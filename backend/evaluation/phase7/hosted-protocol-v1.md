# Phase 7 hosted-model amendment, 9 December 2026

The project owner authorized the existing KnowAct API key for the P7-05 evaluation with a combined ceiling of USD 1.00. This amendment precedes the first hosted result. The 1 December protocol and its USD 0 historical runs remain part of the record.

## Materials and scoring

Use only the two synthetic v1 corpus files identified by `manifest-v1.json`. Each split has 50 relation cases, two no-fact controls, two invalid controls and one simulated failure. The December 2 investigation inspected the former holdout. It measures regression on known families. Freeze the comparison prompt and its evidence contract before measuring either split. Do not tune model settings or labels between splits. If a provider or harness issue blocks evaluation, describe any repair and which cases it affected.

Compare the production rule, model advice with rule context and fallback, and standalone model advice. Supply the same source, candidate, candidate identity, available accepted value and authored times for each eligible relation. The hybrid also receives the rule result, reason codes and evidence-support flag. Both advice paths require a verified identity and use the production advice validator. Standalone advice abstains on a blocked or invalid result. The hybrid retains the rule result. Score all 50 frozen relations per complete split, including abstentions. Synthetic reference heads contain authored values and timestamps with a historical-evidence placeholder. This controlled comparison uses a common evaluation prompt. It does not measure the complete product UI or the ability to find an identity from scratch.

Measure extraction separately by passing raw synthetic sources through the production extraction service in an isolated database. Record model outputs, generated proposals, published proposals, automated evidence-support scores and emissions on controls. The injected provider-failure fixture is excluded from hosted extraction. Record the denominator and completeness for any partial run.

## Provider and spending

Use the configured GPT-4o mini on the official OpenAI API, record the returned model snapshot, and use standard text pricing. The published input and output rates per million tokens are USD 0.15 and USD 0.60. Cached input costs USD 0.075 per million tokens. Charging uncached input throughout gives a conservative price estimate. [OpenAI model and pricing](https://developers.openai.com/api/docs/models/gpt-4o-mini)

Before each request, reserve its maximum cost in one persistent evaluation ledger shared by both splits, pilots and interruptions. Release the unused reservation only when the charge can be bounded from the result. Keep uncertain charges in the budget. Stop before sending a request that would exceed the ceiling. Disable automatic network retries. Preserve successful responses to resume without repurchasing them. Do not load user documents, mail or calendar records or modify the application's model configuration.

Report per-arm coverage, five-class macro F1, confusion, missed and false changes, observed latency, token usage, estimated cost, failures and fallback. Measure extraction and controls separately, using the original quality thresholds. A complete evaluation may miss a quality threshold. Any separate observed-time target for the warmed rule applies to the rule path only.
