"""Bank statements (CAMT.053, CSV, card statement PDF) and reconciliation."""

import uuid
from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from justif_api.bank import parsers
from justif_api.db import get_sessionmaker
from justif_api.models import (
    BankTransaction,
    Document,
    DocumentStatus,
    ExtractedField,
    Organization,
)
from tests.test_upload import logged_in  # noqa: F401 (fixture)

IBAN = "LU280019400644750000"


def camt(entries: list[tuple[str, str, str, str]], iban: str = IBAN) -> bytes:
    """entries: (booking date, amount, DBIT|CRDT, text)."""
    ntry = "".join(
        f"""<Ntry><Amt Ccy="EUR">{amount}</Amt><CdtDbtInd>{side}</CdtDbtInd>
        <BookgDt><Dt>{day}</Dt></BookgDt><ValDt><Dt>{day}</Dt></ValDt>
        <AddtlNtryInf>{text}</AddtlNtryInf>
        <NtryDtls><TxDtls><RltdPties><Cdtr><Nm>{text.split()[0]}</Nm></Cdtr></RltdPties>
        <RmtInf><Ustrd>REF {day}</Ustrd></RmtInf></TxDtls></NtryDtls></Ntry>"""
        for day, amount, side, text in entries
    )
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.02"><BkToCstmrStmt>
<Stmt><Id>1</Id><FrToDt><FrDtTm>2026-11-01T00:00:00</FrDtTm><ToDtTm>2026-11-30T23:59:59</ToDtTm></FrToDt>
<Acct><Id><IBAN>{iban}</IBAN></Id></Acct>{ntry}</Stmt></BkToCstmrStmt></Document>""".encode()


def text_pdf(lines: list[str]) -> bytes:
    """A one-page PDF with a real text layer, like an issuer's statement."""
    ops = (
        "BT /F1 9 Tf 40 800 Td 12 TL "
        + " ".join(
            "(" + ln.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") + ") Tj T*"
            for ln in lines
        )
        + " ET"
    )
    stream = ops.encode("latin-1")
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842]"
        b" /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return bytes(out)


CARD_STATEMENT = [
    "BIL - Releve de votre carte VISA Business",
    "Carte XXXX XXXX XXXX 4810   Periode du 01.11.2026 au 30.11.2026",
    "Date      Date ope.  Description                         Montant EUR",
    "03.11     02.11      ESSO GAICHEL L-8469                       47,38",
    "10.11     09.11      CACTUS BERELDANGE                         54,09",
    "15.11     15.11      REMBOURSEMENT AMAZON                       12,00 CR",
    "Montant total a debiter le 05.12.2026                           89,47",
]


# BIL / Worldline layout, two months downloaded as one PDF (as BILnet offers).
BIL_CARD_MONTHS = [
    "Relevé global de carte(s) au 22/11/2025",
    "Mouvements de la carte VISA BUSINESS N° 4940 3627 0009 1217 - J DOE",
    "Date de transaction Date de traitement Description de l'opération Localité Montant en EUR",
    "28/10/2025 22/11/2025 Total Nl000013 Windhof In Windhof - 56,64",
    "30/10/2025 22/11/2025 STRIKINGLY STRIKING.LY 60,77 USD",
    "(0,920026)",
    "- 55,91",
    "Mouvements de la carte BIL VISA Business N° 4940 3627 0483 4810 - J DOE",
    "17/11/2025 22/11/2025 ESSO GAICHEL GAICHEL -80,76",
    "Total des mouvements -193,31",
    "Le montant de 193,31 EUR sera débité en date du 05/12/2025 du compte IBAN"
    " LU29 0024 1101 9100 9500.",
    "Relevé global de carte(s) au 20/12/2025",
    "Mouvements de la carte BIL VISA Business N° 4940 3627 0483 4810 - J DOE",
    "02/12/2025 20/12/2025 Indigo Neo PUTEAUX -4,00",
    "20/11/2025 20/12/2025 STRIKINGLY 3219611687 255,00 USD",
    "(0,843412) + 215,07",
    "Total des mouvements + 211,07",
    "Le montant de 211,07 EUR sera crédité en date du 02/01/2026 sur le compte IBAN"
    " LU29 0024 1101 9100 9500.",
]
BIL_IBAN = "LU290024110191009500"
OLD_CARD_MONTH = [
    "Relevé global de carte(s) au 25/10/2025",
    "Mouvements de la carte VISA BUSINESS N° 4940 3627 0009 1217 - J DOE",
    "01/10/2025 25/10/2025 ESSO GAICHEL GAICHEL - 10,00",
    "Le montant de 10,00 EUR sera débité en date du 07/11/2025 du compte IBAN"
    " LU29 0024 1101 9100 9500.",
]


# --------------------------------------------------------------- parsers


def test_bil_card_statements_one_per_month() -> None:
    text = "\n".join(BIL_CARD_MONTHS)
    assert parsers.looks_like_card_statement(text)
    nov, dec = parsers.parse_card_statements(text)
    # The renewed card is the one the bank debit names; each line keeps its own card.
    assert (nov.last4, nov.iban, nov.total) == ("4810", BIL_IBAN, Decimal("193.31"))
    assert (nov.period_start, nov.period_end) == (date(2025, 10, 28), date(2025, 11, 22))
    assert [(t.description, t.amount, t.card_last4) for t in nov.transactions] == [
        ("Total Nl000013 Windhof In Windhof", Decimal("-56.64"), "1217"),  # a fuel station
        ("STRIKINGLY STRIKING.LY 60,77 USD (0,920026)", Decimal("-55.91"), "1217"),
        ("ESSO GAICHEL GAICHEL", Decimal("-80.76"), "4810"),
    ]
    # Refunds above the purchases: the bank account is credited.
    assert dec.total == Decimal("-211.07")
    assert [t.amount for t in dec.transactions] == [Decimal("-4.00"), Decimal("215.07")]
    for st in (nov, dec):
        assert st.total == -sum(t.amount for t in st.transactions)


def test_camt053() -> None:
    data = camt(
        [
            ("2026-11-04", "47.38", "DBIT", "ESSO GAICHEL CARTE 4810"),
            ("2026-11-05", "1200.00", "CRDT", "CLIENT SA facture 12"),
        ]
    )
    assert parsers.detect_format(data) == "camt053"
    st = parsers.parse_camt053(data)
    assert st.iban == IBAN
    assert (st.period_start, st.period_end) == (date(2026, 11, 1), date(2026, 11, 30))
    out, inc = st.transactions
    assert (out.amount, out.card_last4, out.counterparty) == (Decimal("-47.38"), "4810", "ESSO")
    assert "REF 2026-11-04" in out.description
    assert inc.amount == Decimal("1200.00")


def test_csv_french_bank_export() -> None:
    data = (
        "Relevé compte courant\n\n"
        "Date opération;Date valeur;Libellé;Débit;Crédit\n"
        "04/11/2026;04/11/2026;PAIEMENT CARTE 4810 ESSO GAICHEL;47,38;\n"
        "05/11/2026;05/11/2026;VIR CLIENT SA;;1.200,00\n"
    ).encode("cp1252")
    assert parsers.detect_format(data) == "csv"  # even with title lines above the header
    st = parsers.parse_csv(data)
    assert [t.amount for t in st.transactions] == [Decimal("-47.38"), Decimal("1200.00")]
    assert st.transactions[0].card_last4 == "4810"


def test_csv_bilnet_export() -> None:
    data = (
        "\ufeffBILnet;;;;\n"
        "LIST OF ACCOUNT MOVEMENTS;;;;\n"
        "LU290024110191009500 Current account professional;;;;\n"
        ";;;;\n"
        "Date;Value date;Name;Message;Amount\n"
        '06/11/2026;06/11/2026;Monthly Visa payment;" 49403627****4810 24/10/2026";-319.64\n'
        '29-09-23;29-09-23;TRANSFER;"Beneficiary:AXA ASSURANCES\nLUXEMBOURG SA";-1,235.10\n'
    ).encode()
    st = parsers.parse_csv(data)
    assert st.iban == "LU290024110191009500"  # the account comes from the title lines
    visa, axa = st.transactions
    assert visa.description == "Monthly Visa payment · 49403627****4810 24/10/2026"
    assert (visa.amount, visa.card_last4, visa.counterparty) == (Decimal("-319.64"), "4810", None)
    assert (axa.booking_date, axa.amount) == (date(2023, 9, 29), Decimal("-1235.10"))
    assert "AXA ASSURANCES" in axa.description


def test_card_statement_text() -> None:
    text = "\n".join(CARD_STATEMENT)
    assert parsers.looks_like_card_statement(text)
    st = parsers.parse_card_statement(text)
    assert st.last4 == "4810"
    assert st.total == Decimal("89.47")
    assert [(t.booking_date, t.amount) for t in st.transactions] == [
        (date(2026, 11, 3), Decimal("-47.38")),
        (date(2026, 11, 10), Decimal("-54.09")),
        (date(2026, 11, 15), Decimal("12.00")),
    ]
    invoice = "Facture n° 12\nDate 03.11.2026\nTotal TTC 47,38\nCarte Visa"
    assert not parsers.looks_like_card_statement(invoice)


# ------------------------------------------------------------ end to end


def _doc(org_id: uuid.UUID, supplier: str, day: str, total: str, **extra: str) -> uuid.UUID:
    with get_sessionmaker()() as db:
        doc = Document(
            organization_id=org_id,
            sha256=uuid.uuid4().hex * 2,
            status=DocumentStatus.VALIDATED,
            original_key="x",
        )
        db.add(doc)
        db.flush()
        for name, value in {
            "supplier_name": supplier,
            "date": day,
            "total": total,
            "doc_type": "receipt",
            **extra,
        }.items():
            db.add(
                ExtractedField(
                    document_id=doc.id, name=name, value=value, confidence=1, method="user"
                )
            )
        db.commit()
        return doc.id


def _org() -> uuid.UUID:
    with get_sessionmaker()() as db:
        return db.scalars(select(Organization.id)).one()


def _import_pending() -> None:
    from justif_api.bank.importer import import_statement
    from justif_api.models import Statement

    with get_sessionmaker()() as db:
        for st_id in db.scalars(select(Statement.id).where(Statement.status == "pending")).all():
            import_statement(db, st_id)


def test_bank_and_card_reconciliation(logged_in: TestClient) -> None:  # noqa: F811
    pytest.importorskip("pypdfium2")
    org = _org()
    esso = _doc(org, "Esso Gaichel", "2026-11-02", "47.38", card="4810")
    cactus = _doc(org, "Cactus", "2026-11-09", "54.09")
    lunch = _doc(org, "La Table", "2026-11-12", "35.00", paid_by="personal")
    taxi = _doc(org, "Taxi Colux", "2026-11-14", "15.20", paid_by="personal")
    orphan = _doc(org, "Shell", "2026-11-20", "60.00")

    # The bank statement, dropped like any file: told apart from documents.
    bank = camt(
        [
            ("2026-12-05", "89.47", "DBIT", "DECOMPTE VISA 4810"),
            ("2026-12-06", "50.20", "DBIT", "VIREMENT NOTE DE FRAIS"),
            ("2026-12-07", "18.50", "DBIT", "FRAIS BANCAIRES"),
        ]
    )
    res = logged_in.post("/api/documents", files=[("files", ("bil.xml", bank, "application/xml"))])
    assert res.status_code == 201, res.text
    assert res.json()[0]["kind"] == "statement"
    _import_pending()

    # The card statement PDF, dropped with the receipts: the worker recognizes it.
    from justif_api.processing import process

    res = logged_in.post(
        "/api/documents",
        files=[("files", ("visa.pdf", text_pdf(CARD_STATEMENT), "application/pdf"))],
    )
    assert res.json()[0]["kind"] == "document"
    with get_sessionmaker()() as db:
        process(db, uuid.UUID(res.json()[0]["id"]))
    assert (
        logged_in.get(f"/api/documents/{res.json()[0]['id']}").status_code == 404
    )  # became a statement

    accounts = {a["kind"]: a for a in logged_in.get("/api/bank/accounts").json()}
    assert accounts["bank"]["iban"] == IBAN
    assert accounts["credit_card"]["last4"] == "4810"
    assert accounts["credit_card"]["settles_to"] == accounts["bank"]["id"]

    txs = logged_in.get("/api/bank/transactions").json()
    by = {t["description"].split(" ·")[0]: t for t in txs}
    # Card purchases matched to their receipts, the monthly debit to the card statement.
    assert by["ESSO GAICHEL L-8469"]["status"] == "matched"
    assert by["ESSO GAICHEL L-8469"]["links"][0]["id"] == str(esso)
    assert by["CACTUS BERELDANGE"]["links"][0]["id"] == str(cactus)
    assert (by["DECOMPTE VISA 4810"]["kind"], by["DECOMPTE VISA 4810"]["status"]) == (
        "card_settlement",
        "matched",
    )
    # 35.00 + 15.20: the transfer pays back both expense reports, to be confirmed.
    refund = by["VIREMENT NOTE DE FRAIS"]
    assert refund["kind"] == "reimbursement" and refund["status"] == "open"
    assert {ln["id"] for ln in refund["links"]} == {str(lunch), str(taxi)}
    res = logged_in.post(
        f"/api/bank/transactions/{refund['id']}/link",
        json={"document_ids": [str(lunch), str(taxi)]},
    )
    assert res.json()["status"] == "matched"
    docs = {d["id"]: d for d in logged_in.get("/api/documents").json()}
    assert docs[str(lunch)]["reimbursed"] is True and docs[str(lunch)]["owed_to_me"] is None
    assert docs[str(esso)]["paid_on"] == "2026-11-03"
    assert docs[str(orphan)]["paid_on"] is None  # no payment found: to look into

    # The month view: the card debit opens onto its statement, each line onto its ticket.
    dec = logged_in.get("/api/bank/reconciliation/2026-12").json()
    visa = next(b for b in dec["bank"] if b["description"].startswith("DECOMPTE VISA 4810"))
    assert visa["state"] == "card" and visa["card"]["settled"] is True
    card_lines = {ln["description"]: ln for ln in visa["card"]["lines"]}
    assert card_lines["ESSO GAICHEL L-8469"]["state"] == "justified"
    assert card_lines["ESSO GAICHEL L-8469"]["docs"][0]["id"] == str(esso)
    assert card_lines["REMBOURSEMENT AMAZON"]["state"] == "income"
    fees_line = next(b for b in dec["bank"] if b["description"].startswith("FRAIS BANCAIRES"))
    assert fees_line["state"] == "ignored"  # bank fees need no receipt
    nov = logged_in.get("/api/bank/reconciliation/2026-11").json()
    assert [d["id"] for d in nov["orphan_docs"]] == [str(orphan)]  # paid from nowhere known
    [summary] = [
        m for m in logged_in.get("/api/bank/reconciliation").json() if m["month"] == "2026-12"
    ]
    assert summary["bank"]["card"] == 1 and summary["card"]["justified"] == 2

    # "Not this receipt": removed, and matching again never brings it back.
    esso_tx = by["ESSO GAICHEL L-8469"]["id"]
    res = logged_in.delete(f"/api/bank/transactions/{esso_tx}/links/{esso}")
    assert (res.json()["status"], res.json()["links"]) == ("open", [])
    logged_in.post("/api/bank/match")

    def esso_line() -> dict:
        month = logged_in.get("/api/bank/reconciliation/2026-12").json()
        card = next(b["card"] for b in month["bank"] if b["card"])
        return next(ln for ln in card["lines"] if ln["id"] == esso_tx)

    line = esso_line()
    assert (line["state"], line["docs"], line["rejected"]) == ("missing", [], 1)
    # Changing one's mind brings it back.
    logged_in.delete(f"/api/bank/transactions/{esso_tx}/rejections")
    line = esso_line()
    assert (line["state"], line["rejected"]) == ("justified", 0)

    # Bank fees: nothing to expect, labelled by the rule; a transfer can be marked internal.
    fees = by["FRAIS BANCAIRES"]
    assert logged_in.get("/api/bank/labels").json() == ["Frais bancaires"]
    assert (
        logged_in.post(
            f"/api/bank/transactions/{fees['id']}/internal", json={"internal": True}
        ).json()["status"]
        == "internal"
    )
    assert (
        logged_in.post(
            f"/api/bank/transactions/{fees['id']}/internal", json={"internal": False}
        ).json()["status"]
        == "open"
    )
    fees_out = logged_in.post(
        f"/api/bank/transactions/{fees['id']}/ignore", json={"ignored": True}
    ).json()
    assert fees_out["status"] == "ignored" and fees_out["label"] == "Frais bancaires"

    # The same files again: nothing is imported twice.
    again = logged_in.post(
        "/api/documents", files=[("files", ("bil.xml", bank, "application/xml"))]
    )
    assert again.json()[0]["duplicate"] is True
    with get_sessionmaker()() as db:
        assert len(db.scalars(select(BankTransaction)).all()) == 6


def test_multi_month_card_pdf_settles_each_monthly_debit(
    logged_in: TestClient,  # noqa: F811
) -> None:
    pytest.importorskip("pypdfium2")
    bank = camt(
        [
            ("2025-12-05", "193.31", "DBIT", "Monthly Visa payment 49403627****4810 22/11/2025"),
            ("2026-01-02", "211.07", "CRDT", "Monthly Visa payment 49403627****4810 20/12/2025"),
        ],
        iban=BIL_IBAN,
    )
    logged_in.post("/api/documents", files=[("files", ("bil.xml", bank, "application/xml"))])
    _import_pending()
    with get_sessionmaker()() as db:
        from justif_api.ingest import ingest_statement

        got = ingest_statement(
            db,
            _org(),
            "visa.pdf",
            text_pdf(OLD_CARD_MONTH + BIL_CARD_MONTHS),
            "card_pdf",
            defer=False,
        )
    _import_pending()

    statements = {s["filename"]: s for s in logged_in.get("/api/bank/statements").json()}
    assert {
        "visa.pdf — 25/10/2025",
        "visa.pdf — 22/11/2025",
        "visa.pdf — 20/12/2025",
    } <= set(statements)
    accounts = logged_in.get("/api/bank/accounts").json()
    [bank_acc] = [a for a in accounts if a["kind"] == "bank"]
    cards = {a["last4"]: a for a in accounts if a["kind"] == "credit_card"}
    # Each month goes to its own card, not to the first month's.
    assert set(cards) == {"1217", "4810"}
    assert cards["4810"]["settles_to"] == bank_acc["id"]
    txs = logged_in.get("/api/bank/transactions").json()
    monthly = [t for t in txs if t["description"].startswith("Monthly Visa")]
    assert {(t["kind"], t["status"]) for t in monthly} == {("card_settlement", "matched")}
    assert len({t["settles_statement_id"] for t in monthly}) == 2

    # A month downloaded twice (another multi-month file) adds no statement.
    with get_sessionmaker()() as db:
        from justif_api.ingest import ingest_statement

        ingest_statement(
            db, _org(), "visa-2.pdf", text_pdf(BIL_CARD_MONTHS[11:]), "card_pdf", defer=False
        )
    _import_pending()
    assert len(logged_in.get("/api/bank/statements").json()) == len(statements) + 1

    # Importing the same file again creates nothing.
    with get_sessionmaker()() as db:
        from justif_api.bank.importer import import_statement

        import_statement(db, got.statement.id)
    assert len(logged_in.get("/api/bank/statements").json()) == len(statements) + 1


def test_full_card_number_is_refused(logged_in: TestClient) -> None:  # noqa: F811
    res = logged_in.post(
        "/api/bank/accounts",
        json={"name": "Visa", "kind": "credit_card", "last4": "4940361234564810"},
    )
    assert res.status_code == 422
    ok = logged_in.post(
        "/api/bank/accounts",
        json={"name": "BIL pro", "kind": "bank", "iban": "lu28 0019 4006 4475 0000"},
    )
    assert ok.json()["iban"] == IBAN


def test_movement_is_matched_again_once_its_receipt_is_deleted(
    logged_in: TestClient,  # noqa: F811
) -> None:
    """Deleting a receipt removes its link: the movement must be open again, not stuck matched."""
    from justif_api.bank.matching import match_organization
    from justif_api.models import BankTransaction, Document

    org = _org()
    bank = camt([("2026-11-05", "100.00", "DBIT", "VIR SALAIRE DUPONT")])
    res = logged_in.post("/api/documents", files=[("files", ("bil.xml", bank, "application/xml"))])
    assert res.status_code == 201, res.text
    _import_pending()

    def rematch() -> None:
        with get_sessionmaker()() as db:
            match_organization(db, org)

    def state() -> tuple[str, list[str]]:
        with get_sessionmaker()() as db:
            tx = db.scalars(select(BankTransaction).where(BankTransaction.amount == -100)).one()
            return tx.status, [str(ln.document_id) for ln in tx.links if ln.status == "confirmed"]

    first = _doc(org, "Dupont", "2026-11-01", "100.00")
    rematch()
    assert state() == ("matched", [str(first)])

    with get_sessionmaker()() as db:
        db.delete(db.get(Document, first))
        db.commit()
    rematch()
    assert state() == ("open", [])

    second = _doc(org, "Dupont", "2026-11-01", "100.00")
    rematch()
    assert state() == ("matched", [str(second)])


def test_document_with_two_totals_is_suggested_never_automatic(
    logged_in: TestClient,  # noqa: F811
) -> None:
    """A payslip read with one total per page: paid in one transfer (the sum) or in one of the
    two amounts, the pair is a suggestion for a person, never confirmed on its own."""
    from justif_api.bank.matching import match_organization
    from justif_api.models import BankTransaction

    org = _org()
    bank = camt(
        [
            ("2026-11-05", "3831.47", "DBIT", "VIR SALAIRE DUPONT"),
            ("2026-11-20", "2031.47", "DBIT", "VIR SALAIRE DUPONT"),
        ]
    )
    res = logged_in.post("/api/documents", files=[("files", ("bil.xml", bank, "application/xml"))])
    assert res.status_code == 201, res.text
    _import_pending()
    payslip = _doc(org, "Dupont", "2026-11-01", "1800.00", total_alternatives="2031.47")

    with get_sessionmaker()() as db:
        match_organization(db, org)
        links = {
            (float(tx.amount), ln.status, str(ln.document_id))
            for tx in db.scalars(select(BankTransaction)).all()
            for ln in tx.links
        }
    assert links == {
        (-3831.47, "suggested", str(payslip)),
        (-2031.47, "suggested", str(payslip)),
    }
