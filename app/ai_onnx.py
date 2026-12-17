"""Schneller SpeciesNet-Backend auf Basis von ONNX Runtime.

Nutzt das Whole-Image-Modell SpeciesNet v4.0.3b (Google, Apache-2.0) als
ONNX-Export (sasakiuri/speciesnet-v4.0.3b-onnx auf HuggingFace). Das Modell
braucht keinen MegaDetector und läuft auch auf schwachen CPUs ohne AVX/AVX2
in wenigen Sekunden pro Bild.

Enthalten sind die Labels, Taxonomie und Geofencing-Regeln des SpeciesNet-
Releases 20260609 (Copyright Google LLC, Apache-2.0); die Geofencing-Logik
ist eine kompakte Adaption aus `speciesnet/geofence_utils.py`.
"""
from __future__ import annotations

import gzip
import json
import logging
import os
import time
import urllib.request
from pathlib import Path
from typing import Any

from .species import parse_taxonomy_class

log = logging.getLogger("wildwacht.ai.onnx")

IMG_SIZE = 480
MAX_CROP_RATIO = 0.3
MAX_CROP_SIZE = 400
TOP_K = 5  # entspricht NUM_CLASSIFICATIONS_FOR_ENSEMBLE in SpeciesNet

DATA_DIR = Path(__file__).resolve().parent / "data"
LABELS_FILE = DATA_DIR / "labels_speciesnet_v4.0.3b.txt"
TAXONOMY_FILE = DATA_DIR / "taxonomy_release.20260609.txt.gz"
GEOFENCE_FILE = DATA_DIR / "geofence_release.20260609.json.gz"

DEFAULT_REPO = "sasakiuri/speciesnet-v4.0.3b-onnx"
DEFAULT_MODEL_FILENAME = "speciesnet-v4.0.3b-full_image.onnx"
DEFAULT_HF_ENDPOINT = "https://huggingface.co"
MIN_MODEL_BYTES = 50_000_000
MODEL_SHA256 = "7d345ad09a2132910e6e811c8ccd9c2b08967fe5cb42b0c2213068fd863986f5"

# Feste Taxonomie-Labels aus speciesnet/constants.py (Release 20260609).
_BLANK = "f1856211-cfb7-4a5b-9158-c0f72fd09ee6;;;;;;blank"
_ANIMAL = "1f689929-883d-4dae-958c-3d57ab5b6c16;;;;;;animal"
_HUMAN = (
    "990ae9dd-7a59-4344-afcb-1b7b21368000;mammalia;primates;hominidae;homo;"
    "sapiens;human"
)
_VEHICLE = "e2895ed5-780b-48f6-8a11-9e27cb594511;;;;;;vehicle"
_UNKNOWN = (
    "f2efdae9-efb8-48fb-8a91-eccf79ab4ffb;no cv result;no cv result;"
    "no cv result;no cv result;no cv result;no cv result"
)


def softmax(values: Any) -> list[float]:
    import numpy as np

    arr = np.asarray(values, dtype=np.float64)
    arr = arr - float(arr.max())
    exp = np.exp(arr)
    probs = exp / float(exp.sum())
    return [float(x) for x in probs]


def load_labels(path: Path = LABELS_FILE) -> list[str]:
    return [
        line.strip()
        for line in Path(path).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def taxa_from_label(label: str) -> str:
    parts = label.split(";")
    if len(parts) != 7:
        return ""
    return ";".join(parts[1:6])


def _open_text(path: Path):
    path = Path(path)
    if path.suffix == ".gz":
        return gzip.open(path, "rt", encoding="utf-8")
    return open(path, encoding="utf-8")


def load_taxonomy_map(path: Path = TAXONOMY_FILE) -> dict[str, str]:
    """Taxonomie-Map (Taxa-String → vollständiges Label) wie in SpeciesNet."""
    with _open_text(path) as fp:
        labels = [line.strip() for line in fp if line.strip()]
    taxonomy_map = {taxa_from_label(label): label for label in labels}
    for label in (_BLANK, _VEHICLE, _UNKNOWN):
        taxonomy_map.pop(taxa_from_label(label), None)
    for label in (_HUMAN, _ANIMAL):
        taxonomy_map[taxa_from_label(label)] = label
    return taxonomy_map


def load_geofence_map(path: Path = GEOFENCE_FILE) -> dict:
    with _open_text(path) as fp:
        return json.load(fp)


def get_ancestor_at_level(
    label: str, taxonomy_level: str, taxonomy_map: dict[str, str]
) -> str | None:
    parts = label.split(";")
    if len(parts) != 7:
        return None
    if taxonomy_level == "species":
        ancestor_parts = parts[1:6]
        if not ancestor_parts[4]:
            return None
    elif taxonomy_level == "genus":
        ancestor_parts = parts[1:5] + [""]
        if not ancestor_parts[3]:
            return None
    elif taxonomy_level == "family":
        ancestor_parts = parts[1:4] + ["", ""]
        if not ancestor_parts[2]:
            return None
    elif taxonomy_level == "order":
        ancestor_parts = parts[1:3] + ["", "", ""]
        if not ancestor_parts[1]:
            return None
    elif taxonomy_level == "class":
        ancestor_parts = parts[1:2] + ["", "", "", ""]
        if not ancestor_parts[0]:
            return None
    elif taxonomy_level == "kingdom":
        ancestor_parts = ["", "", "", "", ""]
        if not parts[1] and label != _ANIMAL:
            return None
    else:
        return None
    return taxonomy_map.get(";".join(ancestor_parts))


def should_geofence_animal_classification(
    label: str,
    country: str | None,
    geofence_map: dict,
    enable_geofence: bool = True,
) -> bool:
    if not enable_geofence or not country:
        return False
    country = country.upper()
    if len(country) != 3:
        return False
    full_class_string = taxa_from_label(label)
    if not full_class_string or full_class_string not in geofence_map:
        return False
    rule = geofence_map[full_class_string]
    allow_countries = rule.get("allow")
    if allow_countries:
        if country not in allow_countries:
            return True
    block_countries = rule.get("block")
    if block_countries and country in block_countries:
        # block_countries[country] wäre eine Liste von Admin1-Regionen; ohne
        # Region-Kontext blockiert ein leerer Eintrag das ganze Land.
        if not block_countries[country]:
            return True
    return False


def roll_up_labels_to_first_matching_level(
    *,
    labels: list[str],
    scores: list[float],
    country: str | None,
    target_taxonomy_levels: list[str],
    non_blank_threshold: float,
    taxonomy_map: dict[str, str],
    geofence_map: dict,
    enable_geofence: bool = True,
):
    valid_levels = {"species", "genus", "family", "order", "class", "kingdom"}
    if set(target_taxonomy_levels) - valid_levels:
        raise ValueError("Ungültige Taxonomie-Ebene")
    for level in target_taxonomy_levels:
        accumulated: dict[str, float] = {}
        for label, score in zip(labels, scores):
            rollup_label = get_ancestor_at_level(label, level, taxonomy_map)
            if rollup_label:
                accumulated[rollup_label] = accumulated.get(rollup_label, 0.0) + float(score)
        best_label = None
        best_score = 0.0
        for rollup_label, rollup_score in accumulated.items():
            if (
                rollup_score > best_score
                and not should_geofence_animal_classification(
                    rollup_label, country, geofence_map, enable_geofence
                )
            ):
                best_label = rollup_label
                best_score = rollup_score
        if best_score > non_blank_threshold and best_label:
            return (
                best_label,
                best_score,
                f"classifier+rollup_to_{level}",
            )
    return None


def geofence_animal_classification(
    *,
    labels: list[str],
    scores: list[float],
    country: str | None,
    taxonomy_map: dict[str, str],
    geofence_map: dict,
    enable_geofence: bool = True,
) -> tuple[str, float, str]:
    """Geofencing + Taxonomie-Rollup (adaptiert aus speciesnet.geofence_utils)."""
    if not labels or not scores:
        return "", 0.0, "classifier"
    if should_geofence_animal_classification(
        labels[0], country, geofence_map, enable_geofence
    ):
        rollup = roll_up_labels_to_first_matching_level(
            labels=labels,
            scores=scores,
            country=country,
            target_taxonomy_levels=["family", "order", "class", "kingdom"],
            non_blank_threshold=float(scores[0]) - 1e-10,
            taxonomy_map=taxonomy_map,
            geofence_map=geofence_map,
            enable_geofence=enable_geofence,
        )
        if rollup:
            rollup_label, rollup_score, rollup_source = rollup
            source = "classifier+geofence+" + rollup_source[len("classifier+"):]
            return rollup_label, float(rollup_score), source
        return _UNKNOWN, float(scores[0]), "classifier+geofence+rollup_failed"
    return labels[0], float(scores[0]), "classifier"


def preprocess_bgr_to_nhwc(img, img_size: int = IMG_SIZE):
    """Schneidet oben/unten zu (wie SpeciesNet full_image) und skaliert auf 480."""
    import cv2
    import numpy as np

    height, width = img.shape[:2]
    target_height = max(
        int(height * (1.0 - MAX_CROP_RATIO)), height - MAX_CROP_SIZE
    )
    target_height = max(1, min(height, target_height))
    top = int(round((height - target_height) / 2.0))
    crop = img[top : top + target_height, :]
    resized = cv2.resize(crop, (img_size, img_size), interpolation=cv2.INTER_LINEAR)
    rgb = cv2.cvtColor(resized, cv2.COLOR_BGR2RGB)
    arr = (rgb.astype(np.float32) / 255.0)[None, ...]
    return np.ascontiguousarray(arr, dtype=np.float32)


class OnnxSpeciesNetBackend:
    """SpeciesNet v4.0.3b (Whole-Image) mit ONNX Runtime – schnell auf CPU."""

    name = "speciesnet-onnx"

    def __init__(
        self,
        model_name: str = "",
        *,
        model_dir: str | Path | None = None,
    ):
        self.model_name = (model_name or "").strip()
        self.model_dir = Path(model_dir).expanduser() if model_dir else None
        self._session = None
        self._input_name = ""
        self._labels: list[str] = []
        self._taxonomy_map: dict[str, str] = {}
        self._geofence_map: dict = {}
        self.model_path: Path | None = None
        self.loaded_model = ""

    # ── Modellbeschaffung ──────────────────────────────────────────────────
    def _resolve_target(self) -> tuple[Path, str | None]:
        """Liefert (lokaler Modellpfad, Download-URL oder None)."""
        env_file = os.environ.get("WILDWACHT_AI_ONNX_FILE", "").strip()
        if env_file and Path(env_file).is_file():
            path = Path(env_file)
            return path, None

        if self.model_name and Path(self.model_name).is_file():
            return Path(self.model_name), None

        repo = os.environ.get("WILDWACHT_AI_ONNX_REPO", "").strip() or DEFAULT_REPO
        filename = (
            os.environ.get("WILDWACHT_AI_ONNX_MODEL_FILE", "").strip()
            or DEFAULT_MODEL_FILENAME
        )
        base_dir = self.model_dir or (
            Path(os.environ.get("WILDWACHT_DATA_DIR", "/var/lib/wildwacht"))
            / "models"
        )
        target = base_dir / filename
        url = os.environ.get("WILDWACHT_AI_ONNX_URL", "").strip()
        if self.model_name.startswith(("http://", "https://")):
            url = self.model_name
        if not url:
            endpoint = (
                os.environ.get("HF_ENDPOINT", "").strip().rstrip("/")
                or DEFAULT_HF_ENDPOINT
            )
            url = f"{endpoint}/{repo}/resolve/main/{filename}"
        return target, url

    def _download(self, url: str, target: Path) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".part")
        last_error: Exception | None = None
        for attempt in range(1, 4):
            try:
                log.info(
                    "Lade SpeciesNet-ONNX-Modell herunter (Versuch %d/3): %s",
                    attempt,
                    url,
                )
                request = urllib.request.Request(
                    url, headers={"User-Agent": "WildWacht/1.0"}
                )
                with urllib.request.urlopen(request, timeout=120) as response:
                    total = int(response.headers.get("Content-Length") or 0)
                    done = 0
                    last_log = time.monotonic()
                    with open(tmp, "wb") as fp:
                        while True:
                            chunk = response.read(1024 * 1024)
                            if not chunk:
                                break
                            fp.write(chunk)
                            done += len(chunk)
                            if time.monotonic() - last_log >= 15:
                                if total:
                                    log.info(
                                        "Modell-Download: %d/%d MB",
                                        done // 1_000_000,
                                        total // 1_000_000,
                                    )
                                else:
                                    log.info(
                                        "Modell-Download: %d MB", done // 1_000_000
                                    )
                                last_log = time.monotonic()
                size = tmp.stat().st_size
                if size < MIN_MODEL_BYTES:
                    raise OSError(
                        f"Download unvollständig ({size} Bytes, erwartet > {MIN_MODEL_BYTES})"
                    )
                tmp.replace(target)
                log.info("SpeciesNet-ONNX-Modell gespeichert: %s (%d MB)", target, size // 1_000_000)
                return
            except Exception as exc:  # noqa: BLE001 - Retry mit Backoff
                last_error = exc
                log.warning("Modell-Download fehlgeschlagen (Versuch %d): %s", attempt, exc)
                if attempt < 3:
                    time.sleep(2 * attempt)
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        from .ai import AIError

        raise AIError(f"ONNX-Modell konnte nicht geladen werden: {last_error}")

    def _ensure_model(self) -> tuple[Path, str]:
        target, url = self._resolve_target()
        if target.is_file() and target.stat().st_size >= MIN_MODEL_BYTES:
            return target, target.name
        if target.is_file():
            try:
                target.unlink()
            except OSError:
                pass
        if not url:
            from .ai import AIError

            raise AIError(f"ONNX-Modell nicht gefunden: {target}")
        self._download(url, target)
        return target, target.name

    # ── Laden / Vorhersage ─────────────────────────────────────────────────
    def reset(self) -> None:
        self._session = None
        self._input_name = ""
        self.loaded_model = ""
        self.model_path = None

    def load(self) -> None:
        from .ai import AIError

        path, _ = self._ensure_model()
        try:
            import onnxruntime as ort
        except Exception as exc:  # noqa: BLE001
            raise AIError(
                "onnxruntime ist nicht installiert (pip install onnxruntime)"
            ) from exc
        threads_raw = (
            os.environ.get("WILDWACHT_ONNX_THREADS")
            or os.environ.get("WILDWACHT_TORCH_THREADS")
            or "2"
        )
        try:
            threads = max(1, int(threads_raw))
        except ValueError:
            threads = 2
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        log.info("Lade SpeciesNet-ONNX-Modell %s (%d Threads) …", path, threads)
        try:
            session = ort.InferenceSession(
                str(path),
                sess_options=options,
                providers=["CPUExecutionProvider"],
            )
        except Exception as exc:  # noqa: BLE001
            raise AIError(f"ONNX-Modell konnte nicht geladen werden: {exc}") from exc

        labels = load_labels(LABELS_FILE)
        if not labels:
            raise AIError("SpeciesNet-Labels fehlen")
        output_shape = session.get_outputs()[0].shape
        if isinstance(output_shape[-1], int) and output_shape[-1] != len(labels):
            raise AIError(
                f"Label-Datei passt nicht zum Modell ({len(labels)} != {output_shape[-1]})"
            )
        self._labels = labels
        self._taxonomy_map = load_taxonomy_map(TAXONOMY_FILE)
        self._geofence_map = load_geofence_map(GEOFENCE_FILE)
        self._input_name = session.get_inputs()[0].name
        self._session = session
        self.model_path = path
        self.loaded_model = f"SpeciesNet v4.0.3b ONNX ({path.name})"
        log.info(
            "SpeciesNet-ONNX-Modell geladen (%d Labels, Taxonomie %d, Geofence %d).",
            len(labels),
            len(self._taxonomy_map),
            len(self._geofence_map),
        )

    def predict(self, image_path: str, country: str | None = None) -> dict:
        import cv2
        import numpy as np

        from .ai import AIError, parse_speciesnet_predictions

        if self._session is None:
            raise AIError("SpeciesNet-ONNX-Modell ist nicht geladen")
        img = cv2.imread(str(image_path), cv2.IMREAD_COLOR)
        if img is None:
            raise AIError("Bild konnte nicht gelesen werden")
        batch = preprocess_bgr_to_nhwc(img)
        try:
            logits = self._session.run(None, {self._input_name: batch})[0][0]
        except Exception as exc:  # noqa: BLE001
            raise AIError(f"ONNX-Inferenz fehlgeschlagen: {exc}") from exc
        probs = softmax(logits)
        order = np.argsort(-np.asarray(probs))[:TOP_K]
        top_labels = [self._labels[int(i)] for i in order]
        top_scores = [float(probs[int(i)]) for i in order]
        top_common = parse_taxonomy_class(top_labels[0])["common_name"].strip().lower()

        if top_common == "blank":
            det_label, processed_label, processed_score, source = (
                "blank",
                top_labels[0],
                top_scores[0],
                "classifier",
            )
        elif top_common == "human":
            det_label, processed_label, processed_score, source = (
                "human",
                top_labels[0],
                top_scores[0],
                "classifier",
            )
        elif top_common == "vehicle":
            det_label, processed_label, processed_score, source = (
                "vehicle",
                top_labels[0],
                top_scores[0],
                "classifier",
            )
        else:
            det_label = "animal"
            country_code = (country or "").strip().upper()
            if len(country_code) == 3 and country_code.isalpha():
                processed_label, processed_score, source = (
                    geofence_animal_classification(
                        labels=top_labels,
                        scores=top_scores,
                        country=country_code,
                        taxonomy_map=self._taxonomy_map,
                        geofence_map=self._geofence_map,
                    )
                )
            else:
                processed_label, processed_score, source = (
                    top_labels[0],
                    top_scores[0],
                    "classifier",
                )

        prediction = {
            "predictions": [
                {
                    "detections": [
                        {
                            "label": det_label,
                            "conf": float(processed_score),
                            "processed_classification": {
                                "class": processed_label,
                                "score": float(processed_score),
                                "source": source,
                            },
                            "raw_classifications": {
                                "classes": top_labels,
                                "scores": top_scores,
                            },
                        }
                    ],
                    "failures": [],
                }
            ]
        }
        result = parse_speciesnet_predictions(prediction)
        if processed_label == _UNKNOWN:
            result["category"] = "unknown"
            result["species_en"] = ""
            result["species_de"] = "Unbekannt"
        return result
