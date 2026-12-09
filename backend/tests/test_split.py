"""Mixed receipts (professional part only) and who paid (card memory)."""

import io
import uuid

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont

from justif_api.db import get_sessionmaker
from tests.test_upload import logged_in, upload  # noqa: F401 (fixture)


def mixed_receipt(card: str = "4810", seed: str = "") -> bytes:
    im = Image.new("RGB", (1000, 1500), "white")
    draw = ImageDraw.Draw(im)
    font = ImageFont.load_default(size=40)
    rows = [
        "SUPERMARCHE TEST SA",
        "TVA LU 18644983",
        "Date: 03.11.2026",
        "Ramette papier A4     17.00",
        "Chocolat noir          3.09",
        "Cartouche encre       34.00",
        "TOTAL EUR             54.09",
        "TVA 17%  46.23   7.86",
        f"Visa XXXXXXXXXXXX{card}",
        seed,
    ]
    for i, line in enumerate(rows):
        draw.text((60, 80 + i * 120), line, fill="black", font=font)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=92)
    return buf.getvalue()


def processed(client: TestClient, data: bytes) -> dict:  # type: ignore[type-arg]
    from justif_api.processing import process

    [result] = upload(client, data)
    with get_sessionmaker()() as db:
        process(db, uuid.UUID(str(result["id"])))
    out: dict = client.get(f"/api/documents/{result['id']}").json()  # type: ignore[type-arg]
    return out


def test_tick_professional_rows(logged_in: TestClient) -> None:  # noqa: F811
    pytest.importorskip("rapidocr")
    doc = processed(logged_in, mixed_receipt())
    items = {it["text"].split()[0]: it for it in doc["pages"][0]["items"]}
    assert {"Ramette", "Chocolat", "Cartouche"} <= set(items)
    assert not any("TOTAL" in t or "TVA" in t for t in items)  # summaries are not items
    assert doc["fields"]["card"]["value"] == "4810"
    assert doc["fields"]["paid_by"]["value"] is None  # card never seen yet

    pro = [{"page": 0, "row": items[k]["row"], "rate": "17"} for k in ("Ramette", "Cartouche")]
    res = logged_in.patch(
        f"/api/documents/{doc['id']}",
        json={"split": {"mode": "lines", "lines": pro}, "fields": {"paid_by": "personal"}},
    )
    assert res.status_code == 200, res.text
    out = res.json()
    split = out["pro_split"]
    assert split["total"] == "51.00"
    assert split["vat"] == [{"rate": "17", "base": "43.59", "vat": "7.41"}]
    assert out["mixed"] is True
    assert out["pro_total"] == "51.00"
    assert out["owed_to_me"] == "51.00"  # paid personally: the professional part comes back
    assert out["owed_by_me"] is None

    # Paid with the company card instead: the personal part is owed to the company.
    out = logged_in.patch(f"/api/documents/{doc['id']}", json={"fields": {"paid_by": "company"}})
    assert out.json()["owed_by_me"] == "3.09"
    assert out.json()["owed_to_me"] is None

    # Back to all professional.
    out = logged_in.patch(f"/api/documents/{doc['id']}", json={"split": None})
    assert out.json()["pro_split"] is None and out.json()["pro_total"] == "54.09"


def test_manual_split_and_checks(logged_in: TestClient) -> None:  # noqa: F811
    pytest.importorskip("rapidocr")
    doc = processed(logged_in, mixed_receipt(seed="m"))
    url = f"/api/documents/{doc['id']}"
    res = logged_in.patch(url, json={"split": {"mode": "manual", "total": "20", "rate": "8"}})
    assert res.json()["pro_split"]["vat"] == [{"rate": "8", "base": "18.52", "vat": "1.48"}]
    for bad in (
        {"mode": "manual", "total": "99"},  # more than the receipt
        {"mode": "manual", "total": "5", "rate": "13"},  # unknown rate
        {"mode": "lines", "lines": [{"page": 0, "row": 999}]},  # no such row
    ):
        res = logged_in.patch(url, json={"split": bad})
        assert res.status_code == 422, bad


def test_card_is_remembered_on_validation(logged_in: TestClient) -> None:  # noqa: F811
    pytest.importorskip("rapidocr")
    first = processed(logged_in, mixed_receipt(card="2387", seed="1"))
    res = logged_in.patch(
        f"/api/documents/{first['id']}", json={"fields": {"paid_by": "personal"}, "validate": True}
    )
    assert res.status_code == 200
    second = processed(logged_in, mixed_receipt(card="2387", seed="2"))
    paid_by = second["fields"]["paid_by"]
    assert (paid_by["value"], paid_by["method"]) == ("personal", "memory")
    assert second["owed_to_me"] == "54.09"
