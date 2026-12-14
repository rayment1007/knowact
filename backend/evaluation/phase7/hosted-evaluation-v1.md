# Hosted evaluation of KnowAct fact comparison and extraction

The 9–10 December 2026 evaluation found that rules scored 0.6895 macro F1 on 50 previously inspected holdout cases. Hybrid advice scored 0.6921 and model-only advice scored 0.6000. All three scored below the registered macro F1 target of 0.80. The raw model output recovered a reference-supported claim for 20/50 sources. The service persisted 0 atomic fact proposals from the holdout.

## Relation classification

| Split | Method | Macro F1 | Correct | Predictions | Decisive | False change / 30 | Missed change / 20 | p95 ms (n) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Development | Rules | 0.712 | 35/50 (70.0%) | 50/50 | 25/50 | 0 | 6 | 8.4 (50) |
| Development | Rules + model advice | 0.730 | 36/50 (72.0%) | 50/50 | 26/50 | 0 | 5 | 2249.0 (50) |
| Development | Model advice alone | 0.658 | 33/50 (66.0%) | 41/50 | 41/50 | 4 | 0 | 2277.5 (44) |
| Former holdout | Rules | 0.689 | 33/50 (66.0%) | 50/50 | 23/50 | 0 | 8 | 19.7 (50) |
| Former holdout | Rules + model advice | 0.692 | 33/50 (66.0%) | 50/50 | 25/50 | 1 | 7 | 2375.1 (50) |
| Former holdout | Model advice alone | 0.600 | 30/50 (60.0%) | 40/50 | 40/50 | 5 | 0 | 3444.7 (45) |

Each split contains ten examples of each of five relation classes. Predictions include UNCLEAR. Decisive predictions exclude both UNCLEAR and abstentions. Change flags include REVISION and CONFLICT. False flags use the 30 other gold labels as the denominator. Misses use the 20 actual changes. Development had 21/50 hybrid fallbacks (6 unresolved identities and 15 invalid or unavailable responses). Former holdout had 25/50 hybrid fallbacks (5 unresolved identities and 20 invalid or unavailable responses).

The rules and hybrid advice agreed on correctness for 48/50 former-holdout cases. The model corrected hold-linen-night-shift-4. It introduced an error on hold-pine-booklet-5. Hybrid recall was lowest for NEW (5/10).

The runs used up to 4 development workers and 4 holdout workers with isolated in-memory SQLite databases. Times use nearest-rank p95. The model-only sample excludes calls skipped for unresolved identity. Hybrid timing includes the rule and any model call. Ledger replay uses the original network duration plus local validation time. Queuing between jobs is outside the per-case time. The original rule target of 100 ms was registered for a warmed run. This hosted run used zero warmups. Its timings describe this workload. The warmed rule evaluation is recorded separately. [Phase 7 evaluation](../../../docs/plans/PHASE7_EVALUATION.md)

## Raw-source extraction

| Split | Expected value / gold | Subject and occurrence / gold | Supported / emitted claims | Gold recovered in output | Supported / persisted proposals | Gold recovered in proposals |
| --- | --- | --- | --- | --- | --- | --- |
| Development | 23/50 (46.0%) | 17/50 (34.0%) | 17/38 (44.7%) | 17/50 (34.0%) | Undefined (0/0) | 0/50 (0.0%) |
| Former holdout | 26/50 (52.0%) | 20/50 (40.0%) | 20/40 (50.0%) | 20/50 (40.0%) | Undefined (0/0) | 0/50 (0.0%) |

Each split has 50 expected claims and four negative controls. The scorer requires a matching fact type, normalized value, subject and any supplied occurrence, plus a verbatim passage overlapping the reference. Every emitted claim contributes to evidence precision. Each source contributes at most once to gold-claim recovery. On the former holdout, value recovery was 52% (target 80%), identity recovery was 40% (target 80%), evidence support was 50% (target 95%). Scoring uses the single frozen reference claim per positive source. An additional work fact outside that reference can count as unsupported.

| Split | Sources attempted | Service outcomes | End-to-end extraction p95 s (n) |
| --- | --- | --- | --- |
| Development | 54 | INVALID_AI_OUTPUT 8, SUCCEEDED 42, TRANSPORT_UNAVAILABLE 4 | 4.15 (50) |
| Former holdout | 54 | INVALID_AI_OUTPUT 15, SUCCEEDED 39 | 3.77 (54) |

One additional injected provider-failure fixture per split was excluded in advance. The service-status denominator is 54. A successful service response can contain zero eligible proposals. During execution, 4 source requests were unavailable (connect_failed (1), transport_uncertain (3)). They remain in quality denominators with zero output. Their end-to-end service duration was unavailable. Their recorded network durations remain in the case data. No interrupted source was retransmitted.

Offline replay of the stored model responses through the frozen extraction validator reproduced all 23 invalid-output outcomes (8 development, 15 former holdout). In every one, the model supplied a date and an original-value string that failed the service’s full-date match. Successful responses provided 30 development and 25 former-holdout candidates before deduplication. The service retained 29 and 23 distinct candidates respectively, all marked NEEDS_CLARIFICATION. Of the 23 former-holdout candidates, eight had a mismatch between the quoted original value and normalized decision choice, six had a status mismatch and six had a responsible-person mismatch. A candidate can have multiple reasons. These checks explain how matching the reference value or excerpt can still yield zero saved atomic proposals.

| Split | Control | Cases | Emitted claims | Persisted proposals | Cases with proposals |
| --- | --- | --- | --- | --- | --- |
| Development | no fact | 2 | 2 | 0 | None |
| Development | invalid | 2 | 1 | 0 | None |
| Former holdout | no fact | 2 | 2 | 0 | None |
| Former holdout | invalid | 2 | 2 | 0 | None |

The model emitted seven claims across eight negative controls. Neither split persisted an atomic fact proposal. The service-state assertions recorded no change to approved fact versions, fact reviews or their evidence links. Production fact acceptance requires a reviewer.

## API usage and spending

| Split | Request attempts¹ | With usage | Input tokens | Cached input¹ | Output tokens | Estimated USD for known usage with cache | Known usage at full rate (USD) | Uncertain USD reserved | Total ceiling USD |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Development | 142 | 138 | 170598 | 110592 | 9677 | 0.0231015 | 0.0313959 | 0.0603 | 0.0916959 |
| Former holdout | 144 | 144 | 182244 | 119808 | 10684 | 0.0247614 | 0.033747 | 0 | 0.033747 |
| Total | 286 | 282 | 352842 | 230400 | 20361 | 0.0478629 | 0.0651429 | 0.0603 | 0.1254429 |

¹ Attempts include pre-connection failures. Cached input is provider-reported prompt caching. Local replay of saved successful responses makes no new request. The ledger includes the development pilot and all subsequent work. It recorded 4 attempts without confirmed usage. The completed responses used the returned snapshot `gpt-4o-mini-2024-07-18`. Both splits used temperature 0, a 1500-token output ceiling, zero automatic retries and no tuning between splits. OpenAI lists standard rates per million tokens of USD 0.15 for input, USD 0.075 for cached input and USD 0.60 for output. The final column includes outstanding worst-case reservations against the shared USD 1.00 budget. These figures estimate API charges from usage. [OpenAI pricing for GPT-4o mini](https://developers.openai.com/api/docs/models/gpt-4o-mini)

## Evidence and replay

The comparator used rule version `project-fact-comparison-v13`, extractor `project-fact-v14`, and the date-only fixture normalization `M1_DATE_V1`. All arms received the frozen candidate, selected identity, source and available accepted value. The hybrid also received rule output, reasons and the evidence-support flag. Both model arms used the same evaluation prompt and the production citation validator. The prompt used P/C evidence identifiers and a placeholder for missing historical excerpts. Citation validation requires every supplied ID once and a verbatim substring. Model-only advice abstains if identity is unresolved or validation fails. Hybrid advice falls back to the rule. The scored comparison preselects the identity and bypasses the product advisory HTTP endpoint, ownership checks, revision freshness checks and reviewer interaction.

The comparison fixture supplies authored times for 47/50 sources per split. Production extraction recovers a reliable source time on the 16 email cases in each split. The 31 dated manual/file fixtures per split supply no reliable authored time through production extraction. Raw extraction starts from synthetic text and the selected project in an isolated database. The extraction and comparison scores measure different stages. The December 2 diagnosis had already inspected holdout families, so the reported scores establish regression performance on this corpus. Performance on unseen cases remains unmeasured.

| Split | Corpus SHA-256 | Recorded hosted runner SHA-256 |
| --- | --- | --- |
| Development | cb234f92d2d65f5304afe14ea08c9a508eafdcba49181c6d170f4d3c5625e96d | e093af689e318ff67cdeba80ae7cd03251655ae7c68046df253a24646c302ea2 |
| Former holdout | 041da4461294336e0710fc961948a5fc6ae4253d389de1f2bbbc4425d52aa3be | e093af689e318ff67cdeba80ae7cd03251655ae7c68046df253a24646c302ea2 |

The JSON artifacts contain complete confusion matrices, per-class precision, recall and F1, individual observations, and source and prompt checksums. [Development results](hosted-development-v1.json) · [Former holdout results](hosted-holdout-v1.json) · [Original protocol](protocol.md) · [Budget amendment](hosted-protocol-v1.md) · [Frozen corpus manifest](manifest-v1.json)

To replay completed comparison requests from the original ledger, run the following from the backend directory with its environment active. Set `$ledger` to the path of the existing `live-budget-v1.sqlite`. The command uses a new output filename. An empty ledger starts a chargeable run.

```powershell
python -B evaluation/phase7/run_hosted_v1.py --backend . --split holdout --comparison-limit 50 --extraction-limit 0 --workers 1 --ledger "$ledger" --report holdout-comparisons-replay.json
```
