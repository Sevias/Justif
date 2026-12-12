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


# ------------------------------------------------ same day / near dates (second pass)

import uuid  # noqa: E402

from justif_api.bank.matching import AUTO, SUGGEST, _pair_identical, _pair_nearby  # noqa: E402


def _movement(booked: str, amount: str = "-4.00") -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        status="open",
        links=[],
        booking_date=date.fromisoformat(booked),
        amount=Decimal(amount),
        description="Indigo Neo PUTEAUX",
        counterparty=None,
        card_last4="4810",
    )


def _receipt(doc_date: str, total: str = "4.00", number: str = "") -> SimpleNamespace:
    fields = {"total": total, "date": doc_date, "doc_type": "invoice", "card": "4810"}
    if number:
        fields["doc_number"] = number
    return SimpleNamespace(
        id=uuid.uuid4(),
        fields=[SimpleNamespace(name=k, value=v) for k, v in fields.items()],
    )


def _pairs(txs, docs):
    out = []
    for tx in txs:
        for doc in docs:
            sc = score(tx, doc)
            if sc >= SUGGEST:
                out.append((sc, tx, doc))
    return sorted(out, key=lambda p: -p[0])


def _confirmed(tx) -> list:
    return [ln for ln in tx.links if ln.status == "confirmed"]


def test_same_day_same_amount_pairs_one_by_one() -> None:
    txs = [_movement("2026-11-27"), _movement("2026-11-27")]
    docs = [_receipt("2026-11-27", number="43933757"), _receipt("2026-11-27", number="43947578")]
    used: set = set()
    stats = {"matched": 0}
    _pair_identical(_pairs(txs, docs), used, stats)
    assert stats["matched"] == 2
    assert all(tx.status == "matched" for tx in txs)
    assert {_confirmed(tx)[0].document_id for tx in txs} == {d.id for d in docs}
    assert {_confirmed(tx)[0].method for tx in txs} == {"auto_group"}


def test_unequal_counts_are_left_to_a_person() -> None:
    txs = [_movement("2026-11-27")]
    docs = [_receipt("2026-11-27"), _receipt("2026-11-27")]
    used: set = set()
    _pair_identical(_pairs(txs, docs), used, {"matched": 0})
    assert txs[0].status == "open"
    assert not used


def test_near_date_pass_takes_closest_date_and_never_steals_an_exact_day() -> None:
    # Movement of the 10th, receipt of the 12th (2 days) and one of the 10th: exact day wins.
    tx = _movement("2026-11-10")
    near, exact = _receipt("2026-11-12"), _receipt("2026-11-10")
    used: set = set()
    _pair_nearby(_pairs([tx], [near, exact]), used, {"matched": 0})
    assert tx.status == "matched"
    assert _confirmed(tx)[0].document_id == exact.id
    assert _confirmed(tx)[0].method == "auto_near"
    assert near.id not in used


def test_near_date_beyond_three_days_is_not_paired() -> None:
    tx = _movement("2026-11-10")
    doc = _receipt("2026-11-15")  # 5 days: outside the window
    used: set = set()
    _pair_nearby(_pairs([tx], [doc]), used, {"matched": 0})
    assert tx.status == "open"
    assert not used
    assert score(tx, doc) < AUTO


def test_exact_day_survives_the_per_document_cap() -> None:
    # One 4 EUR receipt of the 30th, with same-amount movements of the days around it:
    # every one scores 1.0, the exact day must still be kept among the best three.
    from justif_api.bank.matching import PER_DOCUMENT, _best_per_document

    doc = _receipt("2026-04-30")
    txs = [
        _movement(d) for d in ("2026-04-28", "2026-04-29", "2026-05-01", "2026-05-02", "2026-04-30")
    ]
    kept = _best_per_document(_pairs(txs, [doc]))
    assert len(kept) == PER_DOCUMENT
    assert txs[-1].booking_date == date(2026, 4, 30)
    assert any(tx is txs[-1] for _sc, tx, _d in kept)


# ------------------------------------------------ reference number


def _numbered(number: str, total: str = "100.00", doc_date: str = "2026-10-01"):
    fields = {"total": total, "date": doc_date, "doc_type": "invoice", "doc_number": number}
    return SimpleNamespace(fields=[SimpleNamespace(name=k, value=v) for k, v in fields.items()])


def test_reference_number_found_whatever_the_separators() -> None:
    from justif_api.bank.matching import reference_hit

    tx = _tx("2026-10-10")
    tx.description = "VIREMENT · Facture FA 2026/0042 merci"
    assert reference_hit(tx, _numbered("FA2026-0042"))
    assert not reference_hit(tx, _numbered("FA2026-004"))  # part of a longer number
    assert not reference_hit(tx, _numbered("2026"))  # too short to mean anything
    assert not reference_hit(tx, _numbered(""))


def test_reference_settles_a_late_payment_but_not_another_amount() -> None:
    tx = _tx("2027-03-10")
    tx.description = "Facture 884512"
    assert score(tx, _numbered("884512")) == 1.0  # five months late: the number is enough
    assert SUGGEST <= score(tx, _numbered("884512", total="90.00")) < AUTO
    assert score(tx, _numbered("999999", total="90.00")) == 0.0
