# Local release verification, 4 December 2026

**12 December 2026 update.** Subsequent P7-05 measurements cover real-model comparison, latency and source extraction for FR-10–12 and NFR-05. The participant reported all six workflow attempts. Five reached the requested outcome. The Willow Gmail draft initially contained two incorrect dates. The participant later reported correcting and checking the draft in Gmail in about 41 seconds. The tables below preserve the earlier release check. The target database recovery rehearsal passed. The FYP demonstration uses temporary hosted file storage. [Hosted evaluation](../../backend/evaluation/phase7/hosted-evaluation-v1.md) · [Human trial log](../../backend/evaluation/phase7/workflow-trial.md#trial-log)

The tested working tree was based on `5f516a1` on `feature/conflict-aware` and included uncommitted changes. The release candidate still needs a reviewed commit. This record covers the local checks for P8-01, the isolated account and database exercise for P8-02, and the traceability and handoff for P8-07.

## Hosted database preflight, 12 December 2026

A connection to the Neon endpoint configured in the local backend confirmed that the transaction was read-only. The branch ID ended in `az3lpfpj`, the endpoint ID ended in `az8ykbpi`, and the database was `neondb`. The database reported Alembic revision `0013_sync_preferences` and pgvector 0.8.1. The pre-upgrade baseline contained six business entities, two knowledge items and one action item. All three tables predate the workspace owner column; the post-upgrade ownership inventory must be run on a migrated recovery copy.

Render confirmed that its configured database endpoint and database name match the connection above. The Neon console identifies this branch as `production` in project `knowact` and shows a six-hour instant restore history. Render and Vercel both list main commit `2bd0478` as the live deployment. That commit's Vercel config forwards `/api/*` to `knowact-api.onrender.com`. Render deploys on commit and its live start command runs `alembic upgrade head`.

### Recovery rehearsal on the confirmed target

Neon created the temporary `p8-01-recovery-rehearsal` branch from the `production` history at 12:05 pm Malaysia time on 12 December 2026. The rehearsal branch expires at 12:05 pm Malaysia time on 13 December. Read-only connections verified both branch IDs and confirmed both databases began at revision 0013. An aggregate fingerprint of each table's original columns matched between production and the restore for all four tables below.

Alembic upgraded the temporary branch from 0013 to 0025. A subsequent `alembic check` reported no new upgrade operations. The four tables retained the same original values and row counts after migration. The read-only production check at the end still reported revision 0013.

| Records | Retained in recovery branch | Assigned an owner | Awaiting owner mapping |
| --- | ---: | ---: | ---: |
| Business entities | 6 | 0 | 6 |
| Knowledge items | 2 | 2 | 0 |
| Action items | 1 | 1 | 0 |
| Source items | 10 | Existing creators preserved | Not part of this backfill |

The revision 0014 candidate query returned zero ownership links for the six business entities. Their ownership stays unset and personal workspace lists exclude those records. The migrated database contained zero fact versions. Review the visibility impact and confirm any ownership mapping from evidence before applying it.

P8-01 passed for the tested source revision and working tree. At release, capture a fresh recovery point and compare the current ownership inventory to this rehearsal before deploying. Keep the recovery point available through post-deployment verification. Follow the [rollout and rollback steps](../../DEPLOYMENT.md#updating-an-existing-deployment).

P6-03 passed local document tests within the FYP demonstration scope. The production service uses Render Free compute and a temporary filesystem. Long-term retention of original uploads is deferred. [Phase 6 storage scope](PHASE6_WORKFLOW_ACCEPTANCE.md#hosted-file-storage-for-the-fyp-demonstration)

## Local rerun on 12 December 2026

The rerun used the current application source from the working tree based on `5f516a1` and isolated test data. These results support the local portions of P6-03 and P8-01.

| Check | Result |
| --- | --- |
| Regression and frontend build | The backend suite passed 1,035 tests with 39 skipped. The separate PostgreSQL run passed 41 tests across six modules. The suites overlap. The frontend passed all 152 tests across 22 files, TypeScript checking and the production build with the API base set to `/api`. |
| Database recovery and migrations | Restored a custom-format synthetic backup at revision 0013 into a separate local database and checked the revision, legacy IDs and content. Upgrading the test database to the single 0025 head left one known owner, one unresolved owner and zero converted facts. Signed-in reads of old and new records and revision history passed. The 0025 → 0024 → 0025 round trip preserved the rows and restored the index. Alembic detected no schema drift. |
| File recovery after application restart | An authenticated upload of a 67-byte TXT returned HTTP 201. After that process exited, a second process opened the same SQLite database and filesystem storage root. A fresh login, list and detail request succeeded. The original bytes read through the storage backend matched the upload (SHA-256 `d5daae10e08a79ce22ee6d8fe6369dc7ace48662e1f3d8ae472d0fab7a0bda02`). The document processed to `INDEXED` after restart. |
| Release boundary | At the time of this local rerun, the hosted checks had yet to run. The target recovery rehearsal is recorded above. The FYP demonstration still requires deployed browser acceptance. |

## Regression and recovery evidence

| Check | Observed result |
| --- | --- |
| Backend | The 3 December offline suite passed 1,035 tests, with 39 skipped. A separate run on an isolated PostgreSQL instance passed 41 tests across six modules. These totals overlap. |
| Frontend | 152 tests across 22 files and the project typecheck passed on 3 December. On 4 December the standard `npm run build` compiled the TypeScript projects and built 102 modules from an isolated copy of the frontend source with the API base set to `/api`. |
| Recoverable backup | A disposable PostgreSQL 18 instance with pgvector 0.8.7 was migrated to `0013_sync_preferences`. A custom-format dump containing a synthetic user, source and two legacy knowledge rows was restored into a second database. The restored revision, IDs, summaries and source text matched. The temporary container was stopped after verification. |
| Ownership backfill | After upgrading the seeded database to head, one knowledge row with direct provenance belonged to the source creator. The other remained without a resolved owner. The read-only inventory reported one of each, and the fact version count was zero. |
| New and old records | Through the signed-in API the synthetic user read the legacy source, created a new note, edited it, read revision 1 and retrieved both the current note and the original legacy content. The development fact-count route returned 404, 200 and 404 as the development flag was turned off, on and off. |
| Schema drift | At revision 0024, Alembic detected one missing organization index on `source_removals`. Revision `0025_source_removal_org_index` creates it. The full migration chain, 0025 → 0024 → 0025 round trip and final `alembic check` passed. The index disappeared on downgrade and returned on upgrade. Both sources and both knowledge rows survived. |

## Report v4 requirements and evidence

The identifiers follow the [original report audit](REPORT_V4_GAP_AUDIT.md#functional-requirement-traceability). Each row identifies what can be demonstrated locally and where a release or quality claim still needs evidence.

| Functional requirements | Evidence and limits |
| --- | --- |
| FR-01 sign-in, FR-02 connection management, FR-03 permitted sync | The isolated login and existing account/sync controls cover the local paths. Chrome exercised a real test Gmail connection. Production sign-in, sync ranges and provider callbacks require the deployed build. [Phase 6](PHASE6_WORKFLOW_ACCEPTANCE.md) |
| FR-04 documents, FR-05 manual notes | Local file upload, inspection, removal and retry cover PDF, DOCX and TXT. The release trial exercised old and new notes and revision readback. The hosted demonstration checks upload, indexing and passage readback in the active session. [File and privacy tests](../../backend/tests/test_phase6_source_privacy.py) |
| FR-06 source search, FR-07 semantic retrieval, FR-08 grounded answers, FR-09 evidence | Workspace search covers original sources and scoped semantic results. Raw-source Copilot answers use cited excerpts. Open-domain answer quality and live-model retrieval quality remain unmeasured by the mock run. [Memory consumers](PHASE5_MEMORY_CONSUMERS.md) · [Evaluation](PHASE7_EVALUATION.md) |
| FR-10 typed facts, FR-11 identity comparison, FR-12 relationship classification | Selected-source tests exercise five fact types and scoped comparison. Rule v13 scored 0.6895 macro F1 on the previously inspected holdout against the 0.80 target. Live model comparison remains open. [Extraction](PHASE3_SELECTED_SOURCE_EXTRACTION.md) · [Evaluation](PHASE7_EVALUATION.md) |
| FR-13 pending proposals, FR-14 human decisions, FR-15 same-value evidence | Review tests cover pending state, edit, rejection, approval and same-value support. PostgreSQL tests cover concurrent reviews and accepted version history. [Conflict review](PHASE4_M1_CONFLICT_REVIEW.md) · [Database tests](../../backend/tests/test_fact_memory_postgres.py) |
| FR-16 follow-up suggestions, FR-17 reviewed actions, FR-18 action lifecycle | Action review, evidence dependencies, edit, completion and removal have local workflow evidence. [Phase 6](PHASE6_WORKFLOW_ACCEPTANCE.md) |
| FR-19 editable email, FR-20 explicit send | Chrome verified an approved, unsent draft in the test Gmail account. Edge verified a local save and reload. Send guards and recovery have simulated provider tests. The Meadow self-email was native test setup. [Trial log](../../backend/evaluation/phase7/workflow-trial.md) · [Gmail operations](../../backend/tests/test_phase6_gmail_operations.py) |
| FR-21 Calendar proposals, FR-22 exact approval | Local tests exercise preview, provider edits and write recovery. The native Meadow event supplied a meeting source. A live KnowAct Calendar write was outside this trial. [Calendar operations](../../backend/tests/test_phase6_calendar_operations.py) |
| FR-23 history, FR-24 owner isolation, FR-25 classification and review | The note trial verified historical and current text. Local tests cover versioned evidence, reviewed proposals, external receipts, same-organization user isolation and classification independent of approval. [Memory consumers](PHASE5_MEMORY_CONSUMERS.md) · [Owner tests](../../backend/tests/test_cwi_same_org_user_isolation.py) · [Selected-source tests](../../backend/tests/test_phase3_source_acceptance.py) |

| Nonfunctional requirement | Evidence and limits |
| --- | --- |
| NFR-01 usability | All three workflow pairs reached their functional endpoints. Participant timing and comparable human review effort are deferred. [Trial kit](../../backend/evaluation/phase7/workflow-trial.md) |
| NFR-02 security | Auth, owner-scoped queries and same-organization isolation have local regressions. Hosted configuration requires release review. [Auth tests](../../backend/tests/test_auth_routes.py) · [Isolation tests](../../backend/tests/test_cwi_same_org_user_isolation.py) |
| NFR-03 privacy | Local retention, source removal, erasure and retry have dedicated tests. [Phase 6](PHASE6_WORKFLOW_ACCEPTANCE.md) |
| NFR-04 reliability | Dedicated PostgreSQL runs exercise concurrency and operation recovery. The separate database restore verified the local backup. [External operation tests](../../backend/tests/test_phase6_external_postgres.py) |
| NFR-05 performance | The original in-process rules comparison recorded a 2.99 ms p95 for 50 cases. Live-model latency, production response time and human productivity require separate measurements. [Evaluation](PHASE7_EVALUATION.md) |
| NFR-06 maintainability | Backend/frontend regression, TypeScript build and Alembic schema parity passed within the scopes above. |
| NFR-07 compatibility | Chrome 158.0.8127.38 and Edge 158.0.4370.45 ran desktop workflows. The cross-browser evidence uses the local UI. [Desktop observations](PHASE7_EVALUATION.md#desktop-observation) |
| NFR-08 traceability | The reviewer can inspect source editions, fact/evidence links and operation receipts. The trial verified the earlier date in Edge and both native meeting sources in Chrome. [Phase 6](PHASE6_WORKFLOW_ACCEPTANCE.md) · [Trial log](../../backend/evaluation/phase7/workflow-trial.md) |

## Demonstration and release handoff

Use the [isolated browser fixture](../../backend/evaluation/phase7/browser_fixture.py) and the launch instructions in the [Phase 7 evaluation](PHASE7_EVALUATION.md#reproducing-the-offline-evaluation). Open **Material deadline** for 14 December 2026. In **UAT meeting**, compare revision 1 on 10 December with the updated date of 12 December. Edit the synthetic weekly draft, save and reload to verify both dates and the recipient. The fixture uses mock providers and a disposable workspace. The [participant trial kit](../../backend/evaluation/phase7/workflow-trial.md) defines the separate human measurement.

Before releasing, refresh the recovery point for the verified target and compare the new ownership inventory to the rehearsal above. Use the [deployment steps](../../DEPLOYMENT.md#updating-an-existing-deployment). For P8-04, use a fresh synthetic file to verify upload, indexing and evidence readback in the active Render session. The candidate supplies a separate production opt-in for the signed-in fact workflow. The deployed acceptance needs to verify selected-source extraction, a pending proposal, explicit review, and its current and historical evidence.
