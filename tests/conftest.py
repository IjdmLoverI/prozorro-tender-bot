from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from tenderbot.demo import DATA_DIR as RECORDED
from tenderbot.models import Tender, parse_tender

FIXTURES = Path(__file__).parent / "fixtures"  # the feed page; recorded tenders: RECORDED


def load(name: str) -> dict[str, Any]:
    folder = RECORDED if name.startswith("tender_") else FIXTURES
    return json.loads((folder / name).read_text(encoding="utf-8"))


@pytest.fixture
def pumps() -> Tender:
    """aboveThreshold, Хмельницька область, 266 666.66 UAH, ДК021 42120000-6, 4 items."""
    return parse_tender(load("tender_aboveThreshold_active_tendering.json"))


@pytest.fixture
def printers() -> Tender:
    """priceQuotation, buyer in Київська область, delivery to м. Київ, ДК021 30230000-0."""
    return parse_tender(load("tender_priceQuotation_active_tendering.json"))
