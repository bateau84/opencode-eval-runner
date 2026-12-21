# Public eval CLI and profile reference

> **Current interface:** `eval` has three mutually exclusive modes: the existing `--profile MODULE:ATTRIBUTE` mode, built-in execution with explicit `--input PATH --family agent-runtime|skill` arguments, and persisted-run rendering with `--render-run RUN_DIRECTORY`. Skill mode accepts one or more explicitly supplied input files. Built-in target and judge transport is OpenCode-only; existing profile mode keeps its transport flexibility. Use [ARS-001](architecture/eval-format-ownership/specifications/ars-001-runner-eval-contract.md) for the normative accepted input fields and family semantics. Built-in output is one selected JSON, YAML, Markdown, or HTML view rendered from verified persisted records. Markdown and HTML use a readable result hierarchy; they do not add grading semantics or make a provider/spend compatibility guarantee.

## Built-in runner-owned inputs and output

Built-in mode does not load an external `EvalProfile`. It reads explicitly supplied JSON input file(s) and requires an explicit `--family`; it does not scan directories, discover files, or infer family from file shape/name. The supported families are the `agent-runtime/v1` suite and the specified `skill-cases/v1` shapes only. Agent/runtime mode accepts exactly one input. Skill mode accepts one input for the existing one-skill path or multiple inputs for a combined skill-family run; each input occurrence is explicit. Invalid or ambiguous input is rejected before invocation. For skill-family inputs, the runner uses the baseline-target, baseline-judge, candidate-target, candidate-judge paired ablation lifecycle; expectations, negative expectations and trap semantics remain skill-owned.

```bash
opencode-eval-runner eval --input cases.json --family agent-runtime \
  --target-model openai/gpt-5.6 --cases CASE-01 --format markdown

# Combine two skill inputs. Each --skill binds to the --input at the same
# position; wrapper identities must agree with their bindings.
opencode-eval-runner eval \
  --input skills/python-testing/evals/evals.json --skill python-testing \
  --input skills/python-error-handling/evals/evals.json --skill python-error-handling \
  --family skill --all --iterations 5 \
  --target-model '<provider/model>' --format html

# Render a previously completed run without invoking a model:
opencode-eval-runner eval --render-run .opencode-evals/RUN_ID --format html
```

Built-in mode requires `--target-model`, uses OpenCode for every target/judge phase, and rejects a non-OpenCode transport request before invocation. Live built-in execution also requires the caller to set `OPENCODE_EVAL_RUNNER_OPENCODE_IMAGE` to a compatible full local image ID or digest-qualified identity. The runner checks that identity and the runtime-version (`io.opencode-eval-runner.opencode-version`)/invocation-adapter labels against the selected local engine's metadata without pulling or contacting a registry; tags, absent local images, incompatible metadata, and remote engine endpoints fail closed. The exact selection is preserved for every target and judge OCI run, which uses pull-never. The general OCI version label may identify the release tag instead of the installed CLI. Older images without the dedicated runtime label remain compatible only if their OCI version label exactly matches the pinned OpenCode runtime. Existing `--profile` image resolution is unchanged. Built-in evaluation resolves one validated catalog snapshot before scheduling, then shares it across all phases, iterations and retries. `--models-catalog` overrides `OPENCODE_EVAL_RUNNER_MODELS`; otherwise the runner downloads `https://models.opencode.ai/api.json`. An acquisition or validation failure is a preparation error before invocation. OpenCode receives the snapshot through its supported file setting with background fetching disabled. OpenCode provider/model configuration continues through the existing `invoke` path; the built-in interface does not claim cross-provider transport compatibility. `--transport-retries` defaults to `0`; retries are opt-in and each permitted attempt is a separate `invoke`. One `invoke` and its image still perform exactly one isolated invocation.

For combined skill runs, repeat `--input PATH` and provide exactly one `--skill NAME` for each input occurrence, in the same order. Inputs are explicit; paths do not trigger directory scanning or discovery. A raw top-level case array gets its skill identity from the paired `--skill`; a wrapped input declares its identity and must agree with the paired binding. Repeated skill names are allowed when the case identities do not collide. Duplicate `(skill, case)` identities anywhere in the submitted inputs—including cases omitted by selection—reject the complete set before a target or judge invocation. `--all` selects all cases across the submitted inputs; `--cases` selects cases from that combined set. `--iterations 5` runs each selected case five times, with iterations separately attributed under their skill and case. The agent/runtime family remains single-input and cannot be mixed into a skill run.

Each invocation selects one format (`json`, `yaml`, `markdown`, or `html`; default JSON). `--output PATH` writes the representation, otherwise it is written to stdout; progress and diagnostics are separated from built-in representation output. `--render-run` verifies the persisted manifest/artifacts and never evaluates or invokes a model; use it with `--format` to select a saved-run view. A conforming output can be reported only for a completed, verified run where every planned case-iteration job has a family result. Pre-result orchestration/preparation errors and not-run jobs retain their terminal state without fabricated family results or classifications, and make the run ineligible for successful conforming output. Markdown and HTML present a readable hierarchy derived from that same verified result and include full case answers and evidence details in the report alongside individually visible iterations. JSON and YAML preserve the existing result semantics; combined runs use the specified v2 projection to carry input and skill/case identity, with no per-skill roll-up or cross-skill aggregate. Historical input aliases/migration and external v1 consumer compatibility are not promised.

For a combined skill run, the result hierarchy is run → skill → case → iteration. Each skill/case retains its own baseline/candidate comparison at each iteration. The run summary counts planned case-iteration jobs; the output does not create per-skill summary objects or aggregate comparisons across skills. One-input skill runs retain the existing v1 output and selector spelling; combined inputs use `opencode-eval-runner/eval-output/v2`. Rendering a saved run uses the persisted inputs/results and does not re-evaluate it. See the [combined skill report baseline](design/eval-format-ownership/multiskill-readable-report-baseline.md) for the accepted readable hierarchy; it is a design reference, not a separate output contract.

Family-specific judge gates differ: agent/runtime judging runs only if the target is usable and every deterministic check passes; a deterministic fail or non-evidence check suppresses that judge. In skill ablation, a side judge is suppressed by non-evidence checks, but a behavioral fail alone does not suppress it. Classification and skill comparison rules are specified in ARS-001.

<code>opencode-eval-runner</code> has two public execution boundaries:

~~~text
opencode-eval-runner invoke ...
opencode-eval-runner eval ...
~~~

<code>invoke</code> still means **exactly one isolated model invocation**. It has no hidden retry loop.

In profile mode, <code>eval</code> is generic orchestration over one or more <code>invoke</code> attempts. The project supplies cases, fixtures, prompts, evidence requirements, deterministic checks, judge construction/parsing, semantic meaning, and opaque metadata through the frozen <code>EvalProfile</code> interface in <code>runner.eval_api</code>. Built-in modes instead use runner-owned family contracts and adapters described above.

The shared orchestration layer owns common selection, iterations, scheduling, attempts, evidence readiness, durable artifacts, summaries, and process exit status. Profile mode retains project-owned target/judge semantics; built-in family adapters own the accepted family-specific evaluation semantics.

## Offline metrics export

```sh
bin/opencode-eval-runner eval --metrics-run .opencode-evals/RUN_ID \
  --output measurements.json
```

This is a provider-free JSON-only projection of the generic single and paired
durable artifacts, including external profiles that use the run manifest and
paired store. It does not require a model, image, profile import or credentials.
It works with fully recorded runs containing failed or non-evidence decisions
as well as passing runs. Every planned artifact is re-read through the existing
integrity and identity checks; a running run, duplicate identity, missing,
corrupt, mismatched or unresolved planned record aborts export. It does not
interpret arbitrary project summary or rubric metadata. No source records are
rewritten; use an output path outside the durable run directory or stdout.

The versioned `opencode-eval-runner/eval-metrics/v1` JSON records the run,
canonical manifest digest, case/iteration, single or paired side, pair execution
order and evidence IDs. Per target/judge phase it retains actual attempts,
retries, failed attempts and summed attempt duration (not wall-clock elapsed
time). Per attempt it retains reported identity, recorded output character
count, failure code/plane and native and code-mode execution start counts only
for complete observed boundaries. These counts are distinct boundaries, not a
deduplicated total. Character counts measure recorded text, not token usage or
necessarily final answer size. A missing result, unsupported boundary or
unavailable measurement is represented as null, not zero. An uninvoked judge
has zero attempts, not a passing semantic decision. Whole-invocation token usage and monetary cost remain null; do not use
character counts as a substitute.

### Observed OpenCode root-step usage

For OpenCode records with an untruncated, line-terminated retained JSON event
stream, the export additionally reports `observed_root_step_usage`. This
projection matches the root-session start and finish event shape of
[OpenCode v2.2.2](https://github.com/anomalyco/opencode/blob/098aa7fd6e02b03d6fc410f0b052038c7d4c5e81/packages/cli/src/run/noninteractive.ts).
It matches by session and assistant message, rejects duplicate part identities,
unmatched starts/finishes or incompatible fields, and sums only the matched
emitted steps. It also supplies a reason if that measurement is unavailable.

The [upstream normalization](https://github.com/anomalyco/opencode/blob/098aa7fd6e02b03d6fc410f0b052038c7d4c5e81/packages/core/src/session/usage.ts)
separates non-cached input, visible output, reasoning, cache reads and cache
writes. It can substitute zero when provider usage is absent. Its USD cost can
be endpoint-reported or calculated from the model catalog; the step does not
identify which. Consequently these are **OpenCode-reported values**, not proof
of actual provider token counts, invoice cost, or complete invocation/child
session usage. Do not substitute them for the null whole-invocation fields.
They can be useful for paired root-session observations when coverage and
configuration match. No pricing lookup or model call is made. Copilot,
truncated, redacted/incompatible and historical records lacking this event
shape remain unavailable.

The new field is additive to the metrics v1 projection. It reads existing
retained artifacts and introduces no container/image change.

This export is an observation view, not a new rubric, comparison grade, or
proof of equivalent treatment controls. Existing JSON/YAML/Markdown/HTML
outputs and artifact schemas are unchanged. The project retains responsibility
for interpreting the checks, actual skill exposure, revisions, quality metrics,
and controlled experiment comparisons.

## Existing profile mode

The existing `--profile` interface remains available, separately from the built-in modes. It preserves the profile's external case semantics and its existing transport flexibility; built-in OpenCode-only restrictions do not apply to it. New built-in-only controls (`--input`, `--family`, `--skill`, `--ablation`, `--format`, `--output`, `--render-run`) cannot be combined with profile mode.

## Profile loading

The public profile hook is explicit:

~~~text
--profile module:attribute
~~~

The attribute must already be an initialized object that implements the frozen <code>EvalProfile</code> methods. The loader does not execute arbitrary profile files, call factories, or perform implicit discovery.

For example:

~~~bash
opencode-eval-runner eval \
  --profile myproject.eval_profile:PROFILE \
  --list
~~~

The module must be importable by the Python process running the CLI. A repository can normally make its profile importable by running from the repository root with the repository on <code>PYTHONPATH</code>, or by installing its Python package.

The stable profile API is:

- <code>discover_cases()</code>
- <code>prepare(case, iteration)</code>
- <code>target_spec(case, prepared)</code>
- <code>target_evidence_requirement(case, prepared)</code>
- <code>deterministic_checks(case, prepared, target, readiness)</code>
- <code>judge_spec(case, prepared, target, checks)</code>
- <code>parse_judge(case, prepared, judge)</code>
- <code>artifact_metadata(case, prepared)</code>

Use the normalized public types exported by <code>runner.eval_api</code>. The runner does not define a universal assertion language or judge JSON schema.

## Listing cases

Listing is provider-free:

~~~bash
opencode-eval-runner eval \
  --profile myproject.eval_profile:PROFILE \
  --list
~~~

Output is tab-separated:

~~~text
CASE-01    standard    smoke,fast
RUNTIME-01 runtime     runtime
~~~

The columns are canonical case ID, execution lane, and non-canonical selector aliases. <code>--list</code> performs discovery/validation only. It does not call <code>prepare</code>, construct invocation specs, or run target/judge inference.

Built-in families support the same offline list operation. Run it from the evaluated project's root to validate the complete explicitly supplied input set and referenced project resources, and see the exact canonical case IDs before spending inference:

~~~bash
opencode-eval-runner eval --family skill \\
  --input skills/example/evals/evals.json --skill example --list
~~~

No target/judge model, model catalog, immutable image, credentials, or container execution is required. Invalid fields, duplicate identities and unavailable project skill/agent files fail with a nonzero exit status before selection. The native runner input contract remains strict; this command does not migrate project-specific formats. In built-in mode, do not combine `--list` with live selection or artifact/output options. Listing does not qualify provider routing or runtime evidence.

## Spend safeguard and selection

A live eval never means "all cases" implicitly.

Use explicit selectors:

~~~bash
opencode-eval-runner eval \
  --profile myproject.eval_profile:PROFILE \
  --cases CASE-01,CASE-02
~~~

<code>--cases</code> accepts canonical IDs or profile aliases and may be repeated.

Or explicitly select everything:

~~~bash
opencode-eval-runner eval \
  --profile myproject.eval_profile:PROFILE \
  --all
~~~

A live command with neither <code>--cases</code> nor <code>--all</code> is rejected before <code>prepare</code> or any model invocation. Unknown selectors are also rejected before inference.

## CLI reference

| Option | Default | Meaning |
| --- | --- | --- |
| <code>--profile MODULE:ATTRIBUTE</code> | Required in profile mode | Initialized external <code>EvalProfile</code> export. |
| <code>--list</code> | Off | List normalized cases and exit without provider calls. |
| <code>--all</code> | Off | Explicitly select all discovered cases. |
| <code>--cases SELECTOR[,SELECTOR...]</code> | None | Explicit case/alias selection. Repeatable. |
| <code>--iterations N</code> | <code>1</code> | Run each selected case N times. |
| <code>--parallel [N]</code> | <code>1</code> | Standard-lane concurrency. Bare <code>--parallel</code> means all planned standard jobs may run concurrently. |
| <code>--runtime-parallel N</code> | <code>1</code> | Independent runtime-lane concurrency. |
| <code>--target-transport TRANSPORT</code> | Profile value | Override target transport with <code>opencode</code> or <code>github-copilot-cli</code>. |
| <code>--judge-transport TRANSPORT</code> | Profile value | Override judge transport. |
| <code>--target-model MODEL</code> | Profile value | Override target model. |
| <code>--judge-model MODEL</code> | Profile value | Override judge model. |
| <code>--reasoning LEVEL</code> | Profile value | Common target/judge reasoning override. |
| <code>--target-reasoning LEVEL</code> | Common/profile value | Target-only reasoning override. |
| <code>--judge-reasoning LEVEL</code> | Common/profile value | Judge-only reasoning override. |
| <code>--engine {auto,podman,docker}</code> | Profile value | Override OCI engine for target and judge. |
| <code>--network MODE</code> | Profile value | Override OCI network mode/name for target and judge. |
| <code>--artifact-dir PATH</code> | <code>.opencode-evals/&lt;run-id&gt;</code> | Directory owned by this eval run. |
| <code>--timeout-seconds N</code> | Profile value | Override inner model invocation timeout. Must be at least 1. |
| <code>--container-timeout N</code> | Profile value | Override outer OCI process timeout. Must be at least 1. |
| <code>--transport-retries N</code> | <code>0</code> | Opt in to replay-safe transient provider retries. Range <code>0..5</code>. |

### Override precedence

The profile constructs complete target and judge <code>InvocationSpec</code> values. The CLI only changes fields that the caller explicitly overrides.

Reasoning precedence is:

~~~text
phase-specific override
  > --reasoning
  > profile InvocationSpec.reasoning
~~~

For example:

~~~bash
opencode-eval-runner eval \
  --profile myproject.eval_profile:PROFILE \
  --cases CASE-01 \
  --target-model openai/gpt-5.6 \
  --judge-model openai/gpt-5.6 \
  --reasoning medium \
  --judge-reasoning high
~~~

The target uses <code>medium</code>; the judge uses <code>high</code>.

<code>--engine</code>, <code>--network</code>, <code>--timeout-seconds</code>, and <code>--container-timeout</code> apply to both target and judge when supplied. Otherwise the profile-produced values remain unchanged.

## Iterations and concurrency lanes

Profiles assign every normalized case to either the <code>standard</code> or <code>runtime</code> lane.

The public scheduler preserves the generic engine contract:

1. run the standard group with resolved <code>--parallel</code>;
2. then run the runtime group with resolved <code>--runtime-parallel</code>.

Examples:

~~~bash
# Sequential standard and runtime jobs.
opencode-eval-runner eval \
  --profile myproject.eval_profile:PROFILE \
  --all
~~~

~~~bash
# Up to four standard jobs at once; runtime remains serialized.
opencode-eval-runner eval \
  --profile myproject.eval_profile:PROFILE \
  --all \
  --iterations 3 \
  --parallel 4
~~~

~~~bash
# Allow all standard jobs concurrently and up to two runtime jobs.
opencode-eval-runner eval \
  --profile myproject.eval_profile:PROFILE \
  --all \
  --parallel \
  --runtime-parallel 2
~~~

A profile that keeps mutable shared state must make its hooks safe for the concurrency the caller requests. <code>prepare</code> should normally create per-job fixture/workspace state.

## Explicit retries

<code>invoke</code> never retries.

The public eval command defaults to:

~~~text
--transport-retries 0
~~~

A non-zero value opts into the runner's narrow <code>TransientProviderRetryPolicy</code>. It recognizes only the architecture-approved transient provider routing case and still retries only when authoritative runtime evidence proves the failed attempt is replay-safe.

The maximum number of actual attempts is:

~~~text
1 + --transport-retries
~~~

Every actual attempt is preserved in the per-job artifact together with retry decisions. Behavioral FAIL, product timeout/error, evidence failure, and any failure whose replay safety cannot be established are not made retryable by the flag.

Current public range:

~~~text
0..5
~~~

## Artifacts

Every live run claims one artifact directory. The default is:

~~~text
.opencode-evals/<generated-run-id>/
~~~

Layout:

~~~text
.opencode-evals/<run-id>/
  .eval-run-owner.json
  run.json
  jobs/
    case-<encoded-case-id>/
      iteration-1.json
      iteration-2.json
~~~

<code>run.json</code> uses <code>opencode-eval-runner/eval-run/v1</code>.

Each job artifact uses <code>opencode-eval-runner/eval-artifact/v1</code> and includes:

- target attempt history;
- canonical evidence readiness;
- deterministic check outcomes;
- judge attempt history and semantic decision when applicable;
- classification <code>pass | fail | non-evidence</code>;
- opaque project metadata;
- artifact integrity ID.

The CLI writes each job artifact through the generic artifact store and re-reads/verifies it before including it in the run summary.

A directory that is non-empty without a compatible ownership claim, or is already owned by another run, is rejected.

## Exit status

The public eval command has stable process-level semantics:

| Exit | Meaning |
| ---: | --- |
| <code>0</code> | Every selected case/iteration completed with classification <code>pass</code>. |
| <code>1</code> | The run completed normally, but at least one durable result was <code>fail</code> or <code>non-evidence</code>. |
| <code>2</code> | Usage/profile/planning/storage/orchestration failure prevented a normal complete run. |

<code>non-evidence</code> is deliberately not collapsed into behavioral <code>fail</code>. Both produce exit <code>1</code> only when the run itself completed normally.

Profile/import errors, invalid selection, invalid concurrency/timeouts/retry counts, incompatible artifact storage, or unexpected job/profile exceptions produce exit <code>2</code>.

If an orchestration/profile exception occurs in the standard lane, the CLI does not start the later runtime lane. This avoids additional inference after the run is already known to be incomplete.

## Complete example

~~~bash
opencode-eval-runner eval \
  --profile myproject.eval_profile:PROFILE \
  --cases smoke,runtime \
  --iterations 2 \
  --parallel 4 \
  --runtime-parallel 1 \
  --target-transport opencode \
  --target-model openai/gpt-5.6 \
  --target-reasoning medium \
  --judge-transport github-copilot-cli \
  --judge-model gpt-5.4 \
  --judge-reasoning high \
  --engine podman \
  --network host \
  --timeout-seconds 240 \
  --container-timeout 300 \
  --transport-retries 2 \
  --artifact-dir .opencode-evals/manual-run
~~~

Transport/model/reasoning controls change only the generic invocation fields. Project-specific agent, skill, fixture, evidence, assertion, rubric, threshold, and judge meaning remain profile-owned.

## Optional paired baseline/candidate evaluations

The generic Python API also supports paired execution. This is **opt-in** and
does not change the public `eval` CLI, its profile requirements, its artifacts,
or its exit codes. There is currently **no paired CLI flag**.

- Build two `PairedSideExecution` inputs (one baseline, one candidate). Each
  supplies its own target spec, prepared fixture, evidence requirements,
  profile callbacks, and target/judge retry settings.
- Call `run_paired_evaluation(..., policy=PairedExecutionPolicy(mode="sequential"))`
  or select `mode="parallel"` for concurrent sides. Sequential mode uses
  an explicit side order; both sides share one run/case/iteration identity.
- Optionally pass `comparison_extension=project_profile`, where the extension
  implements `compare_pair(baseline, candidate) -> ComparisonDecision`.
  It receives the two **completed** `EvaluationResult` objects, including
  target/judge attempts, readiness, checks, and their classifications.
- Serialize with `build_paired_eval_artifact(result)` and persist via
  `RunArtifactStore.write_paired_job_artifact(identity, artifact)`.
  Use `read_paired_job_artifact` to verify durable round trips.

Imports:

~~~python
from runner.eval_paired import (
    PairedExecutionPolicy,
    PairedSideExecution,
    build_paired_eval_artifact,
    run_paired_evaluation,
)
from runner.eval_compare import ComparisonDecision
~~~

The optional `comparison` field uses
`opencode-eval-runner/eval-comparison/v1`. Its `status` is one of:

- `compared`: a valid **project-owned** `classification`, summary, and JSON
  data; the core does not choose scores or thresholds.
- `non-evidence`: at least one side is ineligible; the callback is not run
  and no numeric value is substituted for unavailable evidence.
- `invalid`: missing callback or invalid/throwing project comparison code;
  an explicit failure code is retained rather than a fabricated decision.

When no comparison extension is passed, both sides still execute and their
paired artifact intentionally omits `comparison`. The
`eval-paired-artifact/v1` includes two complete `eval-artifact/v1` side
envelopes and a stable pair identity. Any included comparison is validated
against their real classifications and is **sealed in the paired integrity
digest**. Normal single-case eval artifacts remain unchanged.

Projects own baseline/candidate meaning, score interpretation, thresholds,
trap rules, and any higher-level PASS/FAIL decision. The generic paired
result does not define a final combined verdict. The caller owns any paired
run scheduling, user-facing summary, or exit behavior beyond this API.

## Scope limits

The public generic eval interface does not add:

- Loom-specific cases, selectors, prompts, or verdict rules;
- Loom-specific ablation policies, skill loading, or scoring thresholds;
- a universal assertion DSL;
- a universal judge result schema;
- an input JSON request API;
- repository or binary renaming.

For the one-invocation boundary and transport-specific options, see [Invocation usage and interface reference](invocation-usage.md).

For the architecture and ownership split, see [Generic eval-engine architecture](eval-engine-architecture.md).

## Controlled role and skill matrix (external profiles)

A matrix compares the same task and explicit target model under four instruction
conditions: B (neither project role nor project skill), A (role only), S (skill
only), AS (both). The neutral host/system instructions still exist in B; this
is not an instruction-free model. Select cases whose common task and rubric are
meaningful under all selected conditions. The runner never infers treatment exposure
from an agent or skill name.

```bash
# Plan first: no preparation, invocation or artifact creation.
opencode-eval-runner eval --profile myproject.eval_profile:PROFILE \
  --matrix --matrix-plan --cases decision --iterations 4

# Once the profile has implemented real exposure checks:
opencode-eval-runner eval --profile myproject.eval_profile:PROFILE \
  --matrix --cases decision --iterations 4 --target-model provider/model \
  --artifact-dir .opencode-evals/decision-matrix
opencode-eval-runner eval --metrics-run .opencode-evals/decision-matrix
```

These are external-profile examples, not new built-in skill or agent-runtime
input contracts. Extend an otherwise valid generic profile with
`prepare_matrix(case, iteration, order)`, a context manager yielding a mapping
from exactly the treatments in `order` to `runner.eval_matrix.MatrixCell`.
The default order contains B, A, S, AS. Each cell contains
the original prepared context, a target InvocationSpec, EvidenceRequirement,
MatrixProvenance, and JSON project metadata. Profile callbacks receive the
original case, not the synthetic artifact ID. The profile owns isolated fresh
fixtures/configurations, effective instruction loading, shared rubric,
semantic scoring, and cleanup. It must implement the deterministic
`matrix-treatment-integrity` check on observed treatment exposure (including
absence of unintended instructions); declarations, config names or the
model's self-report alone are not exposure evidence. Missing or failed
exposure produces non-evidence, not behavioral failure, and skips the judge.

Preflight compares all common target invocation fields and evidence
requirements, demands distinct existing non-nested workspaces, explicit prepared
config and catalog paths, and an immutable local OpenCode image. Common fixture,
policy and rubric SHA-256 declarations must match; A/AS role and S/AS skill
digests must match. Those declared digests do not prove what the model received.
The profile must prevent config contamination, shared mutable state, changes to
controls, and cross-cell artifact leakage. Judge calls must use matching
invocation controls (apart from response-dependent prompts and materialized
paths); project-owned judge configuration and rubric must also remain equivalent.
A judge contract error is non-evidence.

Each case/repetition forms one sequential block. A rotating order
balances each position over four repetitions in v1 or eight in v2, not randomization. Planning
reports nominal target calls and upper attempt counts for target and judge,
including configured retries; it does not estimate billing or model quality.
Artifacts retain original case, repetition, treatment, order, declared provenance,
requested invocation identity and task-prompt digest in project metadata.
Every completed cell is persisted immediately. Orchestration failure stops
subsequent blocks and preserves completed records; offline metrics refuse an
incomplete matrix and join each verified cell to its original block identity.
A complete run alone does not imply improvement or promotion. The offline
measurement export provides descriptive matched-block contrasts, not pooled
estimates, significance claims or automated decisions. No provider-backed treatment qualification
is included in this implementation.

### Optional third factor

Add `--matrix-three-factor` to the plan or live matrix command for an explicit
eight-treatment block: B, A, S, AS, T, AT, ST, AST. T is a second, independently
controlled method (for example a communication skill). This is a bounded
three-factor comparison, not arbitrary skill-set enumeration. The profile
must implement all eight cells and declare `MatrixProvenance.supplemental_sha256`
only when T is present. The exact role, primary skill and supplemental content
digests must agree across all cells including the relevant factor; forbidden
factors must have null digests. Common invocation controls and exposure checks
remain required. Existing four-cell profiles and artifacts retain v1; the
eight-cell plan and cell metadata use `opencode-eval-runner/eval-matrix/v2`.
One repetition requires eight target and at most eight judge calls without
retries. The CLI cannot add T implicitly or treat native discovery as exposure.

### Offline matched-block contrasts

The existing `eval --metrics-run RUN_DIR` JSON export includes
`matrix_contrasts` for complete matrix runs. Each original case/repetition
contains four values and A−B, S−B, AS−B, AS−A, AS−S and AS−A−S+B for
each numeric measure in v1. The v2 contrast schema contains all eight values,
the same base contrasts, conditional effects of T (T−B, AT−A, ST−S, AST−AS),
conditional role and skill effects, pair interactions with T and the three-way
interaction AST−AS−AT−ST+A+S+T−B. No contrast is made when any cell is non-evidence,
when a measure is unavailable, or when units differ. The observed values
remain available for diagnostics. No averaging across cases, repetitions,
or scenario families is done by the runner. A difference is descriptive,
not an attribution of cause or proof of improvement.

The generic measurements include target and judge attempts, retries, attempt
duration, final recorded output size, observed runtime boundary starts, and
limited reported root-step usage and cost. Total token counts and actual
billed amounts remain unavailable. Usage and tool totals require observed
values on every attempt in the phase; an absent value is not a zero.

A project may optionally emit named numerical measurements in its validated
semantic decision's `data.matrix_measures` object, for example:

```json
{"matrix_measures":{"decision-quality":{"unit":"ratio","value":0.75}}}
```

Names and units are lower-case stable identifiers (letters, digits, dots,
underscores and hyphens, 1–64 characters, starting with a letter). Each entry
has exactly one finite JSON number (within the interoperable integer range)
or null, and a unit. Invalid measurement metadata is marked invalid and
excluded from the analysis; it does not erase raw artifacts or the original
classification. The project owns the definition, rubric, direction of
improvement, and evidence for each measure. The export does not forward
arbitrary semantic data or judge rationale. Keep the original rubric and
full artifact evidence for interpretation.
