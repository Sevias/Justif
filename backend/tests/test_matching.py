"""Score of a movement / document pair: date windows per kind of payment."""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from justif_api.bank.matching import _own_transfer, no_receipt_label, score


def test_bank_fees_and_donation_get_their_label() -> None:
    assert no_receipt_label("FRAIS BANCAIRES TRIMESTRIELS 2026-Q4") == "Frais bancaires"
    assert no_receipt_label("Frais de tenue de compte") == "Frais bancaires"
    assert no_receipt_label("DON OBSERVATOIRE ENVIRONEMENT") == "Don Observatoire environnement"
    assert no_receipt_label("Don Observatoire de l'Environnement") is not None
    assert no_receipt_label("ESSO GAICHEL L-8469") is None
    assert no_receipt_label("OBSERVATOIRE DU PATRIMOINE") is None  # not the donation


def test_transfer_naming_another_company_account_is_internal() -> None:
    import uuid

    cash, bank = uuid.uuid4(), uuid.uuid4()
    ibans = {bank: "LU12 0019 3000 0000 0000", cash: "LU99 0000 0000 0000 0000"}
    tx = SimpleNamespace(
        account_id=bank,
        description="VIR INTERNE vers LU99 0000 0000 0000 0000 caisse",
        counterparty=None,
    )
    assert _own_transfer(tx, ibans)
    tx.description = "ESSO GAICHEL"
    assert not _own_transfer(tx, ibans)


def _doc(doc_type: str, doc_date: str, total: str = "100.00", card: str | None = None):
    fields = {"total": total, "date": doc_date, "doc_type": doc_type}
    if card:
        fields["card"] = card
    return SimpleNamespace(fields=[SimpleNamespace(name=k, value=v) for k, v in fields.items()])


def _tx(booked: str, amount: str = "-100.00", card_last4: str | None = None):
    return SimpleNamespace(
        booking_date=date.fromisoformat(booked),
        amount=Decimal(amount),
        description="",
        counterparty=None,
        card_last4=card_last4,
    )


def test_transfer_paid_before_invoice_date_matches() -> None:
    # Invoice dated 23/10, transfer 10/10: paid 13 days ahead.
    assert score(_tx("2026-10-10"), _doc("invoice", "2026-10-23")) > 0.45


def test_direct_debit_weeks_after_statement_matches() -> None:
    # Social security statement dated 10/04, debit 24/04.
    assert score(_tx("2026-04-24"), _doc("statement", "2026-04-10")) > 0.45


def test_same_amount_far_away_is_only_suggested() -> None:
    from justif_api.bank.matching import AUTO, SUGGEST

    far = score(_tx("2026-09-01"), _doc("invoice", "2026-10-23"))  # 52 days ahead
    assert SUGGEST <= far < AUTO
    assert score(_tx("2026-12-23"), _doc("invoice", "2026-10-23")) < AUTO  # 61 days after


def test_card_purchase_keeps_narrow_window() -> None:
    # A card receipt paid 14 days later is not the same purchase.
    doc = _doc("receipt", "2026-04-10", card="4810")
    assert score(_tx("2026-04-24", card_last4="4810"), doc) < 0.8
    assert score(_tx("2026-04-12", card_last4="4810"), doc) >= 0.8


def test_closer_date_scores_higher() -> None:
    near = score(_tx("2026-10-02"), _doc("invoice", "2026-10-01"))
    far = score(_tx("2026-11-20"), _doc("invoice", "2026-10-01"))
    assert near > far > 0.45


def test_wrong_card_still_excludes() -> None:
    doc = _doc("receipt", "2026-04-10", card="4810")
    assert score(_tx("2026-04-10", card_last4="1217"), doc) == 0.0


def test_amount_alone_suggests_and_a_different_amount_never_does() -> None:
    assert (
        score(_tx("2026-10-10", amount="-1773.81"), _doc("invoice", "2026-10-23", "1773.81")) > 0.45
    )
    assert (
        score(_tx("2026-10-10", amount="-1773.80"), _doc("invoice", "2026-10-23", "1773.81")) == 0.0
    )


def test_same_amount_inside_the_window_is_automatic_candidate() -> None:
    from justif_api.bank.matching import AUTO

    # Insurance invoice of 23/10 paid by transfer on 10/10: 13 days ahead.
    assert (
        score(_tx("2026-10-10", amount="-1773.81"), _doc("invoice", "2026-10-23", "1773.81"))
        >= AUTO
    )
    # Same amount long after, and a matching name: a person decides.
    assert score(_tx("2025-07-25"), _doc("invoice", "2026-10-01")) < AUTO
