# Holdout test set (25 synthetic claims)

The kit's `data/synthetic-dataset/README.md` asks teams to "keep a separate hidden
evaluation split for their final metrics and not tune only on these four cases".
This folder is that split.

## Protocol

1. The 25 claims and their answer key (`expected-results.json`) were written
   **from the contract** (`data/synthetic-dataset/contracts/auto-policy-synthetic.md`,
   clauses C-01 to C-05), **without reading the decision or fraud code** and
   **before any run** of the pipeline on them.
2. They were committed to git **before the first evaluation run**: the commit
   date proves the labels were not changed after seeing the results.
3. The pipeline is evaluated on them with `python eval/run_holdout.py`, once.
   No rule, weight or threshold is tuned on this set. If the code is changed
   because of what this set revealed, the set is "used": the change and its
   effect must be reported as such, and a fresh holdout is needed for a clean
   number.

## Contents

| File | Role |
| --- | --- |
| `claims.json` | 25 claims, same format as the kit's `claims.json` (+ `declared_at`) |
| `policies.json` | 8 synthetic policies (`POL-HO-*`); `POL-HO-999` intentionally missing |
| `estimates/` | Repair estimates (text). Formats vary (`2 680,00 EUR`, `15/11/2026`). `devis-ho-15.txt` intentionally missing, `devis-ho-16.txt` intentionally unreadable (binary) |
| `images/` | New synthetic SVG drawings (not those of `data/sample-claim`) |
| `expected-results.json` | Answer key: decision, route, fraud risk, required clauses, eligible amount, ground-truth estimate fields, and the reason from the contract |

## Scenarios

| Claims | Scenario | Expected |
| --- | --- | --- |
| HO-01 to HO-03 | Normal covered collisions | `covered`, automatic, amount = estimate - deductible |
| HO-04, 05, 06, 08 | **False-positive probes**: high but consistent amount, small declared/estimate gap, late estimate, recent policy | `covered`, automatic, low risk |
| HO-07 | Deductible larger than the estimate | `covered`, eligible 0 |
| HO-09, HO-10 | Mechanical failure | `not_covered` (C-02) |
| HO-11, HO-12 | Incident outside the policy period | `not_covered` (C-01) |
| HO-13 | Third-party-only policy, own damage | `not_covered` (C-01) or human review |
| HO-14 to HO-19 | Missing / missing-file / unreadable estimate, empty description, unknown policy, no photo | human review (C-03) |
| HO-20 to HO-25 | Estimate dated before the incident, inflated amount, zone contradiction, both | fraud review (C-04), never an automatic accusation |

`is_fraud_suspect` (6 positives, 19 negatives) is the label for the fraud
confusion matrix. `acceptable_alternatives` lists the other outcome accepted
where the contract is silent (HO-13, HO-19); every other case has one answer.

All names, identifiers, amounts and events are fictional.
