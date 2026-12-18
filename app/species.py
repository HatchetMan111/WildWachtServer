"""Deutsche Artnamen, Kategorien und Parsing der SpeciesNet-Taxonomie."""
from __future__ import annotations

import re

CATEGORY_LABELS: dict[str, str] = {
    "animal": "Tier",
    "person": "Mensch",
    "vehicle": "Fahrzeug",
    "blank": "Leer",
    "unknown": "Unbekannt",
}

# SpeciesNet liefert englische Trivialnamen (letzte Spalte der Taxonomie).
# Diese Zuordnung übersetzt die für Deutschland relevanten Arten.
GERMAN_NAMES: dict[str, str] = {
    # Huftiere
    "european roe deer": "Reh",
    "roe deer": "Reh",
    "red deer": "Rothirsch",
    "elk": "Elch",
    "moose": "Elch",
    "common fallow deer": "Damhirsch",
    "fallow deer": "Damhirsch",
    "sika deer": "Sikahirsch",
    "wild boar": "Wildschwein",
    "chamois": "Gämse",
    "ibex": "Alpensteinbock",
    "mouflon": "Mufflon",
    "reindeer": "Ren",
    "bison": "Wisent",
    "musk deer": "Moschustier",
    # Hasenartige / Nagetiere
    "european hare": "Feldhase",
    "hare": "Hase",
    "mountain hare": "Schneehase",
    "european rabbit": "Wildkaninchen",
    "rabbit": "Kaninchen",
    "eurasian red squirrel": "Eichhörnchen",
    "red squirrel": "Eichhörnchen",
    "squirrel": "Eichhörnchen",
    "muskrat": "Bisamratte",
    "brown rat": "Wanderratte",
    "house mouse": "Hausmaus",
    "beaver": "Biber",
    "eurasian beaver": "Biber",
    "marmot": "Murmeltier",
    "coypu": "Nutria",
    "nutria": "Nutria",
    # Raubtiere
    "red fox": "Rotfuchs",
    "red fox adult": "Rotfuchs",
    "red fox juvenile": "Rotfuchs (Jungtier)",
    "fox": "Fuchs",
    "arctic fox": "Polarfuchs",
    "northern raccoon": "Waschbär",
    "raccoon": "Waschbär",
    "crab-eating raccoon": "Krabbenwaschbär",
    "eurasian badger": "Dachs",
    "badger": "Dachs",
    "american badger": "Amerikanischer Dachs",
    "beech marten": "Steinmarder",
    "european pine marten": "Baummarder",
    "pine marten": "Baummarder",
    "marten": "Marder",
    "western polecat": "Iltis",
    "polecat": "Iltis",
    "stoat": "Hermelin",
    "least weasel": "Mauswiesel",
    "weasel": "Wiesel",
    "european otter": "Fischotter",
    "otter": "Fischotter",
    "raccoon dog": "Marderhund",
    "golden jackal": "Goldschakal",
    "grey wolf": "Wolf",
    "wolf": "Wolf",
    "eurasian lynx": "Luchs",
    "lynx": "Luchs",
    "common genet": "Ginsterkatze",
    "genet": "Ginsterkatze",
    "western european hedgehog": "Igel",
    "hedgehog": "Igel",
    "eurasian wildcat": "Wildkatze",
    "wild cat": "Wildkatze",
    "domestic cat": "Hauskatze",
    "cat": "Katze",
    "domestic dog": "Haushund",
    "dog": "Hund",
    # Haustiere
    "cattle": "Rind",
    "cow": "Kuh",
    "sheep": "Schaf",
    "goat": "Ziege",
    "horse": "Pferd",
    "donkey": "Esel",
    "pig": "Schwein",
    "domestic cattle": "Hausrind",
    # Menschen / Fahrzeuge
    "human": "Mensch",
    "person": "Mensch",
    "vehicle": "Fahrzeug",
    "car": "Auto",
    "truck": "LKW",
    "bicycle": "Fahrrad",
    "motorcycle": "Motorrad",
    "blank": "Leer",
    # Vögel (häufige Garten-/Feldarten)
    "common blackbird": "Amsel",
    "blackbird": "Amsel",
    "european robin": "Rotkehlchen",
    "house sparrow": "Haussperling",
    "eurasian tree sparrow": "Feldsperling",
    "common chaffinch": "Buchfink",
    "great tit": "Kohlmeise",
    "eurasian blue tit": "Blaumeise",
    "marsh tit": "Sumpfmeise",
    "coal tit": "Tannenmeise",
    "long-tailed tit": "Schwanzmeise",
    "song thrush": "Singdrossel",
    "common starling": "Star",
    "common wood pigeon": "Ringeltaube",
    "wood pigeon": "Ringeltaube",
    "eurasian collared dove": "Türkentaube",
    "eurasian magpie": "Elster",
    "magpie": "Elster",
    "eurasian jay": "Eichelhäher",
    "jay": "Eichelhäher",
    "dunnock": "Heckenbraunelle",
    "great spotted woodpecker": "Buntspecht",
    "european green woodpecker": "Grünspecht",
    "eurasian wren": "Zaunkönig",
    "black redstart": "Hausrotschwanz",
    "eurasian nuthatch": "Kleiber",
    "short-toed treecreeper": "Gartenbaumläufer",
    "european greenfinch": "Grünfink",
    "european goldfinch": "Stieglitz",
    "eurasian siskin": "Erlenzeisig",
    "hawfinch": "Kernbeißer",
    "common pheasant": "Fasan",
    "mallard": "Stockente",
    "grey heron": "Graureiher",
    "white stork": "Weißstorch",
    "common buzzard": "Mäusebussard",
    "tawny owl": "Waldkauz",
    "barn owl": "Schleiereule",
    "eurasian eagle-owl": "Uhu",
    "common kestrel": "Turmfalke",
    "eurasian sparrowhawk": "Sperber",
    "northern goshawk": "Habicht",
    "common raven": "Kolkrabe",
    "carrion crow": "Rabenkrähe",
    "hooded crow": "Nebelkrähe",
    "common crane": "Kranich",
    "canada goose": "Kanadagans",
    "greylag goose": "Graugans",
    "great cormorant": "Kormoran",
    "common kingfisher": "Eisvogel",
    "barn swallow": "Rauchschwalbe",
    "house martin": "Mehlschwalbe",
    "white wagtail": "Bachstelze",
    "eurasian blackcap": "Mönchsgrasmücke",
    "common chiffchaff": "Zilpzalp",
    "blue tit": "Blaumeise",
    "great tit (bird)": "Kohlmeise",
    "bird": "Vogel",
    "birds": "Vögel",
    "mammal": "Säugetier",
    "mammals": "Säugetiere",
    "amphibian": "Amphibie",
    "reptile": "Reptil",
    "insect": "Insekt",
    "animal": "Tier (unbestimmt)",
    # Höhere Taxonomie-Ebenen (Geofencing-Rollups)
    "artiodactyla order": "Paarhufer",
    "carnivorous mammal": "Raubtiere",
    "rodent": "Nagetiere",
    "lagomorpha order": "Hasenartige",
    "primate": "Primaten",
    "bat": "Fledermäuse",
    "cervidae family": "Hirschartige",
    "bovidae family": "Hornträger",
    "suidae family": "Schweineartige",
    "canine family": "Hundeartige",
    "cat family": "Katzenartige",
    "weasel family": "Marderartige",
    "bear family": "Bären",
    "hedgehog family": "Igel",
    "rabbit and hare family": "Hasenartige",
    "sciuridae family": "Hörnchen",
    "muridae family": "Langschwanzmäuse",
    "castoridae family": "Biber",
    "owl": "Eulen",
}


def _lookup_german(common_name: str) -> str | None:
    if not common_name:
        return None
    key = re.sub(r"\s+", " ", common_name.strip().lower())
    if key in GERMAN_NAMES:
        return GERMAN_NAMES[key]
    # Fallbacks für "… species"-Rollups oder Zusätze
    if key.endswith(" species"):
        base = key[: -len(" species")].strip()
        if base in GERMAN_NAMES:
            return GERMAN_NAMES[base]
    return None


def german_name(common_name: str, category: str = "") -> str:
    """Liefert den deutschen Anzeigenamen (Fallback: englischer Name)."""
    common_name = (common_name or "").strip()
    found = _lookup_german(common_name)
    if found:
        return found
    if category == "person":
        return "Mensch"
    if category == "vehicle":
        return "Fahrzeug"
    if category == "blank":
        return "Leer"
    if not common_name:
        return "Unbekannt"
    return common_name[:1].upper() + common_name[1:]


def parse_taxonomy_class(class_str: str) -> dict:
    """Zerlegt eine SpeciesNet-Klasse der Form
    ``uuid;class;order;family;genus;species;common name``.

    Liefert dict mit common_name, scientific_name, taxon_class.
    """
    result = {"common_name": "", "scientific_name": "", "taxon_class": ""}
    if not class_str:
        return result
    parts = class_str.split(";")
    if len(parts) >= 7:
        cls = parts[1].strip()
        genus = parts[4].strip()
        species = parts[5].strip()
        common = ";".join(parts[6:]).strip()
        result["taxon_class"] = cls
        result["common_name"] = common
        if genus and species:
            result["scientific_name"] = f"{genus.capitalize()} {species}"
        elif genus:
            result["scientific_name"] = genus.capitalize()
    else:
        # Generische Labels wie "animal", "blank" oder "human"
        result["common_name"] = parts[-1].strip()
    return result


def category_from_detection_label(label: str) -> str:
    label = (label or "").strip().lower()
    if label == "human":
        return "person"
    if label == "vehicle":
        return "vehicle"
    if label == "animal":
        return "animal"
    if label == "blank":
        return "blank"
    return "unknown"


def species_label_for_event(
    common_name: str,
    scientific_name: str,
    category: str,
    class_str: str = "",
) -> tuple[str, str]:
    """Ermittelt (species_en, species_de) für ein Ereignis."""
    parsed = parse_taxonomy_class(class_str) if class_str else {}
    common = (common_name or parsed.get("common_name") or "").strip()
    scientific = (scientific_name or parsed.get("scientific_name") or "").strip()
    if category == "person":
        return (common or "human", "Mensch")
    if category == "vehicle":
        return (common or "vehicle", "Fahrzeug")
    if category == "blank" or not common:
        return ("", "Unbekannt" if category == "unknown" else "Leer")
    if common.lower() in {"animal", "mammal", "bird"}:
        return (common, german_name(common, category))
    return (common, german_name(common, category))


# Kuratierte Artenliste für die manuelle Korrektur in der UI.
SPECIES_OPTIONS: list[dict[str, str]] = [
    {"species_de": "Reh", "species_en": "european roe deer", "scientific_name": "Capreolus capreolus", "category": "animal"},
    {"species_de": "Rothirsch", "species_en": "red deer", "scientific_name": "Cervus elaphus", "category": "animal"},
    {"species_de": "Damhirsch", "species_en": "fallow deer", "scientific_name": "Dama dama", "category": "animal"},
    {"species_de": "Wildschwein", "species_en": "wild boar", "scientific_name": "Sus scrofa", "category": "animal"},
    {"species_de": "Feldhase", "species_en": "european hare", "scientific_name": "Lepus europaeus", "category": "animal"},
    {"species_de": "Wildkaninchen", "species_en": "european rabbit", "scientific_name": "Oryctolagus cuniculus", "category": "animal"},
    {"species_de": "Rotfuchs", "species_en": "red fox", "scientific_name": "Vulpes vulpes", "category": "animal"},
    {"species_de": "Waschbär", "species_en": "northern raccoon", "scientific_name": "Procyon lotor", "category": "animal"},
    {"species_de": "Dachs", "species_en": "eurasian badger", "scientific_name": "Meles meles", "category": "animal"},
    {"species_de": "Steinmarder", "species_en": "beech marten", "scientific_name": "Martes foina", "category": "animal"},
    {"species_de": "Baummarder", "species_en": "european pine marten", "scientific_name": "Martes martes", "category": "animal"},
    {"species_de": "Iltis", "species_en": "western polecat", "scientific_name": "Mustela putorius", "category": "animal"},
    {"species_de": "Hermelin", "species_en": "stoat", "scientific_name": "Mustela erminea", "category": "animal"},
    {"species_de": "Mauswiesel", "species_en": "least weasel", "scientific_name": "Mustela nivalis", "category": "animal"},
    {"species_de": "Marderhund", "species_en": "raccoon dog", "scientific_name": "Nyctereutes procyonoides", "category": "animal"},
    {"species_de": "Fischotter", "species_en": "european otter", "scientific_name": "Lutra lutra", "category": "animal"},
    {"species_de": "Luchs", "species_en": "eurasian lynx", "scientific_name": "Lynx lynx", "category": "animal"},
    {"species_de": "Wolf", "species_en": "grey wolf", "scientific_name": "Canis lupus", "category": "animal"},
    {"species_de": "Igel", "species_en": "western european hedgehog", "scientific_name": "Erinaceus europaeus", "category": "animal"},
    {"species_de": "Eichhörnchen", "species_en": "eurasian red squirrel", "scientific_name": "Sciurus vulgaris", "category": "animal"},
    {"species_de": "Nutria", "species_en": "coypu", "scientific_name": "Myocastor coypus", "category": "animal"},
    {"species_de": "Bisamratte", "species_en": "muskrat", "scientific_name": "Ondatra zibethicus", "category": "animal"},
    {"species_de": "Biber", "species_en": "eurasian beaver", "scientific_name": "Castor fiber", "category": "animal"},
    {"species_de": "Wildkatze", "species_en": "eurasian wildcat", "scientific_name": "Felis silvestris", "category": "animal"},
    {"species_de": "Hauskatze", "species_en": "domestic cat", "scientific_name": "Felis catus", "category": "animal"},
    {"species_de": "Haushund", "species_en": "domestic dog", "scientific_name": "Canis lupus familiaris", "category": "animal"},
    {"species_de": "Mensch", "species_en": "human", "scientific_name": "Homo sapiens", "category": "person"},
    {"species_de": "Fahrzeug", "species_en": "vehicle", "scientific_name": "", "category": "vehicle"},
    {"species_de": "Leer", "species_en": "", "scientific_name": "", "category": "blank"},
]
