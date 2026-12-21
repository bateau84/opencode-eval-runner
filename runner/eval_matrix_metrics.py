"""Descriptive within-block contrasts, never a promotion verdict."""
from __future__ import annotations

import math
import re
from collections import defaultdict
from typing import Any

from runner.eval_matrix import TREATMENTS, THREE_FACTOR_TREATMENTS, THREE_FACTOR_SCHEMA, SCHEMA as MATRIX_SCHEMA, treatments_for_schema
from runner.eval_step_usage import TOKEN_NAMES

SCHEMA = "opencode-eval-runner/matrix-contrasts/v1"
_NAME = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")


def _number(value: Any) -> bool:
    return (type(value) in (int, float) and abs(value) <= 2**53 - 1
            and math.isfinite(value))


def project_measures(semantic: Any) -> dict[str, Any]:
    """Opt-in numeric project measures; never copy judge prose or arbitrary data."""
    data = semantic.get("data") if isinstance(semantic, dict) else None
    raw = data.get("matrix_measures") if isinstance(data, dict) else None
    if not isinstance(data, dict) or "matrix_measures" not in data:
        return {"status": "absent", "measures": {}}
    if not isinstance(raw, dict):
        return {"status": "invalid", "measures": {}}
    for name, measurement in raw.items():
        if (not isinstance(name, str) or not _NAME.fullmatch(name)
                or not isinstance(measurement, dict) or set(measurement) != {"unit", "value"}
                or not isinstance(measurement["unit"], str) or not _NAME.fullmatch(measurement["unit"])
                or (measurement["value"] is not None and not _number(measurement["value"]))):
            return {"status": "invalid", "measures": {}}
    return {"status": "provided", "measures": raw}


def _observed_sum(attempts, getter):
    if not attempts:
        return None
    values = [getter(attempt) for attempt in attempts]
    if not all(_number(v) for v in values):
        return None
    value = sum(values)
    return value if _number(value) else None


def _cell_measures(row):
    side = row["sides"][0]
    measures = {}

    def put(name, unit, value):
        measures[name] = {"unit": unit, "value": value if _number(value) else None}

    for phase_name in ("target", "judge"):
        phase = side[phase_name]
        attempts = phase["attempts"]
        for key, unit in (("attempt_count", "count"), ("retry_count", "count"),
                          ("failed_attempt_count", "count"), ("attempt_duration_seconds", "seconds")):
            put(f"{phase_name}.{key}", unit, phase[key])
        final = attempts[-1] if attempts else {}
        put(f"{phase_name}.final_recorded_output_characters", "characters",
            final.get("recorded_output_characters"))
        for boundary in ("native", "code_mode_execution"):
            put(f"{phase_name}.{boundary}_starts", "count", _observed_sum(
                attempts, lambda a: a["runtime"][boundary]["starts"]))
        for token in TOKEN_NAMES:
            put(f"{phase_name}.observed_root_{token}_tokens", "tokens", _observed_sum(
                attempts, lambda a: (a["observed_root_step_usage"]["reported_tokens"] or {}).get(token)))
        put(f"{phase_name}.observed_root_reported_cost", "usd", _observed_sum(
            attempts, lambda a: a["observed_root_step_usage"]["reported_cost_usd"]))
    for name, measurement in row["matrix_project_measures"]["measures"].items():
        measures[f"project.{name}"] = measurement
    return measures


def _contrast(values):
    b, a, s, both = (values[name] for name in TREATMENTS)
    deltas = {"agent_without_skill": a - b, "skill_without_agent": s - b,
              "combined": both - b, "skill_with_agent": both - a, "agent_with_skill": both - s,
              "interaction": both - a - s + b}
    if set(values) == set(THREE_FACTOR_TREATMENTS):
        t, at, st, ast = (values[name] for name in ("T", "AT", "ST", "AST"))
        deltas.update({
            "all_factors": ast - b,
            "supplemental_without_agent_or_skill": t - b,
            "supplemental_with_agent": at - a,
            "supplemental_with_skill": st - s,
            "supplemental_with_agent_and_skill": ast - both,
            "agent_with_supplemental": at - t,
            "agent_with_skill_and_supplemental": ast - st,
            "skill_with_supplemental": st - t,
            "skill_with_agent_and_supplemental": ast - at,
            "agent_skill_interaction_with_supplemental": ast - at - st + t,
            "agent_supplemental_interaction_without_skill": at - a - t + b,
            "skill_supplemental_interaction_without_agent": st - s - t + b,
            "three_factor_interaction": ast - both - at - st + a + s + t - b,
        })
    return deltas if all(_number(v) for v in deltas.values()) else None


def matrix_contrasts(rows):
    groups = defaultdict(dict)
    for row in rows:
        identity = row["matrix"]
        groups[(identity["case"], identity["iteration"])][identity["treatment"]] = row
    blocks = []
    schemas = set()
    for (case, iteration), cells in groups.items():
        schema = cells["B"]["matrix"].get("schema", MATRIX_SCHEMA)
        schemas.add(schema)
        treatments = treatments_for_schema(schema)
        if set(cells) != set(treatments):
            raise ValueError("incomplete matrix contrast block")
        measures = {treatment: _cell_measures(cells[treatment]) for treatment in treatments}
        classifications = {t: cells[t]["sides"][0]["classification"] for t in treatments}
        eligible = all(value in {"pass", "fail"} for value in classifications.values())
        block_metrics = {}
        for name in sorted(set().union(*(set(m) for m in measures.values()))):
            raw = {t: measures[t].get(name) for t in treatments}
            units = {value["unit"] for value in raw.values() if value is not None}
            values = {t: item["value"] if item is not None else None for t, item in raw.items()}
            reason = None
            if not eligible:
                reason = "non_evidence_cell"
            elif len(units) != 1:
                reason = "incompatible_units"
            elif any(v is None for v in values.values()):
                reason = "missing_measurement"
            deltas = _contrast(values) if reason is None else None
            if reason is None and deltas is None:
                reason = "contrast_out_of_range"
            block_metrics[name] = {"unit": next(iter(units)) if len(units) == 1 else None,
                                   "values": values, "contrasts": deltas,
                                   "unavailable_reason": reason}
        blocks.append({"case": case, "iteration": iteration,
                       "order": cells["B"]["matrix"]["order"],
                       "classifications": classifications, "eligible": eligible,
                       "project_measure_status": {t: cells[t]["matrix_project_measures"]["status"] for t in treatments},
                       "metrics": block_metrics})
    if len(schemas) > 1:
        raise ValueError("cannot combine distinct matrix schemas")
    return {"schema": ("opencode-eval-runner/matrix-contrasts/v2" if THREE_FACTOR_SCHEMA in schemas else SCHEMA), "block_count": len(blocks),
            "eligible_block_count": sum(block["eligible"] for block in blocks),
            "blocks": blocks}
