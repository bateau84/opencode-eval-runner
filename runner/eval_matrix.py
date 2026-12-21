"""Controlled, sequential two- or three-factor blocks over the eval lifecycle.

Project-owned profiles retain responsibility for actual treatment exposure,
fixture preparation and assessment. Equality of declared digests is a
precondition, not evidence that a model received those bytes.
"""
from __future__ import annotations

import hashlib
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, fields, replace
from pathlib import Path
from typing import Any

from runner.eval_artifacts import canonical_json_bytes
from runner.eval_classification import EvalProfileCallbacks
from runner.eval_engine import build_eval_artifact, run_evaluation_phase
from runner.eval_evidence import EvidenceRequirement
from runner.eval_execute import InvokeAdapter, SleepFn, invoke_once
from runner.eval_plan import select_cases, validate_iterations
from runner.oci_image import validate_immutable_image_identity
from runner.eval_types import CheckOutcome, EvalJob, InvocationSpec, NormalizedCase, RetryPolicy

TREATMENTS = ("B", "A", "S", "AS")
THREE_FACTOR_TREATMENTS = (*TREATMENTS, "T", "AT", "ST", "AST")
# Balanced consecutive block orders. Each treatment occupies each position once
# over four repetitions. No reliance on the random module's implementation.
_ORDER = ("B", "A", "AS", "S")
_THREE_FACTOR_ORDER = ("B", "A", "AS", "S", "ST", "AST", "AT", "T")
SCHEMA = "opencode-eval-runner/eval-matrix/v1"
THREE_FACTOR_SCHEMA = "opencode-eval-runner/eval-matrix/v2"
METADATA_KEY = "runner_eval_matrix"
TREATMENT_CHECK = "matrix-treatment-integrity"
_DIGEST = re.compile(r"^[0-9a-f]{64}$")
_VARYING_SPEC_FIELDS = {"workspace", "config", "config_root", "agent", "skill"}


@dataclass(frozen=True)
class MatrixProvenance:
    """Project-declared SHA-256 digests of common controls and factor contents."""

    fixture_sha256: str
    policy_sha256: str
    rubric_sha256: str
    role_sha256: str | None
    skills_sha256: str | None
    supplemental_sha256: str | None = None


@dataclass(frozen=True)
class MatrixCell:
    """Independently prepared input for one treatment of the common case."""

    prepared: Any
    target_spec: InvocationSpec
    evidence_requirement: EvidenceRequirement
    provenance: MatrixProvenance
    project_metadata: dict[str, Any]


@dataclass(frozen=True)
class MatrixBlock:
    case: NormalizedCase
    iteration: int
    order: tuple[str, ...]

    @property
    def schema(self) -> str:
        for schema in (SCHEMA, THREE_FACTOR_SCHEMA):
            expected = treatments_for_schema(schema)
            if len(self.order) == len(expected) and set(self.order) == set(expected):
                return schema
        raise ValueError("matrix block has an unsupported treatment order")

    def cell_id(self, treatment: str) -> str:
        if treatment not in self.order:
            raise ValueError("unknown matrix treatment")
        # Keep cell identity bounded even for long arbitrary project case IDs.
        return matrix_cell_id(self.case.id, treatment)

    def jobs(self) -> tuple[EvalJob, ...]:
        return tuple(
            EvalJob(
                replace(self.case, id=self.cell_id(treatment), selectors=(self.cell_id(treatment),)),
                self.iteration,
                f"{self.case.id}#{self.iteration}/{treatment}",
            )
            for treatment in self.order
        )

    def record(self) -> dict[str, Any]:
        return {
            "case": self.case.id, "iteration": self.iteration,
            "order": list(self.order),
            "cells": {t: self.cell_id(t) for t in self.order},
        }


def treatments_for_schema(schema: str) -> tuple[str, ...]:
    if schema == SCHEMA:
        return TREATMENTS
    if schema == THREE_FACTOR_SCHEMA:
        return THREE_FACTOR_TREATMENTS
    raise ValueError("unknown matrix schema")


def matrix_cell_id(case_id: str, treatment: str) -> str:
    digest = hashlib.sha256(canonical_json_bytes([case_id, treatment])).hexdigest()
    return f"matrix-{treatment}-{digest}"


def plan_matrix_blocks(
    cases: Sequence[NormalizedCase], *, selectors: Sequence[str] = (),
    select_all: bool = False, iterations: int = 1, three_factor: bool = False,
) -> tuple[MatrixBlock, ...]:
    count = validate_iterations(iterations)
    selected = select_cases(cases, selectors=selectors, select_all=select_all)
    blocks = []
    base_order = _THREE_FACTOR_ORDER if three_factor else _ORDER
    for index, case in enumerate(selected):
        for iteration in range(1, count + 1):
            offset = (index + iteration - 1) % len(base_order)
            order = base_order[offset:] + base_order[:offset]
            blocks.append(MatrixBlock(case, iteration, order))
    return tuple(blocks)


def validate_matrix_cells(block: MatrixBlock, cells: Mapping[str, MatrixCell]) -> None:
    """Fail before any target invocation when declared controls disagree."""
    treatments = treatments_for_schema(block.schema)
    if set(cells) != set(treatments):
        raise ValueError("matrix block must contain each planned treatment exactly once")
    if any(not isinstance(cell, MatrixCell) for cell in cells.values()):
        raise ValueError("matrix preparation must supply MatrixCell inputs")
    common = cells["B"]
    workspaces: list[Path] = []
    factors = (("role_sha256", "A"), ("skills_sha256", "S"), ("supplemental_sha256", "T"))
    factor_digests: dict[str, str] = {}
    for treatment in treatments:
        cell = cells[treatment]
        spec = cell.target_spec
        prov = cell.provenance
        if not isinstance(spec, InvocationSpec) or not isinstance(prov, MatrixProvenance):
            raise ValueError("invalid matrix invocation or provenance")
        if not isinstance(cell.evidence_requirement, EvidenceRequirement):
            raise ValueError("matrix requires an explicit evidence requirement")
        if type(cell.project_metadata) is not dict or METADATA_KEY in cell.project_metadata:
            raise ValueError("invalid or reserved matrix project metadata")
        canonical_json_bytes(cell.project_metadata)
        for field in ("fixture_sha256", "policy_sha256", "rubric_sha256"):
            value = getattr(prov, field)
            if type(value) is not str or _DIGEST.fullmatch(value) is None:
                raise ValueError(f"matrix requires a valid {field}")
            if value != getattr(common.provenance, field):
                raise ValueError(f"matrix common {field} differs between treatments")
        for field, factor in factors:
            value = getattr(prov, field)
            if factor in treatment:
                if type(value) is not str or _DIGEST.fullmatch(value) is None:
                    raise ValueError(f"matrix {treatment} requires a valid {field}")
                if factor_digests.setdefault(field, value) != value:
                    raise ValueError(f"matrix {field} bytes differ between treatments")
            elif value is not None:
                raise ValueError(f"matrix {treatment} must omit {field}")
        if spec.transport != "opencode" or not isinstance(spec.model, str) or not spec.model.strip():
            raise ValueError("matrix v1 requires explicit OpenCode target model")
        validate_immutable_image_identity(spec.image)
        if spec.require_local_image is not True:
            raise ValueError("matrix requires the local immutable OpenCode image contract")
        if spec.models_catalog is None or not spec.models_catalog.is_file():
            raise ValueError("matrix requires a shared explicit model catalog file")
        if spec.config is None or not spec.config.is_file() or spec.config_root is None or not spec.config_root.is_dir():
            raise ValueError("matrix requires explicit prepared configuration paths")
        # All settings other than the deliberately varied instruction selectors
        # and isolated project/config paths must agree exactly.
        for field in fields(InvocationSpec):
            if field.name not in _VARYING_SPEC_FIELDS and getattr(spec, field.name) != getattr(common.target_spec, field.name):
                raise ValueError(f"matrix common invocation field differs: {field.name}")
        if cell.evidence_requirement != common.evidence_requirement:
            raise ValueError("matrix common target evidence requirement differs")
        workspace = spec.workspace.resolve(strict=True)
        if not workspace.is_dir() or any(
            workspace == previous or workspace in previous.parents or previous in workspace.parents
            for previous in workspaces
        ):
            raise ValueError("matrix workspaces must be distinct, non-nested directories")
        workspaces.append(workspace)


def matrix_metadata(block: MatrixBlock, treatment: str, cell: MatrixCell) -> dict[str, Any]:
    provenance = asdict(cell.provenance)
    if block.schema == SCHEMA:
        # Preserve the v1 artifact representation.
        provenance.pop("supplemental_sha256")
    return {
        "schema": block.schema, "case": block.case.id, "iteration": block.iteration,
        "treatment": treatment, "order": list(block.order),
        "declared_provenance": provenance,
        "task_prompt_sha256": hashlib.sha256(cell.target_spec.prompt.encode("utf-8")).hexdigest(),
        "invocation": {
            "transport": cell.target_spec.transport, "model": cell.target_spec.model,
            "reasoning": cell.target_spec.reasoning, "image": cell.target_spec.image,
            "workspace_mode": cell.target_spec.workspace_mode,
            "agent": cell.target_spec.agent, "skill": cell.target_spec.skill,
        },
    }


class _MatrixCallbacks:
    """Require a project exposure check and keep judge controls common per block."""

    def __init__(self, profile: EvalProfileCallbacks):
        self.profile = profile
        self.judge_seen = False
        self.judge_control: tuple[Any, ...] | None = None

    def deterministic_checks(self, case, prepared, target, readiness):
        checks = tuple(self.profile.deterministic_checks(case, prepared, target, readiness))
        found = [check for check in checks if isinstance(check, CheckOutcome) and check.name == TREATMENT_CHECK]
        if len(found) == 1 and found[0].status != "pass":
            return tuple(
                replace(check, status="non-evidence") if check is found[0] else check
                for check in checks
            )
        if len(found) != 1:
            return tuple(check for check in checks if not isinstance(check, CheckOutcome) or check.name != TREATMENT_CHECK) + (
                CheckOutcome(TREATMENT_CHECK, "non-evidence", "project did not establish intended treatment exposure", {}),
            )
        return checks

    def judge_spec(self, case, prepared, target, checks):
        if not any(check.name == TREATMENT_CHECK and check.status == "pass" for check in checks):
            return None
        # An already unassessable target must not establish a different judge
        # control contract for the otherwise assessable cells of the block.
        if any(check.status == "non-evidence" for check in checks):
            return None
        spec = self.profile.judge_spec(case, prepared, target, checks)
        if spec is not None and not isinstance(spec, InvocationSpec):
            raise TypeError("matrix judge must return InvocationSpec or None")
        # Judge prompt includes the target outcome, and workspace/config paths
        # may be newly materialized. All other judge invocation controls agree.
        control = None if spec is None else tuple(
            getattr(spec, field.name) for field in fields(InvocationSpec)
            if field.name not in {"prompt", "workspace", "config", "config_root"}
        )
        if self.judge_seen and control != self.judge_control:
            raise ValueError("matrix judge invocation controls differ across treatments")
        self.judge_seen = True
        self.judge_control = control
        return spec

    def parse_judge(self, case, prepared, judge):
        return self.profile.parse_judge(case, prepared, judge)


def execute_matrix_block(
    block: MatrixBlock, cells: Mapping[str, MatrixCell], *,
    run_id: str, profile: EvalProfileCallbacks,
    persist: Callable[[EvalJob, dict[str, Any]], None],
    retry_policy: RetryPolicy | None = None, max_attempts: int = 1,
    invoker: InvokeAdapter = invoke_once, sleep: SleepFn = time.sleep,
) -> None:
    """Execute a validated block through the ordinary eval phase; persist each cell immediately."""
    validate_matrix_cells(block, cells)
    callbacks = _MatrixCallbacks(profile)
    for treatment, job in zip(block.order, block.jobs()):
        cell = cells[treatment]
        metadata = dict(cell.project_metadata)
        metadata[METADATA_KEY] = matrix_metadata(block, treatment, cell)
        result = run_evaluation_phase(
            case=block.case, prepared=cell.prepared, target_spec=cell.target_spec,
            evidence_requirement=cell.evidence_requirement, profile=callbacks,
            project_metadata=metadata,
            target_retry_policy=retry_policy, target_max_attempts=max_attempts,
            target_invoker=invoker, target_sleep=sleep,
            judge_retry_policy=retry_policy, judge_max_attempts=max_attempts,
            judge_invoker=invoker, judge_sleep=sleep,
        )
        if (result.judge_contract_failure is not None
            or any(check.status == "non-evidence" for check in result.deterministic_checks)
            or not any(
            check.name == TREATMENT_CHECK and check.status == "pass"
            for check in result.deterministic_checks
        )):
            # A matrix cell with unestablished evidence is not comparable, even
            # if another deterministic check established a behavioral failure.
            result = replace(result, classification="non-evidence")
        # Callbacks see the original, shared case. Only persistence adopts the
        # stable treatment-specific identity.
        artifact = build_eval_artifact(
            replace(result, case=job.case), run_id=run_id, iteration=job.iteration,
        )
        persist(job, artifact)
