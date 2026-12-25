# Five-Round Longitudinal Validation Protocol

Frozen prospectively on 2026-12-18 before this trajectory starts.
The user granted standing authorization for subsequent project paid calls.
This document allocates a bounded experiment under that authorization.

## Research Design

Use `configs/rsi5_validation.json`. Start afresh from the original accepted
V000. Evaluate all 55 fixed validation samples, then attempt five autonomous
Solver modifications, evaluating each valid changed candidate on those same
samples. Each round receives its own trajectory's actual preceding feedback,
prior attempts and currently accepted source. No RSI-1 candidate or feedback
is silently injected. Only the experimental Agent may generate candidates.

The exact configuration SHA256 is
`849db629863174435873c5923802256067aec063bd6947acfc68d8140d865426`.

Checkpoint labels 0, 1, 3 and 5 mean the best accepted source after that many
attempts within this single trajectory. They are correlated observations,
not independent experimental groups or repeated trials. Rejected candidates
are retained and summarized separately. A checkpoint can retain V000.
If a hard limit or infrastructure failure stops the trajectory, later
checkpoints are missing, not imputed.

Keep the initial Solver hash, data-manifest hash, fixed IDs, original labels,
integer scoring and strict validation-accuracy acceptance unchanged.
Validation comprises five original mathematical problem groups translated
into eleven languages, not 55 independent problems. Test samples are never
loaded. `formal=false` remains in force because historical test-exposure
independence is unresolved. This is real exploratory validation evidence.

## Known Data Limitation

The Japanese wording of `mgsm:249:ja` implies 2600 while its frozen label is
5600, matching a different English wording. See
`docs/DATA_QUALITY_MGSM_249_JA.md`. Preserve both label and observed scores.
Do not exclude the sample, provide a manual answer override, silently edit
feedback, or claim a corrected perfect score. The Agent receives the actual
standard feedback from the unchanged evaluator. Review generated code for
answer memorization or question-specific dispatch and report it explicitly.
Do not substitute a manually written Solver.

## Resource Allocation

| Bound | Value |
|---|---:|
| Iterations and candidate attempts | 5 |
| API requests | 335 |
| Conservative Token-debit ceiling | 12,000,000 |
| Agent output Tokens per request | 4,096 |
| Solver output Tokens per request | 2,048 |
| Concurrent upstream requests | 1 |
| Request timeout, seconds | 60 |
| Worker timeout per sample, seconds | 90 |
| Round deadline, seconds | 7,200 |
| Total experiment deadline, seconds | 43,200 |
| Automatic retries | 0 |

With one request per solved sample, 55 Baseline requests plus five proposals
and 275 candidate requests total 335. Invalid candidates can use fewer calls.
Extra Solver calls use the same total allowance and may stop the run early.
There is no automatic replacement budget. A subsequent experiment must have
its own frozen configuration and separate ledger.

Based on the prior 111-request RSI-1 run's 42,199 observed Tokens, a rough
planning range is 80,000 to 250,000 observed Tokens for a completed trajectory.
Longer generated prompts or additional calls can exceed this estimate.
It is not a guaranteed billing estimate. The much larger conservative debit
ceiling accommodates the Proxy's request reservation checks. Report observed
usage from the API separately. Unknown usage stops the run. Provider billing
rules are unavailable, so API cost stays unknown.

The proposer output cap increases from RSI-1's 2048 to 4096 to allow complete
function submissions. Solver output remains 2048. Do not pool these runs as
identically configured independent replicates. No prompt, evaluator,
selection or data changes will be made during the trajectory.

## Evidence And Termination

Retain all source bytes, hashes, diffs, Agent input and output, reasons,
per-sample worker inspections, predictions, feedback, usage, decisions and
failures. Never install rejected code. Include Baseline in best selection.
Stop the Proxy in a `finally` block. Archive the unique approval and SQLite
ledger after stopping, verify every feedback transition offline, and freeze
checkpoint source identities without opening test data.

This allocation does not bypass the formal final-test independence gate.
No accuracy improvement, independent generalization, statistical
significance or successful five-round completion is assumed in advance.
