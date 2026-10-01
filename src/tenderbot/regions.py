"""Ukrainian regions as ProZorro writes them, and a way to recognise its spelling variants."""

from __future__ import annotations

import re

KYIV_CITY = "м. Київ"

REGIONS: tuple[str, ...] = (
    "Вінницька область",
    "Волинська область",
    "Дніпропетровська область",
    "Донецька область",
    "Житомирська область",
    "Закарпатська область",
    "Запорізька область",
    "Івано-Франківська область",
    "Київська область",
    "Кіровоградська область",
    "Луганська область",
    "Львівська область",
    "Миколаївська область",
    "Одеська область",
    "Полтавська область",
    "Рівненська область",
    "Сумська область",
    "Тернопільська область",
    "Харківська область",
    "Херсонська область",
    "Хмельницька область",
    "Черкаська область",
    "Чернівецька область",
    "Чернігівська область",
    KYIV_CITY,
)

# "Хмельницька область" -> "хмельницька"; the city of Kyiv is keyed as "київ".
_BY_STEM = {r.split()[0].lower(): r for r in REGIONS if r != KYIV_CITY} | {"київ": KYIV_CITY}
_NOISE = re.compile(r"\b(область|обл|місто|м)\b\.?", re.IGNORECASE)


def canonical_region(raw: str | None) -> str | None:
    """Map "Хмельницька обл.", "місто Київ", "м.Київ" and the like to an entry of REGIONS."""
    if not raw:
        return None
    text = _NOISE.sub(" ", raw.replace("м.", "м. ")).replace("’", "'").strip().lower()
    for word in text.split():
        if word in _BY_STEM:
            return _BY_STEM[word]
    return None


def short_name(region: str) -> str:
    """Button label: "Хмельницька" for an oblast, "Київ (місто)" for the capital."""
    return "Київ (місто)" if region == KYIV_CITY else region.split()[0]
