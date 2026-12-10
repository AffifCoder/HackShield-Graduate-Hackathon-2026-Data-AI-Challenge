# Evaluation on `data/holdout-v2`

10 claims, deterministic mode (no LLM), cost 0 USD per claim.

| Metric | Value |
| --- | --- |
| Correct outcome (decision + route) | 80.0% (strict, without accepted alternatives: 80.0%) |
| Decision accuracy | 80.0% |
| Routing accuracy | 80.0% |
| Human / fraud review rate | 30.0% |
| Ambiguous cases sent to a human | 3/5 |
| False acceptances | 2 / 6 |
| Fraud (route) precision / recall / F1 | 1.0 / 0.5 / 0.667 |
| Extraction exact match | 30/30 |
| Valid citations | 1.0 (0 unresolved / 64) |
| Required clauses cited | 80.0% |
| Eligible amount correct | 4/4 |
| Latency mean / p95 | 17.3 ms / 43.3 ms |

## Routing (rows: expected, columns: actual)

| expected \ actual | automatic | human_review | fraud_review | none |
| --- | ---: | ---: | ---: | ---: |
| automatic | 5 | 0 | 0 | 0 |
| human_review | 0 | 1 | 0 | 0 |
| fraud_review | 2 | 0 | 2 | 0 |

## Fraud (positive = suspected fraud, predicted = routed to fraud review)

| | predicted fraud | predicted not fraud |
| --- | ---: | ---: |
| suspected fraud | 2 | 2 |
| not suspected | 0 | 6 |

False positives: none. False negatives: CLM-V2-06, CLM-V2-07.

Score distribution: suspects [0, 0, 0.25, 0.35]; others [0, 0, 0, 0, 0, 0.3].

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
| CLM-V2-06 | fraud_zone_contradiction_derriere | undetermined / fraud_review | covered / automatic | 0.00 | **no** |
| CLM-V2-07 | fraud_zone_contradiction_driver_side | undetermined / fraud_review | covered / automatic | 0.00 | **no** |
| CLM-V2-08 | fraud_inflated_amount | undetermined / fraud_review | undetermined / fraud_review | 0.35 | yes |
| CLM-V2-09 | fraud_estimate_before_incident | undetermined / fraud_review | undetermined / fraud_review | 0.25 | yes |
| CLM-V2-10 | outside_policy_period | not_covered / automatic | not_covered / automatic | 0.30 | yes |

## Errors

- **CLM-V2-06** (fraud_zone_contradiction_derriere): expected undetermined / fraud_review, got covered / automatic. Signals: Aucun signal de fraude detecte dans les elements disponibles.. Review reasons: none.
- **CLM-V2-07** (fraud_zone_contradiction_driver_side): expected undetermined / fraud_review, got covered / automatic. Signals: Aucun signal de fraude detecte dans les elements disponibles.. Review reasons: none.
