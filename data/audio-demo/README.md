# Audio demo set (4 claims)

Small synthetic set showing how VeriClaim uses a phone call with the
policyholder. All calls, names, vehicles and amounts are invented; no real
voice or personal data is included.

**Not an independent test set.** These claims were written together with the
audio agent to illustrate its behaviour. Independent results are the holdout
sets (`data/holdout-dataset`, `data/holdout-v2`).

| Claim | Call | What the system should do |
| --- | --- | --- |
| CLM-AUD-01 | `calls/appel-aud-01.vtt`: rear impact on 14 November, about 1,200 EUR, same as the form, estimate and photo | Covered, automatic, 900 EUR (1,200 - 300) |
| CLM-AUD-02 | `calls/appel-aud-02.vtt`: the caller says the **passenger-side** (right) door; form, estimate and photo say the **front-left** door | Fraud review (C-04): material contradiction, not an accusation |
| CLM-AUD-03 | `calls/appel-aud-03.vtt`: the caller says **3 November**; the form says 19 November | Fraud review (C-04) |
| CLM-AUD-04 | `calls/appel-aud-04.wav`: a recording with no transcript (0.5 s of silence) | Recorded as "not transcribed", not used; the claim is otherwise complete, so covered, 1,100 EUR |

## Format

Transcripts are WebVTT (`.vtt`) with speaker tags (`<v Assure>`, `<v Conseiller>`).
SubRip (`.srt`) and `Name : text` prefixes are also read. Only the caller's
lines are used, so an adviser's question ("front or rear?") is not read as a
statement. A recording (`.wav`, `.mp3` ...) is read through a transcript with
the same name next to it (`appel.wav` + `appel.vtt`).

## Run

```
python eval/run_holdout.py --dataset data/audio-demo --out-prefix audio-demo
python -m vericlaim run data/audio-demo/claims.json --claim-id CLM-AUD-02 --policies data/audio-demo/policies.json
```
