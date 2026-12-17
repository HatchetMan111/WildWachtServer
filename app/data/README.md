# SpeciesNet-Daten (Release 20260609)

Diese Dateien stammen aus Googles [SpeciesNet](https://github.com/google/cameratrapai)
(Apache-2.0, Copyright Google LLC) und werden unverändert mitgeliefert:

- `labels_speciesnet_v4.0.3b.txt` – Labels des Whole-Image-Klassifikators v4.0.3b
  (aus <https://huggingface.co/sasakiuri/speciesnet-v4.0.3b-onnx>, Apache-2.0)
- `taxonomy_release.20260609.txt.gz` – Taxonomie (komprimiert)
- `geofence_release.20260609.json.gz` – Geofencing-Regeln (komprimiert)

Das ONNX-Modell selbst (`speciesnet-v4.0.3b-full_image.onnx`, ~215 MB) wird beim
ersten Start von HuggingFace geladen und nicht im Repository mitgeführt.
