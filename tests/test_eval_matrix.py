"""Provider-free matrix contract and complete fake-invocation CLI tests."""
import io
import json
import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from container.runtime_evidence import build_runtime_evidence
from runner.cli import parser
from runner.eval_artifacts import RunArtifactStore
from runner.eval_cli import run_eval
from runner.eval_evidence import EvidenceRequirement
from runner.eval_metrics import load_verified_metrics
from runner.eval_matrix import (
    MatrixCell, MatrixProvenance, METADATA_KEY, TREATMENTS, TREATMENT_CHECK,
    plan_matrix_blocks, validate_matrix_cells, THREE_FACTOR_TREATMENTS, THREE_FACTOR_SCHEMA,
)
from runner.eval_types import CheckOutcome, InvocationSpec, NormalizedCase, ArtifactIdentity, SemanticDecision

CASE = NormalizedCase("decision", ("decision",), "standard", {}, {})


def invocation_result(spec):
    evidence = build_runtime_evidence({
        "capture_started": True, "capture_ended": True, "records": [],
        "observer_failures": 0, "callback_failures": 0, "issues": [],
    })
    return 0, {
        "schema": "opencode-eval-runner/v1", "transport": spec.transport,
        "model": spec.model, "reasoning": "provider-default", "reasoning_source": "provider-default",
        "agent": spec.agent, "skill": spec.skill, "exit_code": 0,
        "text": "decision", "stderr": "", "tools": [], "actions": [], "skills_loaded": [],
        "session_id": "session", "runtime_evidence": evidence,
    }


class Profile:
    def __init__(self, root):
        self.root = root
        self.prepare_calls = 0
        self.mutate = lambda cells: None
        self.contaminated = None
        self.catalog = root / "catalog.json"
        self.catalog.write_text("{}")

    def discover_cases(self):
        return (CASE,)

    @contextmanager
    def prepare_matrix(self, case, iteration, order):
        self.prepare_calls += 1
        self.asserted_case = case
        cells = {}
        with tempfile.TemporaryDirectory(dir=self.root) as scratch:
            root = Path(scratch)
            for treatment in order:
                workspace = root / treatment
                workspace.mkdir()
                config_root = workspace / "config"
                config_root.mkdir()
                config = config_root / "opencode.json"
                config.write_text("{}")
                role = "a" * 64 if "A" in treatment else None
                skills = "b" * 64 if "S" in treatment else None
                supplemental = "d" * 64 if "T" in treatment else None
                spec = InvocationSpec(
                    transport="opencode", model="provider/model", reasoning=None,
                    agent="role" if role else "neutral", skill="skill" if skills else None,
                    workspace=workspace, workspace_mode="ro", prompt="same task", system=None,
                    expected_plugin=None, engine="podman", network=None, image="c" * 64,
                    auth=None, database=None, models_catalog=self.catalog, config=config,
                    config_root=config_root, env_names=(), timeout_seconds=60,
                    container_timeout=120, require_local_image=True,
                )
                cells[treatment] = MatrixCell(
                    treatment, spec, EvidenceRequirement(),
                    MatrixProvenance("1" * 64, "2" * 64, "3" * 64, role, skills, supplemental), {},
                )
            self.mutate(cells)
            self.current_cells = cells
            yield cells

    def deterministic_checks(self, case, prepared, target, readiness):
        assert case is CASE
        return [
            CheckOutcome(TREATMENT_CHECK, "fail" if prepared == self.contaminated else "pass", "fixture exposure", {}),
            CheckOutcome("decision", "fail" if prepared in ("B", self.contaminated) else "pass", "fixture decision", {}),
        ]

    def judge_spec(self, case, prepared, target, checks):
        return None

    def parse_judge(self, case, prepared, judge):
        raise AssertionError("judge not expected")


class MatrixTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.profile = Profile(self.root)
        self.artifacts = self.root / "artifacts"

    def cli(self, *args, invoke_result=invocation_result):
        out, err = io.StringIO(), io.StringIO()
        invoker = Mock(side_effect=invoke_result)
        opts = parser().parse_args(["eval", "--profile", "fixture:PROFILE", *args])
        with patch("runner.eval_cli.load_eval_profile", return_value=self.profile):
            code = run_eval(opts, stdout=out, stderr=err, invoker=invoker)
        return code, out.getvalue(), err.getvalue(), invoker

    def test_balanced_plan_without_preparation_or_spend(self):
        code, stdout, _, invoke = self.cli("--matrix", "--matrix-plan", "--all", "--iterations", "4")
        self.assertEqual(code, 0)
        self.assertEqual(self.profile.prepare_calls, 0)
        invoke.assert_not_called()
        model = json.loads(stdout)
        self.assertEqual(model["nominal_target_calls"], 16)
        self.assertEqual(model["maximum_judge_attempts"], 16)
        for position in range(4):
            self.assertEqual({block["order"][position] for block in model["blocks"]}, set(TREATMENTS))
        self.assertEqual(len(set(model["blocks"][0]["cells"].values())), 4)
        self.assertEqual(model["blocks"][0]["cells"], model["blocks"][1]["cells"])

    def test_three_factor_plan_and_retained_results(self):
        code, stdout, _, invoke = self.cli("--matrix", "--matrix-three-factor", "--matrix-plan",
                                          "--all", "--iterations", "8")
        self.assertEqual(code, 0)
        invoke.assert_not_called()
        self.assertEqual(self.profile.prepare_calls, 0)
        plan = json.loads(stdout)
        self.assertEqual(plan["schema"], THREE_FACTOR_SCHEMA)
        self.assertEqual(plan["nominal_target_calls"], 64)
        self.assertEqual(plan["maximum_judge_attempts"], 64)
        for position in range(8):
            self.assertEqual({b["order"][position] for b in plan["blocks"]}, set(THREE_FACTOR_TREATMENTS))
        code, _, stderr, invoke = self.cli("--matrix", "--matrix-three-factor", "--all",
            "--target-model", "provider/model", "--artifact-dir", str(self.artifacts))
        self.assertEqual(code, 1, stderr)
        self.assertEqual(invoke.call_count, 8)
        metrics = load_verified_metrics(self.artifacts)
        self.assertEqual({r["matrix"]["treatment"] for r in metrics["jobs"]}, set(THREE_FACTOR_TREATMENTS))
        self.assertEqual(metrics["matrix_contrasts"]["schema"], "opencode-eval-runner/matrix-contrasts/v2")
        store = RunArtifactStore(self.artifacts, metrics["run_id"])
        for row in metrics["jobs"]:
            metadata = store.read_job_artifact(ArtifactIdentity(store.run_id, row["case"], 1))["project_metadata"][METADATA_KEY]
            self.assertEqual(metadata["schema"], THREE_FACTOR_SCHEMA)
            self.assertEqual(metadata["declared_provenance"]["supplemental_sha256"],
                             "d" * 64 if "T" in metadata["treatment"] else None)

    def test_three_factor_contamination_fails_before_spend(self):
        block = plan_matrix_blocks((CASE,), select_all=True, three_factor=True)[0]
        with self.profile.prepare_matrix(CASE, 1, block.order) as cells:
            validate_matrix_cells(block, cells)
            for treatment, digest in (("AS", "d" * 64), ("AST", "e" * 64), ("ST", None)):
                changed = dict(cells)
                changed[treatment] = replace(cells[treatment], provenance=replace(
                    cells[treatment].provenance, supplemental_sha256=digest))
                with self.assertRaises(ValueError):
                    validate_matrix_cells(block, changed)
        self.profile.mutate = lambda cells: cells.update(AST=replace(cells["AST"],
            provenance=replace(cells["AST"].provenance, supplemental_sha256="e" * 64)))
        code, _, _, invoke = self.cli("--matrix", "--matrix-three-factor", "--all",
            "--target-model", "provider/model", "--artifact-dir", str(self.artifacts))
        self.assertEqual(code, 2)
        invoke.assert_not_called()

    def test_three_factor_flag_requires_matrix(self):
        code, _, _, invoke = self.cli("--matrix-three-factor", "--list")
        self.assertEqual(code, 2)
        invoke.assert_not_called()

    def test_mismatched_preflight_blocks_all_invocations(self):
        def mutate(cells):
            cells["AS"] = replace(cells["AS"], target_spec=replace(cells["AS"].target_spec, prompt="different"))
        self.profile.mutate = mutate
        code, _, _, invoke = self.cli("--matrix", "--cases", "decision", "--target-model", "provider/model",
                                      "--artifact-dir", str(self.artifacts))
        self.assertEqual(code, 2)
        invoke.assert_not_called()
        manifest = json.loads((self.artifacts / "run.json").read_text())
        self.assertEqual(manifest["summary"]["errors"], 1)
        self.assertEqual(manifest["summary"]["not_run"], 3)

    def test_bad_provenance_or_shared_workspace_rejected(self):
        block = plan_matrix_blocks((CASE,), select_all=True)[0]
        with self.profile.prepare_matrix(CASE, 1, block.order) as cells:
            validate_matrix_cells(block, cells)
            polluted = dict(cells)
            polluted["B"] = replace(cells["B"], provenance=replace(cells["B"].provenance, role_sha256="a"*64))
            with self.assertRaisesRegex(ValueError, "must omit"):
                validate_matrix_cells(block, polluted)
            shared = dict(cells)
            shared["S"] = replace(cells["S"], target_spec=replace(cells["S"].target_spec, workspace=cells["B"].target_spec.workspace))
            with self.assertRaisesRegex(ValueError, "distinct"):
                validate_matrix_cells(block, shared)

    def test_live_block_retains_four_verified_results_and_non_evidence(self):
        self.profile.contaminated = "S"
        code, _, stderr, invoke = self.cli("--matrix", "--all", "--target-model", "provider/model",
                                          "--artifact-dir", str(self.artifacts))
        self.assertEqual(code, 1, stderr)
        self.assertEqual(invoke.call_count, 4)
        manifest = json.loads((self.artifacts / "run.json").read_text())
        store = RunArtifactStore(self.artifacts, manifest["run_id"])
        block = manifest["project_metadata"][METADATA_KEY]["blocks"][0]
        self.assertEqual([x.args[0].agent for x in invoke.call_args_list], ["neutral", "role", "role", "neutral"])
        status = {}
        for treatment, id in block["cells"].items():
            cell = store.read_job_artifact(ArtifactIdentity(store.run_id, id, 1))
            self.assertEqual(cell["project_metadata"][METADATA_KEY]["case"], CASE.id)
            self.assertEqual(cell["project_metadata"][METADATA_KEY]["treatment"], treatment)
            status[treatment] = cell["classification"]
        self.assertEqual(status, {"B": "fail", "A": "pass", "AS": "pass", "S": "non-evidence"})
        metrics = load_verified_metrics(self.artifacts)
        self.assertEqual({row["matrix"]["treatment"] for row in metrics["jobs"]}, set(TREATMENTS))
        self.assertTrue(all(row["matrix"]["case"] == CASE.id for row in metrics["jobs"]))

    def test_project_judge_measure_contrasts_from_verified_artifacts(self):
        self.profile.judge_spec = lambda case, prepared, target, checks: replace(
            self.profile.current_cells[prepared].target_spec,
            prompt="judge " + prepared, agent="judge", skill=None)
        values = {"B": 0.25, "A": 0.5, "S": 0.5, "AS": 1.0}
        self.profile.parse_judge = lambda case, prepared, judge: SemanticDecision(
            "pass", "quality", {"matrix_measures": {"decision-quality": {
                "unit": "ratio", "value": values[prepared]}}})
        code, _, stderr, invoke = self.cli("--matrix", "--all", "--target-model", "provider/model",
                                          "--artifact-dir", str(self.artifacts))
        self.assertEqual(code, 1, stderr)
        self.assertEqual(invoke.call_count, 8)
        report = load_verified_metrics(self.artifacts)["matrix_contrasts"]
        self.assertEqual(report["eligible_block_count"], 1)
        measure = report["blocks"][0]["metrics"]["project.decision-quality"]
        self.assertEqual(measure["values"], values)
        self.assertEqual(measure["contrasts"]["interaction"], 0.25)

    def test_unassessable_first_cell_does_not_poison_later_judge_controls(self):
        original = self.profile.deterministic_checks
        self.profile.deterministic_checks = lambda case, prepared, target, readiness: (
            *original(case, prepared, target, readiness),
            CheckOutcome("response-evidence", "non-evidence" if prepared == "B" else "pass", "fixture", {}))
        self.profile.judge_spec = lambda case, prepared, target, checks: (
            None if prepared == "B" else replace(self.profile.current_cells[prepared].target_spec,
                agent="judge", skill=None, prompt="judge " + prepared))
        self.profile.parse_judge = lambda case, prepared, judge: SemanticDecision("pass", "quality", {})
        code, _, stderr, invoke = self.cli("--matrix", "--all", "--target-model", "provider/model",
                                          "--artifact-dir", str(self.artifacts))
        self.assertEqual(code, 1, stderr)
        self.assertEqual(invoke.call_count, 7)
        report = load_verified_metrics(self.artifacts)["matrix_contrasts"]["blocks"][0]
        self.assertEqual(report["classifications"]["B"], "non-evidence")
        self.assertFalse(report["eligible"])
        self.assertEqual({t: report["classifications"][t] for t in ("A", "S", "AS")},
                         {"A": "pass", "S": "pass", "AS": "pass"})

    def test_judge_no_route_is_identified_without_exposing_raw_logs_or_retrying(self):
        self.profile.judge_spec = lambda case, prepared, target, checks: replace(
            self.profile.current_cells[prepared].target_spec,
            prompt="judge " + prepared, agent="judge", skill=None)
        # The private provider diagnostic must never be echoed to the terminal.
        raw = {"type": "error", "error": {
            "type": "provider.no-route", "message": "private-model-diagnostic"}}
        def failed_judge(spec):
            status, result = invocation_result(spec)
            if spec.agent == "judge":
                result.update(exit_code=1, text="", stdout=json.dumps(raw))
            return status, result
        code, stdout, stderr, invoke = self.cli(
            "--matrix", "--all", "--target-model", "provider/model",
            "--transport-retries", "1", "--artifact-dir", str(self.artifacts),
            invoke_result=failed_judge)
        self.assertEqual(code, 1, stderr)
        self.assertEqual(invoke.call_count, 8)
        self.assertEqual(stdout.count("judge: provider.no-route"), 4)
        self.assertNotIn("private-model-diagnostic", stdout + stderr)
        manifest = json.loads((self.artifacts / "run.json").read_text())
        self.assertEqual(manifest["summary"]["non-evidence"], 4)
        store = RunArtifactStore(self.artifacts, manifest["run_id"])
        for job in manifest["jobs"]:
            artifact = store.read_job_artifact(ArtifactIdentity(store.run_id, job["case"], job["iteration"]))
            self.assertIsNone(artifact["target"]["attempts"][0]["failure"])
            failure = artifact["judge"]["attempts"][0]["failure"]
            self.assertEqual(failure["code"], "product_no_route")
            self.assertFalse(failure["retry_safe"])

    def test_model_text_cannot_masquerade_as_structured_no_route(self):
        from runner.eval_execute import _classify_result
        marker = json.dumps({"type": "error", "error": {"type": "provider.no-route"}})
        for stdout in (marker.replace('"error"', '"text"', 1),
                       json.dumps({"type": "text", "text": marker}),
                       "provider.no-route", "{truncated"):
            result = {"transport": "opencode", "stdout": stdout, "exit_code": 1}
            self.assertEqual(_classify_result(result, 0).code, "product_error")
        self.assertEqual(_classify_result(
            {"transport": "github-copilot-cli", "stdout": marker, "exit_code": 1}, 0).code,
            "product_error")
        self.assertIsNone(_classify_result(
            {"transport": "opencode", "stdout": marker, "exit_code": 0}, 0))

    def test_no_judge_spend_when_exposure_invalid(self):
        self.profile.contaminated = "S"
        original = self.profile.judge_spec
        self.profile.judge_spec = Mock(side_effect=original)
        code, _, stderr, invoke = self.cli("--matrix", "--all", "--target-model", "provider/model",
                                          "--artifact-dir", str(self.artifacts))
        self.assertEqual(code, 1, stderr)
        self.assertEqual(invoke.call_count, 4)
        self.assertEqual(self.profile.judge_spec.call_count, 3)
        self.assertNotIn("S", [call.args[1] for call in self.profile.judge_spec.call_args_list])


if __name__ == "__main__":
    unittest.main()
