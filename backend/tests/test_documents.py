from fastapi.testclient import TestClient
from sqlalchemy import select

from justif_api.db import get_sessionmaker
from justif_api.models import Document, Organization
from tests.conftest import PASSWORD


def test_documents_are_scoped_to_organization(client: TestClient, owner: str) -> None:
    with get_sessionmaker()() as db:
        mine = db.scalars(select(Organization)).one()
        other = Organization(name="Autre société")
        db.add(other)
        db.flush()
        db.add_all(
            [
                Document(organization_id=mine.id, original_filename="mien.jpg"),
                Document(organization_id=other.id, original_filename="pas-a-moi.jpg"),
            ]
        )
        db.commit()

    client.post("/api/auth/login", json={"email": owner, "password": PASSWORD})
    names = [d["original_filename"] for d in client.get("/api/documents").json()]
    assert names == ["mien.jpg"]


def test_same_date_and_total_are_flagged_as_possible_duplicates() -> None:
    from types import SimpleNamespace

    from justif_api.documents import _duplicates

    def doc(id_: str, date: str | None, total: str | None) -> SimpleNamespace:
        fields = [
            SimpleNamespace(name="date", value=date),
            SimpleNamespace(name="total", value=total),
        ]
        return SimpleNamespace(id=id_, fields=fields)

    same = _duplicates(
        [
            doc("a", "2026-06-05", "47.38"),
            doc("b", "2026-06-05", "47.38"),
            doc("c", "2026-06-05", "12.00"),
            doc("d", "2026-06-06", "47.38"),
            doc("e", None, "47.38"),
        ]
    )
    assert same == {"a": ["b"], "b": ["a"]}
