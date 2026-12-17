import pytest

from app.ai import AIError, parse_speciesnet_predictions
from app.species import (
    category_from_detection_label,
    german_name,
    parse_taxonomy_class,
    species_label_for_event,
)


@pytest.mark.parametrize(
    "english,german",
    [
        ("european roe deer", "Reh"),
        ("European roe deer", "Reh"),
        ("european hare", "Feldhase"),
        ("red fox", "Rotfuchs"),
        ("northern raccoon", "Waschbär"),
        ("eurasian badger", "Dachs"),
        ("wild boar", "Wildschwein"),
        ("western european hedgehog", "Igel"),
        ("eurasian red squirrel", "Eichhörnchen"),
        ("beech marten", "Steinmarder"),
        ("european pine marten", "Baummarder"),
        ("western polecat", "Iltis"),
        ("stoat", "Hermelin"),
        ("least weasel", "Mauswiesel"),
        ("raccoon dog", "Marderhund"),
        ("common fallow deer", "Damhirsch"),
        ("red deer", "Rothirsch"),
        ("common blackbird", "Amsel"),
    ],
)
def test_german_names(english, german):
    assert german_name(english, "animal") == german


def test_german_name_fallbacks():
    assert german_name("unknown beast", "animal") == "Unknown beast"
    assert german_name("", "person") == "Mensch"
    assert german_name("", "vehicle") == "Fahrzeug"
    assert german_name("", "blank") == "Leer"
    assert german_name("", "unknown") == "Unbekannt"


def test_parse_taxonomy_class():
    parsed = parse_taxonomy_class(
        "317171d7-d306-4e71-9a4a-33e62012076b;mammalia;artiodactyla;cervidae;capreolus;capreolus;european roe deer"
    )
    assert parsed["common_name"] == "european roe deer"
    assert parsed["scientific_name"] == "Capreolus capreolus"
    assert parsed["taxon_class"] == "mammalia"


def test_parse_generic_class():
    parsed = parse_taxonomy_class("1f689929-883d-4dae-958c-3d57ab5b6c16;;;;;;animal")
    assert parsed["common_name"] == "animal"
    assert parsed["scientific_name"] == ""


def test_category_from_detection_label():
    assert category_from_detection_label("animal") == "animal"
    assert category_from_detection_label("human") == "person"
    assert category_from_detection_label("vehicle") == "vehicle"
    assert category_from_detection_label("something") == "unknown"


def test_species_label_for_event():
    assert species_label_for_event("red fox", "Vulpes vulpes", "animal") == (
        "red fox",
        "Rotfuchs",
    )
    assert species_label_for_event("human", "", "person") == ("human", "Mensch")
    assert species_label_for_event("", "", "blank") == ("", "Leer")


def _sample_prediction(detections):
    return {
        "info": {"format_version": "20261015"},
        "predictions": [
            {
                "filepath": "/tmp/event.jpg",
                "detections": detections,
                "model_version": "4.0.3a",
            }
        ],
    }


def test_parse_speciesnet_animal_prediction():
    data = _sample_prediction(
        [
            {
                "category": "1",
                "label": "animal",
                "conf": 0.95,
                "bbox": [0.1, 0.2, 0.4, 0.3],
                "raw_classifications": {
                    "classes": [
                        "x;mammalia;carnivora;canidae;vulpes;vulpes;red fox",
                        "y;mammalia;carnivora;procyonidae;procyon;lotor;northern raccoon",
                    ],
                    "scores": [0.93, 0.04],
                },
                "processed_classification": {
                    "class": "x;mammalia;carnivora;canidae;vulpes;vulpes;red fox",
                    "score": 0.93,
                    "source": "classifier",
                },
            }
        ]
    )
    result = parse_speciesnet_predictions(data)
    assert result["category"] == "animal"
    assert result["species_en"] == "red fox"
    assert result["species_de"] == "Rotfuchs"
    assert result["scientific_name"] == "Vulpes vulpes"
    assert result["confidence"] == pytest.approx(0.93, abs=1e-4)
    assert result["alternatives"][0]["species_de"] == "Rotfuchs"
    assert result["alternatives"][1]["species_de"] == "Waschbär"


def test_parse_speciesnet_picks_highest_score_detection():
    data = _sample_prediction(
        [
            {
                "category": "2",
                "label": "human",
                "conf": 0.3,
                "processed_classification": {
                    "class": "h;mammalia;primates;hominidae;homo;sapiens;human",
                    "score": 0.3,
                },
            },
            {
                "category": "1",
                "label": "animal",
                "conf": 0.9,
                "processed_classification": {
                    "class": "r;mammalia;artiodactyla;cervidae;capreolus;capreolus;european roe deer",
                    "score": 0.91,
                },
            },
        ]
    )
    result = parse_speciesnet_predictions(data)
    assert result["species_de"] == "Reh"
    assert result["category"] == "animal"


def test_parse_speciesnet_blank_when_no_detections():
    result = parse_speciesnet_predictions(_sample_prediction([]))
    assert result["category"] == "blank"
    assert result["species_de"] == "Leer"
    assert result["confidence"] == 0.0


def test_parse_speciesnet_failure_raises():
    data = {
        "predictions": [
            {"filepath": "x.jpg", "failures": ["DETECTOR"], "detections": []}
        ]
    }
    with pytest.raises(AIError):
        parse_speciesnet_predictions(data)


def test_parse_speciesnet_human():
    data = _sample_prediction(
        [
            {
                "category": "2",
                "label": "human",
                "conf": 0.99,
                "processed_classification": {
                    "class": "h;mammalia;primates;hominidae;homo;sapiens;human",
                    "score": 0.99,
                },
            }
        ]
    )
    result = parse_speciesnet_predictions(data)
    assert result["category"] == "person"
    assert result["species_de"] == "Mensch"


def test_parse_speciesnet_without_processed_uses_raw():
    data = _sample_prediction(
        [
            {
                "category": "1",
                "label": "animal",
                "conf": 0.88,
                "raw_classifications": {
                    "classes": ["m;mammalia;eulipotyphla;erinaceidae;erinaceus;europaeus;western european hedgehog"],
                    "scores": [0.87],
                },
            }
        ]
    )
    result = parse_speciesnet_predictions(data)
    assert result["species_de"] == "Igel"
    assert result["confidence"] == pytest.approx(0.87, abs=1e-3)
