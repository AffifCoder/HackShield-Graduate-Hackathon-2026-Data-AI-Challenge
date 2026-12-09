# VeriClaim Hackathon

VeriClaim est un prototype de tri et d'arbitrage de sinistres d'assurance. Le systeme recoit un dossier de sinistre automobile et produit une decision traceable, un score de risque de fraude et un projet de lettre.

Ce depot est le kit de depart des equipes. Il contient le sujet, le perimetre recommande, les contrats d'echange, un dossier de demonstration et la grille d'evaluation.

## Implementation de l'equipe AccessAI

Le prototype complet est dans le package `vericlaim/` (Python 3.9+, aucune dependance cloud obligatoire) :

```text
claim.json + pieces jointes
  -> ingest/validation (invalid_input : dossier illisible, piece absente,
     format non supporte)
  -> agents specialistes : formulaire, document/PDF, image (SVG heuristique
     ou vision Gemini), police -> EvidenceStore
  -> controleur de coherence + score de fraude explicable
  -> clauses du contrat (C-01..C-05) -> arbitre aveugle
  -> decision couverte / non couverte / revue humaine + lettre

etats d'erreur par cause : invalid_input | extraction_failed (fichier non
analysable ou EvidenceStore invalide) | low_quality (fichier lisible sans
contenu exploitable) | citation_invalid | needs_human_review (revue sans
cause plus specifique)
```

### Installation

```bash
python3 -m venv .venv
source .venv/bin/activate        # Windows : .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env             # optionnel : GOOGLE_API_KEY pour Gemini
```

### Utilisation

```bash
# dossier complet (sample-claim)
python -m vericlaim run data/sample-claim --out results/demo

# cas du dataset synthetique
python -m vericlaim run data/synthetic-dataset/claims.json --claim-id CLM-SYN-001

# tests (aucune cle API requise)
pytest

# evaluation des 4 cas + perturbations
python eval/run_synthetic.py
python eval/perturbation.py
```

Sorties produites : `evidence-store.json`, `decision.json`, `letter.txt`.
Toutes les decisions citent des `evidence_id` et clauses `C-XX` verifiables ;
une citation invalide est rejetee (`citation_invalid`) et envoyee en revue.

### Choix techniques

- **Deterministe par defaut** : tout le pipeline fonctionne sans cle API.
  Gemini n'est utilise que pour l'analyse d'images raster et la reformulation
  optionnelle de l'explication (`--use-llm`).
- **Arbitre aveugle** : `arbiter.decide()` ne recoit que l'EvidenceStore et
  les clauses du contrat, jamais les pieces brutes.
- **Fraude explicable** : score additif 0-1, chaque signal a un poids, une
  explication et les `evidence_id` qui le fondent.

### Resultats mesures

Voir `results/synthetic-metrics.json` : 4/4 cas conformes aux resultats
attendus (decision, routage, bande de fraude, citations requises),
latence moyenne ~5 ms par dossier en mode heuristique.

## Demarrage rapide (kit de depart)

1. Lire [BRIEF.md](BRIEF.md), puis choisir un niveau d'ambition.
2. Prendre connaissance du contrat [contracts/evidence-store.schema.json](contracts/evidence-store.schema.json).
3. Executer la chaine sur [data/sample-claim](data/sample-claim/).
4. Mesurer le resultat avec [EVALUATION.md](EVALUATION.md).
5. Pour noter les equipes, suivre [EVALUATOR_GUIDE.md](EVALUATOR_GUIDE.md).
6. Completer [SUBMISSION.md](SUBMISSION.md) avant la soutenance.
7. Pour le workflow des branches et les acces directs, suivre [COLLABORATION.md](COLLABORATION.md).
8. Pour les resultats et metriques a fournir, suivre [RESULTS_EXPECTATIONS.md](RESULTS_EXPECTATIONS.md).

## Travail demande aux equipes

Construire un prototype qui transforme un dossier de sinistre automobile en decision exploitable et verifiable.

Le prototype doit au minimum :

- recevoir et valider un dossier de sinistre ;
- analyser au moins deux modalites, par exemple formulaire + image ou formulaire + document ;
- produire des conclusions structurees dans l'EvidenceStore ;
- rechercher les clauses pertinentes du contrat et citer les preuves utilisees ;
- calculer un score de risque de fraude avec des signaux explicables ;
- prendre une decision ou orienter le dossier vers une revue humaine ;
- gerer au moins un fichier manquant, une information contradictoire ou une sortie invalide ;
- fournir une demonstration, des tests et des mesures ;
- documenter les choix techniques, les limites, la latence et le cout estime.

Les equipes peuvent choisir le niveau de base, intermediaire ou avance decrit dans [BRIEF.md](BRIEF.md). Elles doivent privilegier une chaine complete et mesuree plutot qu'une couverture superficielle de toutes les modalites.

## Dataset principal recommande

Le projet recommande **VehiDE** pour l'analyse des dommages automobiles. Il contient environ 13 945 photos haute resolution et plus de 32 000 instances annotees. La page du dataset indique une licence Apache 2.0. Les instructions de telechargement reproductibles sont dans [data/vehide/README.md](data/vehide/README.md).

Les images ne sont pas incluses dans GitHub en raison de leur taille ; chaque equipe les telecharge localement.

Le pack de cas synthetiques inclut aussi des declarations, polices, clauses de contrat et resultats attendus pour tester le flux complet : [data/synthetic-dataset/README.md](data/synthetic-dataset/README.md).



## Principes non negociables

- Les donnees de demonstration sont synthetiques : ne jamais deposer de donnees personnelles reelles.
- L'arbitre ne lit que l'EvidenceStore, jamais les pieces brutes.
- Toute affirmation de decision doit citer un `evidence_id` existant.
- Une sortie invalide doit etre rejetee explicitement et rester observable.
- Les secrets restent dans un fichier `.env` local et ne sont jamais commites.

## Structure

```text
BRIEF.md                 Sujet et objectifs
ARCHITECTURE.md          Architecture cible et flux de demo
DATASETS.md              Donnees autorisees et regles de confidentialite
EVALUATION.md            Mesures et grille de notation
SUBMISSION.md            Checklist de rendu des equipes
EVALUATOR_GUIDE.md       Procedure de notation commune
contracts/               Contrats JSON de l'interface entre agents
data/sample-claim/       Dossier synthetique de demonstration
data/synthetic-dataset/  Cas, polices et contrat synthetiques
data/vehide/             Instructions pour le dataset image principal
```

## Services optionnels

Une implementation locale est acceptable. Les services suivants sont facultatifs : un fournisseur LLM, Supabase pour la persistance et Langfuse pour la tracabilite. Les equipes doivent documenter leurs choix et les limites de leur prototype.

## Licence des donnees

Chaque equipe doit verifier la licence des jeux de donnees externes utilises et l'indiquer dans sa presentation. Le dossier `data/sample-claim` est synthetique et fourni uniquement pour la demonstration.