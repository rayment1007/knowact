# Phase 7 evaluation, 1 December 2026

## Hosted comparison and source extraction, 9–10 December 2026

On the 50 previously inspected holdout relations, rule-only and hybrid each classified 33 correctly. Hybrid macro F1 was 0.6921, rule-only 0.6895, and model-only 0.6000. All three missed the registered 0.80 target. These paired scores describe a known corpus with preselected candidate identities.

In a separate run through the source extraction service, 20 of 40 emitted claims on the former holdout matched the reference value, identity and passage. The service persisted zero reviewable atomic proposals on either split. Four interrupted development requests remained in the denominators. The two reports retain all scored cases and service outcomes. [Hosted evaluation, usage and replay](../../backend/evaluation/phase7/hosted-evaluation-v1.md)

One participant reported elapsed times for all six workflow attempts. The KnowAct deadline was visible before timing began. Native weekly follow-up took about 48 seconds to verify and correct an existing draft. The KnowAct weekly attempt took about 120 seconds and produced an unsent Gmail draft with the correct recipient and two incorrect dates. Five of six original attempts reached the requested outcome. In a separately timed correction in Gmail, the participant reported fixing the Willow dates and verifying the reopened unsent draft in about 41 seconds. The weekly pair has no comparable time to correct completion. [Human trial log](../../backend/evaluation/phase7/workflow-trial.md#trial-log)

## Offline repair follow-up, 2 December 2026

For source-mode ASK queries, KnowAct now displays the numbered excerpts from the cited backend records. It no longer presents a provider's raw-source paraphrase as evidence. The two-email regression now asserts both outcomes: citing the location email shows the room, and citing the onboarding email shows only its own excerpt. This check covers source lookup. It does not measure general semantic entailment for other generated summaries.

Rule v12 and extractor v13 added explicit old-to-new constructions for dates, scoped status, named decisions and ownership. Existing identity, authored-time, attribution, predecessor-value and human review checks remain in force. Five new HTTP scenarios exercise four supported changes and a predecessor mismatch. Four successful replacements were committed only after explicit review.

| Same 50 comparison cases per split | Baseline revision recall | Updated revision recall | Baseline macro F1 | Updated macro F1 |
| --- | ---: | ---: | ---: | ---: |
| Development | 0/10 | 8/10 | 0.5131 | 0.7121 |
| Previously frozen holdout | 0/10 | 0/10 | 0.5076 | 0.5076 |

The post-change holdout rerun still gave UNCLEAR for ten revisions. Two meeting cases failed date attribution and eight cases used deadline, status, decision or ownership wording outside the supported grammar. It recorded zero false change flags and 15 missed changes across 20 revisions and conflicts. Development improvements did not establish generalization. A subsequent version should evaluate on new unseen source families, preserve this baseline, and check wrong-subject, wrong-predecessor and tentative examples alongside recall.

To replay this follow-up, create a new lock in a fresh temporary directory with `python -B evaluation/phase7/run_rules_v1.py --freeze --lock <new-lock.json>` from backend. Pass that lock to the same evaluator using `--lock`, the corpus path, the expected manifest SHA-256 and a new output path. The original v1 reports and locks below refer to the pre-repair implementation.

### Further offline regression and Chrome pilot, 2 December 2026

Rule v13 and extractor v14 recognize more single-statement revisions with an explicit predecessor and successor. The HTTP regression panel includes seven affirmative cases and seven controls for identity, predecessor, chronology, combined subjects and tentative wording. Before the repair the seven affirmative cases failed and all controls passed. After the repair all 14 passed, including explicit review of each accepted change.

| Previously inspected split (50 comparisons each) | Correct revisions | Macro F1 | False change flags | Missed changes |
| --- | ---: | ---: | ---: | ---: |
| Development | 8/10 | 0.7121 | 0 | 6/20 |
| Former holdout | 7/10 | 0.6895 | 0 | 8/20 |

The former holdout was inspected during diagnosis and now measures regression on known cases. The 0.80 macro F1 target and generalization to unseen wording remain open. The comparator uses authored candidates and source timing. The HTTP panel separately covers extraction and human approval. Both runs used zero paid calls.

Chrome completed both deadline variants and verified the native Cedar draft after reload. The trial records the exact source evidence, a corrected empty draft body and limits on comparing times. On 3 December the KnowAct weekly draft reached real Gmail and survived reload. The KnowAct meeting arm verified the original event and correction email. A subsequent native run verified the original Meadow event in Google Calendar and the received correction in Gmail after reload. All three functional pairs have now been observed. Comparable human timings remain open. [Workflow trial observations](../../backend/evaluation/phase7/workflow-trial.md#chrome-pilot-on-2-december-2026)

## Original baseline decision

The local comparison service met its timing target on this workload. It missed the preregistered classification target. In particular, all ten revisions were returned as UNCLEAR. A Copilot control also demonstrated a valid citation ID whose cited text did not support the answer. Phase 7 remains open.

## Corpus and results

The versioned corpus has 55 development and 55 held-out rows, with disjoint projects, source text and case families. Each split has 50 comparisons, two no-fact examples, two invalid examples and one simulated provider failure. The comparisons cover all 25 fact-type and relationship combinations twice. The ten held-out families repeat a similar scenario structure, so the 50 cases are correlated. The assisted label review found the relationship labels defensible given the supplied identities. It identified ambiguity around recurring meetings and project status transitions. There were no human trial participants. The [protocol](../../backend/evaluation/phase7/protocol.md), [manifest](../../backend/evaluation/phase7/manifest-v1.json) and [label review](../../backend/evaluation/phase7/label-audit.md) record the decisions.

| Held-out measure | Observed | Registered target |
| --- | ---: | ---: |
| Controlled rule comparison, five-class macro F1 | 0.5076 | ≥0.80 |
| Rule comparison p95 over 50 assessments after warmup | 2.99 ms | ≤100 ms |
| Expected value recovered from raw source text by the deterministic mock | 16/50 (32%) | ≥80% |
| Subject and supplied occurrence recovered from raw text by the mock | 15/50 (30%) | ≥80% |
| Emitted claims supported under the attribution check | 15/17 (88.2%) | ≥95% |
| Gold claims recovered with matching subject, value and evidence | 15/50 (30%) | Report coverage |
| Paid provider usage in the evaluation | 0 requests, 0 tokens, USD 0 | USD 0 |

The comparator's five-way confusion matrix, false positives, false negatives and per-class precision, recall and F1 are in the [per-case rule results](../../backend/evaluation/phase7/rules-holdout-v1.json). Of 50 cases, 34 received UNCLEAR, including all ten gold UNCLEAR examples. All 16 decisive outputs were correct. Fifteen of the 20 changed or conflicting values went unflagged, with zero false change flags. Decision and deadline wording that the rules could not substantiate accounted for 15 UNCLEAR results. The timing covers one in-process assessment with isolated SQLite data and excludes fixture creation and end-user review.

The parser emitted 17 verbatim excerpts. Only 15 matched the annotated claim under the scoring rule. One private Calendar lunch produced an out-of-scope candidate. No-fact and invalid cases contribute emitted claims to the evidence-precision denominator. The provider-failure row is excluded from raw-text scoring and tested separately as failure recovery. Claim support here requires matching fact type, normalized value, subject/occurrence and source-bound excerpt overlap. This automated measure is a proxy for semantic support. [Raw extraction results](../../backend/evaluation/phase7/extraction-holdout-v1.json)

Given the selected project and authored candidate subject, the production identity service ranked the correct identity first for 45/45 identifiable cases. For all five ambiguous subjects it still returned a suggestion. All suggestions remained in the selected project and fact type, and the calls made zero assignments. [Identity evaluation](../../backend/evaluation/phase7/identity-evaluation.md)

The controlled rule run used the authored source times. The advice endpoint uses the source adapters and runs its own rules on that same input. On that paired path, 45/50 mock responses were available and all 45 matched its rule output. Five unresolved identities returned HTTP 409. On the matched inputs the rule macro F1 was 0.4030. Scoring a refused standalone advice request as an abstention gave 0.3662. Applying the rule to those five yields the same results as the matched rule on all 50. No real model was run. The reference values had to be reconstructed as historical evidence for this controlled fixture. [Paired route results](../../backend/evaluation/phase7/mock-advice-holdout-v1.json)

## Copilot and database controls

An answer about a workshop location cited an email about onboarding. The email belonged to the correct user and fell within the retrieved evidence set. The answer still displayed the unsupported location. The strict expected-failure test records this known defect. Missing and out-of-scope citations, mixed IDs, stale facts, unresolved state and requests embedded in source material are exercised separately. The PostgreSQL 18 suite passed 41/41 tests, including double approval, stale heads, transaction rollback, idempotency and migration round trips. A forced extraction failure retained the raw input and an existing confirmed version. [Control results and replay commands](../../backend/evaluation/phase7/controls.md)

The [paired trial kit](../../backend/evaluation/phase7/workflow-trial.md) provides two equivalent synthetic variants per task, a counterbalanced order, common completion criteria, and a recording sheet. The [participant comparison](../../backend/evaluation/phase7/workflow-trial.md#participant-comparison-for-report-36) records the six observed attempts, reported steps and service transitions, and limits on timing comparisons.

## Desktop observation

Chrome 158.0.8127.38 ran the locally built frontend against an isolated SQLite workspace. Gmail and AI used test providers. The expected answers and original source editions were set before opening the browser. The table counts intentional UI actions starting from the authenticated Sources list. Resetting the list between tasks is excluded. All three tasks used one tab and had zero application switches.

| Task | Outcome verified in Chrome | Actions | Observed automation time | Review |
| --- | --- | ---: | --- | --- |
| Look up the material deadline | Original note shows 14 December 2026 | 1 | 0.55 s to opening and reading its detail | Inspect one source |
| Verify the UAT meeting revision | Revision 2 shows 12 December and revision 1 shows 10 December 2026 | 3 | 3.13 s combined active command time, excluding the interval between commands | Compare two editions |
| Prepare the weekly follow-up | Reload retained both dates and coordinator@example.test in the local draft | 7 | 23.12 s elapsed including automation pauses and reload | Check recipient, compare both dates, replace generic body, verify save |

The mock draft had no confirmed facts attached and did not supply the two dates. The operator read both sources and added the dates before saving. The operator already knew the synthetic scenario. These observations establish functional completion. The later native runs completed the functional pairs. The subsequent author-only trial varied tool order by task. A larger study with comparable starting screens and direct action counts would be needed for a productivity estimate. For a future paired trial, present equivalent unseen source sets, alternate which workflow is used first, start at the signed-in home view for both, and stop when a reviewer verifies the answer or saved draft.

On 3 December 2026, Microsoft Edge 158.0.4370.45 ran the freshly built product UI against the isolated browser fixture via its Windows desktop window. The reviewer signed in, opened the material source (14 December 2026), checked the revised UAT note (12 December) and opened revision 1 (10 December). The reviewer edited and saved the local weekly draft. After refresh its body still contained both the revised meeting date and material deadline, with coordinator@example.test as its recipient. The fixture used SQLite, mock AI and a fake Gmail provider. These observations complete the Edge desktop compatibility check. The original Chrome rehearsal saved a local draft. Historical Phase 6 tests exercised cancellation and simulated external writes. On 3 December a separate Chrome run verified one approved KnowAct draft in the authorized Gmail account. The operator reopened the matching draft after reload and verified the recipient and both dates. The draft stayed unsent. [Live workflow evidence](../../backend/evaluation/phase7/workflow-trial.md#live-gmail-and-meeting-follow-up-on-3-december-2026) [Phase 6 evidence](PHASE6_WORKFLOW_ACCEPTANCE.md)

## Reproducing the offline evaluation

From the repository's backend directory, activate the project Python environment and run the following commands. The JSON reports in the evaluation directory retain the original times and decisions. New runs below write to temporary paths.

```powershell
$d = 'evaluation/phase7'
$hash = (Get-Content "$d/manifest-v1.json" -Raw | ConvertFrom-Json).splits.holdout.sha256
python -B "$d/validate_corpus_v1.py"
python -B "$d/run_rules_v1.py" --corpus "$d/holdout-v1.jsonl" --expect-sha256 $hash --report "$env:TEMP/knowact-rules.json"
python -B "$d/run_mock_advice_v1.py" --corpus "$d/holdout-v1.jsonl" --expect-sha256 $hash --report "$env:TEMP/knowact-advice.json"
python -B "$d/run_extraction_v1.py" --split holdout --report "$env:TEMP/knowact-extraction.json"
python -B "$d/run_identity_v1.py" --output "$env:TEMP/knowact-identity.json"
```

The v1 rules and advice scripts check the captured production dependencies byte for byte. Use the same checkout and line endings to reproduce this baseline. For the synthetic browser workspace, build the frontend locally, then from backend set `$env:PYTHONPATH=(Get-Location).Path` and run `python -B evaluation/phase7/browser_fixture.py --dist ../frontend/dist`. Open the printed loopback URL and sign in with the synthetic fixture credentials in the script. Stopping the server disposes of its temporary workspace.
