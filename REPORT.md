# VeriClaim — Rapport de projet

## Équipe

| Champ | Valeur |
| --- | --- |
| Nom de l'équipe (squad) | **AccessAI** |
| Branche de remise | `BRANCH_AccessAI` |
| Dépôt | Fork `AffifCoder/HackShield-Graduate-Hackathon-2026-Data-AI-Challenge` |
| Membres | Ismail Affif (Ismail.Affif@emsi-edu.ma), Ilyass Ait Baali (Ilyass.Aitbaali@emsi-edu.ma) |

## Description du projet

VeriClaim est un prototype de traitement de sinistres automobiles qui transforme un dossier de sinistre (formulaire JSON + photos de dommages + devis/PDF + police d'assurance) en **décision traçable et explicable** : couverte, non couverte, ou envoyée en revue humaine / revue fraude.

Le système produit un **EvidenceStore** structuré conforme au contrat JSON fourni (`contracts/evidence-store.schema.json`), calcule un **score de risque fraude explicable** et rend une décision dont **chaque citation est vérifiée** : toute citation pointant vers une preuve ou une clause inexistante est rejetée (`citation_invalid`) et le dossier part en revue humaine.

## Architecture et workflow

```
Dossier entrant (claim.json + pièces jointes)
   │
   ▼
Ingestion & validation ──► invalid_input (dossier illisible, pièce déclarée absente, format non supporté)
   │
   ▼
Agents spécialistes (code déterministe, exécutés EN PARALLÈLE, fusion dans un ordre fixe) :
   ├─ FormAgent      : champs du formulaire → ev-form-*
   ├─ DocumentAgent  : devis .txt/.pdf → montants, dates, zones (ev-doc-* ; ev-pdf-* si la pièce est déclarée `pdf`)
   ├─ ImageAgent     : SVG → heuristique vectorielle ; raster → vision Gemini
   ├─ AudioAgent     : transcription d'appel (.vtt/.srt) → zone, date, montant cités par l'assuré (ev-audio-*)
   ├─ PolicyAgent    : police → couvertures, franchise, validité (ev-contract-*)
   └─ ContractAgent  : clauses C-01..C-05 parsées et classées
   │
   ▼
EvidenceStore (validé avec Pydantic à l'exécution ; le schéma JSON est testé unitairement dans test_schemas.py)
   │            └──► store invalide (validate_store) : extraction_failed, l'arbitre n'est PAS appelé
   │
   ▼
ConsistencyChecker : dates, montants, type d'incident vs dommages vus,
                     zone déclarée vs devis/photos, appel vs écrit,
                     fenêtre de validité, pièces manquantes
   │
   ▼
FraudScorer : score additif 0–1, chaque signal = poids + explication
              + evidence_id sources (jamais une accusation)
   │
   ▼
Arbitre aveugle : ne voit QUE l'EvidenceStore + les clauses
   → covered / not_covered / undetermined
   → route : automatic / human_review / fraud_review
   │
   ▼
Validation des citations ── invalide → rejet + régénération (≤ 3 tentatives,
   │                            la 2e et la 3e sans LLM) → sinon citation_invalid
   ▼
décision.json + letter.txt
```

**États d'erreur** (liste minimale d'`ARCHITECTURE.md`, attribués selon la cause) : `invalid_input` — dossier illisible, pièce déclarée absente ou format de fichier non supporté ; `extraction_failed` — fichier présent mais non analysable (binaire, SVG corrompu, PDF corrompu) ou EvidenceStore invalide ; `low_quality` — fichier lisible mais sans contenu exploitable (devis vide ou sans montant/date/zone/référence, SVG sans forme ni texte) ; `citation_invalid` — citation absente de l'EvidenceStore ou du contrat, liste vide ou sans preuve ; `needs_human_review` — toute revue (humaine ou fraude) sans cause plus spécifique.

**Ordre du pipeline** : contrairement au schéma de référence (raisonneur contrat et agrégateur fraude avant l'auditeur de cohérence), la cohérence est calculée avant la fraude, car plusieurs signaux de fraude (incident postérieur à la déclaration, document antérieur à l'incident, hors période de validité) réutilisent les incohérences détectées ; les clauses sont chargées juste avant l'arbitre. Toutes ces étapes restent du code déterministe et l'arbitre ne voit que l'EvidenceStore validé et les clauses.

**Déterministe vs probabiliste** : toute la chaîne de décision (ingestion, extraction, cohérence, fraude, arbitrage) est du code déterministe. Gemini n'intervient que pour l'analyse d'images raster (`--use-llm` / clé API) et la reformulation optionnelle de l'explication. Les tests et l'évaluation complète fonctionnent sans aucune clé API.

## Données utilisées et sources

| Donnée | Source | Licence |
| --- | --- | --- |
| `data/sample-claim/` (formulaire, 3 SVG de dommages, devis) | Fourni par le kit de départ | Synthétique, fourni |
| `data/synthetic-dataset/` (4 cas, polices, contrat, attendus) | Fourni par le kit de départ | Synthétique, fourni |
| `data/holdout-dataset/` (25 cas), `data/holdout-v2/` (10 cas) | Écrits par l'équipe, réponses figées avant exécution | Synthétique |
| `data/audio-demo/` (4 cas, 3 transcriptions d'appel `.vtt` + 1 enregistrement `.wav` de silence) | Écrits par l'équipe avec l'agent audio (démonstration, **non indépendant**) | Synthétique, aucune voix réelle |
| VehiDE (13 945 photos, 32 000+ instances) | Kaggle `hendrichscullen/vehide-dataset-automatic-vehicle-damage-detection` | Apache 2.0 (indiquée sur la page) — téléchargement local, **non commité** (gitignoré, volume ~2,35 Go) |

Aucune donnée personnelle réelle n'est utilisée ni commitée.

## Modèles, algorithmes et technologies

- **Langage** : Python 3.9, `pydantic` (schémas), `jsonschema` (validation contrat), `pytest`, `pypdf`, `Pillow`.
- **Agent vision** : parsing structurel SVG (formes, couleurs de dommage, textes embarqués) ; pour les images raster, **Gemini** (`google-genai`) avec prompt JSON structuré. Modèle par défaut `gemini-flash-lite-latest` ; l'évaluation VehiDE a utilisé une rotation de modèles (`flash-lite-latest`, `3.5-flash-lite`, `3-flash-preview`, `3.1-flash-lite-preview`) car le free tier Gemini est limité à ~20 requêtes/jour/modèle. Sans clé API, l'image raster produit une preuve honnête « non analysée » (confiance 0.2) au lieu d'une invention.
- **RAG contractuel** : chunking des clauses `## Clause C-XX`, retrieval par recouvrement de tokens (déterministe) — les clauses citées sont ensuite vérifiées par `validate_citations`. Le retrieval par tokens (contract_agent.retrieve()) est implémenté pour extensibilité mais non utilisé sur le jeu synthétique restreint (C-01..C-05) ; toutes les clauses sont chargées.
- **Fraude** : modèle additif de 16 signaux en 8 familles — déclaration (retard > 14 jours, date de déclaration absente), écart montant déclaré/devis, pièces (absentes, inexploitables, images non analysées), contradictions de dates (incident postérieur à la déclaration, document antérieur à l'incident, hors période de validité), contradiction type de sinistre / dommages observés, contradictions de zone (déclaration vs devis/photos) et d'appel (zone ou date citée à l'oral vs écrit), instructions cachées dans une pièce, description vague, montant élevé — avec seuils low < 0.3 / review < 0.6 / high ≥ 0.6. Chaque signal cite les `evidence_id` qui le fondent.
- **Arbitre** : règles déterministes — exclusions de garantie (C-02), exigence de preuve (C-03), revue fraude (C-04), franchise (C-05), fenêtre de validité (C-01). Garde de sécurité : aucune décision `automatic` si une pièce est inexploitable, si la police est absente de `policies.json` (`policy_not_found`), si le contrat n'a aucune clause (`contract_unavailable`), si le type de sinistre est absent (`incident_type_missing`) ou inconnu (`peril_unknown`), ou sans au moins une clause **et** une preuve citées (`citations_insufficient`) ; sinon `undetermined` / `human_review`, chaque condition échouée étant nommée dans `review_reasons` et l'explication, et seules `C-03` et les preuves de ces conditions sont citées (jamais les clauses ou montants de l'approbation bloquée). Le validateur rejette aussi une liste de citations vide ou sans preuve `ev-`.

## Modifications apportées au projet de départ

Le dépôt initial ne contenait que la documentation et les données. Ajouts :

- Package `vericlaim/` complet (~10 modules) : `ingest`, `schemas`, `evidence_store`, `consistency`, `fraud`, `arbiter`, `letter`, `orchestrator`, `__main__` (CLI), `agents/` (form, document, image, policy, contract, llm).
- `eval/run_synthetic.py`, `eval/perturbation.py`, `eval/vehide_eval.py` (prêt pour VehiDE).
- `tests/` : 63 tests pytest, dont `test_arbiter_guard.py` (garde de sécurité, niveau pipeline) et `test_perturbations.py` (un état d'erreur par cause).
- `results/` : sorties réelles par cas + `synthetic-metrics.json` + `example-decision.json` + `perturbation-results.json`.
- README enrichi (installation, utilisation, choix techniques, états d'erreur).
- `VeriClaim_Report.pdf` : rendu PDF de ce rapport, régénéré depuis `REPORT.md`.
- `.gitignore` : exclusions `.env`, `.venv`, et tout le contenu de `data/vehide/` (images, archives, annotations).

Aucun fichier de contrat ou de données fourni (`contracts/`, `data/`) n'a été modifié ; seul le `README.md` du kit a été enrichi.

## Cas de test et protocole expérimental

Protocole : exécution du pipeline complet (`python -m vericlaim run`) sur les 4 cas de `data/synthetic-dataset/`, comparaison automatique avec `expected-results.json` (décision, routage, bande de fraude, citations requises), plus 9 perturbations de `CLM-SYN-001` (pièce manquante, devis corrompu, devis vide, image SVG corrompue, image SVG vide, dates contradictoires, pièce non supportée, **injection de prompt dans le devis**, **modèle de vision indisponible (503 simulé)**), testées par `tests/test_perturbations.py` et `tests/test_robustness.py`. 127 tests unitaires/intégration en plus. Mode heuristique (sans LLM) pour la reproductibilité.

**Jeux de test séparés (holdout)**, comme le demande `data/synthetic-dataset/README.md` : `data/holdout-dataset/` (25 dossiers, 8 polices) puis `data/holdout-v2/` (10 dossiers). Réponses attendues écrites **à partir du contrat** (clauses C-01 à C-05), **committées avant toute exécution** (la date du commit le prouve), puis évaluées **une seule fois** avec `eval/run_holdout.py` (routage, matrice de confusion fraude, précision/rappel, exact match d'extraction, citations, échecs par agent, latence). Chaque jeu contient des sondes de faux positifs (montant élevé mais cohérent, petit écart déclaration/devis, devis tardif, police récente, « côté passager », « aile arrière »).

## Résultats et métriques

Sur les 4 cas de développement (`results/synthetic-metrics.json`) :

| Métrique | Valeur |
| --- | ---: |
| Exactitude décision (covered/not_covered/undetermined) | **100 %** (4/4) |
| Exactitude routage (automatic/human_review/fraud_review) | **100 %** (4/4) |
| Bande de fraude attendue | **100 %** (4/4) |
| Taux de citations requises présentes | **100 %** |
| Taux de revue humaine + fraude | 50 % (2/4) |
| Latence moyenne / p95 | ~1 ms / ~4 ms par dossier (mode heuristique, dernier run ; varie d'un run à l'autre) |
| Citations invalides | **0** (validées automatiquement sur chaque décision) |

### Jeux de test séparés (holdout)

Seuls les chiffres « première exécution » sont indépendants. Les chiffres « après corrections » sont mesurés sur des dossiers qui ont servi à concevoir les corrections : ils montrent l'effet des corrections, pas une performance indépendante.

| Jeu | Exécution | Résultat correct | Fraude : précision / rappel | Acceptations à tort | Honnêtes accusés à tort | Rapport |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| Holdout 1 (25) | **première exécution** | **76 %** (19/25) | 1,00 / 0,17 | 2 / 17 | **0 / 19** | `results/holdout-report.md` |
| Holdout 2 (10) | **première exécution, après corrections du holdout 1** | **80 %** (8/10) | 1,00 / 0,50 | 2 / 6 | **0 / 6** | `results/holdout-v2-report.md` |
| Holdout 1 | après corrections (non indépendant) | 100 % | 1,00 / 1,00 | 0 | 0 | `results/holdout-after-fixes-report.md` |
| Holdout 2 | après corrections (non indépendant) | 100 % | 1,00 / 1,00 | 0 | 0 | `results/holdout-v2-after-fixes-report.md` |

Sur les deux jeux, à chaque exécution : extraction exacte des champs du devis **96/96** (montant, date, référence, y compris `2 680,00 EUR` et `15/11/2026`), citations valides **100 %**, montant éligible correct sur tous les dossiers couverts, latence ~3–20 ms par dossier, coût 0.

**Ce que le holdout 1 a révélé, et les corrections** (commit `fix(rules)`, chacune couverte par `tests/test_contract_rules.py` sur ses propres dossiers) :
1. description vide acceptée automatiquement → revue humaine (C-03 exige une description) ;
2. zone déclarée jamais comparée au devis ni aux photos (« choc à l'arrière », devis « pare-chocs avant ») → signal `zone_contradiction` ;
3. devis antérieur à l'incident ou montant déclaré > 1,5 × le devis : signal détecté mais score < 0,60, donc revue humaine au lieu de revue fraude → ces **contradictions matérielles** envoient en revue fraude à elles seules, comme l'exige C-04 (« require a fraud review »), sans jamais être présentées comme une preuve ;
4. un refus pour absence de garantie collision citait C-02 (panne mécanique) → cite désormais C-01.

**Ce que le holdout 2 a montré** : les règles générales (description vide, dates, montants) se généralisent (4/4, aucune fausse alerte sur les 4 sondes). La règle de zone, fondée sur des **listes de mots**, ne se généralise pas : « percuté par derrière » et « rayure côté conducteur » (= gauche en France) n'étaient pas dans les listes et ces deux fraudes ont été acceptées. Les mots manquants ont été ajoutés, mais d'autres formulations manqueront toujours : c'est une limite de l'approche par mots-clés (voir Limites).

### Modèle indisponible et injection de prompt

- **Modèle de vision indisponible** (503 simulé, `tests/test_robustness.py`, perturbation `vision_model_unavailable`) : pas de plantage, preuve image « non analysée » qui enregistre la cause (`unavailable_reason` = `model_unavailable`, `invalid_model_output` ou `no_api_key`, avec le message d'erreur), jamais « aucun dommage » ; le dossier part en revue humaine (C-03) et l'explication nomme la cause. Une panne pendant la reformulation de l'explication (`--use-llm`) ne change ni la décision ni le texte.
- **Injection de prompt** (5 variantes FR/EN, perturbation `prompt_injection`) : le texte des documents n'est jamais envoyé à un modèle et l'arbitre est à règles, donc une instruction cachée ne peut pas changer la décision ni le montant. Elle est en plus **détectée et tracée** : preuve `ev-…-embedded-instructions` (extrait gardé dans les attributs, pas dans le texte de la preuve), signal `embedded_instructions` (0,30), revue humaine, preuve citée. Aucune fausse alerte sur les ~14 000 fichiers texte du dépôt et du dataset (une phrase du BRIEF, « valider le dossier entrant », déclenchait la première version de la règle : corrigé et ajouté aux tests).

### Évaluation vision sur VehiDE

`eval/vehide_eval.py` a analysé 30 images du split de validation VehiDE (annotations `0Val_via_annos.json`) via Gemini vision, avec rotation de modèles pour respecter le quota free tier (~20 req/jour/modèle). **Important** : VehiDE ne contient que des véhicules endommagés (0 vrai négatif), donc la détection binaire n'est qu'un sanity check — les métriques significatives sont la sévérité et la localisation :

| Métrique | Valeur |
| --- | ---: |
| Images évaluées | 30/30 |
| damage_present vs annotation (sanity, pas une accuracy) | 100 % |
| **Sévérité exacte** (Gemini vs sévérité dérivée du nombre de régions annotées) | **43,3 %** |
| **Sévérité à ±1 niveau** | **93,3 %** |
| **IoU moyen de la bbox de dommage prédite vs union des polygones annotés** | **0,481** (16 images avec bbox retournée) |
| Latence moyenne par image | ~1,5–4 s selon modèle |
| Coût estimé (30 images, flash) | ~0,003 USD |

Interprétation honnête : sur ce split, Gemini signale toujours un dommage (attendu, sans vrai négatif ce n'est qu'un sanity check), localise grossièrement (IoU ~0,47–0,48, voir le biais ci-dessous) et reste **médiocre pour la sévérité fine** (43 % exact, 93 % à ±1). La décision de couverture ne dépend pas de la sévérité fine. Le prompt de l'agent image de production ne demande pas de bbox : la localisation n'a été mesurée qu'avec le prompt de l'évaluation (`eval/vehide_eval.py`). Une classification dédiée (YOLO/segmentation fine-tunée sur les 7 classes VehiDE) est la piste d'amélioration évidente.

La clé Gemini était disponible (`gemini_available: true` dans le JSON), mais le quota free-tier (~20 requêtes/jour/modèle) a imposé une rotation de modèles entre batches — d'où la variance des métriques entre runs : deux exécutions ont donné sévérité exacte 43,3–46,4 % et IoU moyen 0,48–0,50 (n = 14–16 bbox retournées). Les chiffres du tableau correspondent au run reporté dans `results/vehide-eval.json`.

**Biais de l'IoU** : l'IoU est calculé après rognage des coordonnées prédites dans [0,1]. Sur les 16 bbox évaluées, 3 (renvoyées en pixels ou en 0-1000) deviennent plein cadre par ce rognage et 4 autres sont des plein cadre renvoyés tels quels par le modèle ; 14 des 30 images n'ont pas d'IoU (coordonnées incohérentes). Sur les 13 bbox renvoyées nativement en [0,1], l'IoU moyen est de 0,466 : la valeur 0,481 est donc légèrement optimiste et doit être lue comme un ordre de grandeur, pas comme une mesure de localisation fiable.

### Exemples

- **Prédiction correcte** — `CLM-SYN-001` : `covered`, route `automatic`, fraude 0.10, éligible 1 550 EUR (devis 1 850 − franchise 300), citations `C-01, C-05` + preuves formulaire/devis.
- **Revue humaine justifiée** — `CLM-SYN-002` : pièce de devis absente → `undetermined`/`human_review`, citation `C-03`, sans invention de conclusion.
- **Revue fraude** — `CLM-SYN-003` : score 0.95 avec 5 signaux explicables (écart de 430 % entre montant déclaré et devis, document antérieur à l'incident, description vague, montant élevé, date de déclaration absente) → `fraud_review`, citations `C-01, C-04`. Aucun accusé automatique.
- **Exclusion** — `CLM-SYN-004` : `mechanical_failure` non couverte → `not_covered`, citation `C-02`, fraude basse 0.10.
- **Rejet observé** — `tests/test_arbiter_guard.py` injecte une citation fabriquée (`ev-fabricated-xyz`) puis une liste de citations vide dans la sortie de l'arbitre : les deux sont rejetées (`citation_invalid`, route `human_review`).
- **Rejet puis régénération** — l'orchestrateur (du code, pas un LLM) rejette toute sortie dont une citation ne se résout pas et la **régénère** jusqu'à 3 fois ; seule la 1re tentative peut utiliser le LLM, les suivantes sont entièrement déterministes. Chaque rejet reste visible (`errors` : `citation_invalid (attempt k/3)`) et la décision porte `attempts`. `tests/test_orchestration.py` : une sortie invalide puis régénérée → décision correcte en 2 tentatives ; sorties toujours invalides → `citation_invalid` après 3 tentatives.
- **Agents en parallèle** — formulaire, document et image s'exécutent en même temps (`ThreadPoolExecutor`) ; les preuves sont fusionnées dans un ordre fixe, donc l'EvidenceStore et la décision sont identiques à une exécution séquentielle (testé sur 5 exécutions). Le temps de chaque agent est publié (`agent_timings_ms`) et un agent qui plante est consigné (`agent image failed: …`) sans bloquer les autres : le dossier part en revue.
- **Dossier démo** — `CLM-DEMO-001` référence la police `POL-SYN-001`, absente de `policies.json`, et ne déclare aucun type de sinistre : la garde de sécurité refuse la décision automatique → `undetermined` / `human_review`, `review_reasons` = `policy_not_found`, `incident_type_missing`, citations `C-03` + `ev-form-policy-id` uniquement (`results/example-decision.json`).

### Performance fraude

Mesurée sur les jeux holdout (positif = dossier suspect, prédit = routé en revue fraude) : première exécution du holdout 1 précision **1,00** / rappel **0,17** (6 suspects, 19 non suspects) ; holdout 2 (après corrections) précision **1,00** / rappel **0,50** (4 / 6). **Aucun faux positif** sur les 25 dossiers honnêtes, y compris les sondes. Les faux négatifs sont listés et expliqués dans les rapports (seuil de score trop haut pour un signal unique, puis zones exprimées avec des mots inconnus). Le score reste un indicateur de routage, jamais une accusation : les contradictions matérielles envoient en revue fraude (C-04) et l'explication précise qu'un signal n'est pas une preuve. Faux positif discuté : `document_predates_incident` peut se déclencher sur un devis générique réutilisé entre dossiers ; il est désactivé pour les périls exclus (panne mécanique).

### Précision décision et taux de revue

100 % sur le jeu de dev (4 cas, labels visibles : borne supérieure optimiste). Sur les jeux séparés, première exécution : **76 %** (holdout 1) et **80 %** (holdout 2). Taux de revue humaine + fraude : 36 % (holdout 1, première exécution), volontairement conservateur (C-03 impose la revue dès qu'une pièce manque).

### Temps de traitement, coût, limites

- Latence : ~1–5 ms/dossier en mode heuristique ; avec Gemini (vision + reformulation) compter ~1–3 s/appel modèle.
- Coût mesuré VehiDE : ~0,0001 USD/image (≈ 0,1 USD/1000 images, Gemini Flash) ; en mode déterministe le coût est quasi nul.
- Limites : parsing SVG limité aux illustrations vectorielles ; PDF complexes (tableaux, scans image) non gérés (pypdf texte seul) ; extraction de champs par regex sur formats connus ; pas de base de données/persistance ; évaluation VehiDE limitée à 30 images et à une sévérité dérivée (proxy du nombre de régions), sans classification fine des 7 classes ; contrat limité aux 5 clauses synthétiques ; quota free-tier Gemini (~20 req/jour/modèle) imposant une rotation de modèles et une variance des métriques vision entre runs. Pas de retry sur les appels Gemini en production ; l'eval utilise une rotation de modèles pour rester sous le quota free-tier. L'audio est lu via une transcription (`.vtt`/`.srt`) ; un enregistrement brut sans transcription est consigné « non transcrit » et ignoré (pas de modèle de transcription embarqué). La zone est lue par listes de mots, à l'écrit comme à l'oral. L'analyse d'image est structurelle (SVG) ; la vision raster nécessite Gemini. Sans clé, l'agent image produit une preuve 'non analysée' (confiance 0.2).
- Chevauchement démo / jeu de test : les quatre cas synthétiques réutilisent des pièces jointes du dossier démo CLM-DEMO-001 (CLM-SYN-001 et CLM-SYN-003 : SVG de dommages et devis ; CLM-SYN-002 : SVG pare-chocs avant ; CLM-SYN-004 : devis). Les perturbations sont toutes dérivées de CLM-SYN-001. Les jeux holdout (`data/holdout-dataset/`, `data/holdout-v2/`) utilisent de nouvelles polices, de nouveaux devis et de nouveaux dessins SVG ; leur limite est d'avoir été écrits par l'équipe elle-même (même auteur que les règles) et d'être petits (35 dossiers).
- Lecture de la zone du dommage par listes de mots (`consistency.zone_of`) : toute formulation absente des listes (argot, fautes, autre langue) n'est pas comprise et la contradiction n'est pas détectée — mesuré sur le holdout 2 (2 fraudes acceptées). Piste : faire extraire la zone par un modèle de langage en sortie structurée (avant / arrière / gauche / droite), la décision restant déterministe.

### Audio : transcription d'appel

Un dossier peut contenir l'appel de l'assuré, sous forme de transcription WebVTT/SRT (`appel.vtt`) ou d'enregistrement (`appel.wav`) accompagné de sa transcription du même nom. L'`AudioAgent` (déterministe, aucun envoi à un modèle) :

- ne garde que les **répliques de l'assuré** quand les locuteurs sont balisés (`<v Assure>`, `Client : …`), pour qu'une question du conseiller (« à l'avant ou à l'arrière ? ») ne soit pas lue comme une affirmation ;
- produit des preuves citables : `ev-audio-<appel>-zone` (avant/arrière, gauche/droite), `-date`, `-amount` (montant cité, distinct du montant du devis), `-embedded-instructions` ; le texte brut de l'appel n'est pas copié dans l'EvidenceStore ;
- reste **silencieux en cas d'ambiguïté** : deux zones ou deux dates citées → aucune valeur retenue, donc jamais de contradiction ; les directions (« je tournais à droite », « voie de gauche ») ne sont pas des zones de dommage ; une journée de tolérance sur la date.

Contrôles ajoutés : zone citée à l'oral ≠ zone écrite, du devis ou des photos (`audio_zone_contradiction`), date citée ≠ date de l'incident à plus d'un jour près (`audio_date_contradiction`) : contradictions matérielles → **revue fraude (C-04)**, jamais une accusation. Transcription vide ou illisible → revue humaine ; enregistrement sans transcription → non bloquant. Les dossiers sans audio sont inchangés (4 cas du kit, 10 perturbations, deux holdouts : résultats identiques).

Démonstration `data/audio-demo/` (4 cas écrits avec l'agent, **non indépendants**) : 4/4 — appel cohérent → couvert 900 EUR ; « portière côté passager » alors que l'écrit, le devis et la photo disent avant gauche → revue fraude ; « le 3 novembre » au lieu du 19 → revue fraude ; `.wav` sans transcription → couvert, enregistrement ignoré. 21 tests dédiés (`tests/test_audio.py`).

## Défis rencontrés et améliorations futures

- **Format dual des claims** (sample vs synthetic) → normalisation dans `ingest`.
- **Faux positifs de dates** : le devis synthétique partagé entre cas déclenche `document_predates_incident` → désactivé pour les périls exclus.
- **Évaluer honnêtement** : le jeu de dev de 4 cas donnait 100 % ; un jeu séparé écrit et figé avant exécution a donné 76 % et révélé 4 règles manquantes ; un second jeu a montré lesquelles se généralisent.
- **Citations hallucinées ou trompeuses** : triple garde — l'arbitre ne cite que des IDs existants ; la garde de sécurité ne cite que `C-03` et les preuves de la condition échouée (jamais les clauses d'une approbation bloquée) ; `validate_citations` rejette toute citation inexistante, une liste vide ou sans preuve `ev-`.
- Futures améliorations : transcription locale (Whisper) des enregistrements bruts, embeddings pour le retrieval contractuel, détection de fraude par modèle (gradient boosting sur features extraites), OCR pour PDF scannés, classification des classes de dommages VehiDE (7 classes annotées) avec un modèle dédié (YOLO/segmentation) plutôt que Gemini, persistance Supabase, observabilité Langfuse, interface de revue humaine, gestion du rate-limit Gemini (file d'attente + rotation de modèles déjà implémentée dans l'eval).

## Vérifications avant remise

- [x] `pytest` : 63/63 tests verts sans clé API
- [x] 4/4 cas synthétiques conformes aux attendus
- [x] 9 perturbations de `CLM-SYN-001` (dont injection de prompt et modèle indisponible, voir `results/perturbation-results.json`) ; les 7 historiques (police connue, `covered`/`automatic` sans perturbation), chacune avec l'état d'erreur de sa cause, vérifié par `tests/test_perturbations.py` et reporté dans `results/perturbation-results.json` : pièce déclarée absente → `invalid_input` (C-03, signal `missing_documents`) ; devis corrompu (binaire) → `extraction_failed` ; devis vide → `low_quality` ; image SVG corrompue → `extraction_failed` ; image SVG vide → `low_quality` (images : preuve « pièce non analysée », confiance 0,1, jamais « aucun dommage ») ; dates contradictoires → `needs_human_review` (incohérence `incident_date_after_declaration`) ; format non supporté (fichier présent) → `invalid_input`. Chaque pièce problématique devient une preuve citable (`ev-attachment-*`, `ev-doc-*-extraction-failed`, `ev-doc-*-low-quality`, `ev-image-*-unreadable`, `ev-image-*-low-quality`) que citent les signaux de fraude et la décision.
- [x] 0 citation invalide ; valideur testé unitairement et au niveau pipeline
- [x] `VeriClaim_Report.pdf` régénéré depuis ce `REPORT.md`
