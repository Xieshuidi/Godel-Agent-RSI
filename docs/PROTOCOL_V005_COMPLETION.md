# Frozen Candidate Supplementary Evaluation

Prepared on 2026-12-18 after the original trajectory stopped at its immutable
335-request ceiling. The user's standing project payment authorization
applies. The original run, stopped state, approval and ledger remain intact.
This is an explicitly post-stop supplemental allocation, not an increase to
the original budget and not a new independent five-round experiment.

The frozen config is `configs/v005_completion.json`, with SHA256
`805ee91824b41b29d78b963e44c7936d45a3a86569085b765360657cc3a13371`.

Evaluate only the already Agent-generated V005 in
`20261218T042944Z_c49cda81e1df`. No proposer request, new Solver,
human code change or manual feedback injection is permitted.
Its source hash is
`b3e0410b3d59fd9c25441a69237d4c153735a6c7d056366c4f975aab9176d5b4`.
It made no completed per-sample evaluation in the original run.

Use the same fixed 55 validation samples, labels, sample order, Solver output
cap, model, worker image and strict selection rule. Compare against the
accepted V000's saved evaluation from that trajectory. Do not rerun Baseline
or count the reused Baseline as new calls or an independent observation.
No final test is authorized by this protocol. Formal eligibility remains false.

Allocate at most 55 API requests, 3,000,000 conservative debit Tokens,
2048 maximum output Tokens, one concurrent request, a 60-second request
timeout, a 90-second worker timeout, a 7200-second evaluation/total deadline,
and zero retries. Existing source uses one model request per question.
An additional limit or infrastructure failure must stop and be reported.
Observed usage is expected to be roughly 10,000 to 40,000 Tokens, with
no provider cost estimate available.

The supplement uses the existing RunStore. V000 in the supplemental store
is a clearly labeled reused reference, and V001 is an exact-byte copy of
original V005 with complete original proposal and parent provenance.
Only actual new sample evaluations and ledger usage count as new evidence.
Preserve and link the two runs in summaries. A completed supplement may
finish evaluation of the fifth attempt, but does not turn the original run
into an uninterrupted five-round run within its original allocation.
No independent repeat or causal compute-controlled comparison is claimed.
