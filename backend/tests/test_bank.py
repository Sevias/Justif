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


# --------------------------------------------------------------- parsers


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

    # Bank fees: nothing to expect.
    fees = by["FRAIS BANCAIRES"]
    assert (
        logged_in.post(
            f"/api/bank/transactions/{fees['id']}/ignore", json={"ignored": True}
        ).json()["status"]
        == "ignored"
    )

    # The same files again: nothing is imported twice.
    again = logged_in.post(
        "/api/documents", files=[("files", ("bil.xml", bank, "application/xml"))]
    )
    assert again.json()[0]["duplicate"] is True
    with get_sessionmaker()() as db:
        assert len(db.scalars(select(BankTransaction)).all()) == 6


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
