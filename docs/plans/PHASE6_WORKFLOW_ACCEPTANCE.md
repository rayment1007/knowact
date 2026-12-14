# Phase 6 workflow acceptance

## Local acceptance

| Task | Verification |
| --- | --- |
| P6-01 | Editing a manual note saves its title and text as a new edition. An unchanged save creates no edition. The server compares the editor’s starting revision under lock. Fact evidence and approved work link to the reviewed edition. Edits invalidate pending reviews even if a subsequent edit restores the original wording. |
| P6-02 | Sign-in and connection tests cover connect, disconnect, range selection, the last successful sync and failures. The status menu retries an individual account. Navigating between workspace pages preserves the saved range and does not call the provider again. |
| P6-03 | Local tests cover PDF, DOCX and TXT upload, inspection, processing, deletion, processing retry and a failed binary deletion followed by retry. The focused rerun passed 29 tests. P6-03 is accepted for the FYP prototype. Long-term hosted retention of the original files is deferred. |
| P6-04 | A Gmail suggestion needs a human decision before it becomes an action. Repeating approval cannot create another action. An accepted action can be edited, completed or removed, and its detail links to the source and any fact versions used. Changed or unavailable evidence calls for a new review. |
| P6-05 | Gmail approval binds the recipients, subject and body. A local edit or mismatched provider draft invalidates the prior approval. Creating a provider draft and sending it are separate user actions. |
| P6-06 | Calendar preview identifies the calendar and event, prior and proposed values, dates or datetimes, and timezone. Update and delete use the reviewed Google ETag. A remote change requires a fresh preview. |
| P6-07/08 | The external operations journal commits the actor, reviewed payload, approval time and request key before dispatch. A confirmed result carries the provider reference. A timeout or local commit failure triggers read-only reconciliation. The integration tests cover ambiguous outcomes, retries, duplicate submissions, revoked access and concurrent provider changes. |
| P6-09 | Activity connects the source edition, proposal, review, accepted fact or action and external result. Operation details are owner-scoped. Once linked content is purged, the remaining receipt exposes its status without the reviewed text. |
| P6-10 | Ordinary removal and permanent erasure have separate controls. Erasure follows saved lineage across note editions, facts and evidence, search vectors, AI outputs, operation payloads and files. A storage failure retains a retry receipt. Reimport checks the provider origin across local IDs. Records lacking attributable lineage cannot be reliably matched to a single source. |

## Runtime evidence

- A real PostgreSQL 18 instance with pgvector 0.8.7 upgraded from an empty database through `0024_source_removals`, downgraded to `0017_fact_resolution` and upgraded again. The migration check preserved two historical answer rows.
- Two concurrent edits submitted revision 1 of the same note to separate HTTP requests. PostgreSQL committed one edit, returned HTTP 409 to the other request, and retained exactly two editions.
- An authenticated browser edited the title and changed the handover day from Friday to Monday. Opening revision 1 showed the original title and Friday text. Refreshing the link and signing in again both returned to the original edition. Opening the current note showed Monday.
- The browser also edited and approved a synthetic Gmail draft, created the provider draft, then completed the separate send confirmation. For a synthetic all-day Calendar event it previewed and confirmed creation, compared old and new titles, and reviewed deletion. Activity showed the successful result, reviewer, request ID, provider reference and the reviewed event title.
- The full backend run against the project checkout passed 1,005 tests and skipped 39 opt-in cases. A separate run of all six PostgreSQL test modules passed 41 tests, including simultaneous Gmail and Calendar confirmations that produced one simulated provider write each. The frontend run passed all 152 tests, and the TypeScript and Vite production build succeeded.
- Google authorization, Gmail, Calendar and model-dependent regression scenarios ran with synthetic accounts and test providers. The external writes in these tests affect only the test providers.

## Hosted file storage for the FYP demonstration

The FYP report requires upload, inspection and removal of text-based PDF, DOCX and TXT in FR-04. Its architecture also describes durable storage for upload originals. The FYP demonstration uses Render Free and the local storage path `./var/storage`. Uploaded originals on that filesystem are lost when Render spins down, restarts or redeploys. PostgreSQL document metadata and passages from already indexed files reside in Neon. An upload interrupted before indexing may need to be uploaded again from the original. [Render Free services](https://render.com/docs/free#local-files-lost-on-redeploy)

For the hosted demonstration, keep the synthetic sample files available locally. Upload, process and open the indexed passage during the same active session. In P8-04, verify those actions, the passage used by selected-source extraction, and removal of the synthetic sample. Durable file retention remains a gap against the report's architecture. Before claiming that capability, configure persistent storage and verify the same sample's byte checksum after a hosted restart.
