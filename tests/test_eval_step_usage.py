"""Provider-free tests of the limited OpenCode step-finish usage projection."""
import json
import unittest

from runner.eval_step_usage import observed_root_step_usage


def step(kind, id, *, message="m", session="s", tokens=None, cost=0.0):
    part = {"id": id, "sessionID": session, "messageID": message,
            "type": kind.replace("_", "-")}
    if kind == "step_finish":
        part["tokens"] = tokens if tokens is not None else {
            "input": 20, "output": 3, "reasoning": 2,
            "cache": {"read": 100, "write": 5},
        }
        part["cost"] = cost
    return {"type": kind, "sessionID": session, "part": part}


def result(*events, **overrides):
    stdout = "".join(json.dumps(event) + "\n" for event in events)
    return {"transport": "opencode", "session_id": "s", "stdout": stdout,
            "stdout_total_chars": len(stdout), "stdout_truncated": False,
            **overrides}


class StepUsageTests(unittest.TestCase):
    def test_normalized_reported_fields_sum_over_steps(self):
        usage = observed_root_step_usage(result(
            step("step_start", "a"), step("step_finish", "b", cost=0.1),
            step("step_start", "c"), step("step_finish", "d", cost=0.02),
        ))
        self.assertEqual(usage["status"], "observed")
        self.assertEqual(usage["scope"], "matched_emitted_root_session_steps")
        self.assertEqual(usage["step_count"], 2)
        self.assertEqual(usage["reported_tokens"], {
            "non_cached_input": 40, "visible_output": 6, "reasoning": 4,
            "cache_read": 200, "cache_write": 10,
        })
        self.assertAlmostEqual(usage["reported_cost_usd"], 0.12)

    def test_valid_zero_is_reported_zero_not_missing(self):
        usage = observed_root_step_usage(result(
            step("step_start", "a"),
            step("step_finish", "b", tokens={"input": 0, "output": 0, "reasoning": 0,
                                               "cache": {"read": 0, "write": 0}}),
        ))
        self.assertEqual(usage["status"], "observed")
        self.assertEqual(usage["reported_cost_usd"], 0.0)
        self.assertEqual(sum(usage["reported_tokens"].values()), 0)

    def test_unavailable_capture_is_not_zero(self):
        cases = [
            ({}, "missing_or_unsupported_transport"),
            (result(transport="github-copilot-cli"), "missing_or_unsupported_transport"),
            (result(), "missing_stdout"),
            (result(step("step_start", "a"), stdout_truncated=True), "stdout_truncated_or_unknown"),
            (result(step("step_start", "a"), stdout_total_chars=1), "stdout_length_mismatch"),
            (result(stdout="{}", stdout_total_chars=2), "stdout_not_line_terminated"),
            (result(stdout="malformed\n", stdout_total_chars=10), "unparseable_stdout"),
            (result({"type": "text"}), "no_reported_steps"),
        ]
        for data, reason in cases:
            with self.subTest(reason=reason):
                usage = observed_root_step_usage(data)
                self.assertEqual(usage["reason"], reason)
                self.assertIsNone(usage["reported_tokens"])
                self.assertIsNone(usage["reported_cost_usd"])

    def test_refuses_ambiguous_step_accounting(self):
        cases = [
            ((step("step_start", "a"),), "unmatched_step"),
            ((step("step_finish", "b"),), "unmatched_step"),
            ((step("step_start", "a"), step("step_finish", "a")), "duplicate_step_part"),
            ((step("step_start", "a"), step("step_start", "b")), "overlapping_steps"),
            ((step("step_start", "a"), step("step_finish", "b", message="other")), "unmatched_step"),
            ((step("step_start", "a", session="child"),), "incompatible_step_identity"),
        ]
        for events, reason in cases:
            with self.subTest(reason=reason):
                self.assertEqual(observed_root_step_usage(result(*events))["reason"], reason)

    def test_missing_redacted_negative_and_boolean_usage_is_refused(self):
        for tokens, cost in [
            ({}, 0),
            ({"input": True, "output": 0, "reasoning": 0, "cache": {"read": 0, "write": 0}}, 0),
            ({"input": -1, "output": 0, "reasoning": 0, "cache": {"read": 0, "write": 0}}, 0),
            ({"input": "<redacted>", "output": 0, "reasoning": 0, "cache": {"read": 0, "write": 0}}, 0),
            (None, -1),
            (None, True),
        ]:
            with self.subTest(tokens=tokens, cost=cost):
                usage = observed_root_step_usage(result(
                    step("step_start", "a"), step("step_finish", "b", tokens=tokens, cost=cost),
                ))
                self.assertEqual(usage["status"], "unavailable")


if __name__ == "__main__":
    unittest.main()
