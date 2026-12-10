# Evaluation on `data/audio-demo`

4 claims, deterministic mode (no LLM), cost 0 USD per claim.

| Metric | Value |
| --- | --- |
| Correct outcome (decision + route) | 100.0% (strict, without accepted alternatives: 100.0%) |
| Decision accuracy | 100.0% |
| Routing accuracy | 100.0% |
| Human / fraud review rate | 50.0% |
| Ambiguous cases sent to a human | 2/2 |
| False acceptances | 0 / 2 |
| Fraud (route) precision / recall / F1 | 1.0 / 1.0 / 1.0 |
| Extraction exact match | 12/12 |
| Valid citations | 1.0 (0 unresolved / 36) |
| Required clauses cited | 100.0% |
| Eligible amount correct | 2/2 |
| Latency mean / p95 | 28.7 ms / 61.9 ms |

## Routing (rows: expected, columns: actual)

| expected \ actual | automatic | human_review | fraud_review | none |
| --- | ---: | ---: | ---: | ---: |
| automatic | 2 | 0 | 0 | 0 |
| human_review | 0 | 0 | 0 | 0 |
| fraud_review | 0 | 0 | 2 | 0 |

## Fraud (positive = suspected fraud, predicted = routed to fraud review)

| | predicted fraud | predicted not fraud |
| --- | ---: | ---: |
| suspected fraud | 2 | 0 |
| not suspected | 0 | 2 |

False positives: none. False negatives: none.

Score distribution: suspects [0.3, 0.3]; others [0, 0].

## Failures per agent (claims with a degraded or failed output)

- form: 0/4
- document: 0/4
- image: 0/4
- policy: 0/4

## Per claim

| Claim | Scenario | Expected | Actual | Fraud score | OK |
| --- | --- | --- | --- | ---: | :---: |
| CLM-AUD-01 | call_consistent | covered / automatic | covered / automatic | 0.00 | yes |
| CLM-AUD-02 | call_zone_contradiction | undetermined / fraud_review | undetermined / fraud_review | 0.30 | yes |
| CLM-AUD-03 | call_date_contradiction | undetermined / fraud_review | undetermined / fraud_review | 0.30 | yes |
| CLM-AUD-04 | raw_recording_not_transcribed | covered / automatic | covered / automatic | 0.00 | yes |
