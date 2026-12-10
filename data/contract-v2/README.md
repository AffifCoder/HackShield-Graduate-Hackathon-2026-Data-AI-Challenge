# Contrat étendu et questions de recherche (synthétiques)

Jeu créé pour mesurer la **recherche de clauses** (RAG) de VeriClaim.

## Contenu

- `auto-policy-extended.md` : contrat fictif de **30 clauses** en français
  (garanties, exclusions, procédure). Les clauses **C-01 à C-05 reprennent sans
  changement de sens** les cinq clauses du contrat du kit, pour que les règles de
  l'arbitre restent valides.
- `retrieval-queries.json` : **30 questions** formulées comme un assuré les
  écrirait, avec la clause attendue (`expected`) et, quand une autre clause est
  défendable, les clauses acceptées (`acceptable`).

## Protocole

- Les questions évitent volontairement les mots exacts de la clause attendue
  (« tracter » pour remorquage, « gazole » pour carburant inadapté, « sans avoir
  le droit de conduire » pour sans permis) : on mesure la compréhension, pas la
  recopie de mots.
- Le contrat, les questions et le corrigé sont **commités avant toute exécution**
  de la recherche, comme les jeux holdout.
- Mesures : clause attendue en 1re position (top-1), dans les 3 premières
  (top-3), et rang moyen réciproque (MRR), pour BM25 seul et pour BM25 + modèles.
- Les 35 dossiers holdout servent aussi de questions (type + description) : la
  clause de garantie attendue est C-01 pour une collision ou un accident, C-02
  pour une panne mécanique.

Données entièrement fictives : aucune personne, aucun assureur, aucun contrat réel.
