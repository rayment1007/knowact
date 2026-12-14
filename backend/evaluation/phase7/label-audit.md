# Independent label review, v1 holdout

On 2026-12-01 a separate AI reviewer read all 55 rows with the gold relationship, case ID, case kind, review decision, resulting state and label rationale hidden. The view retained source text, kind, title, candidate and accepted values, project and identity scope, verification flag and source times. The reviewer had seen the schema and some development examples. No holdout system predictions or scores were consulted. This was a second reading by an AI from the same model family. No human participant or inter-rater reliability estimate is reported.

## Relationship labels

The review assigned the following sequence in each of the ten five-case families, in file order: NEW, SAME, REVISION, CONFLICT, UNCLEAR. All 50 preliminary judgments matched the stored relationship after unmasking. The family names are Bench inspection, Night shift briefing, Ferry permit, Audio mix, Stair survey, Booklet layout, Proofing medium, Locker finish, Rig inspection and Catalogue proof. The repeated ordering makes the exercise predictable. Neither its match count nor the comparator score estimates accuracy on naturally occurring cases.

Three decisions illustrate where additional context changes the interpretation:

- In Night shift briefing case 4, the Calendar booking supplies a different date without an explicit move, source update time or event identifier in the text. Given the supplied verified identity, CONFLICT is reasonable. An actual recurring briefing would require checking the occurrence before calling the two bookings incompatible.
- In Stair survey case 4, a newer message says work has been completed after a blocked status. This can be a normal progression in practice. The rubric treats the assertion as CONFLICT because it does not connect the new status to the accepted value. It calls for a review of the transition.
- In Booklet layout case 5, the archived completion statement predates the accepted update and names a different predecessor. UNCLEAR preserves the current head. The sentence can still describe an earlier state.

## Controls

The bird observation and private lunch establish no in-scope project fact. The Crane date is impossible, and the Finish review date has two valid locale interpretations. The reviewer found all four source-level outcomes defensible. The Radio test message asserts a valid status. Its failure label can only be verified by observing a provider timeout and checking the stored state. The post-unmasking fixture specifies that condition and a retained BLOCKED head. Keep this case in failure-recovery testing and outside ordinary extraction accuracy.

The rows supply a verified identity for most comparisons. Agreement conditional on that input does not establish identity retrieval from raw text. The review checked relationship interpretation and control meaning only. Human review decisions are scripted actions. Holdout SHA-256 during review was `041da4461294336e0710fc961948a5fc6ae4253d389de1f2bbbc4425d52aa3be`.
