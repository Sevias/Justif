import io
import uuid

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont
from sqlalchemy import select, text

from justif_api.db import get_sessionmaker
from justif_api.models import (
    Correction,
    Document,
    DocumentStatus,
    ExtractedField,
    Organization,
    Supplier,
)
from tests.conftest import PASSWORD


def receipt_jpeg(seed: str = "") -> bytes:
    """A small, clean synthetic receipt the OCR can read."""
    im = Image.new("RGB", (900, 1200), "white")
    draw = ImageDraw.Draw(im)
    font = ImageFont.load_default(size=44)
    rows = [
        "BOULANGERIE TEST SARL",
        "TVA LU 18644983",
        "Date: 03.11.2026",
        "Pain          10.00",
        "TVA 3%  10.00  0.30",
        "TOTAL EUR     10.30",
        "Carte VISA    10.30",
        seed,
    ]
    for i, line in enumerate(rows):
        draw.text((60, 80 + i * 110), line, fill="black", font=font)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=92)
    return buf.getvalue()


@pytest.fixture
def logged_in(client: TestClient, owner: str) -> TestClient:
    client.post("/api/auth/login", json={"email": owner, "password": PASSWORD})
    return client


def upload(client: TestClient, data: bytes, name: str = "ticket.jpg") -> list[dict[str, object]]:
    res = client.post("/api/documents", files=[("files", (name, data, "image/jpeg"))])
    assert res.status_code == 201, res.text
    return res.json()  # type: ignore[no-any-return]


def test_upload_stores_original_and_queues_processing(logged_in: TestClient) -> None:
    [result] = upload(logged_in, receipt_jpeg())
    assert result["duplicate"] is False
    with get_sessionmaker()() as db:
        doc = db.get(Document, result["id"])
        assert doc is not None and doc.status == DocumentStatus.UPLOADED
        assert doc.content_type == "image/jpeg"
        jobs = db.execute(text("select task_name, args from procrastinate_jobs order by id")).all()
    assert jobs[-1].task_name == "process_document"
    assert jobs[-1].args == {"document_id": result["id"]}


def test_same_file_twice_is_a_duplicate(logged_in: TestClient) -> None:
    data = receipt_jpeg()
    [first] = upload(logged_in, data)
    [second] = upload(logged_in, data, "copie.jpg")
    assert second == {**first, "duplicate": True}


def test_rejects_non_images(logged_in: TestClient) -> None:
    res = logged_in.post(
        "/api/documents", files=[("files", ("notes.txt", b"hello world", "text/plain"))]
    )
    assert res.status_code == 415


def test_upload_requires_login(client: TestClient) -> None:
    res = client.post("/api/documents", files=[("files", ("t.jpg", receipt_jpeg(), "image/jpeg"))])
    assert res.status_code == 401


def test_process_review_and_validate(logged_in: TestClient) -> None:
    pytest.importorskip("rapidocr")
    from justif_api.processing import process

    [result] = upload(logged_in, receipt_jpeg())
    doc_id = result["id"]
    with get_sessionmaker()() as db:
        process(db, uuid.UUID(str(doc_id)))

    detail = logged_in.get(f"/api/documents/{doc_id}").json()
    assert detail["status"] == "needs_review"
    fields = detail["fields"]
    assert fields["total"]["value"] == "10.30"
    assert fields["date"]["value"] == "2026-11-03"
    assert fields["supplier_vat"]["value"] == "LU18644983"
    assert fields["payment_method"]["value"] == "card"
    assert [(v["rate"], v["base"], v["vat"]) for v in detail["vat_lines"]] == [
        ("3.00", "10.00", "0.30")
    ]
    assert fields["total"]["bbox"] is not None

    assert detail["pages"][0]["clean_method"] in ("paper", "text", "none")
    for kind in ("display", "thumb", "original", "archive"):
        img = logged_in.get(f"/api/documents/{doc_id}/pages/0/{kind}")
        assert img.status_code == 200
        assert Image.open(io.BytesIO(img.content)).getexif() == {}  # metadata stripped

    res = logged_in.patch(
        f"/api/documents/{doc_id}",
        json={
            "fields": {"supplier_name": "Boulangerie Test", "category": "client_gifts"},
            "validate": True,
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "validated"
    assert body["fields"]["supplier_name"] == {
        "value": "Boulangerie Test",
        "confidence": 1.0,
        "method": "user",
        "page_index": body["fields"]["supplier_name"]["page_index"],
        "bbox": body["fields"]["supplier_name"]["bbox"],
    }
    with get_sessionmaker()() as db:
        assert {c.field for c in db.scalars(select(Correction))} == {"supplier_name", "category"}
        supplier = db.scalars(select(Supplier)).one()
        assert (supplier.name, supplier.vat_number, supplier.category) == (
            "Boulangerie Test",
            "LU18644983",
            "client_gifts",
        )

    # The next receipt from the same supplier is recognised from memory.
    [second] = upload(logged_in, receipt_jpeg("ticket 2"))
    with get_sessionmaker()() as db:
        process(db, uuid.UUID(str(second["id"])))
    fields = logged_in.get(f"/api/documents/{second['id']}").json()["fields"]
    assert fields["supplier_name"]["value"] == "Boulangerie Test"
    assert fields["supplier_name"]["method"] == "memory"
    assert fields["category"]["value"] == "client_gifts"


def test_invalid_edit_is_rejected(logged_in: TestClient) -> None:
    [result] = upload(logged_in, receipt_jpeg())
    with get_sessionmaker()() as db:
        doc = db.get(Document, result["id"])
        assert doc is not None
        doc.status = DocumentStatus.NEEDS_REVIEW
        db.commit()
    for patch in ({"total": "douze"}, {"date": "31/02/2026"}, {"category": "nope"}):
        res = logged_in.patch(f"/api/documents/{result['id']}", json={"fields": patch})
        assert res.status_code == 422, patch


def test_other_organization_cannot_see_or_delete(logged_in: TestClient) -> None:
    with get_sessionmaker()() as db:
        other = Organization(name="Autre")
        db.add(other)
        db.flush()
        doc = Document(organization_id=other.id, original_filename="secret.jpg")
        db.add(doc)
        db.commit()
        doc_id = doc.id
    assert logged_in.get(f"/api/documents/{doc_id}").status_code == 404
    assert logged_in.delete(f"/api/documents/{doc_id}").status_code == 404
    assert logged_in.get(f"/api/documents/{doc_id}/pages/0/display").status_code == 404


def test_delete_removes_document(logged_in: TestClient) -> None:
    [result] = upload(logged_in, receipt_jpeg())
    assert logged_in.delete(f"/api/documents/{result['id']}").status_code == 204
    assert logged_in.get(f"/api/documents/{result['id']}").status_code == 404


def test_clean_images_backfills_old_documents(logged_in: TestClient) -> None:
    pytest.importorskip("rapidocr")
    from justif_api.cli import clean_images
    from justif_api.models import Page
    from justif_api.processing import process

    [result] = upload(logged_in, receipt_jpeg())
    doc_id = uuid.UUID(str(result["id"]))
    with get_sessionmaker()() as db:
        process(db, doc_id)
        # Simulate a document processed before the cleanup step.
        page = db.scalars(select(Page)).one()
        page.archive_key = page.original_display_key = page.transform = None
        db.commit()
    logged_in.patch(f"/api/documents/{doc_id}", json={"validate": True})

    clean_images()

    detail = logged_in.get(f"/api/documents/{doc_id}").json()
    assert detail["status"] == "validated"  # untouched
    assert detail["fields"]["total"]["value"] == "10.30"
    assert logged_in.get(f"/api/documents/{doc_id}/pages/0/archive").status_code == 200


def test_multi_page_pdf(logged_in: TestClient) -> None:
    pytest.importorskip("pypdfium2")
    from justif_api.processing import process

    font = ImageFont.load_default(size=36)
    pages = []
    for rows in (
        ["COWORKLY SARL", "TVA LU 18644983", "Facture FAC/2026/00142", "Date: 03.11.2026"],
        ["Bureau coworking   350.00", "TVA 17%  350.00  59.50", "TOTAL EUR   409.50"],
    ):
        im = Image.new("RGB", (1240, 1754), "white")
        draw = ImageDraw.Draw(im)
        for i, row in enumerate(rows):
            draw.text((120, 200 + i * 120), row, fill="black", font=font)
        pages.append(im)
    buf = io.BytesIO()
    pages[0].save(buf, "PDF", resolution=150, save_all=True, append_images=pages[1:])

    res = logged_in.post(
        "/api/documents", files=[("files", ("facture.pdf", buf.getvalue(), "application/pdf"))]
    )
    assert res.status_code == 201, res.text
    doc_id = res.json()[0]["id"]
    with get_sessionmaker()() as db:
        process(db, uuid.UUID(doc_id))

    detail = logged_in.get(f"/api/documents/{doc_id}").json()
    assert detail["content_type"] == "application/pdf"
    assert [p["clean_method"] for p in detail["pages"]] == ["pdf", "pdf"]
    total = detail["fields"]["total"]
    assert total["value"] == "409.50"
    assert total["page_index"] == 1
    assert detail["fields"]["date"]["page_index"] == 0
    assert detail["fields"]["supplier_vat"]["value"] == "LU18644983"
    for index in (0, 1):
        assert logged_in.get(f"/api/documents/{doc_id}/pages/{index}/display").status_code == 200
    pdf = logged_in.get(f"/api/documents/{doc_id}/file")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF-")
    assert "facture.pdf" in pdf.headers["content-disposition"]


def test_manual_crop_and_rotation(logged_in: TestClient) -> None:
    pytest.importorskip("rapidocr")
    from justif_api.processing import process
    from justif_api.worker import recrop_page

    [result] = upload(logged_in, receipt_jpeg("crop"))
    doc_id = str(result["id"])
    with get_sessionmaker()() as db:
        process(db, uuid.UUID(doc_id))
    detail = logged_in.get(f"/api/documents/{doc_id}").json()
    crop = detail["pages"][0]["crop"]
    assert crop is not None and len(crop) == 4

    def crop_to(quad: list[list[float]] | None) -> dict:  # type: ignore[type-arg]
        res = logged_in.put(f"/api/documents/{doc_id}/pages/0/crop", json={"quad": quad})
        assert res.status_code == 202, res.text
        assert logged_in.get(f"/api/documents/{doc_id}").json()["status"] == "processing"
        recrop_page(document_id=doc_id, index=0, quad=quad, status="needs_review")
        out: dict = logged_in.get(f"/api/documents/{doc_id}").json()  # type: ignore[type-arg]
        assert out["status"] == "needs_review"
        return out

    whole = crop_to([[0, 0], [1, 0], [1, 1], [0, 1]])
    page = whole["pages"][0]
    assert page["clean_method"] == "manual"
    assert page["version"] == 1
    with get_sessionmaker()() as db:  # nothing left to backfill
        from justif_api.cli import fill_crops

        assert fill_crops(db) == 0
    original = Image.open(io.BytesIO(receipt_jpeg("crop")))
    assert abs(page["width"] / page["height"] - original.width / original.height) < 0.01
    x0, y0, x1, y1 = whole["fields"]["total"]["bbox"]

    # A quarter turn clockwise: the bottom-left corner becomes the top-left one.
    turned = crop_to([[0, 1], [0, 0], [1, 0], [1, 1]])
    assert turned["pages"][0]["width"] == page["height"]
    assert turned["pages"][0]["version"] == 2
    expected = (1 - y1, x0, 1 - y0, x1)
    assert all(
        abs(a - b) < 0.01 for a, b in zip(turned["fields"]["total"]["bbox"], expected, strict=True)
    )
    assert turned["fields"]["total"]["value"] == "10.30"  # values are kept

    auto = crop_to(None)
    assert auto["pages"][0]["clean_method"] in ("paper", "text", "none")
    img = logged_in.get(f"/api/documents/{doc_id}/pages/0/display")
    assert img.status_code == 200

    tiny = [[0.5, 0.5], [0.51, 0.5], [0.51, 0.51], [0.5, 0.51]]
    res = logged_in.put(f"/api/documents/{doc_id}/pages/0/crop", json={"quad": tiny})
    assert res.status_code == 422


def test_verso_is_a_second_page_and_keeps_hand_edits(logged_in: TestClient) -> None:
    pytest.importorskip("rapidocr")
    from justif_api.processing import process

    [result] = upload(logged_in, receipt_jpeg("recto"))
    doc_id = result["id"]
    with get_sessionmaker()() as db:
        process(db, uuid.UUID(str(doc_id)))
        total = db.scalars(
            select(ExtractedField).where(
                ExtractedField.document_id == uuid.UUID(str(doc_id)),
                ExtractedField.name == "total",
            )
        ).one()
        total.value = "10.50"  # corrected by hand, not what the photo says
        db.commit()

    verso = logged_in.post(
        f"/api/documents/{doc_id}/pages",
        files={"file": ("verso.jpg", receipt_jpeg("verso"), "image/jpeg")},
    )
    assert verso.status_code == 202, verso.text
    with get_sessionmaker()() as db:
        doc = db.get(Document, uuid.UUID(str(doc_id)))
        assert doc is not None and len(doc.extra_original_keys) == 1
        assert doc.status == DocumentStatus.UPLOADED
        process(db, uuid.UUID(str(doc_id)), keep_edits=True)

    detail = logged_in.get(f"/api/documents/{doc_id}").json()
    assert [p["index"] for p in detail["pages"]] == [0, 1]
    assert detail["fields"]["total"]["value"] == "10.50"
    for index in (0, 1):
        assert logged_in.get(f"/api/documents/{doc_id}/pages/{index}/display").status_code == 200


def test_verso_refused_for_pdf_and_non_photos(logged_in: TestClient) -> None:
    pdf = b"%PDF-1.4\n%test\n"
    [result] = upload(logged_in, receipt_jpeg("pdf-test"))
    with get_sessionmaker()() as db:
        db.get(Document, uuid.UUID(result["id"])).status = DocumentStatus.NEEDS_REVIEW  # type: ignore[union-attr]
        db.commit()
    res = logged_in.post(
        f"/api/documents/{result['id']}/pages",
        files={"file": ("x.pdf", pdf, "application/pdf")},
    )
    assert res.status_code == 415
    res = logged_in.post(
        f"/api/documents/{uuid.uuid4()}/pages",
        files={"file": ("verso.jpg", receipt_jpeg(), "image/jpeg")},
    )
    assert res.status_code == 404
