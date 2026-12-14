# Identity retrieval on the v1 holdout

The production `identity_suggestions` service ranked the expected identity first on **45 of 45** identifiable comparisons. The other five comparisons had insufficient identity evidence. Every one still returned a related name at rank one. For example, the unspecified permit ranked the synthetic “archived permit” first. Under a policy of blindly selecting the first result, this would mean five unsupported assignments. The product returned suggestions for human review and made zero assignments.

| Observed quantity | Count |
| --- | ---: |
| Comparisons queried | 50 |
| Correct first suggestion for a known identity | 45 / 45 |
| Expected identity in returned list for a known identity | 45 / 45 |
| Empty result when identity was unspecified | 0 / 5 |
| Suggestions outside the selected project or fact type | 0 |
| External model requests / USD charged | 0 / 0 |

The single SQLite directory was built from the frozen split's ten reference identities and 42 supported distractors. Each registered name had a wrong-project replica, a wrong-type replica and two related names within scope. Meetings also had an alternate occurrence. Every candidate entered with its authored subject, fact type and occurrence. The selected project was supplied even for ambiguous questions, as the product requires a user to pick one before suggesting names. The directory included identities with no accepted value so the “new value” rows could still test name ranking. Candidate identity, verification flag, comparison label, expected identity and value were excluded from the ranking call. The verification flag and expected identity were used afterward for scoring. The evaluator rejects any non-SELECT statement issued during retrieval.

This benchmark isolates ranking in a small directory given a candidate subject and project. It does not measure automatic project selection or inference from raw text. The corpus has few alternate names and repeats each family across cases. The controlled top-one rate should be interpreted alongside raw subject extraction, the five uncertain inputs and the independent product tests for reviewed aliases.

To reproduce, run the following from `backend` in the project environment. The script verifies the stored hashes before scoring. The output path is an ordinary local file.

```powershell
python evaluation/phase7/run_identity_v1.py --output "$env:TEMP/knowact-phase7-identity.json"
```

The harness and input lock were created before this retrieval run. The same reviewer had already seen the holdout text while auditing labels. No production ranking logic or thresholds were modified for this evaluation.
