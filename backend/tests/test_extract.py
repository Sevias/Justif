from justif_api.pipeline.extract import extract
from justif_api.pipeline.ocr import OcrLine


def line(text: str, x0: float, y0: float, x1: float, h: float = 0.035) -> OcrLine:
    return OcrLine(text, 0.97, (x0, y0, x1, y0 + h))


def test_fuel_receipt_values_printed_below_their_labels() -> None:
    """Esso layout: each value sits half a line below its label, so "TOTAL" lands on
    the row of the unit price "€ 1.782/l" (read "/8"). The total is the amount below,
    which base + VAT confirm."""
    lines = [
        line("ESSO Gaichel", 0.31, 0.015, 0.59),
        line("Date", 0.28, 0.412, 0.41),
        line("05-06-2026", 0.39, 0.418, 0.63),
        line("Volume", 0.28, 0.522, 0.42),
        line("26.59 8", 0.66, 0.535, 0.83),
        line("Prix", 0.28, 0.545, 0.38),
        line("€ 1.782/8", 0.61, 0.561, 0.83),
        line("TOTAL", 0.28, 0.573, 0.40),
        line("€ 47.38", 0.65, 0.590, 0.82),
        line("TVA", 0.27, 0.650, 0.35),
        line("17.00%", 0.43, 0.657, 0.59),
        line("€ 6.88", 0.67, 0.670, 0.82),
        line("Net", 0.27, 0.678, 0.34),
        line("€ 40.50", 0.65, 0.697, 0.82),
        line("Visa Credit", 0.27, 0.703, 0.52),
    ]
    result = extract(lines)
    total = result.fields["total"]
    assert total.value == "47.38"
    assert total.confidence >= 0.8
    [vat] = result.vat_lines
    assert (str(vat.rate), str(vat.base), str(vat.vat)) == ("17.00", "40.50", "6.88")


def test_credit_note_keyword_sets_type() -> None:
    result = extract(
        [line("Note de crédit N° 123", 0.1, 0.05, 0.6), line("Total 10.00", 0.1, 0.2, 0.6)]
    )
    assert result.fields["doc_type"].value == "credit_note"


def test_zero_vat_stated_creates_a_zero_vat_line() -> None:
    lines = [
        line("Indigo Neo", 0.1, 0.02, 0.5),
        line("Date 11/12/2025", 0.1, 0.10, 0.6),
        line("Total TTC", 0.1, 0.20, 0.4),
        line("12.50 €", 0.6, 0.20, 0.8),
        line("TVA (0%)", 0.1, 0.25, 0.4),
        line("0.00 €", 0.6, 0.25, 0.8),
    ]
    result = extract(lines)
    [vat] = result.vat_lines
    assert (str(vat.rate), str(vat.base), str(vat.vat)) == ("0", "12.50", "0")


def test_salary_amount_is_the_one_owed_to_the_employee_account_4714() -> None:
    lines = [
        line("Fiche de salaire novembre 2026", 0.1, 0.05, 0.7),
        line("Salaire brut", 0.1, 0.15, 0.4),
        line("3 200,00", 0.7, 0.15, 0.9),
        line("4714 Dettes envers le personnel", 0.1, 0.25, 0.6),
        line("2 512,34", 0.7, 0.25, 0.9),
        line("Total coût employeur", 0.1, 0.35, 0.5),
        line("3 650,00", 0.7, 0.35, 0.9),
    ]
    found = extract(lines)
    assert found.fields["doc_type"].value == "payslip"
    assert found.fields["category"].value == "salary"
    assert found.fields["total"].value == "2512.34"
    assert found.vat_lines == []


def test_payslip_without_account_number_takes_the_net_to_pay() -> None:
    lines = [
        line("Bulletin de paie", 0.1, 0.05, 0.5),
        line("Salaire brut total 3 200,00", 0.1, 0.15, 0.9),
        line("Net à payer 2 512,34", 0.1, 0.25, 0.9),
    ]
    assert extract(lines).fields["total"].value == "2512.34"


def test_two_page_payslip_keeps_one_total_and_lists_the_other() -> None:
    lines = [
        line("Fiche de salaire décembre 2025", 0.1, 0.05, 0.7),
        line("4714 Dettes envers le personnel", 0.1, 0.25, 0.6),
        line("1 800,00", 0.7, 0.25, 0.9),
        # second page, stacked below the first one
        line("Fiche de salaire décembre 2025 suite", 0.1, 1.05, 0.7),
        line("4714 Dettes envers le personnel", 0.1, 1.25, 0.6),
        line("2 031,47", 0.7, 1.25, 0.9),
    ]
    found = extract(lines)
    assert found.fields["category"].value == "salary"
    assert found.fields["total"].confidence < 0.9  # doubtful: two amounts
    read = {found.fields["total"].value, *found.fields["total_alternatives"].value.split(", ")}
    assert read == {"1800.00", "2031.47"}


def test_single_total_has_no_alternatives() -> None:
    lines = [
        line("Fiche de salaire novembre 2026", 0.1, 0.05, 0.7),
        line("4714 Dettes envers le personnel", 0.1, 0.25, 0.6),
        line("2 512,34", 0.7, 0.25, 0.9),
    ]
    found = extract(lines)
    assert "total_alternatives" not in found.fields
