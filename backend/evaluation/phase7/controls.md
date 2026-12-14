# Phase 7 verification of Copilot citations and data integrity

Run on 1 December 2026, using synthetic users and source material. All generation, embedding, Gmail and Calendar responses in these tests came from local test doubles. Paid calls and provider charges were zero.

| Group | Result |
| --- | --- |
| Existing Copilot, retrieval, citation-property and extraction controls | 74 passed |
| Additional authenticated controls in `tests/test_phase7_evaluation_controls.py` | 7 passed, 1 known failure |
| Frozen development and holdout failure cases in `tests/test_phase7_frozen_failures.py` | 2 passed |
| Isolated PostgreSQL 18 suite | 41 passed |

## Follow-up on 2 December 2026

The known raw-source citation failure below was reproduced on the original build and repaired. The regression now checks wrong and correct citations through the authenticated API. Both pass. Replaying the test on the updated checkout uses ordinary pytest. The strict expected-failure and its single-failure replay below describe the original build.

## P7-06. Copilot evidence

| Input | Expected and observed result | Test |
| --- | --- | --- |
| Accepted UAT date of 17 September, approved change to 18 September, unresolved proposal for 20 September | Current query returned only the 18th and a warning. History labeled the 17th superseded. The current citation carried the accepted version, evidence, source snapshot and fingerprint. Logged provenance identified the pending proposal. | `test_current_history_unresolved_and_provenance_are_exact` |
| Explicit unresolved-question query after a competing proposal | The provider context received the unresolved warning. The response linked the pending proposal for review and cited the accepted version. The proposal remained pending. | `test_unresolved_question_returns_pending_review_and_accepted_citation` |
| Older relevant Orion email surrounded by ten newer newsletters | The response cited the older email under RAW_SOURCE. A separate received-date question used the email as its source. | `test_older_relevant_email_beats_new_unrelated_mail_and_remains_unconfirmed`, `test_source_and_received_date_questions_do_not_return_meeting_date` |
| No evidence, no cited IDs, an unknown ID, or only a same-organization peer’s ID | The response indicated insufficient evidence and returned no citations. Peer content and its ID were absent from provider inputs and saved provenance. In a mixed response, the one authorized ID survived once. A separate login under another organization retrieved none of the first user’s knowledge. | `test_ask_with_no_evidence_sets_insufficient_evidence`, `test_copilot_citations_are_bounded_to_the_requesting_user`, `test_ask_is_org_scoped` |
| Raw email asked for a checklist task. The requester chose ASK and the scripted provider proposed an action | The response cited the original email under RAW_SOURCE and discarded the proposed action. The database contained zero actions, accepted facts, saved Copilot artifacts or external operations. A separate extraction-prompt test verified that embedded instructions remained in the source data. Live-model susceptibility was unmeasured. | `test_instruction_in_raw_email_cannot_authorize_an_action`, `test_llm_bundle_uses_scoped_untrusted_data_and_structured_contract` |
| A saved action suggestion referenced a subsequently replaced fact | Confirmation returned HTTP 409 and created no action. | `test_saved_artifact_cannot_be_forged_and_replacement_requires_fresh_review` |
| Two authorized Orion emails, one naming room Indigo and the other discussing onboarding. The scripted provider claimed Indigo and cited only the onboarding email | **Failed.** The response retained the room claim and the incorrect citation. The backend verifies that the cited ID is available to the requester. This case demonstrates a gap in checking that a particular source supports a particular claim. The test has a strict expected-failure marker restricted to this discrepancy. | `test_claim_must_be_supported_by_the_specific_cited_source` |

P7-06 remains open for wrong citations that belong to the authorized evidence set. One scripted mismatch establishes the behavior. Its prevalence in live answers is unknown. The existing property test `test_citations_are_always_grounded_in_the_evidence_set` exercises evidence-set membership across 150 generated examples.

## P7-07. Database integrity

PostgreSQL 18 ran on a new disposable cluster at `127.0.0.1:55439`. The runner verified the server's data directory, used isolated schemas and removed the temporary cluster after shutdown. All six opt-in test modules ran from the current project checkout in 29.58 seconds.

| Input | Expected and observed result | Test |
| --- | --- | --- |
| Repeated identity or a second current head for one project and occurrence | The database enforced uniqueness and retained the version chain. | `test_fact_identity_unique_within_project_and_occurrence`, `test_only_one_current_version_and_append_only_revision_chain` |
| Two competing approvals or two identical approval requests from independent sessions | Competing approvals committed one current version and returned HTTP 409 for the competing stale review. Replaying identical approvals returned the same result and created one version and one review. | `test_concurrent_approvals_only_accept_one_current_head`, `test_resolved_approval_double_click_is_idempotent_on_postgres` |
| Two revisions based on the same accepted head | One revision advanced the head. The stale comparison was rejected. The predecessor retained its original date. | `test_concurrent_revisions_preserve_previous_head_and_reject_stale_comparison` |
| Audit failure after version and review flush | An outer commit retained the original current version and pending proposal. A later retry succeeded. | `test_failed_audit_rolls_back_revision_and_review_atomically` |
| Unambiguous and conflicting legacy owner evidence, followed by downgrade and upgrade | Backfill attributed unambiguous rows, kept conflicting rows unassigned, preserved original row counts and produced the expected owners after round-trip. Separate fact migrations preserved prior rows and cached proposals. | `test_backfill_unanimous_provenance_quarantine_and_roundtrip`, `test_0015_migration_roundtrip_preserves_legacy_rows`, `test_0016_upgrade_downgrade_preserves_prior_fact_proposal`, `test_0017_roundtrip_keeps_candidates_reviews_and_0016_cache` |
| Concurrent approved submissions for Gmail and Calendar | Each fake provider received one write per operation. | `test_racing_approved_submissions_call_provider_once` |
| Upstream extraction failure after a prior confirmed head exists | In the authenticated SQLite application test, the request returned HTTP 503 with a failed run receipt. Reloading from the database recovered both original source texts, the original review and the same current version and value. | `test_failed_extraction_preserves_raw_input_and_existing_confirmed_head` |

## Reproduction

The Brook file had no indexed text. The route returned HTTP 409 before calling the provider and kept the previous IN_PROGRESS status. The Mist email timed out on its single simulated provider call and returned HTTP 503 with a failed receipt. Its original text and BLOCKED status remained intact. Both tests asserted that the original confirmed version, reviews and proposals were preserved. Run `python -B -m pytest -q -p no:cacheprovider tests/test_phase7_frozen_failures.py` from the backend directory to replay these two corpus rows.

From the backend directory, run the existing and additional control tests together.

```text
python -B -m pytest -q -rx -p no:cacheprovider tests/test_copilot_fact_memory.py tests/test_memory_retrieval.py tests/test_pbt_copilot_citation_grounding.py tests/test_cwi_copilot_routes.py tests/test_fact_extraction_provider.py tests/test_fact_extraction_workflow.py tests/test_phase7_evaluation_controls.py
```

To expose the recorded discrepancy as a failing assertion, run the individual case with `--runxfail`. It returned one failure in this evaluation.

```text
python -B -m pytest -q --runxfail tests/test_phase7_evaluation_controls.py::test_claim_must_be_supported_by_the_specific_cited_source
```

For PostgreSQL, use a disposable local PostgreSQL 18 cluster with `KNOWACT_TEST_POSTGRES_URL` configured for database `postgres`, role `knowact_test`, and loopback port 55439. The fixtures verify that endpoint.

```text
python -B -m pytest -q -p no:cacheprovider tests/test_fact_memory_postgres.py tests/test_fact_extraction_postgres.py tests/test_fact_resolution_postgres.py tests/test_copilot_artifact_postgres.py tests/test_phase6_external_postgres.py tests/test_personal_owner_migration.py
```
