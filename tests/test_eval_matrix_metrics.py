"""Provider-free contrasts on matched blocks; no pooling or missing-as-zero."""
import unittest
from runner.eval_matrix import TREATMENTS, THREE_FACTOR_TREATMENTS, THREE_FACTOR_SCHEMA
from runner.eval_matrix_metrics import matrix_contrasts, project_measures


def row(treatment, value, *, classification="pass", iteration=1, unit="ratio"):
    usage = {"reported_tokens": None, "reported_cost_usd": None}
    phase = {"attempt_count": 1, "retry_count": 0, "failed_attempt_count": 0,
             "attempt_duration_seconds": 2.0, "attempts": [{
                 "recorded_output_characters": 12, "runtime": {
                     "native": {"starts": 0}, "code_mode_execution": {"starts": None}},
                 "observed_root_step_usage": usage}]}
    return {"matrix": {"case": "task", "iteration": iteration, "treatment": treatment,
                       "order": list(TREATMENTS)},
            "matrix_project_measures": project_measures({"data": {"matrix_measures": {
                "judgment": {"value": value, "unit": unit}}}}),
            "sides": [{"target": phase, "judge": phase, "classification": classification}]}


class MatrixMetricTests(unittest.TestCase):
    def test_matched_effects_and_missing_telemetry(self):
        rows = [row(t, v) for t, v in zip(TREATMENTS, [0.25, 0.5, 0.5, 1.0])]
        report = matrix_contrasts(rows)
        self.assertEqual(report["eligible_block_count"], 1)
        metrics = report["blocks"][0]["metrics"]
        self.assertEqual(metrics["project.judgment"]["contrasts"], {
            "agent_without_skill": 0.25, "skill_without_agent": 0.25,
            "combined": 0.75, "skill_with_agent": 0.5, "agent_with_skill": 0.5,
            "interaction": 0.25})
        self.assertEqual(metrics["target.native_starts"]["contrasts"]["combined"], 0)
        self.assertIsNone(metrics["target.observed_root_cache_read_tokens"]["contrasts"])
        self.assertEqual(metrics["target.observed_root_cache_read_tokens"]["unavailable_reason"],
                         "missing_measurement")

    def test_three_factor_conditional_effects_and_interaction(self):
        values = dict(zip(THREE_FACTOR_TREATMENTS, (1, 2, 3, 4, 5, 6, 7, 10)))
        rows = [row(t, v) for t, v in values.items()]
        for r in rows:
            r["matrix"].update(schema=THREE_FACTOR_SCHEMA, order=list(THREE_FACTOR_TREATMENTS))
        report = matrix_contrasts(rows)
        self.assertEqual(report["schema"], "opencode-eval-runner/matrix-contrasts/v2")
        m = report["blocks"][0]["metrics"]["project.judgment"]
        self.assertEqual(m["values"], values)
        self.assertEqual(m["contrasts"]["supplemental_with_agent_and_skill"], 6)
        self.assertEqual(m["contrasts"]["supplemental_without_agent_or_skill"], 4)
        self.assertEqual(m["contrasts"]["three_factor_interaction"], 2)
        rows[-1]["sides"][0]["classification"] = "non-evidence"
        self.assertIsNone(matrix_contrasts(rows)["blocks"][0]["metrics"]["project.judgment"]["contrasts"])

    def test_non_evidence_retains_values_but_suppresses_contrasts(self):
        rows = [row(t, 1, classification="non-evidence" if t == "A" else "pass")
                for t in TREATMENTS]
        report = matrix_contrasts(rows)
        self.assertEqual(report["eligible_block_count"], 0)
        metric = report["blocks"][0]["metrics"]["project.judgment"]
        self.assertEqual(metric["values"]["A"], 1)
        self.assertIsNone(metric["contrasts"])
        self.assertEqual(metric["unavailable_reason"], "non_evidence_cell")

    def test_units_and_missing_values_not_coerced(self):
        rows = [row(t, None if t == "S" else 0, unit="count" if t == "A" else "ratio")
                for t in TREATMENTS]
        self.assertEqual(matrix_contrasts(rows)["blocks"][0]["metrics"]["project.judgment"]
                         ["unavailable_reason"], "incompatible_units")
        rows = [row(t, None if t == "S" else 0) for t in TREATMENTS]
        self.assertEqual(matrix_contrasts(rows)["blocks"][0]["metrics"]["project.judgment"]
                         ["unavailable_reason"], "missing_measurement")

    def test_project_measure_contract_does_not_copy_evidence_text(self):
        self.assertEqual(project_measures({"data": {"evidence": "untrusted prose"}})["status"], "absent")
        for bad in (True, float("nan"), 2**60, "0", {"nested": 1}):
            self.assertEqual(project_measures({"data": {"matrix_measures": {
                "quality": {"unit": "ratio", "value": bad}}}})["status"], "invalid")
        self.assertEqual(project_measures({"data": {"matrix_measures": {
            "quality": {"unit": "ratio", "value": 0.0}}, "secret": "never copy"}}),
            {"status": "provided", "measures": {"quality": {"unit": "ratio", "value": 0.0}}})

    def test_repetitions_not_pooled(self):
        rows = [row(t, i, iteration=i) for i in (1, 2) for t in TREATMENTS]
        report = matrix_contrasts(rows)
        self.assertEqual(report["block_count"], 2)
        self.assertEqual([block["iteration"] for block in report["blocks"]], [1, 2])
