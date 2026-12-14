# Appendix — KnowAct implementation and evaluation evidence

**12 December 2026 · Companion to KnowAct FYP Report v4**

KnowAct lets an individual knowledge worker review a proposed change against its source, decide which value to accept, and reuse that value in later work. Local tests traced this path from a source edition to a reviewed fact and a proposed action. A separate test account supplied the Gmail evidence. [Report requirement map](PHASE8_LOCAL_RELEASE_CHECK.md#report-v4-requirements-and-evidence)

## From source to reviewed action

| Report requirements | Observation | Evidence |
| --- | --- | --- |
| FR-10–15, typed facts and human review | In a browser test, the reviewer linked a second passage supporting “Blocked” to version 1. A later “Completed” claim displayed both earlier passages and the proposed passage. Replacing the accepted value required a reason. | [Conflict review](PHASE4_M1_CONFLICT_REVIEW.md#verified-in-the-local-checkout) |
| FR-06–09 and FR-16–18, retrieval and follow-up | A controlled search returned both versions of a UAT date. The current citation opened version 2. An existing task retained the earlier date until explicit review updated the task and its Calendar preview. | [Retrieval and action checks](PHASE5_MEMORY_CONSUMERS.md#acceptance-on-28-november) |
| FR-19–22, Gmail and Calendar | In Chrome, the reviewer approved the content and then created an unsent draft in a real Gmail test account. The reviewer reopened it after reload and checked its recipient and both dates. Calendar preview and write recovery were exercised locally with simulated providers. | [Gmail pilot](../../backend/evaluation/phase7/workflow-trial.md#live-gmail-and-meeting-follow-up-on-3-december-2026) · [Calendar checks](PHASE6_WORKFLOW_ACCEPTANCE.md) |

The implementation drawings cover the 40-table schema at migration 0025, class responsibilities, the fact review activity, and sequences for a fact revision, a Gmail draft and a Calendar event. [Implementation diagrams](KNOWACT_SYSTEM_DIAGRAMS.html)

## Classification and extraction

On 50 previously inspected relation cases, all three methods received the same candidate identities and source evidence. The registered macro F1 target was 0.80. [Comparison protocol and results](../../backend/evaluation/phase7/hosted-evaluation-v1.md#relation-classification)

| Method | Correct classifications | Macro F1 |
| --- | ---: | ---: |
| Rules | 33/50 | 0.6895 |
| Rules with model advice | 33/50 | 0.6921 |
| Model advice alone | 30/50 | 0.6000 |

All three methods fell below the target. In a separate run starting from raw sources, 20 of 40 emitted claims matched the reference identity, value and supporting passage. These matches covered 20 of 50 expected claims. The service persisted zero reviewable atomic proposals on either split. Quality on unseen source families remains unmeasured. [Extraction output and service outcomes](../../backend/evaluation/phase7/hosted-evaluation-v1.md#raw-source-extraction)

## Human workflow trial

One participant reported times for six attempts. Five reached the requested result on the original attempt. Each cell gives the participant’s estimated time. [Trial conditions and evidence](../../backend/evaluation/phase7/workflow-trial.md#trial-log)

| Task | Native Google workflow | KnowAct workflow |
| --- | --- | --- |
| Find a proof deadline | About 13 s. Opened both files to check. | 4–5 s. The preview showed the correct date before timing. |
| Identify the old and revised UAT dates | 13–14 s. The first inbox message gave both dates. | 22.6 s. Both relevant records were visible on entry. |
| Save a weekly follow-up draft | About 48 s. The participant verified an existing draft and corrected its recipient. | About 120 s. The unsent draft reached Gmail with the correct recipient and two dates from another project. |

On 12 December the participant reported spending about 41 s correcting the Willow draft in Gmail. After refreshing and reopening it, the participant confirmed arrival on 11 October 2027, sign-off on 16 October 2027 and the intended recipient. The correction was timed separately. The early preview, different starting drafts and incomplete action counts limit the comparison to descriptive observations. [Participant correction record](../../backend/evaluation/phase7/workflow-trial.md#trial-log)

## Release evidence

In the 12 December local rerun, the backend suite passed 1,035 tests with 39 skipped. A separate, overlapping PostgreSQL run passed 41 tests. The frontend passed 152 tests and typechecking, and its production build completed. A disposable PostgreSQL restore preserved the synthetic legacy records. The recorded migration round trip to revision 0025 passed the schema check. The Neon recovery rehearsal verified upgrade to 0025 on an isolated copy of the release target. The FYP demonstration uses temporary hosted file storage. Post-deployment browser acceptance remains pending. [Local checks and release conditions](PHASE8_LOCAL_RELEASE_CHECK.md#local-rerun-on-12-december-2026)
