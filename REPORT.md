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

Tout tourne **en local, sans clé API** : un **modèle de dommages YOLO entraîné par l'équipe** sur 11 338 photos VehiDE analyse les photos réelles, une **recherche hybride** (BM25 + `bge-m3` + `bge-reranker-v2-m3`) retrouve les clauses d'un contrat de 30 clauses, et une **application web** (`python -m vericlaim serve`) montre le parcours réel d'un sinistre : l'assuré déclare, le système instruit en 7 étapes visibles, le gestionnaire tranche les dossiers douteux.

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
   ├─ ImageAgent     : SVG → heuristique vectorielle ; photo → contrôle qualité, puis
   │                   modèle local YOLO11s-seg (VehiDE), sinon Gemini, sinon « non analysée"
   ├─ AudioAgent     : transcription d'appel (.vtt/.srt) → zone, date, montant cités par l'assuré (ev-audio-*)
   ├─ PolicyAgent    : police → couvertures, franchise, validité (ev-contract-*)
   └─ ContractAgent  : clauses `## Clause C-XX` parsées (5 clauses du kit, 30 dans le contrat étendu)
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
Recherche dans le contrat (BM25 + bge-m3 + reranker) : SECOND AVIS
   │   la clause de garantie citée (C-01/C-02) doit être dans le top-3,
   │   sinon revue humaine (clause_retrieval_mismatch)
   ▼
décision.json + letter.txt     ──►  Application web : déclaration, 7 étapes, file de revue
```

**États d'erreur** (liste minimale d'`ARCHITECTURE.md`, attribués selon la cause) : `invalid_input` — dossier illisible, pièce déclarée absente ou format de fichier non supporté ; `extraction_failed` — fichier présent mais non analysable (binaire, SVG corrompu, PDF corrompu) ou EvidenceStore invalide ; `low_quality` — fichier lisible mais sans contenu exploitable (devis vide ou sans montant/date/zone/référence, SVG sans forme ni texte) ; `citation_invalid` — citation absente de l'EvidenceStore ou du contrat, liste vide ou sans preuve ; `needs_human_review` — toute revue (humaine ou fraude) sans cause plus spécifique.

**Ordre du pipeline** : contrairement au schéma de référence (raisonneur contrat et agrégateur fraude avant l'auditeur de cohérence), la cohérence est calculée avant la fraude, car plusieurs signaux de fraude (incident postérieur à la déclaration, document antérieur à l'incident, hors période de validité) réutilisent les incohérences détectées ; les clauses sont chargées juste avant l'arbitre. Toutes ces étapes restent du code déterministe et l'arbitre ne voit que l'EvidenceStore validé et les clauses.

**Déterministe vs probabiliste** : toute la chaîne de décision (ingestion, extraction, cohérence, fraude, arbitrage) est du code déterministe. Les modèles ne font que **produire des preuves** ou **un second avis**, jamais la décision : le modèle de dommages local (photos), la recherche de clauses (classement du contrat) et, en option, Gemini (photos si le modèle local est absent, reformulation de l'explication avec `--use-llm`). Les tests et l'évaluation complète fonctionnent sans aucune clé API.

## Données utilisées et sources

| Donnée | Source | Licence |
| --- | --- | --- |
| `data/sample-claim/` (formulaire, 3 SVG de dommages, devis) | Fourni par le kit de départ | Synthétique, fourni |
| `data/synthetic-dataset/` (4 cas, polices, contrat, attendus) | Fourni par le kit de départ | Synthétique, fourni |
| `data/holdout-dataset/` (25 cas), `data/holdout-v2/` (10 cas) | Écrits par l'équipe, réponses figées avant exécution | Synthétique |
| `data/audio-demo/` (4 cas, 3 transcriptions d'appel `.vtt` + 1 enregistrement `.wav` de silence) | Écrits par l'équipe avec l'agent audio (démonstration, **non indépendant**) | Synthétique, aucune voix réelle |
| VehiDE (13 945 photos, 36 000+ contours, 7 types) | Kaggle `hendrichscullen/vehide-dataset-automatic-vehicle-damage-detection` | Apache 2.0 (indiquée sur la page) — téléchargement local, **non commité** (gitignoré, ~2,3 Go). Sert à **entraîner et tester** le modèle de dommages |
| `data/contract-v2/` (contrat de 30 clauses, 30 questions de recherche) | Écrits par l'équipe, corrigé figé avant exécution | Synthétique |
| `models/damage-yolo11s-seg.pt` (20 Mo) | Poids entraînés par l'équipe sur VehiDE | Poids seuls, **aucune photo** redistribuée |
| `BAAI/bge-m3`, `BAAI/bge-reranker-v2-m3` | Hugging Face, téléchargés une fois dans le cache local | MIT / Apache 2.0 |

**Données personnelles dans VehiDE** : les photos montrent des plaques d'immatriculation et des tampons d'expert (identifiant, date). Elles sont utilisées **localement uniquement** pour l'entraînement et le test, **jamais commitées ni publiées** ; le modèle commité ne contient que des poids.

Aucune donnée personnelle n'est commitée.

## Modèles, algorithmes et technologies

- **Langage** : Python ≥ 3.9 (testé en 3.13), `pydantic` (schémas), `jsonschema` (validation contrat), `pytest`, `pypdf`, `Pillow` ; `torch` (CUDA), `ultralytics`, `sentence-transformers` pour les modèles locaux ; `fastapi` + `uvicorn` pour l'application web.
- **Agent vision** : parsing structurel SVG (formes, couleurs de dommage, textes embarqués). Pour les photos : **contrôle qualité** (fichier tronqué → illisible ; moins de 160 px ou image uniforme → inexploitable), puis le **modèle de dommages local YOLO11s-seg** entraîné par l'équipe (`vericlaim/vision/damage_model.py`) : chaque dommage devient un élément de preuve (type, confiance, part de la photo, contour) au seuil de confiance 0,25 (défaut Ultralytics, non réglé). Si le modèle est absent : **Gemini** (`google-genai`, prompt JSON), sinon une preuve honnête « non analysée ».
- **Entraînement du modèle de dommages** : `scripts/vehide_to_yolo.py` convertit les polygones VehiDE au format YOLO et redécoupe le jeu **par voiture** (les photos d'un même véhicule, prises à quelques minutes d'intervalle, restent dans la même partie ; le découpage officiel de VehiDE mélange les mêmes voitures entre entraînement et validation) : 11 338 photos d'entraînement, 1 234 de validation, 1 373 de test. `scripts/train_yolo.py` : YOLO11s-seg pré-entraîné COCO, 40 époques, 640 px, ~3 h sur RTX 4060 portable.
- **RAG contractuel** (`vericlaim/retrieval.py`) : clauses découpées sur `## Clause C-XX` ; classement **BM25** et classement **dense** (`bge-m3`, multilingue) fusionnés par rang réciproque (k = 60, valeur standard, non réglée), puis les 8 premières clauses relues par le **reranker** `bge-reranker-v2-m3`. Modèles lus dans le cache local uniquement (aucun appel réseau pendant l'instruction) ; repli automatique et signalé sur BM25 seul s'ils manquent. La recherche **ne décide pas** : elle sert de **second avis** sur la clause de garantie citée par l'arbitre.
- **Fraude** : modèle additif de 16 signaux en 8 familles — déclaration (retard > 14 jours, date de déclaration absente), écart montant déclaré/devis, pièces (absentes, inexploitables, images non analysées), contradictions de dates (incident postérieur à la déclaration, document antérieur à l'incident, hors période de validité), contradiction type de sinistre / dommages observés, contradictions de zone (déclaration vs devis/photos) et d'appel (zone ou date citée à l'oral vs écrit), instructions cachées dans une pièce, description vague, montant élevé — avec seuils low < 0.3 / review < 0.6 / high ≥ 0.6. Chaque signal cite les `evidence_id` qui le fondent.
- **Application web** (`vericlaim/web/`) : FastAPI + une page HTML/JS sans dépendance (pas de Node.js), file de revue en SQLite. Trois écrans : déclaration par l'assuré (formulaire, photos, devis, appel), instruction en 7 étapes cliquables (pièces reçues, agents, EvidenceStore, contrôles, score de fraude, arbitre avec la recherche de clauses, décision et courrier), file de revue du gestionnaire (approuver / refuser / demander des pièces, motif écrit obligatoire). Les photos affichent les contours dessinés par le modèle. Sécurité : types et tailles de fichiers contrôlés, noms de fichiers nettoyés, contenu des pièces jamais exécuté dans la page.
- **Arbitre** : règles déterministes — exclusions de garantie (C-02), exigence de preuve (C-03), revue fraude (C-04), franchise (C-05), fenêtre de validité (C-01). Garde de sécurité : aucune décision `automatic` si une pièce est inexploitable, si la police est absente de `policies.json` (`policy_not_found`), si le contrat n'a aucune clause (`contract_unavailable`), si le type de sinistre est absent (`incident_type_missing`) ou inconnu (`peril_unknown`), ou sans au moins une clause **et** une preuve citées (`citations_insufficient`) ; sinon `undetermined` / `human_review`, chaque condition échouée étant nommée dans `review_reasons` et l'explication, et seules `C-03` et les preuves de ces conditions sont citées (jamais les clauses ou montants de l'approbation bloquée). Le validateur rejette aussi une liste de citations vide ou sans preuve `ev-`.

## Modifications apportées au projet de départ

Le dépôt initial ne contenait que la documentation et les données. Ajouts :

- Package `vericlaim/` complet : `ingest`, `schemas`, `evidence_store`, `consistency`, `fraud`, `arbiter`, `letter`, `orchestrator`, `retrieval` (recherche de clauses), `__main__` (CLI : `run`, `serve`), `agents/` (form, document, image, audio, policy, contract, llm), `vision/damage_model.py` (modèle de dommages), `web/` (application).
- `scripts/` : conversion VehiDE → YOLO, entraînement, mesure unique sur le jeu de test.
- `models/damage-yolo11s-seg.pt` : modèle de dommages entraîné (20 Mo, poids seuls).
- `eval/` : `run_synthetic.py`, `perturbation.py`, `run_holdout.py`, `run_retrieval.py`, `vehide_eval.py` (Gemini).
- `tests/` : 174 tests pytest, dont la garde de sécurité, les perturbations, l'audio, le modèle de dommages, la recherche de clauses et l'application web.
- `results/` : sorties réelles par cas + `synthetic-metrics.json` + `example-decision.json` + `perturbation-results.json`.
- README enrichi (installation, utilisation, choix techniques, états d'erreur).
- `VeriClaim_Report.pdf` : rendu PDF de ce rapport, régénéré depuis `REPORT.md`.
- `.gitignore` : exclusions `.env`, `.venv`, et tout le contenu de `data/vehide/` (images, archives, annotations).

Aucun fichier de contrat ou de données fourni (`contracts/`, `data/`) n'a été modifié ; seul le `README.md` du kit a été enrichi.

## Cas de test et protocole expérimental

Protocole : exécution du pipeline complet (`python -m vericlaim run`) sur les 4 cas de `data/synthetic-dataset/`, comparaison automatique avec `expected-results.json` (décision, routage, bande de fraude, citations requises), plus 9 perturbations de `CLM-SYN-001` (pièce manquante, devis corrompu, devis vide, image SVG corrompue, image SVG vide, dates contradictoires, pièce non supportée, **injection de prompt dans le devis**, **modèle de vision indisponible (503 simulé)**), testées par `tests/test_perturbations.py` et `tests/test_robustness.py`. 174 tests unitaires/intégration en plus. Mode heuristique (sans LLM) pour la reproductibilité.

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

### Modèle de dommages local (YOLO, entraîné sur VehiDE)

Mesuré **une seule fois** sur le jeu de test (`scripts/eval_yolo.py`, rapport `results/yolo-test-report.md`) : **1 372 photos** de voitures jamais vues à l'entraînement ni pour choisir le modèle (1 fichier corrompu ignoré), 3 982 dommages annotés. Un dommage compte comme trouvé si le contour prédit recouvre au moins 50 % du contour annoté et que le type est juste (mAP50 ; 1 = parfait).

| Type de dommage | Dommages dans le test | mAP50 contour | mAP50 boîte |
| --- | ---: | ---: | ---: |
| Vitre brisée | 222 | **0,757** | 0,797 |
| Pièce manquante | 292 | **0,640** | 0,667 |
| Perforation | 326 | 0,389 | 0,399 |
| Fissure / déchirure | 704 | 0,225 | 0,237 |
| Phare / feu cassé | 314 | 0,219 | 0,305 |
| Rayure | 1 418 | 0,177 | 0,218 |
| Bosse | 707 | 0,152 | 0,174 |
| **Tous types** | **3 982** | **0,366** | **0,400** |

Dans l'application, une même zone ne reçoit qu'un seul type : quand deux types se superposent presque exactement, seul le plus sûr est gardé (NMS agnostique de YOLO). Sans cela, la grille d'antibrouillard ci-dessous recevait à la fois « pièce manquante » (0,548) et « perforation » (0,545). Les scores du tableau sont mesurés sans ce réglage.

Vitesse : ~15 ms par photo sur le GPU (préparation + modèle + post-traitement), modèle chargé une fois au démarrage. Sur la validation pendant l'entraînement, le meilleur score était 0,410 : l'écart avec le test (0,366) est attendu, le test portant sur d'autres voitures.

Lecture : le modèle est **fiable sur les dommages nets** (vitre brisée, pièce manquante) et **faible sur les dommages fins** (rayures, bosses), qui sont aussi les plus ambigus à annoter. Ce score mesure la **détection**, pas le coût : le devis reste la référence du montant. La gravité affichée est une **règle écrite par l'équipe** (pièce manquante ou plus de 25 % de la photo → importante ; bosse, fissure, perforation, phare, vitre ou plus de 5 % → moyenne ; sinon légère ; rien détecté → non estimée), **non mesurée** car VehiDE n'a pas d'étiquette de gravité. Une photo ne dit pas quel côté de la voiture elle montre : la zone reste « non précisée », pour ne jamais créer de fausse contradiction gauche/droite.

Comparaison avec l'évaluation Gemini ci-dessous : Gemini a été mesuré sur 30 photos (quota gratuit), à 1,5–4 s par photo et avec une clé API ; le modèle local est mesuré sur 1 372 photos, à ~15 ms, hors ligne et sans coût. Les deux mesures ne portent pas sur la même tâche (gravité et boîte pour Gemini, type et contour pour YOLO).

![Photo de test VehiDE analysée par le modèle local : avant gauche d'une citadine, pare-chocs arraché, aile enfoncée](docs/screenshots/07-photo-contours.jpg)

*Sortie du modèle sur une photo du test (jamais vue à l'entraînement) : rayure 71 %, bosse 46 % sur l'aile, pièce manquante 55 % (grille d'antibrouillard arrachée) ; gravité estimée : importante. La plaque, le tampon de l'expert (e-mail, plaque) et une personne à l'arrière-plan sont floutés, comme l'exige DATASETS.md.*

### Recherche de clauses (RAG) et second avis

Contrat étendu fictif de **30 clauses** (`data/contract-v2/`) : garanties (vol, bris de glace, vandalisme, incendie, catastrophes naturelles, climat, animal, stationnement, responsabilité civile, assistance…), exclusions (alcool, sans permis, courses, usure, dommage intentionnel, usage professionnel) et procédure ; C-01 à C-05 gardent le sens du contrat du kit. **30 questions** écrites comme un assuré les formulerait, **sans les mots de la clause** (« faire tracter » pour remorquage, « gazole » pour carburant inadapté), corrigé commité avant toute exécution, plus les 35 dossiers holdout. Mesure unique (`eval/run_retrieval.py`, `results/retrieval-report.md`) :

| Méthode | Clause attendue en 1re position | Dans les 3 premières | MRR |
| --- | ---: | ---: | ---: |
| BM25 seul (65 questions) | 20 % | 66 % | 0,42 |
| **BM25 + bge-m3 + reranker** (65 questions) | **72 %** | **91 %** | **0,82** |
| dont 30 questions d'assuré | 80 % | 87 % | 0,85 |
| dont 35 dossiers holdout | 66 % | 94 % | 0,80 |

Temps : ~130 ms par recherche avec les modèles chargés (chargement ~30 s une fois). Erreurs (6/65 hors du top-3) : « journée de pilotage sur piste » (courses, rang 10), « la réparation coûte plus que la voiture » (plafond, rang 12), « clôture du voisin » (responsabilité civile, rang 10) et trois chocs par l'arrière classés vandalisme, incendie ou responsabilité civile avant C-01.

**Second avis** : une décision automatique dont la clause de garantie (C-01 ou C-02) n'est pas dans le top-3 de la recherche hybride part chez un gestionnaire (`clause_retrieval_mismatch`, C-03). Coût mesuré : avec le contrat de 30 clauses, **deux dossiers holdout honnêtes** (`CLM-HO-02`, `CLM-V2-01`) seraient envoyés en revue au lieu d'être payés automatiquement — une fausse alerte **sûre** (aucun paiement à tort). Avec le contrat du kit (5 clauses), aucune décision ne change sur les 4 cas du kit, les deux holdouts et la démo audio ; les 13 démos de l'application gardent leur résultat attendu.

![Étape 6 de l'application : les 30 clauses du contrat classées pour le dossier de la citadine](docs/screenshots/05-recherche-clauses.png)

*Étape 6 pour le dossier honnête de la citadine (voir « Application web ») : la recherche place « Vandalisme » en tête, trompée par « arraché » et « frotté », et « Dommages de collision » (C-01) en deuxième. L'arbitre cite C-01 ; elle est dans les 3 premières, donc le second avis confirme. Exemple réel d'un classement imparfait sans conséquence sur la décision.*

### Application web

`python -m vericlaim serve`, puis http://127.0.0.1:8000. 13 dossiers de démonstration classés (sinistres normaux, contradictions et fraude, refus, pièces manquantes) donnent tous le résultat attendu ; un dossier déposé par le formulaire suit le même pipeline. Chaque étape est cliquable, chaque citation renvoie à sa preuve ou à sa clause, les dossiers non décidés automatiquement arrivent dans la file de revue, où le gestionnaire tranche avec un motif écrit (un dossier ne peut pas être tranché deux fois). Les photos affichent les contours du modèle de dommages, avec une légende (type, confiance, part de la photo) et un lien vers la photo d'origine. Avertissement permanent : prototype sur données synthétiques, aucune décision d'assurance réelle.


Les captures suivent **une seule voiture**, la citadine de la photo ci-dessus, dans deux scénarios déclarés par le formulaire de l'application.

**Scénario 1 : déclaration honnête.** Formulaire, photo, devis synthétique de 1 650 €.

![Onglet « L'assuré déclare » : formulaire avec la photo et le devis](docs/screenshots/06-declaration.png)

*Onglet 1 : l'assuré décrit le choc (« pare-chocs avant arraché et rayé, aile enfoncée ») et joint la photo et le devis.*

![Étape 2, agent Photos : contours du modèle et preuve produite](docs/screenshots/02-agent-photos.png)

*Étape 2, agent Photos : le modèle local trace les dommages sur la photo et produit une preuve citable (types, confiances, gravité estimée).*

![Onglet « Le système instruit » : les 7 étapes et la décision couvert à 1 350 €](docs/screenshots/01-instruction-couvert.png)

*Onglet 2 : sept étapes vertes, couvert, 1 350 € (devis 1 650 € − franchise 300 €), décision qui cite C-01, C-05 et ses preuves.*

**Scénario 2 : même voiture, même photo, même devis, mais au téléphone l'assuré dit avoir été « percuté par derrière ».**

![Agent Appel : l'assuré situe le dommage à l'arrière](docs/screenshots/02-agent-appel.png)

*Étape 2, agent Appel : seules les répliques de l'assuré deviennent des preuves ; la zone citée est « arrière ».*

![Étape 4 : l'appel contredit le dossier écrit](docs/screenshots/03-controles.png)

*Étape 4 : le formulaire et le devis parlent de l'avant, l'appel de l'arrière. Le contrôle « Appel et dossier écrit » le signale.*

![Étape 7 : revue fraude, sans accusation, avec les preuves citées](docs/screenshots/04-decision-revue-fraude.png)

*Étape 7 : indéterminé, revue fraude (clause C-04). Le texte précise qu'un signal n'est pas une preuve de fraude.*

![Onglet « Le gestionnaire revoit » : file de revue](docs/screenshots/08-file-de-revue.png)

*Onglet 3 : le dossier attend un gestionnaire, qui approuve, refuse ou demande des pièces avec un motif écrit obligatoire.*

### Évaluation vision Gemini sur VehiDE (historique)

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

Interprétation honnête : sur ce split, Gemini signale toujours un dommage (attendu, sans vrai négatif ce n'est qu'un sanity check), localise grossièrement (IoU ~0,47–0,48, voir le biais ci-dessous) et reste **médiocre pour la sévérité fine** (43 % exact, 93 % à ±1). La décision de couverture ne dépend pas de la sévérité fine. Le prompt de l'agent image de production ne demande pas de bbox : la localisation n'a été mesurée qu'avec le prompt de l'évaluation (`eval/vehide_eval.py`). Cette limite a conduit à entraîner le modèle local (section précédente).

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

- Latence : ~1–5 ms/dossier pour les règles ; + ~15 ms par photo (modèle de dommages, GPU) ; + ~130 ms pour la recherche de clauses ; chargement des modèles ~30 s une fois par processus (l'application web les charge au démarrage). Avec Gemini (option) compter ~1–3 s par appel.
- Coût mesuré VehiDE : ~0,0001 USD/image (≈ 0,1 USD/1000 images, Gemini Flash) ; en mode déterministe le coût est quasi nul.
- Limites : PDF complexes (tableaux, scans image) non gérés (pypdf texte seul) ; extraction de champs par regex sur formats connus ; la seule persistance est la file de revue SQLite de la démo ; le modèle de dommages est faible sur les rayures et les bosses (mAP50 0,18 et 0,15), ne donne pas le côté du véhicule, et sa gravité est une règle non mesurée ; il a été entraîné sur des photos VehiDE (garages vietnamiens, voitures récentes) et peut être moins bon sur d'autres photos (nuit, gros plan, autres véhicules) ; la recherche de clauses classe mal certaines formulations (6/65 hors top-3) et son second avis envoie en revue 2 dossiers honnêtes sur 35 avec le contrat étendu ; un GPU est recommandé (sur CPU, compter ~1 s par recherche et ~0,3 s par photo). L'audio est lu via une transcription (`.vtt`/`.srt`) ; un enregistrement brut sans transcription est consigné « non transcrit » et ignoré (pas de modèle de transcription embarqué). La zone est lue par listes de mots, à l'écrit comme à l'oral.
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
- **Entraîner un vrai modèle sans attendre des heures** : un premier essai (modèle d'images CLIP figé + petite tête) a été abandonné car il ne donnait pas la position des dommages ; l'entraînement YOLO (~3 h) a tourné en arrière-plan pendant le reste du travail.
- **Découpage honnête du jeu de photos** : le découpage officiel de VehiDE mélange les photos d'une même voiture entre entraînement et validation ; redécoupage par voiture pour que le test porte sur des voitures jamais vues.
- Futures améliorations : transcription locale (Whisper) des enregistrements bruts ; modèle de dommages plus grand ou entraîné plus longtemps, et vue du véhicule (avant/arrière/côté) pour relier photo et zone déclarée ; masquage automatique des plaques sur les photos affichées ; extraction de la zone par un modèle de langage en sortie structurée ; détection de fraude par modèle (gradient boosting sur features extraites) ; OCR pour PDF scannés ; persistance Supabase, observabilité Langfuse.

## Vérifications avant remise

- [x] `pytest` : 174/174 tests verts sans clé API (tests des modèles locaux ignorés automatiquement si les poids ou le cache manquent)
- [x] Modèle de dommages mesuré une seule fois sur 1 372 photos de test ; recherche de clauses mesurée une seule fois sur 65 questions ; corrigés commités avant exécution
- [x] Application web : 13 démos conformes, déclaration et file de revue testées dans un navigateur
- [x] 4/4 cas synthétiques conformes aux attendus
- [x] 9 perturbations de `CLM-SYN-001` (dont injection de prompt et modèle indisponible, voir `results/perturbation-results.json`) ; les 7 historiques (police connue, `covered`/`automatic` sans perturbation), chacune avec l'état d'erreur de sa cause, vérifié par `tests/test_perturbations.py` et reporté dans `results/perturbation-results.json` : pièce déclarée absente → `invalid_input` (C-03, signal `missing_documents`) ; devis corrompu (binaire) → `extraction_failed` ; devis vide → `low_quality` ; image SVG corrompue → `extraction_failed` ; image SVG vide → `low_quality` (images : preuve « pièce non analysée », confiance 0,1, jamais « aucun dommage ») ; dates contradictoires → `needs_human_review` (incohérence `incident_date_after_declaration`) ; format non supporté (fichier présent) → `invalid_input`. Chaque pièce problématique devient une preuve citable (`ev-attachment-*`, `ev-doc-*-extraction-failed`, `ev-doc-*-low-quality`, `ev-image-*-unreadable`, `ev-image-*-low-quality`) que citent les signaux de fraude et la décision.
- [x] 0 citation invalide ; valideur testé unitairement et au niveau pipeline
- [x] `VeriClaim_Report.pdf` régénéré depuis ce `REPORT.md`
