import numpy as np
import pytest

from app import ai_onnx


def _write_jpeg(path, image=None):
    import cv2

    if image is None:
        image = np.zeros((120, 160, 3), dtype=np.uint8)
        image[:] = (40, 120, 60)
    ok, encoded = cv2.imencode(".jpg", image)
    assert ok
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(encoded.tobytes())


class _FakeInput:
    name = "image"


class _FakeSession:
    def __init__(self, logits):
        self.logits = logits
        self.inputs = []

    def get_inputs(self):
        return [_FakeInput()]

    def run(self, _outputs, feed):
        self.inputs.append(feed["image"])
        return [self.logits]


def _make_backend_with_logits(logits):
    backend = ai_onnx.OnnxSpeciesNetBackend()
    backend._labels = ai_onnx.load_labels()
    backend._taxonomy_map = ai_onnx.load_taxonomy_map()
    backend._geofence_map = ai_onnx.load_geofence_map()
    backend._input_name = "image"
    backend._session = _FakeSession(logits)
    return backend


def _one_hot(index, size=2498, logit=12.0):
    logits = np.full(size, -8.0, dtype=np.float32)
    logits[index] = logit
    return logits[None, :]


def _label_index(labels, common_name):
    for idx, label in enumerate(labels):
        if label.lower().endswith(";" + common_name.lower()):
            return idx
    raise AssertionError(f"Label {common_name} nicht gefunden")


def test_ai_service_defaults_to_onnx_backend_and_reports_model():
    from app.ai import AIService

    service = AIService(enabled=True, backend="onnx")
    status = service.status()
    assert status["backend"] == "speciesnet-onnx"
    service._backend.loaded_model = "SpeciesNet v4.0.3b ONNX (test.onnx)"
    assert service.status()["model"].startswith("SpeciesNet v4.0.3b ONNX")


def test_bundled_taxonomy_and_geofence_data_load():
    labels = ai_onnx.load_labels()
    taxonomy_map = ai_onnx.load_taxonomy_map()
    geofence_map = ai_onnx.load_geofence_map()
    assert len(labels) == 2498
    assert len(taxonomy_map) > 3000
    assert len(geofence_map) > 3000
    roe = _label_index(labels, "european roe deer")
    assert not ai_onnx.should_geofence_animal_classification(
        labels[roe], "DEU", geofence_map
    )


def test_geofence_rolls_up_implausible_species_for_germany():
    labels = ai_onnx.load_labels()
    taxonomy_map = ai_onnx.load_taxonomy_map()
    geofence_map = ai_onnx.load_geofence_map()
    white_tailed = labels[_label_index(labels, "white-tailed deer")]
    roe = labels[_label_index(labels, "european roe deer")]
    assert ai_onnx.should_geofence_animal_classification(
        white_tailed, "DEU", geofence_map
    )
    result_label, result_score, source = ai_onnx.geofence_animal_classification(
        labels=[white_tailed, roe],
        scores=[0.7, 0.2],
        country="DEU",
        taxonomy_map=taxonomy_map,
        geofence_map=geofence_map,
    )
    assert result_label != white_tailed
    assert "cervidae" in result_label.lower()
    assert result_score == pytest.approx(0.9)
    assert source.startswith("classifier+geofence+rollup")


def test_geofence_keeps_plausible_species():
    labels = ai_onnx.load_labels()
    taxonomy_map = ai_onnx.load_taxonomy_map()
    geofence_map = ai_onnx.load_geofence_map()
    fox = labels[_label_index(labels, "red fox")]
    result = ai_onnx.geofence_animal_classification(
        labels=[fox],
        scores=[0.91],
        country="DEU",
        taxonomy_map=taxonomy_map,
        geofence_map=geofence_map,
    )
    assert result == (fox, 0.91, "classifier")


def test_onnx_backend_predicts_roe_deer(settings, tmp_path):
    labels = ai_onnx.load_labels()
    idx = _label_index(labels, "european roe deer")
    backend = _make_backend_with_logits(_one_hot(idx))
    image = tmp_path / "roe.jpg"
    _write_jpeg(image)
    result = backend.predict(str(image), country="DEU")
    assert result["category"] == "animal"
    assert result["species_en"].lower() == "european roe deer"
    assert result["species_de"] == "Reh"
    assert result["confidence"] > 0.9
    array = backend._session.inputs[0]
    assert array.shape == (1, 480, 480, 3)
    assert array.dtype == np.float32
    assert float(array.max()) <= 1.0 and float(array.min()) >= 0.0


def test_onnx_backend_predicts_blank_and_human(settings, tmp_path):
    labels = ai_onnx.load_labels()
    blank_idx = _label_index(labels, "blank")
    backend = _make_backend_with_logits(_one_hot(blank_idx))
    image = tmp_path / "blank.jpg"
    _write_jpeg(image)
    result = backend.predict(str(image), country="DEU")
    assert result["category"] == "blank"
    assert result["species_de"] == "Leer"

    human_idx = _label_index(labels, "human")
    backend = _make_backend_with_logits(_one_hot(human_idx))
    result = backend.predict(str(image), country="DEU")
    assert result["category"] == "person"
    assert result["species_de"] == "Mensch"


def test_onnx_backend_predicts_fox_from_top_label(settings, tmp_path):
    labels = ai_onnx.load_labels()
    idx = _label_index(labels, "red fox")
    backend = _make_backend_with_logits(_one_hot(idx))
    image = tmp_path / "fox.jpg"
    _write_jpeg(image)
    result = backend.predict(str(image), country="DEU")
    assert result["category"] == "animal"
    assert result["species_de"] == "Rotfuchs"
    assert result["alternatives"]


def test_preprocess_crops_top_and_bottom_centered():
    import cv2

    image = np.zeros((1000, 400, 3), dtype=np.uint8)
    image[:, :] = (0, 255, 0)  # grün (BGR)
    image[:60, :] = (0, 0, 255)  # rot oben
    image[-60:, :] = (0, 0, 255)  # rot unten
    arr = ai_onnx.preprocess_bgr_to_nhwc(image)
    assert arr.shape == (1, 480, 480, 3)
    # Zielhöhe = max(700, 600) = 700 -> mittlerer Bereich ist rein grün;
    # in RGB ist Grün (0, 1, 0).
    assert float(arr[..., 1].mean()) > 0.8
    assert float(arr[..., 0].mean()) < 0.05
