# Modèle de dommages YOLO : mesure unique sur le jeu de test VehiDE

- **Date (UTC)** : `2026-12-10T17:55:59+00:00`
- **Modèle** : YOLO11s-seg entraîné sur VehiDE (`runs\vehide\s40\weights\best.pt`), images 640 px
- **Jeu de test** : 1 372 photos (1 373 dans le découpage, 1 fichier corrompu ignoré), 3 982 dommages annotés, de voitures jamais vues à l'entraînement ni pour choisir le modèle (découpage par voiture, voir `scripts/vehide_to_yolo.py`)
- **Mesuré une seule fois** : le script refuse de réécrire ce rapport sans `--force`.

## Résultat global

| Mesure | Contour (masque) | Boîte |
| --- | ---: | ---: |
| mAP50 | **0.366** | 0.400 |
| mAP50-95 | 0.196 | 0.250 |
| Précision | 0.476 | 0.499 |
| Rappel | 0.379 | 0.400 |

Vitesse (GPU RTX 4060 portable, par photo) : préparation 3.12 ms, modèle 8.37 ms, post-traitement 3.1 ms.

## Par type de dommage

| Type | Dommages dans le test | mAP50 contour | mAP50 boîte | Précision | Rappel |
| --- | ---: | ---: | ---: | ---: | ---: |
| vitre brisée (`broken_glass`) | 222 | **0.757** | 0.797 | 0.764 | 0.733 |
| pièce manquante (`missing_part`) | 292 | **0.640** | 0.667 | 0.621 | 0.620 |
| perforation (`puncture`) | 326 | **0.389** | 0.399 | 0.485 | 0.414 |
| fissure / déchirure (`crack`) | 704 | **0.225** | 0.237 | 0.375 | 0.246 |
| phare / feu cassé (`broken_lamp`) | 314 | **0.219** | 0.305 | 0.399 | 0.299 |
| rayure (`scratch`) | 1418 | **0.177** | 0.218 | 0.347 | 0.188 |
| bosse (`dent`) | 707 | **0.152** | 0.174 | 0.342 | 0.153 |

## Lecture

- **mAP50** : un dommage compte comme trouvé si le contour prédit recouvre au moins 50 % du contour annoté et que le type est juste ; 1 = parfait.
- La matrice de confusion produite par Ultralytics compte aussi les détections très peu sûres (confiance 0,001) : elle n'est pas représentative de l'application et n'est pas commentée ici.
- Ce score mesure la **détection** sur des photos VehiDE. Il ne mesure ni la gravité ni le coût : dans VeriClaim, le modèle produit des preuves (type, zone, surface) que l'arbitre combine avec le devis et le contrat.
