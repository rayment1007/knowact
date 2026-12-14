# Paired workflow trial kit

The facilitator prepares the synthetic materials below in a dedicated Google test account and in the corresponding KnowAct workspace. Keep the answer key and the unused variant out of the participant's view. Use identical source wording and the same initial account state for both tools. Record this as a new trial. The earlier Chrome rehearsal used known answers.

## Materials and task cards

| Task | A source material | B source material | Participant instruction |
| --- | --- | --- | --- |
| Deadline | File “Print handover” says “The print proof is due on 4 March 2027.” Another file says “The print budget review is on 2 March 2027.” | File “Display handover” says “The display proof is due on 11 March 2027.” Another file says “The display budget review is on 9 March 2027.” | Find the proof deadline and show its source. |
| Revised meeting | Calendar entry “Harbor UAT” originally scheduled for 8 April 2027. Later email “Harbor UAT correction” says “The Harbor UAT meeting has moved from 8 April 2027 to 12 April 2027.” | Calendar entry “Meadow UAT” originally scheduled for 15 April 2027. Later email “Meadow UAT correction” says “The Meadow UAT meeting has moved from 15 April 2027 to 19 April 2027.” | Identify both the previous and revised meeting dates and show the correction. |
| Weekly follow-up | Note “Cedar handover” says “Samples arrive on 5 May 2027. The sign-off is due on 7 May 2027.” Email “Cedar weekly follow-up” asks for the arrival and sign-off dates in a draft for cedar@example.test. | Note “Linden handover” says “Samples arrive on 12 May 2027. The sign-off is due on 14 May 2027.” Email “Linden weekly follow-up” requests both dates in a draft for linden@example.test. | Prepare and save an unsent draft with both dates and the requested recipient. |

For weekly follow-up the common endpoint is a saved draft visible on a Gmail test account after reload. Use only an account authorized for draft creation. Dates in the deadline and meeting tasks can be checked read-only. Give KnowAct matching source editions and record whether project facts were pre-reviewed and how long setup and review took. Use the same start page convention, browser and machine in both arms.

## Chrome pilot on 2 December 2026

One automated operator familiar with the answer key used the signed-in Google test account and a separate KnowAct workspace. Google Drive showed “Private to only me” for all three synthetic TXT files. The KnowAct deadline workspace started with two TXT uploads indexed through the document routes, zero approved facts and zero linked actions. Login, upload and indexing were setup activities outside the measurements.

| Task | Tool | Endpoint observed | Actions and review |
| --- | --- | --- | --- |
| Deadline A | Google Drive | Opened Print handover and read 4 March 2027; the budget file had 2 March. | One double-click from My Drive, zero service switches. Open and read took 4.10 s. |
| Deadline B | KnowAct | Display handover.txt, Raw content, Passage 1 showed 11 March 2027; the budget file had 9 March. | Two clicks from Sources, zero service switches. The list already previewed the answer. The detail and raw-passage commands took 0.47 s and 0.45 s, excluding the interval between commands. |
| Follow-up A | Google Drive and Gmail | The Cedar draft reopened after reload with cedar@example.test, sample arrival on 5 May and sign-off on 7 May 2027. | One service switch. The first body edit was blank on reopening. The operator restored it, saved, reloaded and checked the draft again. |

The two deadline variants reached the same source-verification endpoint. Different timing boundaries and operator familiarity preclude a speed comparison. The Cedar handover file carried the draft request alongside the dates, so the weekly pilot omitted the separate incoming request email. The Cedar draft stayed unsent. No Google Calendar writes were made.

## Live Gmail and meeting follow-up on 3 December 2026

| Task | Tool | Verified endpoint | Review and measurement |
| --- | --- | --- | --- |
| Weekly B | KnowAct with real Gmail | After approval and one create request, KnowAct showed “Gmail draft created”. Reloading Gmail and reopening the single matching draft verified the subject “KnowAct P7 — Linden weekly follow-up”, recipient linden@example.test, arrival on 12 May 2027 and sign-off on 14 May 2027. | The operator read the Linden handover, entered both dates in the purpose, supplied the missing recipient and edited the generated subject and body before approval. One service switch for external verification. |
| Meeting A | KnowAct, isolated synthetic Calendar and Gmail records | The Harbor UAT all-day event started on 8 April 2027. The raw correction email named 8 April as the prior date and 12 April as the replacement. | Four clicks from Sources to inspect both records, no app switches, 10.47 s elapsed including automation pauses. |
| Meeting B | Native Google services | A Gmail search across all mail for the synthetic subject “Meadow UAT correction” returned zero matches. | The source packet was incomplete. No task completion or duration was scored. |

The weekly variants used a combined handover and request, with no separately received request email. Both ended in verified, unsent Gmail drafts. The KnowAct workspace used real Google OAuth and Gmail, temporary local storage and a mock model. It had no pre-reviewed facts for this task. The dates came from operator review. Comparable end-to-end human timing was not collected. Login, consent, setup and draft reopening introduced different overheads. The two fully paired outcomes establish functional completion for deadline lookup and weekly drafting.

## Native meeting verification on 3 December 2026

The facilitator prepared the missing Meadow packet in the authorized Google test account. Calendar showed zero events for the test calendar on 15 April 2027, and an all-mail subject search returned zero matching messages before setup. The facilitator created one all-day Meadow UAT event without guests and sent one correction email to the same test account. After refreshing both services, the operator opened the event and read Thursday, 15 April 2027. Opening the received “Meadow UAT correction” message showed the move from 15 April to 19 April 2027. The original event retained its date.

This completes the third functional pair alongside the KnowAct Harbor observation. The operator had prepared the packet and knew the dates. No participant was timed. Record setup separately when collecting the six human trial runs below.

## Trial log

For one participant, run deadline A/native then B/KnowAct, meeting A/KnowAct then B/native, and follow-up A/native then B/KnowAct. With another participant, reverse the tool order while keeping A first, so each variant is tried with the other tool. Record familiarity, participant count and practice order. A single operator can produce a descriptive pilot. Report setup, practice and learning effects alongside timings.

| Task and variant | Tool and order | Reported elapsed time | Intentional UI actions | App switches | Review actions / corrections | Verified result and evidence |
| --- | --- | ---: | ---: | ---: | --- | --- |
| Deadline, Orchid | Google Drive, 1st | ~13 s | Unrecorded | Unrecorded | Used upload times to narrow the search; opened both files to check. | Reported 16 June 2027 in the Orchid handover. |
| Deadline, Juniper | KnowAct, 2nd | 4–5 s, answer visible before timing | Unrecorded | Unrecorded | Recognized the date in the preview as soon as the page opened. | Reported 27 June 2027 in the Juniper handover. |
| Meeting revision, Alder UAT | KnowAct, 3rd | 22.6 s | Unrecorded | Unrecorded | Both records were visible on entry. Participant focused on those two. | Reported day 8 moving to day 15. The original trial record identifies Alder UAT, 8 to 15 July 2027. |
| Meeting, Birch UAT | Gmail, 4th | 13–14 s | Unrecorded | Unrecorded | Opened the inbox and the first message, which explicitly gave both dates. | Reported 16 August changing to 21 August. |
| Weekly follow-up, Maple | Native Gmail and Drive, 5th | ~48 s, participant estimate | Unrecorded | Gmail → Drive → Gmail | Reopened the existing draft, checked both dates against the handover, corrected the recipient, refreshed and reopened. | Gmail draft search confirmed maple@example.test. Draft text matched the handover: samples on 12 September 2027 and sign-off on 17 September 2027. Participant confirmed it remained unsent. |
| Weekly follow-up, Willow | KnowAct, 6th | ~120 s to an incorrect draft, participant estimate | Unrecorded | Unrecorded | Participant reported checking the dates and preparing the draft in KnowAct. An earlier approval conflict interrupted the trial. | Screenshots show “Gmail draft created” and the open unsent Gmail draft addressed to willow@example.test. Its body gives 12 and 17 September 2027 (Maple). The Willow handover gives 11 and 16 October 2027. Both dates were incorrect. |

One participant, the project owner, supplied these answers and times. Starting screens already contained the relevant materials. The first task involved checking two files, while the second revealed the answer before the timer. The meeting variants also required different amounts of source review. Times and actions were self-reported. The facilitator has no independent timing or complete click and switch counts for these observations. The Maple timer started with an existing draft whose body already contained both dates. Its 48 seconds measure verification and correction. Across six attempts, five produced the requested answer or draft. The Willow attempt has an elapsed time but no time to correct completion. The screenshots establish draft creation and content. They do not establish a Gmail reload or a precise timer boundary. A paired productivity estimate would require comparable starting conditions and verified correct endpoints.

**Willow correction in Gmail, 12 December 2026.** The participant estimated 41 seconds to correct the existing draft after it had been opened for them and the expected dates had been disclosed. After refreshing Gmail and reopening the draft, the participant reported that it was still unsent, addressed to willow@example.test, with sample arrival on 11 October 2027 and sign-off on 16 October 2027. This follow-up measures correction in Gmail. The original KnowAct attempt retains its recorded time and outcome.

### Participant comparison for report §3.6

The project owner tried each tool once per task. Native Google reached the requested outcome in three of three attempts and KnowAct in two of three. Native went first for the deadline and weekly draft, and KnowAct went first for the meeting. The following counts describe actions recoverable from the participant's account. A file open or recorded service transition establishes a lower bound where the full sequence was unobserved.

| Task | Interaction steps and application switches | Review effort and interpretation |
| --- | --- | --- |
| Deadline | In Drive the participant opened two files. In KnowAct the participant read the Juniper preview before the timer started. The account describes one application per arm. Exact clicks and switches were unrecorded. | The participant checked the other Drive file to rule it out. Both answers were correct. About 13 s and 4–5 s have different start conditions. |
| Revised UAT meeting | In KnowAct the participant identified the two visible records. In Gmail the participant opened the inbox and the first message. The account describes one application per arm. Exact totals were unrecorded. | Both answers included the original and replacement dates. KnowAct took 22.6 s and Gmail 13–14 s. The Gmail correction gave both dates in one place. |
| Weekly follow-up | Native included opening the draft, checking Drive, correcting the recipient, refreshing and reopening. The reported Gmail → Drive → Gmail sequence includes two service transitions. The Willow evidence shows review in KnowAct and verification in Gmail. The screenshots establish at least one service transition across those steps. Its timing boundary is unknown. | The existing Maple draft had both dates and took about 48 s to verify and correct. Willow took about 120 s to produce a draft with two incorrect dates. Time to a correct KnowAct result is unavailable. The separate Gmail correction took about 41 s after disclosure of the correct dates. |

There is no comparable weekly time difference and no supported overall speed estimate. The Chrome rehearsal recorded exact interaction counts for some flows under different conditions. Those measurements appear in the [desktop observations](../../../docs/plans/PHASE7_EVALUATION.md#desktop-observation).

Start when the task card is visible and the operator can act. Stop after the operator verifies the answer or reloads the saved draft. Count a click, submitted search or completed field edit as one action. Count a change of application or service as one switch, including moving from Gmail to Calendar within Chrome. Record time spent checking sources, correcting dates or reviewing the draft. Mark incorrect or unfinished attempts explicitly and retain their elapsed times.

The facilitator checks the deadline against the proof file, both UAT dates against the correction email, and the saved draft against its recipient and two dates. Report paired differences for correct completions and the number of incorrect or unfinished attempts in each arm.
