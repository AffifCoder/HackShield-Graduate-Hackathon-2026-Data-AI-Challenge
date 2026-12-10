# Evaluation on `data/holdout-v2`

10 claims, deterministic mode (no LLM), cost 0 USD per claim.

| Metric | Value |
| --- | --- |
| Correct outcome (decision + route) | 100.0% (strict, without accepted alternatives: 100.0%) |
| Decision accuracy | 100.0% |
| Routing accuracy | 100.0% |
| Human / fraud review rate | 50.0% |
| Ambiguous cases sent to a human | 5/5 |
| False acceptances | 0 / 6 |
| Fraud (route) precision / recall / F1 | 1.0 / 1.0 / 1.0 |
| Extraction exact match | 30/30 |
| Valid citations | 1.0 (0 unresolved / 76) |
| Required clauses cited | 100.0% |
| Eligible amount correct | 4/4 |
| Latency mean / p95 | 5.7 ms / 25.8 ms |

## Routing (rows: expected, columns: actual)

| expected \ actual | automatic | human_review | fraud_review | none |
| --- | ---: | ---: | ---: | ---: |
| automatic | 5 | 0 | 0 | 0 |
| human_review | 0 | 1 | 0 | 0 |
| fraud_review | 0 | 0 | 4 | 0 |

## Fraud (positive = suspected fraud, predicted = routed to fraud review)

| | predicted fraud | predicted not fraud |
| --- | ---: | ---: |
| suspected fraud | 4 | 0 |
| not suspected | 0 | 6 |

False positives: none. False negatives: none.

Score distribution: suspects [0.25, 0.35, 0.35, 0.35]; others [0, 0, 0, 0, 0, 0.3].

## Failures per agent (claims with a degraded or failed output)

- form: 0/10
- document: 0/10
- image: 0/10
- policy: 0/10

## Per claim

| Claim | Scenario | Expected | Actual | Fraud score | OK |
| --- | --- | --- | --- | ---: | :---: |
| CLM-V2-01 | covered_accident_type | covered / automatic | covered / automatic | 0.00 | yes |
| CLM-V2-02 | covered_english_description | covered / automatic | covered / automatic | 0.00 | yes |
| CLM-V2-03 | covered_passenger_side_probe | covered / automatic | covered / automatic | 0.00 | yes |
| CLM-V2-04 | covered_rear_wing_probe | covered / automatic | covered / automatic | 0.00 | yes |
| CLM-V2-05 | blank_description | undetermined / human_review | undetermined / human_review | 0.00 | yes |
| CLM-V2-06 | fraud_zone_contradiction_derriere | undetermined / fraud_review | undetermined / fraud_review | 0.35 | yes |
| CLM-V2-07 | fraud_zone_contradiction_driver_side | undetermined / fraud_review | undetermined / fraud_review | 0.35 | yes |
| CLM-V2-08 | fraud_inflated_amount | undetermined / fraud_review | undetermined / fraud_review | 0.35 | yes |
| CLM-V2-09 | fraud_estimate_before_incident | undetermined / fraud_review | undetermined / fraud_review | 0.25 | yes |
| CLM-V2-10 | outside_policy_period | not_covered / automatic | not_covered / automatic | 0.30 | yes |
