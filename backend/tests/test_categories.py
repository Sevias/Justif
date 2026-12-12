"""Keyword categories: each new category is reached by its typical wording."""

import pytest

from justif_api.pipeline.extract import extract_category, fold
from justif_api.pipeline.rules import CATEGORY_BY_KEY


@pytest.mark.parametrize(
    "text, key",
    [
        ("Dell Latitude laptop, clavier et souris", "it_hardware"),
        ("Billet SNCF Luxembourg - Bruxelles, 1ère classe", "travel"),
        ("Hotel Ibis, 2 nuitées", "travel"),
        ("Prime d'assurance responsabilité civile 2026", "insurance"),
        ("Police d'assurance habitation", "insurance"),
        ("Frais de tenue de compte trimestriels", "bank_fees"),
        ("Google Ads campagne novembre", "advertising"),
        ("Impression de 500 flyers", "advertising"),
        ("Affranchissement lettre recommandée bpost", "postage"),
        ("Avertissement taxe communale 2026", "taxes"),
    ],
)
def test_typical_wording_is_categorised(text: str, key: str) -> None:
    assert extract_category(fold(text), None, None).value == key


def test_every_category_has_a_pcn_hint() -> None:
    assert all(c.pcn for c in CATEGORY_BY_KEY.values())
