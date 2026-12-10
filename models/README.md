# Modèles entraînés

## damage-yolo11s-seg.pt (20 Mo)

Modèle de dommages automobiles **YOLO11s-seg** (Ultralytics), entraîné par
l'équipe sur **VehiDE** (Kaggle, licence Apache 2.0) avec
`scripts/vehide_to_yolo.py` puis `scripts/train_yolo.py` (40 époques, 640 px).

- 7 types de dommages : rayure, bosse, fissure, pièce manquante, phare/feu cassé,
  perforation, vitre brisée.
- Mesuré **une seule fois** sur 1 372 photos de test (voitures jamais vues) :
  mAP50 contour 0,366 ; détail dans `results/yolo-test-report.md`.
- Le fichier contient uniquement les poids du réseau : **aucune photo** du jeu
  VehiDE n'est redistribuée (ces photos contiennent des plaques
  d'immatriculation et ne doivent jamais être commitées).
- Utilisé par `vericlaim/vision/damage_model.py`. Pour le désactiver :
  `VERICLAIM_DAMAGE_MODEL=off`.
