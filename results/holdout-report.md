# Evaluation on `data/holdout-dataset`

25 claims, deterministic mode (no LLM), cost 0 USD per claim.

| Metric | Value |
| --- | --- |
| Correct outcome (decision + route) | 76.0% (strict, without accepted alternatives: 72.0%) |
| Decision accuracy | 92.0% |
| Routing accuracy | 76.0% |
| Human / fraud review rate | 36.0% |
| Ambiguous cases sent to a human | 9/12 |
| False acceptances | 2 / 17 |
| Fraud (route) precision / recall / F1 | 1.0 / 0.167 / 0.286 |
| Extraction exact match | 66/66 |
| Valid citations | 1.0 (0 unresolved / 140) |
| Required clauses cited | 84.0% |
| Eligible amount correct | 8/8 |
| Latency mean / p95 | 13.5 ms / 26.2 ms |

## Routing (rows: expected, columns: actual)

| expected \ actual | automatic | human_review | fraud_review | none |
| --- | ---: | ---: | ---: | ---: |
| automatic | 13 | 0 | 0 | 0 |
| human_review | 2 | 4 | 0 | 0 |
| fraud_review | 1 | 4 | 1 | 0 |

## Fraud (positive = suspected fraud, predicted = routed to fraud review)

| | predicted fraud | predicted not fraud |
| --- | ---: | ---: |
| suspected fraud | 1 | 5 |
| not suspected | 0 | 19 |

False positives: none. False negatives: CLM-HO-20, CLM-HO-21, CLM-HO-22, CLM-HO-24, CLM-HO-25.

Score distribution: suspects [0, 0.25, 0.25, 0.5, 0.5, 0.75]; others [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0.15, 0.15, 0.2, 0.3, 0.3].

## Failures per agent (claims with a degraded or failed output)

- form: 1/25
- document: 1/25
- image: 0/25
- policy: 0/25

## Per claim

| Claim | Scenario | Expected | Actual | Fraud score | OK |
| --- | --- | --- | --- | ---: | :---: |
| CLM-HO-01 | covered_normal | covered / automatic | covered / automatic | 0.00 | yes |
| CLM-HO-02 | covered_normal | covered / automatic | covered / automatic | 0.00 | yes |
| CLM-HO-03 | covered_zero_deductible | covered / automatic | covered / automatic | 0.00 | yes |
| CLM-HO-04 | covered_high_amount_probe | covered / automatic | covered / automatic | 0.15 | yes |
| CLM-HO-05 | covered_small_gap_probe | covered / automatic | covered / automatic | 0.00 | yes |
| CLM-HO-06 | covered_late_estimate_probe | covered / automatic | covered / automatic | 0.00 | yes |
| CLM-HO-07 | covered_deductible_exceeds_amount | covered / automatic | covered / automatic | 0.00 | yes |
| CLM-HO-08 | covered_recent_policy_probe | covered / automatic | covered / automatic | 0.00 | yes |
| CLM-HO-09 | excluded_mechanical | not_covered / automatic | not_covered / automatic | 0.00 | yes |
| CLM-HO-10 | excluded_mechanical | not_covered / automatic | not_covered / automatic | 0.00 | yes |
| CLM-HO-11 | outside_policy_period | not_covered / automatic | not_covered / automatic | 0.30 | yes |
| CLM-HO-12 | outside_policy_period | not_covered / automatic | not_covered / automatic | 0.30 | yes |
| CLM-HO-13 | no_collision_coverage | not_covered / automatic | not_covered / automatic | 0.00 | yes |
| CLM-HO-14 | missing_estimate | undetermined / human_review | undetermined / human_review | 0.00 | yes |
| CLM-HO-15 | estimate_file_missing | undetermined / human_review | undetermined / human_review | 0.20 | yes |
| CLM-HO-16 | estimate_unreadable | undetermined / human_review | undetermined / human_review | 0.15 | yes |
| CLM-HO-17 | missing_description | undetermined / human_review | covered / automatic | 0.00 | **no** |
| CLM-HO-18 | unknown_policy | undetermined / human_review | undetermined / human_review | 0.00 | yes |
| CLM-HO-19 | missing_photo | undetermined / human_review | covered / automatic | 0.00 | yes |
| CLM-HO-20 | fraud_estimate_before_incident | undetermined / fraud_review | undetermined / human_review | 0.25 | **no** |
| CLM-HO-21 | fraud_inflated_amount | undetermined / fraud_review | undetermined / human_review | 0.50 | **no** |
| CLM-HO-22 | fraud_zone_contradiction | undetermined / fraud_review | covered / automatic | 0.00 | **no** |
| CLM-HO-23 | fraud_date_and_amount | undetermined / fraud_review | undetermined / fraud_review | 0.75 | yes |
| CLM-HO-24 | fraud_inflated_amount | undetermined / fraud_review | undetermined / human_review | 0.50 | **no** |
| CLM-HO-25 | fraud_estimate_before_incident | undetermined / fraud_review | undetermined / human_review | 0.25 | **no** |

## Errors

- **CLM-HO-17** (missing_description): expected undetermined / human_review, got covered / automatic. Signals: Aucun signal de fraude detecte dans les elements disponibles.. Review reasons: none.
- **CLM-HO-20** (fraud_estimate_before_incident): expected undetermined / fraud_review, got undetermined / human_review. Signals: Un document est date d'avant l'incident declare.. Review reasons: document_predates_incident, document_predates_incident.
- **CLM-HO-21** (fraud_inflated_amount): expected undetermined / fraud_review, got undetermined / human_review. Signals: Ecart de 309% entre le montant declare (9400 EUR) et le devis (2300 EUR).; Le montant declare (9400 EUR) est eleve pour un sinistre automobile.. Review reasons: amount_mismatch_form_9400.0_doc_2300.0, amount_mismatch, high_claimed_amount.
- **CLM-HO-22** (fraud_zone_contradiction): expected undetermined / fraud_review, got covered / automatic. Signals: Aucun signal de fraude detecte dans les elements disponibles.. Review reasons: none.
- **CLM-HO-24** (fraud_inflated_amount): expected undetermined / fraud_review, got undetermined / human_review. Signals: Ecart de 352% entre le montant declare (5200 EUR) et le devis (1150 EUR).; Le montant declare (5200 EUR) est eleve pour un sinistre automobile.. Review reasons: amount_mismatch_form_5200.0_doc_1150.0, amount_mismatch, high_claimed_amount.
- **CLM-HO-25** (fraud_estimate_before_incident): expected undetermined / fraud_review, got undetermined / human_review. Signals: Un document est date d'avant l'incident declare.. Review reasons: document_predates_incident, document_predates_incident.
