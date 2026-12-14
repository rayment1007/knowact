# Phase 5 memory consumers

Local development acceptance completed on 28 November 2026. The project checklist records all nine Phase 5 items as complete.

## Cross-source search

Workspace Search and Copilot share an owner-scoped index for notes, Gmail messages, captured Calendar events, indexed document passages, confirmed general knowledge and structured facts. The search page offers an explicit index refresh and an explicit related-results search. Each refresh processes a bounded batch. Existing keyword results remain available when embeddings are unavailable. A query checks live access, the selected project where supplied, the embedding model and the passage fingerprint before returning current source text. A changed or revoked passage drops out of results before the next index refresh.

Copilot keeps accepted current values, historical versions, pending claims and raw material distinguishable. Fact citations identify the version and supporting evidence. A link to a historical version opens the historical view.

## Derived work and human review

New tracked source proposals, actions, email drafts and Calendar links record the origins and versions used for review. Source proposals can be regenerated from updated evidence. An accepted action keeps its existing title, description and due date until the owner explicitly confirms the reviewed fields. The review token binds that decision to the action and current evidence. A source that is no longer available cannot be reaccepted through that review.

Gmail editing, approval, provider draft creation and sending revalidate the tracked context. Regeneration creates a new local suggestion and preserves the earlier draft. Calendar create and update first return the resolved event for review. Confirmation binds the operation to the target, payload and dependencies. Tracked stale retries are refused before provider writes. Artifacts inferred from raw sources or general knowledge are also checked when confirmed. Pre-migration records with a null manifest have unknown freshness. Historical lineage is never reconstructed by guessing.

## Acceptance on 28 November

| Check | Observed result |
|---|---|
| Browser, signed in as an isolated synthetic owner | An accepted UAT action kept 17 September after the fact moved to 18 September. Explicit review changed the saved task and its all-day Calendar preview to 18 September. Cancelling the preview returned to the task. |
| Browser, Gmail drafts | The stale draft disabled approval, provider draft creation and sending. Regeneration opened a different local draft with approval available. |
| Browser, search | A controlled embedding query returned two original emails, the current 18 September fact and the superseded 17 September fact. The current citation opened Version 2. |
| PostgreSQL 18 and pgvector 0.8.7 | A newly created loopback test database migrated from base to `0021_semantic_sources`, downgraded to `0017_fact_resolution` and upgraded again. Two historical answers survived. The index column had type `vector(1536)`. A transactional workflow performed scoped cosine ranking and rejected a replayed task review. |
| Backend | Full regression run had 969 passes and 37 skips. A separate run exercised all five opt-in PostgreSQL modules with 39 passes. A focused eight-case run covered explicit action review, raw and general Copilot freshness, search and external-operation guards. The suites overlap. |
| Frontend | 150 tests passed; TypeScript and the Vite production build completed. |

The browser used the actual app routes, a disposable SQLite workspace and synthetic data. Embeddings, AI, OAuth and Google transports were controlled test implementations. Live embedding accuracy, provider failures with uncertain outcomes, comprehensive purge and production rollout belong to the later evaluation and release work. Revoked vectors are excluded from reads immediately. Physical cleanup during refresh and comprehensive data erasure are separate lifecycle operations.

## Earlier M1 implementation record

The sections below describe the narrower 5 November delivery and its test results.

## Shared memory contract

`app/core/services/memory_retrieval.py` provides `MemoryRetrieval(db, org_id, owner_id).retrieve(query, project_id, mode, limit)` and manifest staleness validation. Every fact identity, project, version, proposal, supporting evidence and source snapshot is scoped to the authenticated organization and personal workspace owner.

| Context | Meaning | AI use |
|---|---|---|
| Current accepted version | The user's currently accepted atomic value | Preferred for questions about the current value |
| Superseded version | A formerly accepted value with its original version/evidence | Historical questions only; label as superseded |
| Pending/unresolved proposal | An unapproved source claim | Label as unconfirmed; never use as the accepted value |
| Legacy/general knowledge | A saved narrative summary, including older `FACT` labels | Background context; approval of a summary is not atomic-fact verification |
| Raw source | A permitted email, Calendar item, document passage or note | May explain what that source states; not automatically accepted memory |

Relevance filtering and ranking happen before bounded selection. Fact/general/email lexical matching and the existing document semantic retrieval are distinct capabilities. No new universal semantic index or all-source semantic search is claimed.

For AI use, source ownership, dismissal/exclusion, sensitivity and availability are checked. Highly sensitive content is excluded from this default retrieval even if a previous extraction was explicitly acknowledged. An ordinary removed source's retained approved excerpt can remain visible to its owner through human search/history, with `source_available=false`. It is excluded from AI context while the source is unavailable. Purged/redacted evidence never becomes context again merely because it still has a version id.

The content-free manifest stores scope, request parameters, exact version/proposal/evidence/snapshot ids, source fingerprints, value hashes and change-signature metadata. It supports stale checks; it is not a proof that an LLM's sentence is supported by its citation.

The first change signature is conservative across the selected project/workspace. Some unrelated fact edits can also invalidate a suggestion and require a new generation. This favors refusing stale writes, at the cost of extra review/API work; narrower dependency invalidation remains part of P5-08.

## Copilot integration

The M1 path distinguishes current-value, history and source questions. Relevant current accepted facts take priority for current-value answers. A source-only answer identifies the content as an unconfirmed source claim where no accepted fact supports it. A historical answer can reference the original version without calling it current.

Relevant unresolved proposals produce a deterministic review warning, independently of whether the model remembers to write one. The warning does not select a winning value or resolve the proposal. Fact citations carry stable version/proposal, evidence and source-snapshot references and links into the fact detail/history UI.

Copilot artifacts are persisted server-side with their proposed payload, revision and source/fact context manifest. Confirmation uses the stored artifact id/revision instead of trusting a client-supplied title/body. A changed accepted head, source revision or relevant pending state can require a fresh proposal/review. Confirmation does not authorize Gmail sending or a Google Calendar write.

This first freshness manifest tracks structured memory dependencies. It does not yet validate every independent raw/general citation for artifacts without fact dependencies; that remains part of P5-08. Answer logs persist the exact memory mode, warning list and manifest, and owner-scoped answer provenance returns them with citation state/version metadata.

`0018_copilot_artifacts` is additive after `0017_fact_resolution`. No production migration is implied by adding the migration file. Existing local and deployed schemas must be checked before using the new backend. The fact consumer path retains the default-off development gate; production enablement remains a later rollout decision.

**P5-08 remains partial:** this protects new Copilot artifacts that carry the manifest. Existing Source → Action suggestions, independent Gmail drafts and Google Calendar previews/operation payloads do not all have complete accepted-version dependency binding yet. An already accepted task or external event is never silently modified when a fact changes.

## Workspace Search

The existing raw/general search remains available. Additional fact results are explicitly labeled Current, Superseded, Pending or Unresolved and link to the exact version/proposal. Owner-scoped SQL pagination/counts cover the combined results; supporting evidence links do not duplicate a fact result.

Search can find source titles/passages and dates as well as identity/project terms. Ordinary removal retains approved evidence history with an unavailable-original marker. Purged/redacted content is filtered before matching. Human search visibility is not permission to feed a retained, unavailable source back to an AI model.

## Daily and project briefs

The active Dashboard continues its local Today's brief calculation; fact review/current/unresolved counts come from the existing workspace read model. Visiting the Dashboard does not generate an AI brief or sync Google.

The older AI daily/entity brief endpoints now use bounded owner-scoped inputs. Current accepted facts are labeled `CURRENT_FACT` and ordered before legacy `GENERAL_CONTEXT`; the prompt tells the model not to override a current value with a narrative date. Unresolved proposals appear as deterministic warnings rather than accepted knowledge.

Each generated `Brief.content` stores a content-free input manifest/hash and exact fact citation metadata. `GET /api/brief/{id}` returns the original saved output plus a computed `content.context_state`:

- `stale=false`: saved context still matches the checked workspace context.
- `stale=true`: relevant context, source revision or feature availability changed; generate a new brief to refresh it.
- `stale=null`: an older record has no manifest, so its freshness is unknown.

Reading a saved brief makes no AI call and does not overwrite its historical prose. Stale is a freshness indicator, not a content-erasure operation. Permanent purge of those derived copies remains Phase 6 work.

## Scope recorded on 5 November

- P5-01–04/06/07/09: M1 contract, consumer integration and regression validation are the current batch. Check the final verification record before marking individual tasks accepted.
- P5-05: partial. Lexical fact/general/email relevance plus existing document vector retrieval; additional semantic coverage/evaluation remains open.
- P5-08: partial. New stored Copilot artifacts carry fact dependencies; complete existing Action/Gmail/Calendar lineage and stale approval handling remain open.
- Legacy narrative `FACT` labels do not establish that those old summaries were atomic, identity-matched or independently verified.
- No new extraction, autoapproval, sync-triggered fact processing, automatic task update or automatic Google write is introduced by memory retrieval.
- The M1 test set and mocked provider output establish behavior, not real LLM semantic accuracy, production performance or cost.
- Browser end-to-end, live AI extraction/answer quality, complete D3 purge, Neon migration and production deployment require their own recorded checks.

## Verification recorded on 5 November

Final local integration verification:

- Full backend: **623 passed, 37 skipped**, 13 library/test-key warnings. Optional PostgreSQL cases were skipped in this run because its explicit test URL was not set; this is a different environment from Phase 4's PG-enabled full run.
- Separately, the artifact suite against an explicitly isolated local PostgreSQL test cluster: **10 passed** (8 service cases plus the 2 real-PG migration/concurrency cases). The updated 0018 round-trip preserved existing answers, added/defaulted/dropped/re-added memory context, enforced scope/state constraints and created one action/audit under duplicate concurrent confirmation. The cluster was stopped afterward. These totals overlap the full suite.
- After the last provenance/display changes, the combined Copilot fact HTTP, Brief fact, memory retrieval and artifact service tests: **27 passed**. This overlaps the full suite.
- Frontend full suite: **119 passed** in 19 files. Five additional Copilot memory tests were then added; these plus the existing display suite passed **9 tests**. Do not add the overlapping totals together.
- Final `npm.cmd run build`, Python compilation, diff whitespace checks and the single Alembic head `0018_copilot_artifacts` passed.
- Tested current vs original UAT dates, unconfirmed source-only answers, email received timestamps, old relevant mail beyond the previous latest-five sample, selected-project isolation, deterministic unresolved warnings/provenance, source privacy/removal, forged confirm payloads, stale accepted-head refusal and exact artifact retries.
- No logged-in browser/visual end-to-end verification, live AI quality/latency/cost evaluation, Neon migration, push, Render/Vercel deployment or Google write was performed.

Brief-specific verification completed before final integration: **40 passed** across fact-memory brief integration, legacy brief service/routes and LLM provider tests. Shared retrieval may continue to change; final integration must cover the combined code.

No live AI, Google write or production database was used by those brief tests.
