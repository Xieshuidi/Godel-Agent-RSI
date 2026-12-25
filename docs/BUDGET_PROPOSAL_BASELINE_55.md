# 55-Question Validation Baseline Budget Proposal

Proposal date: 2026-12-17

This proposal is not approved and must not enable the proxy. It authorizes no
RSI candidate generation and no final test.

## Purpose

Measure the initial Solver on the complete fixed 55-sample validation set using
the same Docker worker, model, prompt and scoring path as the completed smoke.
The result will establish the actual error distribution and per-language
baseline before any further RSI trajectory is proposed.

## Frozen Protocol

Use `configs/baseline.json` without modifying it:

- `experiment_group`: `baseline_validation_55_not_yet_formal`
- model: `gpt-6.2-sol`
- iterations: 0
- candidates: 0
- validation samples: all 55
- test access: forbidden
- retries: 0
- acceptance: no candidate selection
- formal: false

Frozen protocol SHA256:
`e4b18fd704e29b0049b8d207785059d3b994daa22eb93e9402cb91eb94fe89d9`.

The initial Solver SHA256 is
`05ce8935b3e97d0867a8ce6d52fce0f088015128658c5e7e1e9ba42c9087c804`.

The proposal does not authorize changing the Solver, validation set, scoring
function, proxy limits or termination rules during the run.

## Requested Limits

| Limit | Requested value |
|---|---:|
| Maximum API calls | 55 |
| Conservative Token-debit ceiling | 3,000,000 |
| Maximum output Tokens per request | 2,048 |
| Solver output Tokens | 2,048 |
| Maximum concurrency | 1 |
| Request timeout | 60 seconds |
| Per-question worker timeout | 90 seconds |
| Maximum experiment time | 7,200 seconds |
| Maximum round time | 7,200 seconds |
| Automatic retries | 0 |

The workload is bounded to exactly the 55 Solver requests required by the
frozen validation set. Automatic retries are disabled, and the baseline
controller has zero iterations and zero candidates, so no proposer request
is permitted. A failed request therefore consumes part of the fixed 55-call
ceiling rather than receiving replacement-call headroom.

The per-question worker timeout is 90 seconds, so the absolute sum of all
55 worker timeout windows is 4,950 seconds before container startup,
teardown, controller bookkeeping and scheduling overhead. The 7,200-second
experiment/round deadline leaves bounded operational margin without changing
the per-question timeout or allowing extra model calls.

The 3,000,000 Token ceiling is a conservative local debit ceiling. The proxy
reservation formula is request UTF-8 byte length + 256 + 16,384 + requested
output Tokens. This reservation is deliberately distinct from returned model
usage and is not an estimate of provider billing or API cost. With 55 calls,
the ceiling allows an average reservation of about 54,545 units per request;
the fixed 2,048-output allowance and 16,640-unit proxy overhead leave about
35.8 KiB per request body on average, far above the expected MGSM Solver
payload size while still enforcing a finite upper bound.
The proxy must record returned usage separately. If usage is missing, the run
must stop or mark the usage unknown according to the existing proxy policy.
No cost will be reported unless the provider's billing rule is known.

## Expected Evidence

The run must preserve:

- a unique `run_id`;
- V000 source, SHA256 and baseline evaluation;
- every validation sample ID, prediction and execution status;
- per-language and total accuracy;
- proxy usage and durable ledger state;
- worker image ID and isolation inspection;
- zero candidate records;
- no private test path access.

The result must be reported as a validation Baseline, not as a formal test
result and not as evidence that RSI improves performance.

## Approval Boundary

Only after explicit user approval may the project assistant:

1. create a unique `budget.approved.json` bound to the exact protocol hash;
2. restart the proxy and verify zero-call approved state;
3. run `src/main.py run --config configs/baseline.json --baseline-only`;
4. stop the proxy after completion and archive the approval file.

This proposal does not approve later RSI-1/3/5 runs, independent final testing,
ablations or additional model calls.
