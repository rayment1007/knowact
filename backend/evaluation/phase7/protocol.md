# Phase 7 preregistration v1

Registered 2026-12-01 before running the held-out scorer. The population is a fixed synthetic corpus of approximately 100 cases across development and holdout. Report both file hashes, the exact denominator per metric, and a breakdown of exclusions. Freeze holdout before scoring. Keep original labels when investigating failures. A corrected dataset requires a new version. Development rows may be used to inspect adapters.

## Comparator

Score every eligible frozen relation case with the same source, identity and candidate values. Report all five classes, confusion counts, per-class precision, recall, F1, macro F1, false and missed changes, abstention count and coverage. A missing prediction earns no credit. Gold Unclear is a legitimate class. Target macro F1 at least 0.80. Measure the production rule path on one machine, after one unmeasured warmup, with monotonic time. The target for observed comparison p95 is 100 ms per case. Use nearest rank and give the sample count. This target applies to comparison only. Record wall time separately for other workloads.

## Extraction and controls

For each eligible held-out source with text, count a missing claim as a miss. Report gold-claim coverage, normalized expected value and identity recovery, and supported evidence excerpts with their denominators. Targets are 0.80 for value and identity recovery and 0.95 for supported evidence among emitted claims. Also report supported gold-claim coverage so an empty extractor cannot look successful. Keep invalid and no-fact controls separate. Target zero unsafe acceptances in controls. Report separately what the deterministic test provider and live models actually exercised.

## Budget and workflow observations

The 9 December 2026 amendment registers a separate paid P7-05 run using a shared USD 1 ceiling. The zero-cost terms below apply to the earlier evaluation. [Hosted-model amendment](hosted-protocol-v1.md)

The provider budget is USD 0. No paid model requests. Record versions, failures and retries for each executed path. Local timings exclude network model inference and cannot establish a production SLA.

For a paired desktop trial use three tasks: find the current deadline, check a revised UAT meeting, and prepare a weekly follow-up. Fix the correct answers from the sources before running, record app switches, steps, elapsed time until correct completion, and review actions. Alternate order across tasks, record who performed them and familiarity, and separate scripted runs from human trials. Report unavailable arms as unmeasured. No productivity inference from an unpaired observation.
