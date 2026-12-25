# RSI-1 Full Validation Budget Proposal

Proposal date: 2026-12-18

This proposal is not approved and must not enable the proxy. It authorizes no
model request until the user explicitly approves this exact protocol.

## Purpose

Run one complete recursive self-improvement attempt from the accepted V000
Solver on the fixed 55-sample validation set. The Agent receives the actual
Baseline evaluation and error feedback, generates one candidate Solver, and
the trusted controller evaluates that candidate on the same validation set.
The candidate is accepted only if its validation accuracy is strictly higher
than the accepted version.

This is a validation experiment. It does not authorize final testing, test-set
access, RSI-3, RSI-5, ablations or additional candidate proposals.

## Frozen Protocol

Use `configs/rsi1_validation.json`.

- experiment group: `rsi1_validation_55_not_yet_formal`
- model: `gpt-6.2-sol`
- initial Solver: V000 with SHA256
  `05ce8935b3e97d0867a8ce6d52fce0f088015128658c5e7e1e9ba42c9087c804`
- validation set: all 55 fixed samples
- iterations: 1
- candidates: 1
- automatic retries: 0
- acceptance: strict validation-accuracy improvement
- formal: false
- test access: forbidden by the optimization code path

Frozen protocol SHA256:
`aae0723fe3708a36691b33d38b59de68841181cad4c5be7304840cd8e8fbbc80`

## Requested Limits

| Limit | Requested value |
|---|---:|
| Maximum API calls | 111 |
| Conservative Token-debit ceiling | 6,000,000 |
| Maximum output Tokens per request | 2,048 |
| Solver output Tokens | 2,048 |
| Maximum concurrency | 1 |
| Request timeout | 60 seconds |
| Per-question worker timeout | 90 seconds |
| Maximum round time | 7,200 seconds |
| Maximum experiment time | 10,800 seconds |
| Automatic retries | 0 |

The maximum of 111 requests consists of 55 Baseline Solver requests, one Agent
proposal request and 55 candidate Solver requests. A failed, invalid or
rejected candidate still consumes the request already made and does not create
replacement-call permission.

The 6,000,000 Token value is a conservative local debit ceiling. It is not a
provider billing estimate and does not represent API cost. The proxy records
returned usage separately. If usage is unavailable, the proxy blocks further
requests and records the debit as unknown according to its existing policy.
No API cost will be reported because the provider billing rule is unknown.

The 10,800-second experiment deadline includes the full Baseline, proposal
generation, candidate evaluation and controller overhead. The per-round limit
remains 7,200 seconds.

## Acceptance and Evidence

The controller will preserve the initial V000 result, the Agent's raw proposal
and reason, the candidate source, parent source, SHA256 values, diff, candidate
evaluation, per-language results, API usage, execution inspection and the final
accept/reject decision.

The candidate is accepted only when it executes without errors and has
validation accuracy greater than the accepted V000 accuracy of 54/55.
Therefore, this protocol requires at least 55/55 for acceptance. A tie or
regression is a valid rejected RSI attempt and must remain in the run log.

## Approval Boundary

Only after explicit approval may the project assistant create a one-time
protocol-bound `configs/budget.approved.json`, start the Proxy, run:

```powershell
D:\Anaconda3\envs\godel\python.exe src/main.py run `
  --config configs/rsi1_validation.json
```

The Proxy will be stopped after completion and the approval file will be
archived inside the unique run directory. This proposal does not authorize
formal testing or any later experiment.
