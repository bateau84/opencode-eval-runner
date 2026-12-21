"""Limited usage observation from retained OpenCode JSON-line output.

OpenCode 2.2.2 emits root-session step_start and step_finish records. Its
normalized token fields can substitute zeros for unavailable provider usage,
and its cost can be a catalog estimate. This projection is therefore not
whole-invocation usage, provider completeness, or billed spend.
"""
from __future__ import annotations

import json
import math
from collections import Counter
from typing import Any


SOURCE = "opencode.run.json.step_finish"
SCOPE = "matched_emitted_root_session_steps"
TOKEN_NAMES = ("non_cached_input", "visible_output", "reasoning", "cache_read", "cache_write")


def _unavailable(reason: str) -> dict[str, Any]:
    return {
        "source": SOURCE,
        "scope": SCOPE,
        "status": "unavailable",
        "reason": reason,
        "step_count": None,
        "reported_tokens": None,
        "reported_cost_usd": None,
    }


def _unique_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate JSON key")
        value[key] = item
    return value


def _invalid_constant(value: str) -> None:
    raise ValueError("non-finite JSON constant")


def _identity(value: Any) -> bool:
    return type(value) is str and bool(value.strip())


def _token_count(value: Any) -> bool:
    return type(value) is int and 0 <= value <= 2**53 - 1


def _cost(value: Any) -> bool:
    return (
        type(value) in (float, int)
        and 0 <= value
        and (type(value) is float or value <= 2**53 - 1)
        and math.isfinite(value)
    )


def observed_root_step_usage(result: dict[str, Any]) -> dict[str, Any]:
    """Return only comparable observations within a known retained event shape.

    Failed invocations may still have matched emitted steps. Coverage is always
    explicitly limited, even when the saved stream is untruncated.
    """
    if result.get("transport") != "opencode":
        return _unavailable("missing_or_unsupported_transport")
    stdout = result.get("stdout")
    if type(stdout) is not str or not stdout.strip():
        return _unavailable("missing_stdout")
    if result.get("stdout_truncated") is not False:
        return _unavailable("stdout_truncated_or_unknown")
    if type(result.get("stdout_total_chars")) is not int or result["stdout_total_chars"] != len(stdout):
        return _unavailable("stdout_length_mismatch")
    if not stdout.endswith("\n"):
        return _unavailable("stdout_not_line_terminated")
    session = result.get("session_id")
    if not _identity(session):
        return _unavailable("missing_root_session")
    pending: Counter[str] = Counter()
    seen: set[str] = set()
    counts = dict.fromkeys(TOKEN_NAMES, 0)
    costs: list[float | int] = []

    for line in stdout.splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line, object_pairs_hook=_unique_keys, parse_constant=_invalid_constant)
        except (ValueError, RecursionError):
            return _unavailable("unparseable_stdout")
        if type(event) is not dict or type(event.get("type")) is not str:
            return _unavailable("unparseable_stdout")
        kind = event["type"]
        if kind not in {"step_start", "step_finish"}:
            continue
        part = event.get("part")
        if (
            event.get("sessionID") != session
            or type(part) is not dict
            or part.get("sessionID") != session
            or part.get("type") != kind.replace("_", "-")
            or not _identity(part.get("id"))
            or not _identity(part.get("messageID"))
        ):
            return _unavailable("incompatible_step_identity")
        part_id, message = part["id"], part["messageID"]
        if part_id in seen:
            return _unavailable("duplicate_step_part")
        seen.add(part_id)
        if kind == "step_start":
            if pending[message]:
                return _unavailable("overlapping_steps")
            pending[message] += 1
            continue
        if pending[message] != 1:
            return _unavailable("unmatched_step")
        pending[message] -= 1
        tokens = part.get("tokens")
        if type(tokens) is not dict or type(tokens.get("cache")) is not dict:
            return _unavailable("missing_step_usage")
        values = (
            tokens.get("input"), tokens.get("output"), tokens.get("reasoning"),
            tokens["cache"].get("read"), tokens["cache"].get("write"),
        )
        cost = part.get("cost")
        if not all(_token_count(value) for value in values) or not _cost(cost):
            return _unavailable("invalid_step_usage")
        for name, value in zip(TOKEN_NAMES, values):
            counts[name] += value
        costs.append(cost)
    if any(pending.values()):
        return _unavailable("unmatched_step")
    if not costs:
        return _unavailable("no_reported_steps")
    # Keep the JSON number domain lossless for typical JS consumers.
    if not all(_token_count(value) for value in counts.values()):
        return _unavailable("token_total_out_of_range")
    try:
        total_cost = math.fsum(costs)
    except OverflowError:
        return _unavailable("cost_total_out_of_range")
    if not math.isfinite(total_cost):
        return _unavailable("cost_total_out_of_range")
    return {
        "source": SOURCE,
        "scope": SCOPE,
        "status": "observed",
        "reason": None,
        "step_count": len(costs),
        "reported_tokens": counts,
        "reported_cost_usd": total_cost,
    }
