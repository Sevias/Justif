"""Keyword categories: each new category is reached by its typical wording."""

import pytest

from justif_api.pipeline.extract import extract_category, extract_doc_type, fold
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
        ("Fiche de salaire novembre 2026 - Salaire brut 3 200,00", "salary"),
    ],
)
def test_typical_wording_is_categorised(text: str, key: str) -> None:
    assert extract_category(fold(text), None, None).value == key


def test_every_category_has_a_pcn_hint() -> None:
    assert all(c.pcn for c in CATEGORY_BY_KEY.values())


def test_payslip_wins_over_the_social_charges_it_lists() -> None:
    payslip = "Bulletin de paie CCSS cotisations sécurité sociale Net à payer 2 500,00"
    assert extract_category(fold(payslip), "statement", None).value == "salary"


def test_fiduciary_bill_for_payslips_is_not_a_salary() -> None:
    bill = "Fiduciaire - honoraires fiches de salaire, net à payer 120,00"
    assert extract_category(fold(bill), "invoice", None).value == "accounting_fees"


@pytest.mark.parametrize(
    "text, doc_type",
    [
        ("Fiche de salaire - contrat de travail CDI - Salaire brut 3 200,00", "payslip"),
        ("4714 Dettes envers le personnel 2 512,34", "payslip"),
        ("Bilan au 31 décembre 2025 - 4714 Dettes envers le personnel", "annual_accounts"),
        ("Contrat de bail commercial entre les soussignés", "contract"),
        ("Bilan au 31 décembre 2025 - Compte de profits et pertes", "annual_accounts"),
        ("Déclaration pour l'impôt sur le revenu 2025", "tax_return"),
        ("Déclaration de TVA annuelle 2025", "tax_return"),
        ("Facture n° 12 - Fiduciaire, établissement des comptes annuels", "invoice"),
    ],
)
def test_records_are_told_apart_by_their_title(text: str, doc_type: str) -> None:
    assert extract_doc_type(fold(text)).value == doc_type
