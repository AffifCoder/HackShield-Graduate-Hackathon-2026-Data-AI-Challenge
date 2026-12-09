# VeriClaim — Rapport de projet

## Équipe

| Champ | Valeur |
| --- | --- |
| Nom de l'équipe (squad) | **AccessAI** |
| Branche de remise | `BRANCH_AccessAI` |
| Dépôt | Fork `AffifCoder/HackShield-Graduate-Hackathon-2026-Data-AI-Challenge` |
| Membres | Ismail Affif (ismailaffif4@gmail.com), Ilyass Ait Baali (Ilyasbaali02@gmail.com) |

## Description du projet

VeriClaim est un prototype de traitement de sinistres automobiles qui transforme un dossier de sinistre (formulaire JSON + photos de dommages + devis/PDF + police d'assurance) en **décision traçable et explicable** : couverte, non couverte, ou envoyée en revue humaine / revue fraude.

Le système produit un **EvidenceStore** structuré conforme au contrat JSON fourni (`contracts/evidence-store.schema.json`), calcule un **score de risque fraude explicable** et rend une décision dont **chaque citation est vérifiée** : toute citation pointant vers une preuve ou une clause inexistante est rejetée (`citation_invalid`) et le dossier part en revue humaine.

## Architecture et workflow

```
Dossier entrant (claim.json + pièces jointes)
   │
   ▼
Ingestion & validation ──► invalid_input / extraction_failed / unsupported_attachment
   │
   ▼
Agents spécialistes (code déterministe, parallélisables) :
   ├─ FormAgent      : champs du formulaire → ev-form-*
   ├─ DocumentAgent  : devis .txt/.pdf → montants, dates, zones (ev-doc-* ; ev-pdf-* si la pièce est déclarée `pdf`)
   ├─ ImageAgent     : SVG → heuristique vectorielle ; raster → vision Gemini
   ├─ PolicyAgent    : police → couvertures, franchise, validité (ev-contract-*)
   └─ ContractAgent  : clauses C-01..C-05 parsées et classées
   │
   ▼
EvidenceStore (validé avec Pydantic à l'exécution ; le schéma JSON est testé unitairement dans test_schemas.py)
   │
   ▼
ConsistencyChecker : dates, montants, type d'incident vs dommages vus,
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
Validation des citations → décision.json + letter.txt
```

**Déterministe vs probabiliste** : toute la chaîne de décision (ingestion, extraction, cohérence, fraude, arbitrage) est du code déterministe. Gemini n'intervient que pour l'analyse d'images raster (`--use-llm` / clé API) et la reformulation optionnelle de l'explication. Les tests et l'évaluation complète fonctionnent sans aucune clé API.

## Données utilisées et sources

| Donnée | Source | Licence |
| --- | --- | --- |
| `data/sample-claim/` (formulaire, 3 SVG de dommages, devis) | Fourni par le kit de départ | Synthétique, fourni |
| `data/synthetic-dataset/` (4 cas, polices, contrat, attendus) | Fourni par le kit de départ | Synthétique, fourni |
| VehiDE (13 945 photos, 32 000+ instances) | Kaggle `hendrichscullen/vehide-dataset-automatic-vehicle-damage-detection` | Apache 2.0 (indiquée sur la page) — téléchargement local, **non commité** (gitignoré, volume ~2,35 Go) |

Aucune donnée personnelle réelle n'est utilisée ni commitée.

## Modèles, algorithmes et technologies

- **Langage** : Python 3.9, `pydantic` (schémas), `jsonschema` (validation contrat), `pytest`, `pypdf`, `Pillow`.
- **Agent vision** : parsing structurel SVG (formes, couleurs de dommage, textes embarqués) ; pour les images raster, **Gemini** (`google-genai`) avec prompt JSON structuré. Modèle par défaut `gemini-flash-lite-latest` ; l'évaluation VehiDE a utilisé une rotation de modèles (`flash-lite-latest`, `3.5-flash-lite`, `3-flash-preview`, `3.1-flash-lite-preview`) car le free tier Gemini est limité à ~20 requêtes/jour/modèle. Sans clé API, l'image raster produit une preuve honnête « non analysée » (confiance 0.2) au lieu d'une invention.
- **RAG contractuel** : chunking des clauses `## Clause C-XX`, retrieval par recouvrement de tokens (déterministe) — les clauses citées sont ensuite vérifiées par `validate_citations`. Le retrieval par tokens (contract_agent.retrieve()) est implémenté pour extensibilité mais non utilisé sur le jeu synthétique restreint (C-01..C-05) ; toutes les clauses sont chargées.
- **Fraude** : modèle additif à 6 familles de signaux (retard de déclaration, écart montant déclaré/devis, pièces manquantes, contradictions de dates, description vague, montant élevé) avec seuils low < 0.3 / review < 0.6 / high ≥ 0.6.
- **Arbitre** : règles déterministes — exclusions de garantie (C-02), exigence de preuve (C-03), revue fraude (C-04), franchise (C-05), fenêtre de validité (C-01). Garde de sécurité : aucune décision `automatic` sans police trouvée dans `policies.json`, contrat contenant au moins une clause, type de sinistre connu, et au moins une clause **et** une preuve citées ; sinon `undetermined` / `human_review`. Le validateur rejette aussi une liste de citations vide ou sans preuve `ev-`.

## Modifications apportées au projet de départ

Le dépôt initial ne contenait que la documentation et les données. Ajouts :

- Package `vericlaim/` complet (~10 modules) : `ingest`, `schemas`, `evidence_store`, `consistency`, `fraud`, `arbiter`, `letter`, `orchestrator`, `__main__` (CLI), `agents/` (form, document, image, policy, contract, llm).
- `eval/run_synthetic.py`, `eval/perturbation.py`, `eval/vehide_eval.py` (prêt pour VehiDE).
- `tests/` : 60 tests pytest.
- `results/` : sorties réelles par cas + `synthetic-metrics.json` + `example-decision.json` + `perturbation-results.json`.
- README enrichi (installation, utilisation, choix techniques).
- `.gitignore` : exclusions `.env`, `.venv`, et tout le contenu de `data/vehide/` (images, archives, annotations).

Aucun fichier fourni (contrats, données, docs d'origine) n'a été modifié.

## Cas de test et protocole expérimental

Protocole : exécution du pipeline complet (`python -m vericlaim run`) sur les 4 cas de `data/synthetic-dataset/`, comparaison automatique avec `expected-results.json` (décision, routage, bande de fraude, citations requises), plus 5 perturbations de `CLM-SYN-001` (pièce manquante, document corrompu, image SVG corrompue, dates contradictoires, pièce non supportée), testées par `tests/test_perturbations.py`. 60 tests unitaires/intégration en plus. Mode heuristique (sans LLM) pour la reproductibilité.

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

Interprétation honnête : le modèle de vision Gemini est **bon pour détecter qu'un dommage existe et son emplacement approximatif (IoU ~0,48), mais médiocre pour la sévérité fine** (43 % exact, 93 % à ±1). C'est cohérent avec l'usage prévu : l'agent image produit des preuves de présence/localisation de dommage ; la décision de couverture ne dépend pas de la sévérité fine. Une classification dédiée (YOLO/segmentation fine-tunée sur les 7 classes VehiDE) est la piste d'amélioration évidente.

La clé Gemini était disponible (`gemini_available: true` dans le JSON), mais le quota free-tier (~20 requêtes/jour/modèle) a imposé une rotation de modèles entre batches — d'où la variance des métriques entre runs : deux exécutions ont donné sévérité exacte 43,3–46,4 % et IoU moyen 0,48–0,50 (n = 14–16 bbox retournées). Les chiffres du tableau correspondent au run reporté dans `results/vehide-eval.json`.

**Biais de l'IoU** : l'IoU est calculé après rognage des coordonnées prédites dans [0,1]. Sur les 16 bbox évaluées, 3 (renvoyées en pixels ou en 0-1000) deviennent plein cadre par ce rognage et 4 autres sont des plein cadre renvoyés tels quels par le modèle ; 14 des 30 images n'ont pas d'IoU (coordonnées incohérentes). Sur les 13 bbox renvoyées nativement en [0,1], l'IoU moyen est de 0,466 : la valeur 0,481 est donc légèrement optimiste et doit être lue comme un ordre de grandeur, pas comme une mesure de localisation fiable.

### Exemples

- **Prédiction correcte** — `CLM-SYN-001` : `covered`, route `automatic`, fraude 0.10, éligible 1 550 EUR (devis 1 850 − franchise 300), citations `C-01, C-05` + preuves formulaire/devis.
- **Revue humaine justifiée** — `CLM-SYN-002` : pièce de devis absente → `undetermined`/`human_review`, citation `C-03`, sans invention de conclusion.
- **Revue fraude** — `CLM-SYN-003` : score 0.95 avec 5 signaux explicables (écart de 430 % entre montant déclaré et devis, document antérieur à l'incident, description vague, montant élevé, date de déclaration absente) → `fraud_review`, citations `C-01, C-04`. Aucun accusé automatique.
- **Exclusion** — `CLM-SYN-004` : `mechanical_failure` non couverte → `not_covered`, citation `C-02`, fraude basse 0.10.
- **Rejet observé** — `tests/test_arbiter_guard.py` injecte une citation fabriquée (`ev-fabricated-xyz`) puis une liste de citations vide dans la sortie de l'arbitre : les deux sont rejetées (`citation_invalid`, route `human_review`).
- **Dossier démo** — `CLM-DEMO-001` référence la police `POL-SYN-001`, absente de `policies.json` : la garde de sécurité refuse la décision automatique → `undetermined` / `human_review` (`results/example-decision.json`).

### Performance fraude

Sur le jeu de développement : précision/rappel non significatifs (4 cas, 1 positif fraude) — honnêtement rapporté comme **non mesuré** à cette échelle. Les signaux sont néanmoins tous traçables et le seuil de revue est explicite. Faux positifs discutés : le signal `document_predates_incident` peut se déclencher sur un devis générique réutilisé entre dossiers (observé sur les cas synthétiques) ; il est donc désactivé pour les périls non couverts et n'agit qu'en corroboration.

### Précision décision et taux de revue

100 % sur le jeu de dev (4 cas) — à nuancer : jeu minuscule, labels visibles, résultats = borne supérieure optimiste. Le taux de revue humaine de 50 % est volontairement conservateur (C-03 impose la revue dès qu'une pièce manque).

### Temps de traitement, coût, limites

- Latence : ~1–5 ms/dossier en mode heuristique ; avec Gemini (vision + reformulation) compter ~1–3 s/appel modèle.
- Coût mesuré VehiDE : ~0,0001 USD/image (≈ 0,1 USD/1000 images, Gemini Flash) ; en mode déterministe le coût est quasi nul.
- Limites : parsing SVG limité aux illustrations vectorielles ; PDF complexes (tableaux, scans image) non gérés (pypdf texte seul) ; extraction de champs par regex sur formats connus ; pas de base de données/persistance ; évaluation VehiDE limitée à 30 images et à une sévérité dérivée (proxy du nombre de régions), sans classification fine des 7 classes ; contrat limité aux 5 clauses synthétiques ; quota free-tier Gemini (~20 req/jour/modèle) imposant une rotation de modèles et une variance des métriques vision entre runs ; l'état `low_quality` est défini dans le schéma mais n'est émis par aucun chemin actuel (un document illisible produit `extraction_failed`, aucun seuil de qualité d'image n'est implémenté). Les pièces audio passent l'ingestion mais aucun agent ne les analyse. Deux modalités effectives : formulaire (JSON) + documents (text/PDF). L'analyse d'image est structurelle (SVG) ; la vision raster nécessite Gemini. Sans clé, l'agent image produit une preuve 'non analysée' (confiance 0.2).

## Défis rencontrés et améliorations futures

- **Format dual des claims** (sample vs synthetic) → normalisation dans `ingest`.
- **Faux positifs de dates** : le devis synthétique partagé entre cas déclenche `document_predates_incident` → gating par type de peril + poids corroborant.
- **Citations hallucinations** : double garde — l'arbitre ne cite que des IDs existants **et** `validate_citations` rejette toute sortie invalide.
- Futures améliorations : embeddings pour le retrieval contractuel, détection de fraude par modèle (gradient boosting sur features extraites), OCR pour PDF scannés, classification des classes de dommages VehiDE (7 classes annotées) avec un modèle dédié (YOLO/segmentation) plutôt que Gemini, persistance Supabase, observabilité Langfuse, interface de revue humaine, gestion du rate-limit Gemini (file d'attente + rotation de modèles déjà implémentée dans l'eval).

## Vérifications avant remise

- [x] `pytest` : 60/60 tests verts sans clé API
- [x] 4/4 cas synthétiques conformes aux attendus
- [x] 5 perturbations de `CLM-SYN-001` (police connue, `covered`/`automatic` sans perturbation), chacune avec un état propre vérifié par `tests/test_perturbations.py` et reporté dans `results/perturbation-results.json` : pièce manquante → `human_review` (C-03, signal `missing_documents`) ; devis corrompu → `extraction_failed` ; image SVG illisible → `extraction_failed`, preuve « pièce non analysée » (confiance 0,1, jamais « aucun dommage ») ; dates contradictoires → `human_review` (incohérence `incident_date_after_declaration`) ; pièce de format non supporté (fichier présent) → `unsupported_attachment`. Chaque pièce problématique devient une preuve citable (`ev-attachment-*`, `ev-doc-*-extraction-failed`, `ev-image-*-unreadable`) que citent les signaux de fraude et la décision.
- [x] 0 citation invalide ; valideur testé unitairement
