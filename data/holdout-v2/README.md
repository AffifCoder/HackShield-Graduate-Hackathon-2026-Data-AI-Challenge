# Holdout v2 (10 synthetic claims)

Fresh claims to check, on cases never used to change the code, the rule fixes
made after the first holdout run (commit "fix(rules): contract rules missing
according to the holdout evaluation"). `data/holdout-dataset/` can no longer
give an independent score, because those fixes were designed while looking
at it.

Same protocol as `data/holdout-dataset/README.md`: answers written from the
contract (C-01 to C-05), committed before the first run, evaluated once with

    python eval/run_holdout.py --dataset data/holdout-v2 --out-prefix holdout-v2

One difference: this set was written by someone who had read the code. To
avoid writing only cases the code is known to handle, it deliberately uses
wordings the rules were not written for: "par derriere", "cote conducteur"
(= left in France), "cote passager" (= right), an English description, an
"aile arriere" (a side part), a blank description made of spaces, the
incident type "accident", and an estimate date written 28/11/2026.

| Claims | Scenario | Expected |
| --- | --- | --- |
| V2-01 to V2-04 | Covered collisions, including false-positive probes (passenger side, rear wing, English) | `covered`, automatic |
| V2-05 | Description made of spaces only | human review (C-03) |
| V2-06, V2-07 | Zone contradiction in words the rules do not list ("derriere", "cote conducteur") | fraud review (C-04) |
| V2-08 | Declared amount 3 x the estimate | fraud review (C-04) |
| V2-09 | Estimate dated 6 days before the incident | fraud review (C-04) |
| V2-10 | Incident after the policy end | `not_covered` (C-01) |

The photos reuse the drawings of `data/holdout-dataset/images/`. All data is fictional.
