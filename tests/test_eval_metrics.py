"""Provider-free coverage for the generic offline metrics projection."""
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from container.runtime_evidence import build_runtime_evidence, unsupported_runtime_evidence
from runner.cli import parser
from runner.eval_artifacts import (
    EVAL_ARTIFACT_SCHEMA, EVAL_PAIRED_ARTIFACT_SCHEMA, EVAL_RUN_SCHEMA,
    attach_artifact_evidence_id, attach_paired_artifact_evidence_id,
    calculate_pair_id, claim_run_artifact_directory,
)
from runner.eval_cli import run_eval
from runner.eval_metrics import load_verified_metrics
from runner.eval_types import ArtifactIdentity


def phase_attempt(number=1, *, failure=None, evidence=None, text=""):
    return {
        "attempt": number, "started_at": "2026-01-01T00:00:00Z",
        "duration_seconds": 2.5, "host_exit_code": 0 if not failure else 1,
        "result": None if failure else {
            "schema": "opencode-eval-runner/v1",
            "model": "provider/model", "text": text,
            "runtime_evidence": evidence if evidence is not None else build_runtime_evidence({
                "capture_started": True, "capture_ended": True, "records": [],
                "observer_failures": 0, "callback_failures": 0, "issues": [],
            }),
        },
        "failure": failure,
    }


def artifact(identity, classification="pass", *, attempts=None):
    return attach_artifact_evidence_id({
        "schema": EVAL_ARTIFACT_SCHEMA, "run_id": identity.run_id,
        "case": identity.case_id, "iteration": identity.iteration,
        "lane": "standard", "classification": classification, "timing": {},
        "target": {"attempts": attempts if attempts is not None else [phase_attempt()],
                   "evidence_readiness": {}},
        "deterministic_checks": [{"name": "test", "status": classification}],
        "judge": {"attempts": [], "semantic": None},
        "project_metadata": {},
    })


class TestMetrics(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "run"
        self.store = claim_run_artifact_directory(self.root, "run-1")
        self.identity = ArtifactIdentity("run-1", "case-1", 1)

    def manifest(self, jobs, status="pass"):
        self.store.write_run_manifest({
            "schema": EVAL_RUN_SCHEMA, "run_id": "run-1",
            "created_at": "2026-01-01T00:00:00Z",
            "selection": {}, "iterations": 1,
            "concurrency": {"standard": 1, "runtime": 1}, "jobs": jobs,
            "summary": {"status": status},
        })

    def job(self, *, paired=False):
        path = self.store.paired_job_relative_path if paired else self.store.job_relative_path
        return {"case": self.identity.case_id, "iteration": 1,
                "artifact": path(self.identity).as_posix()}

    def invoke(self, *options):
        out, err, invoker = io.StringIO(), io.StringIO(), Mock(side_effect=AssertionError("model invoked"))
        args = parser().parse_args(["eval", "--metrics-run", str(self.root), *options])
        code = run_eval(args, stdout=out, stderr=err, invoker=invoker)
        invoker.assert_not_called()
        return code, out.getvalue(), err.getvalue()

    def test_single_attempt_metrics_and_no_judge(self):
        fail = {"plane": "infrastructure", "code": "unavailable", "message": "retry",
                "retry_safe": True}
        data = artifact(self.identity, attempts=[
            phase_attempt(failure=fail), phase_attempt(2, text="abc"),
        ])
        self.store.write_job_artifact(self.identity, data)
        self.manifest([self.job()])
        result = load_verified_metrics(self.root)
        side = result["jobs"][0]["sides"][0]
        self.assertEqual(side["source_artifact"]["evidence_id"], data["artifact_evidence_id"])
        self.assertEqual(side["target"]["attempt_count"], 2)
        self.assertEqual(side["target"]["retry_count"], 1)
        self.assertEqual(side["target"]["failed_attempt_count"], 1)
        self.assertEqual(side["target"]["attempt_duration_seconds"], 5.0)
        failed, success = side["target"]["attempts"]
        self.assertIsNone(failed["recorded_output_characters"])
        self.assertIsNone(failed["runtime"]["native"]["starts"])
        self.assertEqual(success["recorded_output_characters"], 3)
        self.assertEqual(success["runtime"]["native"]["starts"], 0)
        self.assertIsNone(success["token_usage"])
        self.assertIsNone(success["monetary_cost"])
        self.assertEqual(side["judge"]["attempt_count"], 0)
        self.assertIsNone(side["judge_semantic_status"])
        code, payload, _ = self.invoke()
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(payload), result)

    def test_reported_step_usage_is_retained_without_claiming_billing(self):
        attempt = phase_attempt(text="answer")
        events = [
            {"type": "step_start", "sessionID": "s",
             "part": {"type": "step-start", "id": "start", "messageID": "m", "sessionID": "s"}},
            {"type": "step_finish", "sessionID": "s",
             "part": {"type": "step-finish", "id": "finish", "messageID": "m", "sessionID": "s",
                      "tokens": {"input": 8, "output": 4, "reasoning": 1,
                                 "cache": {"read": 3, "write": 0}}, "cost": 0.01}},
        ]
        stdout = "".join(json.dumps(event) + "\n" for event in events)
        attempt["result"].update({"transport": "opencode", "session_id": "s", "stdout": stdout,
                                  "stdout_total_chars": len(stdout), "stdout_truncated": False})
        data = artifact(self.identity, attempts=[attempt])
        self.store.write_job_artifact(self.identity, data)
        self.manifest([self.job()])
        row = load_verified_metrics(self.root)["jobs"][0]["sides"][0]["target"]["attempts"][0]
        self.assertEqual(row["observed_root_step_usage"]["reported_tokens"]["non_cached_input"], 8)
        self.assertEqual(row["observed_root_step_usage"]["reported_cost_usd"], 0.01)
        self.assertIsNone(row["token_usage"])
        self.assertIsNone(row["monetary_cost"])

    def test_paired_order_non_evidence_and_unsupported_coverage(self):
        baseline = artifact(self.identity, "non-evidence", attempts=[
            phase_attempt(evidence=unsupported_runtime_evidence("fixture"))
        ])
        candidate = artifact(self.identity)
        pair = attach_paired_artifact_evidence_id({
            "schema": EVAL_PAIRED_ARTIFACT_SCHEMA, "run_id": "run-1",
            "case": "case-1", "iteration": 1,
            "pair_id": calculate_pair_id("run-1", "case-1", 1),
            "execution_policy": {"mode": "sequential", "order": ["candidate", "baseline"]},
            "sides": {"baseline": baseline, "candidate": candidate},
        })
        self.store.write_paired_job_artifact(self.identity, pair)
        self.manifest([self.job(paired=True)], status="verdict")
        row = load_verified_metrics(self.root)["jobs"][0]
        self.assertEqual(row["pair"]["evidence_id"], pair["paired_artifact_evidence_id"])
        self.assertEqual([side["side"] for side in row["sides"]], ["candidate", "baseline"])
        side = row["sides"][1]
        self.assertEqual(side["classification"], "non-evidence")
        self.assertEqual(side["target"]["attempts"][0]["runtime"]["native"],
                         {"status": "unsupported", "starts": None})
        self.assertEqual(side["target"]["attempts"][0]["recorded_output_characters"], 0)

    def test_missing_duplicate_corrupt_or_running_refused(self):
        self.manifest([self.job()])
        self.assertEqual(self.invoke()[0], 2)
        self.store.write_job_artifact(self.identity, artifact(self.identity))
        self.manifest([self.job(), self.job()])
        self.assertEqual(self.invoke()[0], 2)
        self.manifest([self.job()], status="running")
        self.assertEqual(self.invoke()[0], 2)
        self.manifest([self.job()])
        path = self.store.job_path(self.identity)
        data = json.loads(path.read_text())
        data["classification"] = "fail"
        path.write_text(json.dumps(data))
        code, out, _ = self.invoke()
        self.assertEqual((code, out), (2, ""))

    def test_output_protection_and_live_options(self):
        self.store.write_job_artifact(self.identity, artifact(self.identity))
        self.manifest([self.job()])
        before = self.store.run_manifest_path.read_bytes()
        self.assertEqual(self.invoke("--output", str(self.store.run_manifest_path))[0], 2)
        self.assertEqual(self.store.run_manifest_path.read_bytes(), before)
        self.assertEqual(self.invoke("--all")[0], 2)
        self.assertEqual(self.invoke("--target-model", "provider/model")[0], 2)
        self.assertEqual(self.invoke("--format", "html")[0], 2)
        target = self.root.parent / "measurements.json"
        self.assertEqual(self.invoke("--output", str(target))[0], 0)
        self.assertEqual(json.loads(target.read_text())["schema"], "opencode-eval-runner/eval-metrics/v1")


if __name__ == "__main__":
    unittest.main()
