import csv
import io
import uuid
import zipfile
from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from justif_api import storage
from justif_api.db import get_sessionmaker
from justif_api.export.csvio import safe_text, write_csv
from justif_api.export.odoo import country_of_vat, supplier_key
from justif_api.models import Document, DocumentStatus, ExtractedField, Organization, Page, VatLine
from tests.conftest import PASSWORD


@pytest.fixture
def logged_in(client: TestClient, owner: str) -> TestClient:
    client.post("/api/auth/login", json={"email": owner, "password": PASSWORD})
    return client


def make_doc(
    *,
    supplier: str | None = "Garage Dupont",
    vat: str | None = "LU18644983",
    day: str | None = "2026-03-10",
    number: str | None = "F-1",
    total: str | None = "117.00",
    currency: str = "EUR",
    doc_type: str = "invoice",
    category: str | None = "fuel",
    vat_lines: tuple[tuple[str, str, str], ...] = (("17", "100.00", "17.00"),),
    status: DocumentStatus = DocumentStatus.VALIDATED,
    ocr_text: str = "",
    key: str | None = "documents/x/original.pdf",
) -> str:
    with get_sessionmaker()() as db:
        org = db.query(Organization).one()
        doc = Document(
            organization_id=org.id,
            status=status,
            original_key=key,
            original_filename="scan.pdf",
            sha256=uuid.uuid4().hex * 2,
        )
        db.add(doc)
        db.flush()
        values = {
            "supplier_name": supplier,
            "supplier_vat": vat,
            "date": day,
            "doc_number": number,
            "total": total,
            "currency": currency,
            "doc_type": doc_type,
            "category": category,
        }
        for name, value in values.items():
            db.add(
                ExtractedField(
                    document_id=doc.id, name=name, value=value, confidence=1.0, method="user"
                )
            )
        for i, (rate, base, vat_amount) in enumerate(vat_lines):
            db.add(
                VatLine(
                    document_id=doc.id,
                    position=i,
                    rate=Decimal(rate),
                    base=Decimal(base),
                    vat=Decimal(vat_amount),
                    confidence=1.0,
                )
            )
        if ocr_text:
            db.add(
                Page(
                    document_id=doc.id,
                    index=0,
                    display_key="d",
                    thumb_key="t",
                    width=1,
                    height=1,
                    ocr_engine="test",
                    ocr=[{"text": ocr_text}],
                )
            )
        db.commit()
        return str(doc.id)


def preview(c: TestClient, **extra: str) -> dict[str, object]:
    params = {"start": "2026-01-01", "end": "2026-12-31", **extra}
    res = c.get("/api/export/preview", params=params)
    assert res.status_code == 200, res.text
    return res.json()  # type: ignore[no-any-return]


def codes(data: dict[str, object], doc_id: str) -> set[str]:
    docs = data["documents"]
    assert isinstance(docs, list)
    [d] = [d for d in docs if d["id"] == doc_id]
    return {a["code"] for a in d["anomalies"]}


@pytest.fixture(autouse=True)
def fake_storage(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(storage, "get_object", lambda key: b"%PDF fake")


def do_export(c: TestClient, **extra: str) -> zipfile.ZipFile:
    params = {"start": "2026-01-01", "end": "2026-12-31", **extra}
    res = c.post("/api/export", params=params)
    assert res.status_code == 200, res.text
    return zipfile.ZipFile(io.BytesIO(res.content))


def rows(z: zipfile.ZipFile, name: str) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(z.read(name).decode("utf-8"))))


def test_only_validated_documents_in_period(logged_in: TestClient) -> None:
    inside = make_doc()
    make_doc(status=DocumentStatus.NEEDS_REVIEW)
    make_doc(day="2025-12-31")
    data = preview(logged_in)
    assert data["count"] == 1
    assert [d["id"] for d in data["documents"]] == [inside]  # type: ignore[index]


def test_several_vat_rates_make_one_line_each(logged_in: TestClient) -> None:
    doc = make_doc(
        total="130.00",
        vat_lines=(("17", "100.00", "17.00"), ("3", "10.68", "0.32"), ("0", "2", "0")),
    )
    logged_in.put(
        "/api/export/settings",
        json={
            "account_map": {"fuel": "6061"},
            "tax_map": {"17.00": "17% achat", "3.00": "3% achat", "0.00": "0% achat"},
            "journal": "Achats",
        },
    )
    z = do_export(logged_in)
    lines = rows(z, "2_factures_fournisseurs.csv")
    assert len(lines) == 3
    assert lines[0]["id"].endswith(doc.replace("-", ""))
    assert lines[1]["id"] == "" and lines[2]["partner_id/id"] == ""
    assert [ln["invoice_line_ids/tax_ids"] for ln in lines] == ["17% achat", "3% achat", "0% achat"]
    assert lines[0]["invoice_line_ids/account_id"] == "6061"
    assert lines[0]["journal_id"] == "Achats"
    assert lines[0]["invoice_date"] == "2026-03-10"


def test_credit_note_is_a_refund_with_positive_lines_and_negative_totals(
    logged_in: TestClient,
) -> None:
    make_doc(doc_type="credit_note", total="-117.00", vat_lines=(("17", "-100.00", "-17.00"),))
    data = preview(logged_in)
    assert data["totals"]["EUR"]["ttc"] == "-117.00"  # type: ignore[index]
    [line] = rows(do_export(logged_in), "2_factures_fournisseurs.csv")
    assert line["move_type"] == "in_refund"
    assert line["invoice_line_ids/price_unit"] == "100.00"


def test_reverse_charge_regime_and_foreign_currency(logged_in: TestClient) -> None:
    doc = make_doc(
        vat="DE123456789",
        currency="USD",
        vat_lines=(("0", "117.00", "0"),),
        ocr_text="Reverse charge",
    )
    data = preview(logged_in)
    assert {"foreign_currency", "regime_check"} <= codes(data, doc)
    z = do_export(logged_in)
    [recap] = rows(z, "recapitulatif.csv")
    assert recap["regime_tva"] == "Autoliquidation"
    assert recap["devise"] == "USD"
    assert rows(z, "2_factures_fournisseurs.csv")[0]["currency_id"] == "USD"
    assert data["totals"].keys() == {"USD"}  # type: ignore[union-attr]


def test_missing_values_are_reported_not_invented(logged_in: TestClient) -> None:
    no_vat = make_doc(vat_lines=(), number=None, category=None)
    no_date = make_doc(day=None)
    data = preview(logged_in)
    assert {"no_vat", "no_number", "no_category", "no_account"} & codes(data, no_vat) >= {
        "no_vat",
        "no_number",
    }
    assert "no_date" in codes(data, no_date)
    assert data["count"] == 1 and data["excluded"] == 1
    [line] = rows(do_export(logged_in), "2_factures_fournisseurs.csv")
    assert line["invoice_line_ids/tax_ids"] == "" and line["ref"] == ""
    assert line["invoice_line_ids/price_unit"] == "117.00"


def test_sum_mismatch_and_category_without_account(logged_in: TestClient) -> None:
    doc = make_doc(total="120.00")
    found = codes(preview(logged_in), doc)
    assert {"sum_mismatch", "no_account", "no_tax"} <= found


def test_same_day_tickets_with_distinct_numbers_are_not_duplicates(logged_in: TestClient) -> None:
    a = make_doc(number="44320225", total="10.00", vat_lines=(("0", "10.00", "0"),))
    b = make_doc(number="44320226", total="10.00", vat_lines=(("0", "10.00", "0"),))
    c = make_doc(number="F-9", total="50.00", vat_lines=(("0", "50.00", "0"),))
    d = make_doc(number="F-9", total="50.00", vat_lines=(("0", "50.00", "0"),))
    data = preview(logged_in)
    assert "duplicate" not in codes(data, a) | codes(data, b)
    assert "duplicate" in codes(data, c) and "duplicate" in codes(data, d)


def test_reexport_keeps_stable_ids_and_history_flags_documents(logged_in: TestClient) -> None:
    make_doc()
    first = do_export(logged_in)
    assert preview(logged_in)["count"] == 0
    data = preview(logged_in, include_exported="true")
    assert data["count"] == 1
    again = do_export(logged_in, include_exported="true")
    key = "2_factures_fournisseurs.csv"
    assert rows(first, key)[0]["id"] == rows(again, key)[0]["id"]
    assert rows(first, "1_fournisseurs.csv")[0]["id"] == rows(again, "1_fournisseurs.csv")[0]["id"]
    history = logged_in.get("/api/export/history").json()
    assert len(history) == 2 and history[0]["document_count"] == 1
    assert "already_exported" in codes(data, data["documents"][0]["id"])  # type: ignore[index]


def test_nothing_to_export_is_a_400(logged_in: TestClient) -> None:
    res = logged_in.post("/api/export", params={"start": "2026-01-01", "end": "2026-12-31"})
    assert res.status_code == 400


def test_zip_contains_named_files_and_summary(logged_in: TestClient) -> None:
    make_doc(number="FA/2026 1")
    z = do_export(logged_in)
    names = z.namelist()
    assert "pieces/2026-03-10_garage-dupont_fa-2026-1.pdf" in names
    assert {
        "1_fournisseurs.csv",
        "2_factures_fournisseurs.csv",
        "recapitulatif.csv",
        "resume.txt",
    } <= set(names)
    assert "provisoires" in z.read("resume.txt").decode()


def test_csv_neutralises_formulas_in_text_but_not_amounts() -> None:
    assert safe_text("=SUM(A1)") == "'=SUM(A1)"
    assert safe_text("@cmd") == "'@cmd" and safe_text("+1") == "'+1" and safe_text("-x") == "'-x"
    out = write_csv(["name", "amount", "day"], [["=evil", Decimal("-12.50"), date(2026, 1, 2)]])
    assert out.decode() == "name,amount,day\n'=evil,-12.50,2026-01-02\n"


def test_supplier_helpers() -> None:
    assert country_of_vat("EL123456789") == "GR"
    assert country_of_vat("LU18644983") == "LU" and country_of_vat("") == ""
    assert supplier_key("LU 1864 4983", "x") == supplier_key("LU18644983", "y")


def test_fill_zero_vat_adds_line_without_touching_others(logged_in: TestClient) -> None:
    from justif_api.cli import fill_zero_vat

    stated = make_doc(vat_lines=(), ocr_text="Total TTC 10.00\nTVA (0%) 0.00", total="10.00")
    other = make_doc(vat_lines=(), ocr_text="Total 10.00", total="10.00")
    with get_sessionmaker()() as db:
        assert fill_zero_vat(db) == 1
    with get_sessionmaker()() as db:
        assert [(v.rate, v.base) for v in db.get(Document, stated).vat_lines] == [  # type: ignore[union-attr]
            (Decimal("0"), Decimal("10.00"))
        ]
        assert db.get(Document, other).vat_lines == []  # type: ignore[union-attr]
