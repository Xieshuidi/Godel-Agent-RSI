# MGSM Data Independence Review

Review date: 2026-12-17

## Scope

This review checks the fixed local MGSM split and the historical records
available in the three handover documents and preserved source snapshots.
It does not claim knowledge of API requests or model context that was not
recorded in those artifacts.

## Current Split

The current manifest is `configs/data_manifest.json`.

- Validation groups: `1, 43, 69, 165, 249`
- Test groups: `40, 49, 51, 169, 178`
- Languages: 11
- Samples per split: 55
- Index base: 0
- Random seed recorded by the source split: 0
- Source provenance: pinned `google-research/url-nlp` commit
  `452a21ad3dae5668c06ceeac21ff073e1e40f9be`

The validation and test group sets are disjoint. Since each language row
corresponds to the same underlying original problem group, the check is made
at the original problem ID level rather than by translated sample ID.

All local source, validation and private test files were hash-checked. The
current manifest records those hashes and refuses changed files during loading.

## Known Historical Exposure

The preserved pre-validation MGSM implementation created one list containing
all 11 languages and 250 rows per language, seeded `random` with `0`, shuffled
the list, and selected positions `128:133` for the old five-sample test
function. The handover records also describe the earlier first-five validation
functional check.

Reconstructing those two recorded selections gives these ten samples:

```text
mgsm:015:th
mgsm:186:zh
mgsm:211:de
mgsm:058:zh
mgsm:139:te
mgsm:080:sw
mgsm:116:sw
mgsm:210:sw
mgsm:186:bn
mgsm:094:ja
```

The corresponding original groups are:

```text
15, 58, 80, 94, 116, 139, 186, 210, 211
```

There is no overlap between these known historical groups and the current
validation or test groups. The known exposure therefore does not invalidate
the current split by itself.

## Unresolved Limitation

The supplied history does not contain a complete request-level inventory for
every old run. It records code and selected terminal output, but not a
cryptographically complete list of every question sent to the model. The
manifest therefore correctly keeps:

```json
"formal_eligible": false
```

This is a provenance limitation, not evidence that the current test groups
were exposed. It means the project cannot make the stronger claim that all
past model exposure has been ruled out.

## Decision

1. The current validation/test split is structurally valid and reproducible.
2. The known historical functional samples do not overlap either current split.
3. The current private test set remains prohibited from optimization.
4. Formal final-test eligibility remains blocked until the research protocol
   explicitly accepts the incomplete historical-exposure limitation, or a new
   reserved test split is established whose provenance begins after the
   project freeze.
5. No existing data file or manifest was changed during this review.

## Recommended Experimental Treatment

The next paid step should be a 55-question validation-only Baseline. It must
not use the private test set and must not change `data_manifest.json`.
The report should label the eventual test result as an evaluation under a
known-exposure audit with incomplete historical API provenance unless a new
post-freeze reserved test split is created.
