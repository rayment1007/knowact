# Phase 4 identity matching and conflict review

Updated 2026-11-24 (Asia/Kuala_Lumpur). P4-01 through P4-11 are implemented for the Development feature. The November 17 [M1 browser and Live AI record](M1_RUNTIME_ACCEPTANCE_20261109.md) covers the original meeting-date workflow.

## Phase 4 acceptance

- In Project facts, select the project and inspect matching names. The search considers up to 120 scoped identities and returns up to six candidates with reasons. Exact names, explicitly approved aliases, known abbreviations and word overlap have distinct explanations. Choosing a candidate, confirming an alias and approving a fact are separate actions. Purging the only approval evidence removes support for alias reuse.
- NEW, SAME, REVISION, CONFLICT and UNCLEAR use rule version `project-fact-comparison-v11`. SAME adds evidence to the accepted version. Replacing a conflicting value requires a review reason. The optional comparison provider sees the displayed evidence, returns one of the allowed conclusions with exact citations and cannot write a version. The server checks the comparison again after the provider returns.
- Meetings and deadlines retain date or explicitly zoned timestamp precision. Explicit validity headings and supported trailing statements normalize to UTC. A future change becomes reviewable at its start. The end is exclusive. Current lists, counts and retrieval exclude an expired head, while history shows EXPIRED. The last approved head remains available for version numbering and stale-write checks. Unsupported qualifiers remain unresolved.
- An expanded recurring Calendar event uses its provider instance ID to retain the occurrence across rescheduling. Two events at the same time remain separate. Existing snapshots without the recurring-instance flag receive provider metadata on their next explicit sync. A new extraction request uses `project-fact-v12`; retrying an existing request returns its recorded result. Free-text recurrence needs an evidenced occurrence. Decisions, statuses and normalized responsible-person sets use scoped comparisons.
- Closing a Calendar preview or cancelling the Gmail confirmation produces zero external write requests. The mock comparison provider and SDK test doubles exercise citations, disagreement and freshness. Broad language coverage and real-model accuracy remain evaluation work.

### Verified in the local checkout

- In the signed-in browser with synthetic data, the reviewer selected **Database integration** for **DB integration**, explicitly confirmed the alias and requested simulated comparison advice. Both cited passages supported **Blocked**. Linking the evidence kept V1. The next **Completed** claim offered the previously approved alias. Selecting it showed **Conflict**, both earlier passages and the proposed passage. Replacing V1 required a reason. The claim remained pending.
- On isolated PostgreSQL with pgvector, migration `0018_copilot_artifacts` advanced to `0019_calendar_instance`. A separate temporary-table upgrade, downgrade and re-upgrade preserved an existing Calendar row and set the new field to false. The synthetic transaction verified a reviewed alias, two-citation SAME, conflict refusal, exact expiry in counts and retained history. The rollback removed the synthetic project.
- Frontend regression: 146 tests passed in 21 files. The TypeScript and Vite production build passed. The final period-only conflict explanation and reason-required replacement passed the 21-case temporal, status and review workflow rerun.
- The general backend suite passed 963 cases and skipped 37 opt-in PostgreSQL cases. The separate PostgreSQL run passed all 39 tests in the five database modules, including the 37 opt-in cases. Four concurrency tests initially stopped during setup because their fixture used an identity absent from its source. Correcting the fixture to the evidenced meeting name allowed those tests to exercise concurrent approval, identical retries, stale revisions and transaction rollback. The test run verified schema cleanup and stopped its temporary cluster.

## Original M1 workflow

## What the user can do

1. Open a selected source and choose **Add to Knowledge**.
2. Explicitly select/create a personal project and prepare summary + facts.
3. Save the general summary independently. Each complete meeting-date candidate has its own **Review fact** entry.
4. Select an existing meeting identity or explicitly name a new meeting and occurrence. A rescheduled date is a value, not the identity key.
5. Compare current/proposed dates, source passages, source times and the server's explanation.
6. Edit and compare again, approve the reviewed result, reject it, or keep it unresolved.
7. Inspect **Knowledge → Project facts → Current / History**. An approved replacement keeps V1 as Superseded and creates V2 as Current. Same adds reviewed supporting evidence without creating V2.

Sources, summaries and fact approvals remain distinct. Fact approval does not create an action, send email or change a Google Calendar event. Navigation uses the existing cache; it does not sync Google.

## Implemented comparison boundary

Rule `project-fact-comparison-v10` compares complete, explicit zoned
timestamps by instant and rechecks scope and occurrence against exact source
evidence. A direct, reliably newer assertion with an exact from/to pair can
enter REVISION. A date-only value and a clock timestamp are distinct values
and need a human decision to replace one with the other.

Rule `project-fact-comparison-v9` checks Responsible Person evidence against
the selected work scope and complete set of names on comparison and approval.
Reordering the same people only adds evidence after approval. A newer
incompatible set requires a reason and human approval to replace the current
value. The previous set and its evidence remain available in history.
Edits require a fresh comparison.

Rule `project-fact-comparison-v8` checks a Decision choice against the
statement for its selected topic during comparison and approval. Same choices
add evidence after approval. Different choices for a reliably newer statement
require an explicit decision on the conflict. Accepted prior choices stay in
history. Choice and evidence edits require a fresh comparison.

Rule `project-fact-comparison-v7` adds scoped Project Status. Identity
selection is type specific. Both comparison and approval check the selected
scope against the original assertion. Equal states add support to the
current version. A different direct state from a reliably newer source
creates a conflict for human review and requires a reason to replace the
current value. Same-source contradictions stay unresolved until the reviewer
clarifies or rejects conflicting candidates.

Rule `project-fact-date-comparison-v6` also reviews complete-date deadlines.
The candidate's stored fact type controls identity lookup. Deadlines use a
task name and a blank occurrence. The selected task must match the original
deadline statement at comparison and approval. NEW, SAME and explicit
REVISION were verified through the real API routes. A Deadline and a meeting
of the same name have separate current versions and histories.

Comparison rule `m1-date-comparison-v5` rechecks date wording in the original
source at comparison and approval. For example, a move subject to venue
approval stays unresolved and leaves the current date in effect. This also
applies when reviewing a saved comparison from an earlier release. An
unconditional move still needs the explicit prior date, new date and existing
source chronology checks.

The November 19 comparison rule `m1-date-comparison-v4` checks the selected
meeting occurrence against the original evidence during comparison and approval.
For example, selecting Release 2 for a date stated for Release 1 leaves the
proposal pending clarification and preserves the current accepted version.
Older prepared proposals go through the same check when someone approves them.
Repeat meetings require a source statement identifying the session. One-off
meetings can still use a meaningful human-entered identifier.

November 18 adds the shared plain-text source-context guard under comparison
rule `m1-date-comparison-v3`. A trimmed quote prefix, forwarded block or mixed
direct/quoted passage cannot be approved merely because a model labelled it
DIRECT or a prior comparison was ready. A previous unrelated `>` line does not
taint an independently asserted new line. Existing non-direct model context
stays conservative. The guard is also checked by the older controlled fact
approval path. This backend-only P3-06 slice passed 187 focused offline tests;
the November 13–17 browser/Live AI acceptance above remains a historical run.

Supported values are complete `YYYY-MM-DD` dates for `MEETING_TIME`, with directly supported source passages and an explicitly resolved project/meeting identity. These are deterministic, conservative rules, not a general semantic contradiction detector.

| Result | M1 condition | Review behavior |
|---|---|---|
| NEW | Supported value; no accepted head or competing different pending value | Explicit approval creates the first Current |
| SAME | Same normalized date as the accepted head | Explicit approval links evidence; no new version |
| REVISION | Supported newer source explicitly replaces the current from-date with the proposed to-date | Explicit approval supersedes the old version |
| CONFLICT | Same resolved identity, incompatible date and reliable newer source, without a valid explicit replacement | User must give a resolution reason to accept the reviewed replacement, or reject/defer |
| UNCLEAR | Unknown/older/simultaneous source time, wrong replacement base or competing initial values | Cases with valid evidence may be manually resolved with a reason; unsupported evidence stays blocked |

Question/proposal/uncertain/negated/cancelled statements, quoted or forwarded content without trustworthy context, an unsupported date, a missing year, unsupported precision/effective interval and unresolved recurring occurrence cannot be promoted by entering a resolution reason. Evidence edits are revalidated against the enclosing source statement, so selecting only the date does not hide a cancellation or question.

Delayed `17 → 18` mail cannot silently replace an already accepted `20`. Date equality also does not give a new source automatic approval. Same-source contradictory candidates remain visible; rejecting/correcting the mistaken candidate permits re-comparison of the other.

Human matching remains a source of error: different names can create separate identities, and users can select the wrong meeting. Exact normalized keys prevent exact duplicates; M1 originally relied on exact names. The Phase 4 acceptance above covers reviewed aliases and ranked suggestions. English rule coverage is deliberately bounded and requires broader evaluation before rollout.

## Data, transactions and review history

- `0017_fact_resolution` follows `0016_fact_extraction_runs`. It adds `FactProposal.comparison_json`, `FactResolution` and `FactComparisonRequest`.
- A resolution links the original extraction candidate/revision to a new proposal. It never reparents the original identity or rewrites previous EDIT reviews. One active resolution per candidate is enforced in PostgreSQL.
- Rematching retires the previous association. An inactive child cannot be approved; editing the original invalidates the association. Once approved, that candidate cannot be rematched to reinterpret its history.
- Owner/project checks, request and source locks, row locks, unique constraints and immutable lineage protect the workflow. Double-click/retry receipts bind a request key to its intent.
- Approval recomputes the assessment and checks proposal revision, current head, complete source fingerprint and active lineage. Version/evidence/review/audit changes commit together.
- Versions and their evidence/reviews are paginated. Source removal marks the original unavailable; accepted evidence stays traceable under the agreed policy. The internal fact-layer purge clears comparison/extraction text and deactivates lineage. **This is not the full workspace D3 purge engine or UI.**
- Source candidate cards derive display value, passage, review status and revalidation warning from their active resolution. The original proposal id/revision/history remain intact.
- Existing extraction/confirm routes create general `CONTEXT`, not approved atomic versions. Existing historical KnowledgeItems are not silently migrated into factual truth.

Main code: `fact_resolution_service.py`, `fact_memory_service.py`, `fact_memory_views.py`, `fact_memory.py`, `FactReview.tsx`, `FactWorkspace.tsx`, `FactCandidates.tsx`.

## Development entry points

Requirements: authenticated user, `MODE=DEVELOPMENT`, `FACT_MEMORY_ENABLED=true`, and an explicitly isolated Development PostgreSQL database verified at the current checkout's head, `0018_copilot_artifacts`. Phase 4 originally introduced `0017_fact_resolution`; the subsequent Phase 5 migration is now required by this checkout. Production responds 404 even if the flag is set. Do not simply enable the flag against an old schema.

Schema changes 0014–0018 must be reviewed/applied to the intended isolated Development database. The historical Phase 4 tests covered through 0017; Phase 5 separately tested 0018. Those tests used a dedicated local PostgreSQL cluster and disposable synthetic test schemas, not the application `.env` database URL. These phases have not applied their migrations to Neon. A downgrade removes the corresponding new records; use disposable migration round-trip tests, not a production downgrade.

Authenticated routes under `/api/dev/fact-memory`:

- `GET /counts`, `/memory`, `/identities`: scoped counts and filtered, paginated discovery.
- `GET /proposals/{id}`: comparison, current/proposed evidence, lineage and approval eligibility.
- `POST /proposals/{candidate}/resolve`: explicit identity choice or new canonical key.
- `PATCH /proposals/{id}` and `POST /proposals/{id}/compare`: edit then recompute; clients cannot submit a relationship classification.
- `POST /proposals/{id}/review`: revision/head/fingerprint-bound decision, optional required resolution reason.
- Identity history and version evidence/review routes: paginated read-only history.

UI: `/workspace/knowledge?memory=needs_review`, `memory=current`, `memory=history`; no additional global navigation tab. Dashboard/Reviews add actual fact counts without counting them again as general knowledge reviews. Stale responses preserve unsaved edits and offer reload/recompare.

## Repeatable M1 walkthrough

Use synthetic sources in an isolated development workspace. The HTTP workflow test supplies controlled email timestamps; a manually entered note has unknown authored time and may correctly need manual resolution instead of receiving REVISION.

1. Project: `M1 UAT Demo`; meeting: `UAT review`; occurrence: `release 1`.
2. Email authored/received 1 September 2026: `UAT review is on 17 September 2026.` Extract, resolve the new identity, inspect NEW and approve.
3. New email dated 2 September 2026: `UAT review was rescheduled from 17 September 2026 to 18 September 2026.` Match the same identity, inspect REVISION and both passages, approve.
4. Inspect history: 17 September is Superseded; 18 September is Current. Summary approval remains independent.
5. New email dated 3 September 2026: `UAT review is on 20 September 2026.` Match the identity. Inspect CONFLICT, choose Keep unresolved; 18 September stays Current.
6. Inspect Dashboard/Reviews and reopen the source: status/value/evidence match the independent review. Reloading an older approval page must be refused until compared against the changed state.

Do not change real Gmail/Calendar data for this demonstration. These dates are deliberate fixture dates, not dates to infer from the user's current clock.

## Historical verification record (2026-11-04)

- Full backend suite: **625 passed**, including local PostgreSQL migrations/constraints and concurrency tests; 14 existing library/test-key warnings, no failures.
- Phase 4 PostgreSQL-specific suite: **9 passed** (also included in the full run): 0017 upgrade/downgrade/re-upgrade, scope FKs, immutable/unique lineage, concurrent resolve/rematch/NEW approval, duplicate approval and request-key collisions.
- After the final Source display correction, extraction + HTTP workflow suite: **33 passed**. This overlaps the full suite and contains a subsequently added regression; do not add totals together.
- Full frontend suite: **113 passed**. Two subsequent display/count tests were added; the affected extraction/dashboard suites then passed **20 tests**, and `npm.cmd run build` passed again. These results overlap the full suite.
- Browser tooling returned no connected browser/native host, so no actual screenshot, visual layout acceptance or logged-in browser end-to-end claim is made.
- No live OpenAI, Google write, Neon migration, push, Render or Vercel deploy was performed. Fake-provider/synthetic tests establish behavior, not extraction accuracy, production latency or cost.

## Next phase

The remaining Phase 5 work tracks existing Action, Gmail and Calendar previews against their fact dependencies (P5-08) and extends retrieval across sources (P5-05). Broader model evaluation and production rollout belong to later phases. See the [Phase 5 implementation record](PHASE5_MEMORY_CONSUMERS.md).
