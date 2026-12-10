# Recherche de clauses : mesure unique (BM25 seul vs BM25 + modèles)

- **Date (UTC)** : `2026-12-10T18:48:20+00:00`
- **Contrat** : `data\contract-v2\auto-policy-extended.md` (30 clauses, fictif)
- **Modèles** : `BAAI/bge-m3` (recherche par le sens) et `BAAI/bge-reranker-v2-m3` (reclassement), fusion des classements BM25 et bge-m3 par rang réciproque (k = 60), puis reclassement des 8 premiers.
- **Questions** : 30 questions écrites comme un assuré, corrigé commité avant toute exécution (`data/contract-v2/`), et les 35 dossiers holdout (clause de garantie attendue : C-01 collision/accident, C-02 panne).
- **Mesuré une seule fois** : aucun réglage n'a été fait sur ces questions.

## Résultats

| Méthode / jeu | Questions | Top-1 | Top-1 (alternatives acceptées) | Top-3 | MRR |
| --- | ---: | ---: | ---: | ---: | ---: |
| BM25 seul · 30 questions | 30 | 37% | 47% | 60% | 0.52 |
| BM25 seul · 35 dossiers holdout | 35 | 6% | 6% | 71% | 0.34 |
| BM25 seul · total | 65 | 20% | 25% | 66% | 0.42 |
| BM25 + bge-m3 + reranker · 30 questions | 30 | 80% | 80% | 87% | 0.85 |
| BM25 + bge-m3 + reranker · 35 dossiers holdout | 35 | 66% | 66% | 94% | 0.80 |
| BM25 + bge-m3 + reranker · total | 65 | 72% | 72% | 91% | 0.82 |

Temps médian par recherche : BM25 1.0 ms, hybride 133.3 ms (GPU RTX 4060 portable, modèles déjà chargés).

## Détail des 30 questions

| Question | Attendue | BM25 : 1re (rang attendue) | Hybride : 1re (rang attendue) |
| --- | --- | --- | --- |
| R-01 On a forcé la portière pendant la nuit et la voiture a dispa | C-06 | ✗ C-18 (8) | ✓ C-06 (1) |
| R-02 Un gravillon projeté par un camion a fendu le pare-brise sur | C-08 | ✓ C-08 (1) | ✓ C-08 (1) |
| R-03 Quelqu'un a griffé toute la carrosserie avec une clé et cass | C-09 | ✓ C-09 (1) | ✓ C-09 (1) |
| R-04 Le moteur a pris feu après un problème de fils électriques,  | C-10 | ✓ C-10 (1) | ✓ C-10 (1) |
| R-05 La rivière a débordé et l'eau est montée jusqu'aux sièges ;  | C-11 | ✗ C-17 (12) | ✓ C-11 (1) |
| R-06 Pendant l'orage, des grêlons ont cabossé le capot et le toit | C-12 | ✗ C-18 (14) | ✓ C-12 (1) |
| R-07 Un sanglier a surgi de la forêt et je l'ai percuté de face. | C-13 | ~ C-01 (13) | ✓ C-13 (1) |
| R-08 En sortant du supermarché, l'aile était enfoncée et l'auteur | C-14 | ✗ C-12 (15) | ✓ C-14 (1) |
| R-09 J'ai embouti l'arrière de la voiture devant moi au feu rouge | C-01 | ✗ C-08 (2) | ✗ C-09 (4) |
| R-10 Le moteur a lâché sur la route alors qu'il n'y avait eu aucu | C-02 | ✗ C-13 (3) | ✓ C-02 (1) |
| R-11 Ma voiture ne démarrait plus et j'ai dû la faire tracter jus | C-17 | ✓ C-17 (1) | ✓ C-17 (1) |
| R-12 Pendant que ma voiture est au garage après l'accident, il me | C-18 | ✗ C-17 (2) | ✓ C-18 (1) |
| R-13 On a brisé la vitre et volé mon ordinateur portable posé sur | C-19 | ~ C-08 (2) | ✓ C-19 (1) |
| R-14 J'ai égaré mes clés de voiture pendant une randonnée. | C-20 | ✓ C-20 (1) | ✓ C-20 (1) |
| R-15 J'ai mis du gazole dans une voiture qui roule à l'essence. | C-21 | ✗ C-18 (21) | ✓ C-21 (1) |
| R-16 Le conducteur avait bu plusieurs verres avant l'accident ; l | C-22 | ✗ C-16 (2) | ✓ C-22 (1) |
| R-17 Mon fils de 16 ans a pris la voiture sans avoir le droit de  | C-23 | ✓ C-23 (1) | ✓ C-23 (1) |
| R-18 Les dégâts sont arrivés pendant une journée de pilotage sur  | C-24 | ✗ C-18 (25) | ✗ C-01 (10) |
| R-19 Les pneus étaient lisses et les plaquettes finies ; le garag | C-25 | ✓ C-25 (1) | ✓ C-25 (1) |
| R-20 L'assuré a lui-même mis le feu à son véhicule pour toucher l | C-26 | ✗ C-18 (2) | ✗ C-15 (2) |
| R-21 J'utilisais la voiture pour livrer des repas le soir, ce n'é | C-27 | ✗ C-16 (2) | ✓ C-27 (1) |
| R-22 Les voleurs ont arraché l'écran du tableau de bord et les ja | C-07 | ✓ C-07 (1) | ✓ C-07 (1) |
| R-23 Je n'ai encore ni photo ni devis à vous envoyer. | C-03 | ✗ C-04 (4) | ✓ C-03 (1) |
| R-24 Combien vais-je payer de ma poche sur la réparation ? | C-05 | ✓ C-05 (1) | ✓ C-05 (1) |
| R-25 L'assureur veut faire examiner la voiture par un spécialiste | C-29 | ✓ C-29 (1) | ✓ C-29 (1) |
| R-26 Je déclare l'accident seulement maintenant, trois semaines a | C-28 | ✗ C-27 (5) | ✓ C-28 (1) |
| R-27 La réparation coûte plus cher que ce que vaut la voiture. | C-30 | ✗ C-05 (30) | ✗ C-05 (12) |
| R-28 La date du devis et l'histoire racontée ne collent pas du to | C-04 | ✓ C-04 (1) | ✓ C-04 (1) |
| R-29 J'ai été blessé au cou lors du choc. | C-16 | ✗ C-13 (16) | ✗ C-13 (2) |
| R-30 J'ai abîmé la clôture du voisin en reculant. | C-15 | ~ C-01 (15) | ✗ C-09 (10) |

## Erreurs de la recherche hybride (clause attendue hors du top-3)

- `R-09` « J'ai embouti l'arrière de la voiture devant moi au feu rouge. » : attendue C-01 (rang 4), trouvées C-09, C-15, C-10
- `R-18` « Les dégâts sont arrivés pendant une journée de pilotage sur piste. » : attendue C-24 (rang 10), trouvées C-01, C-02, C-09
- `R-27` « La réparation coûte plus cher que ce que vaut la voiture. » : attendue C-30 (rang 12), trouvées C-05, C-04, C-07
- `R-30` « J'ai abîmé la clôture du voisin en reculant. » : attendue C-15 (rang 10), trouvées C-09, C-14, C-01
- `CLM-HO-02` « collision. Vehicule percute a l'arriere par un tiers a un feu rouge. » : attendue C-01 (rang 4), trouvées C-15, C-10, C-09
- `CLM-V2-01` « accident. Embouti a l'avant dans un bouchon, le vehicule devant a freine. » : attendue C-01 (rang 11), trouvées C-16, C-17, C-29

## Lecture

- La recherche **ne décide pas** : dans VeriClaim, elle sert de second avis. Une décision automatique dont la clause de garantie n'est pas dans le top-3 de la recherche hybride part chez un gestionnaire.
- ✓ = clause attendue en 1re position ; ~ = une alternative acceptée en 1re position ; ✗ = autre clause en 1re position.
