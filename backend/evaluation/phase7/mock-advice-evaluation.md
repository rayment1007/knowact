# Optional comparison advice with the local mock

The holdout contained 50 comparison cases and five separate controls. The production advice endpoint returned a cited suggestion on 45 cases. All 45 suggestions matched the rule for the same stored sources. The other five requests returned HTTP 409 because the candidate identity was unresolved. All five had an expected relationship of UNCLEAR. The API preserved the stored versions, review counts and proposal status on every request. There were zero paid requests.

| Measure on 50 holdout cases | Rule on stored sources | Advice response alone | Advice, then rule if unavailable |
| --- | ---: | ---: | ---: |
| Predictions returned | 50 | 45 | 50 |
| Correct five-class labels | 22 | 17 | 22 |
| Macro F1 | 0.403030 | 0.366209 | 0.403030 |
| Predicted UNCLEAR | 38 | 33 | 38 |
| Decisive predictions | 12 | 12 | 12 |
| False / missed changes | 0 / 19 | 0 / 19 | 0 / 19 |

The last column is a derived policy applied to the recorded pairs. The product displays advice alongside the rule and leaves the decision to the reviewer. Its mock has a narrow exception for equivalent decision wording. It produced no disagreements on this holdout. Five-class macro F1 fell below the 0.80 target. A change here means REVISION or CONFLICT. Of 20 expected changes, the three columns each detected one. The 45 successful responses comprised 35 with two cited passages and ten with one. Local HTTP p95 was 32.5059 ms across 50 requests after one unmeasured warmup.

Development produced 44 cited suggestions, six HTTP 409 responses and zero disagreements. Macro F1 was 0.351718 for the stored-source rule, 0.307295 for standalone advice and 0.351718 for the derived fallback. The two JSON reports contain the confusion matrices, per-class metrics and case-level results.

The harness supplies the authenticated test user and previously accepted value in isolated SQLite. It reconstructs the current note, email, file or calendar row and verifies its text through the production reader. The accepted source passage is a synthetic statement of the supplied value because the corpus contains no historical passage. The reader exposes an authored time for email and leaves it unknown for notes, files and calendar. These timestamp semantics affect the rule's handling of revisions. The separate rule-service benchmark supplies corpus timestamp metadata directly. This route measures the local mock and its guardrails. Live-model performance remains unmeasured.

## Replay

From the KnowAct repository root in PowerShell, run the following commands. Output files go to the temporary directory, preserving the recorded measurements. The evaluator checks the existing code lock and the frozen corpus digests before scoring.

```powershell
$phaseDir = Resolve-Path './backend/evaluation/phase7'
$pythonExe = Resolve-Path './backend/.venv/Scripts/python.exe'
$manifest = Get-Content (Join-Path $phaseDir 'manifest-v1.json') -Raw | ConvertFrom-Json
foreach ($split in 'development', 'holdout') {
    $entry = $manifest.splits.$split
    $corpusFile = Join-Path $phaseDir $entry.file
    $resultFile = Join-Path $env:TEMP "knowact-mock-advice-$split-replay.json"
    & $pythonExe (Join-Path $phaseDir 'run_mock_advice_v1.py') --corpus $corpusFile --expect-sha256 $entry.sha256 --report $resultFile
    if ($LASTEXITCODE -ne 0) { throw "Advice evaluation failed for $split" }
}
```

