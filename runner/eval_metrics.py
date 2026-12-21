"""Read-only, versioned measurements from generic durable evaluation artifacts."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from runner.eval_artifacts import RunArtifactStore, canonical_json_bytes
from runner.eval_matrix import METADATA_KEY, SCHEMA as MATRIX_SCHEMA, THREE_FACTOR_SCHEMA, matrix_cell_id, treatments_for_schema
from runner.eval_matrix_metrics import matrix_contrasts, project_measures
from runner.eval_output import EvalOutputError, write_output_bytes
from runner.eval_step_usage import observed_root_step_usage
from runner.eval_types import ArtifactIdentity

METRICS_SCHEMA = "opencode-eval-runner/eval-metrics/v1"


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise EvalOutputError(message)


def _boundary_metrics(result: dict[str, Any], name: str) -> dict[str, Any]:
    evidence = result.get("runtime_evidence", {})
    boundary = evidence.get("coverage", {}).get("boundaries", {}).get(name, {})
    status = boundary.get("status")
    starts = boundary.get("starts", {})
    # Partial or unsupported coverage must not masquerade as a measured zero.
    count = (
        starts.get("value")
        if status == "complete" and starts.get("state") == "available"
        else None
    )
    return {"status": status, "starts": count}


def _attempt_metrics(attempt: dict[str, Any]) -> dict[str, Any]:
    result = attempt["result"] or {}
    failure = attempt["failure"]
    text = result.get("text")
    return {
        "attempt": attempt["attempt"],
        "started_at": attempt["started_at"],
        "duration_seconds": attempt["duration_seconds"],
        "host_exit_code": attempt["host_exit_code"],
        "failure": (
            {"plane": failure["plane"], "code": failure["code"]}
            if failure is not None else None
        ),
        "reported_identity": {
            name: result.get(name) if isinstance(result.get(name), str) else None
            for name in ("transport", "model", "reasoning", "agent", "skill")
        },
        "recorded_output_characters": len(text) if isinstance(text, str) else None,
        "runtime": {
            "native": _boundary_metrics(result, "native"),
            "code_mode_execution": _boundary_metrics(result, "code_mode_execution"),
        },
        # Root-step observations cannot establish whole-invocation token totals
        # or billed cost; retain those fields as unavailable.
        "observed_root_step_usage": observed_root_step_usage(result),
        "token_usage": None,
        "monetary_cost": None,
    }


def _phase_metrics(phase: dict[str, Any]) -> dict[str, Any]:
    attempts = [_attempt_metrics(attempt) for attempt in phase["attempts"]]
    return {
        "attempt_count": len(attempts),
        "retry_count": max(0, len(attempts) - 1),
        "failed_attempt_count": sum(item["failure"] is not None for item in attempts),
        "attempt_duration_seconds": sum(item["duration_seconds"] for item in attempts),
        "attempts": attempts,
    }


def _side_metrics(artifact: dict[str, Any], side: str, path: str) -> dict[str, Any]:
    checks = artifact["deterministic_checks"]
    semantic = artifact["judge"]["semantic"]
    return {
        "side": side,
        "classification": artifact["classification"],
        "lane": artifact["lane"],
        "target_readiness": artifact["target"]["evidence_readiness"].get("status"),
        "deterministic_check_counts": {
            status: sum(check.get("status") == status for check in checks)
            for status in ("pass", "fail", "non-evidence")
        },
        "deterministic_check_total": len(checks),
        "judge_semantic_status": semantic.get("status") if semantic else None,
        "target": _phase_metrics(artifact["target"]),
        "judge": _phase_metrics(artifact["judge"]),
        "source_artifact": {
            "schema": artifact["schema"],
            "relative_path": path,
            "evidence_id": artifact["artifact_evidence_id"],
        },
    }


def _matrix_index(manifest: dict[str, Any]) -> dict[tuple[str, int], dict[str, Any]] | None:
    plan = manifest.get("project_metadata", {}).get(METADATA_KEY)
    if plan is None:
        return None
    _require(manifest["summary"].get("status") in {"pass", "verdict"},
             "matrix run did not complete")
    _require(isinstance(plan, dict) and plan.get("schema") in (MATRIX_SCHEMA, THREE_FACTOR_SCHEMA)
             and isinstance(plan.get("blocks"), list) and bool(plan["blocks"]),
             "invalid matrix plan")
    schema = plan["schema"]
    treatments = treatments_for_schema(schema)
    index = {}
    for block in plan["blocks"]:
        _require(isinstance(block, dict), "invalid matrix block")
        case, iteration, order, cells = (block.get(k) for k in ("case", "iteration", "order", "cells"))
        _require(isinstance(case, str) and bool(case) and type(iteration) is int and iteration >= 1,
                 "invalid matrix block identity")
        _require(isinstance(order, list) and len(order) == len(treatments) and all(isinstance(t, str) for t in order)
                 and set(order) == set(treatments) and isinstance(cells, dict)
                 and set(cells) == set(treatments), "invalid matrix treatment order")
        for treatment in order:
            cell = cells[treatment]
            _require(cell == matrix_cell_id(case, treatment), "invalid matrix cell identity")
            key = (cell, iteration)
            _require(key not in index, "duplicate matrix cell")
            index[key] = {"schema": schema, "case": case, "iteration": iteration,
                          "treatment": treatment, "order": order}
    return index


def load_verified_metrics(run_directory: str | Path) -> dict[str, Any]:
    """Project every planned job from verified single or paired records.

    This does not interpret project-owned summary, comparison, or rubric data.
    A missing planned record is an export error, not an invented observation.
    """
    root = Path(run_directory).resolve(strict=True)
    owner_path = root / ".eval-run-owner.json"
    _require(not owner_path.is_symlink(), "run ownership record is a symlink")
    owner = json.loads(owner_path.read_text(encoding="utf-8"))
    _require(
        isinstance(owner, dict) and isinstance(owner.get("run_id"), str)
        and bool(owner["run_id"]), "invalid run ownership record",
    )
    store = RunArtifactStore(root, owner["run_id"])
    manifest = store.read_run_manifest()
    _require(manifest["summary"].get("status") != "running", "run is still running")
    _require(bool(manifest["jobs"]), "run contains no planned jobs")
    matrix_index = _matrix_index(manifest)
    rows = []
    seen = set()
    for job in manifest["jobs"]:
        _require(isinstance(job, dict), "invalid manifest job")
        case, iteration = job.get("case"), job.get("iteration")
        _require(isinstance(case, str) and bool(case)
                 and type(iteration) is int and iteration >= 1,
                 "invalid job identity")
        _require((case, iteration) not in seen, "duplicate planned job")
        seen.add((case, iteration))
        _require(job.get("status") not in {"error", "not-run", "running"},
                 "run contains an unresolved planned job")
        identity = ArtifactIdentity(store.run_id, case, iteration)
        path = job.get("artifact")
        single = store.job_relative_path(identity).as_posix()
        paired = store.paired_job_relative_path(identity).as_posix()
        if path == single:
            artifact = store.read_job_artifact(identity)
            if job.get("status") is not None:
                _require(job["status"] == artifact["classification"],
                         "manifest classification contradicts artifact")
            row = {
                "case": case, "iteration": iteration,
                "pair": None, "sides": [_side_metrics(artifact, "single", single)],
            }
            actual = artifact.get("project_metadata", {}).get(METADATA_KEY)
            if matrix_index is not None:
                expected = matrix_index.get((case, iteration))
                _require(expected is not None and isinstance(actual, dict) and all(
                    actual.get(key) == value for key, value in expected.items()
                ), "matrix artifact identity contradicts manifest")
                row["matrix"] = expected
                row["matrix_project_measures"] = project_measures(artifact["judge"]["semantic"])
            else:
                _require(actual is None, "matrix artifact missing matrix manifest")
            rows.append(row)
        elif path == paired:
            _require(matrix_index is None, "matrix cell must be a single-sided artifact")
            pair = store.read_paired_job_artifact(identity)
            comparison = pair.get("comparison")
            if job.get("status") is not None and comparison is not None:
                expected = (
                    comparison["decision"]["classification"]
                    if comparison["status"] == "compared" else comparison["status"]
                )
                _require(job["status"] == expected,
                         "manifest classification contradicts paired comparison")
            rows.append({
                "case": case, "iteration": iteration,
                "pair": {
                    "evidence_id": pair["paired_artifact_evidence_id"],
                    "relative_path": paired,
                    "execution_policy": pair["execution_policy"],
                    "comparison_status": comparison["status"] if comparison else None,
                },
                "sides": [
                    _side_metrics(pair["sides"][name], name, paired + "#/sides/" + name)
                    for name in pair["execution_policy"]["order"]
                ],
            })
        else:
            raise EvalOutputError("manifest artifact path does not match planned identity")
    _require(matrix_index is None or seen == set(matrix_index), "matrix manifest is incomplete")
    report = {
        "schema": METRICS_SCHEMA,
        "run_id": store.run_id,
        "manifest_sha256": hashlib.sha256(canonical_json_bytes(manifest)).hexdigest(),
        "planned_job_count": len(manifest["jobs"]),
        "jobs": rows,
    }
    if matrix_index is not None:
        report["matrix_contrasts"] = matrix_contrasts(rows)
    return report


def write_metrics(run_directory: str | Path, destination: str | None, stdout: Any) -> None:
    model = load_verified_metrics(run_directory)
    payload = json.dumps(model, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    write_output_bytes(payload.encode("utf-8"), destination, stdout, run_directory=run_directory)
