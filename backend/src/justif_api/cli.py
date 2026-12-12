"""Admin commands. MVP has no sign-up page: the owner account is created here."""

import argparse
import getpass
import os
import sys
from collections.abc import Callable
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.orm import Session

from justif_api.db import get_sessionmaker
from justif_api.models import Membership, Organization, Role, User
from justif_api.security import hash_password

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray

    from justif_api.models import Page
    from justif_api.pipeline.clean import Box


def create_user(email: str, org_name: str, country: str) -> None:
    password = os.environ.get("JUSTIF_NEW_PASSWORD") or getpass.getpass("Mot de passe : ")
    if len(password) < 12:
        sys.exit("Le mot de passe doit faire au moins 12 caractères.")
    email = email.strip().lower()
    with get_sessionmaker()() as db:
        if db.scalars(select(User).where(User.email == email)).first():
            sys.exit(f"L'utilisateur {email} existe déjà.")
        org = Organization(name=org_name, country=country)
        user = User(email=email, password_hash=hash_password(password))
        db.add_all([org, user])
        db.flush()
        db.add(Membership(user_id=user.id, organization_id=org.id, role=Role.OWNER))
        db.commit()
    print(f"Utilisateur {email} créé, propriétaire de « {org_name} ».")


def main() -> None:
    parser = argparse.ArgumentParser(prog="justif-api")
    sub = parser.add_subparsers(dest="command", required=True)
    cu = sub.add_parser("create-user", help="Create an owner account and its organization")
    cu.add_argument("--email", required=True)
    cu.add_argument("--org", required=True, help="Organization name")
    cu.add_argument("--country", default="LU", choices=["LU", "BE", "FR"])
    sub.add_parser(
        "clean-images",
        help="Create cleaned images for documents processed before cleanup existed (worker image)",
    )
    sub.add_parser(
        "fill-zero-vat",
        help='Add the 0% VAT line to documents that state "TVA (0%)" (uses the stored OCR)',
    )
    args = parser.parse_args()
    if args.command == "create-user":
        create_user(args.email, args.org, args.country)
    elif args.command == "clean-images":
        clean_images()
    elif args.command == "fill-zero-vat":
        with get_sessionmaker()() as db:
            print(f"{fill_zero_vat(db)} document(s) mis à jour.")


def clean_images() -> None:
    from justif_api.models import Document, Page
    from justif_api.processing import rebuild_images

    with get_sessionmaker()() as db:
        docs = db.scalars(
            select(Document).join(Page).where(Page.index == 0, Page.archive_key.is_(None))
        ).all()
        for doc in docs:
            rebuild_images(db, doc)
        print(f"{len(docs)} document(s) mis à jour.")
        print(f"{fill_crops(db)} recadrage(s) enregistré(s).")
        print(f"{fill_items(db)} page(s) : lignes d’articles enregistrées.")
        print(f"{fill_cards(db)} document(s) : carte et payeur ajoutés.")


def fill_crops(db: Session) -> int:
    """Store the automatic crop corners of pages processed before manual cropping."""
    import numpy as np

    from justif_api import storage
    from justif_api.models import Document, Page
    from justif_api.pipeline.clean import crop_quad
    from justif_api.pipeline.images import open_image

    pages = db.scalars(select(Page).where(Page.crop.is_(None), Page.transform.is_not(None))).all()
    for page in pages:
        doc = db.get(Document, page.document_id)
        if doc is None or doc.original_key is None or doc.content_type == "application/pdf":
            continue
        size = open_image(storage.get_object(doc.original_key)).size
        quad = crop_quad(np.array(page.transform), (page.width, page.height), size)
        page.crop = [list(p) for p in quad]
    db.commit()
    return len(pages)


def fill_items(db: Session) -> int:
    """Item rows (for mixed receipts) of pages processed before they existed."""
    import numpy as np

    from justif_api import storage
    from justif_api.models import Document, Page
    from justif_api.pipeline.images import open_image
    from justif_api.pipeline.ocr import OcrLine
    from justif_api.processing import _items

    pages = db.scalars(select(Page).where(Page.items.is_(None))).all()
    for page in pages:
        lines = [OcrLine.from_json(d) for d in page.ocr]
        doc = db.get(Document, page.document_id)
        if page.transform is None or doc is None or doc.original_key is None:
            page.items = _items(lines)  # boxes already on the image shown
            continue
        src = open_image(storage.get_object(doc.original_key)).size
        page.items = _items(lines, _shown_mapper(np.array(page.transform), src, page))
    db.commit()
    return len(pages)


def fill_zero_vat(db: Session) -> int:
    """VAT line for documents that print "TVA (0%)" and have none. Nothing else is touched:
    documents are not reprocessed, so edits and statuses stay as they are."""
    from justif_api.models import Document, VatLine
    from justif_api.pipeline.extract import fold, zero_vat_stated

    done = 0
    for doc in db.scalars(select(Document)).unique().all():
        if doc.vat_lines or doc.pro_split:
            continue
        total = next((f.value for f in doc.fields if f.name == "total"), None)
        if not total:
            continue
        text = fold("\n".join(it.get("text", "") for p in doc.pages for it in p.ocr))
        if not zero_vat_stated(text):
            continue
        doc.vat_lines.append(
            VatLine(
                position=0, rate=Decimal(0), base=Decimal(total), vat=Decimal(0), confidence=0.7
            )
        )
        done += 1
    db.commit()
    return done


def fill_cards(db: Session) -> int:
    """Card and "paid by" fields for documents read before they existed (stored OCR;
    the other fields are left alone)."""
    from justif_api.models import Document, ExtractedField, Page, PaymentCard
    from justif_api.pipeline.extract import Context, extract_card, extract_paid_by, group_rows
    from justif_api.pipeline.extract import Field as Read
    from justif_api.pipeline.ocr import OcrLine

    done = 0
    docs = db.scalars(select(Document).join(Page).where(Page.index == 0)).unique().all()
    for doc in docs:
        names = {f.name: f for f in doc.fields}
        if "card" in names or "paid_by" in names:
            continue
        cards = db.scalars(
            select(PaymentCard).where(PaymentCard.organization_id == doc.organization_id)
        )
        ctx = Context(cards={c.last4: c.paid_by for c in cards})
        card = Read(None, 0.0)
        for page in sorted(doc.pages, key=lambda p: p.index):
            card = extract_card(group_rows([OcrLine.from_json(d) for d in page.ocr]))
            if card.value:
                break
        payment = names.get("payment_method")
        paid = extract_paid_by(card, Read(payment.value if payment else None, 0.0), ctx)
        for name, f in (("card", card), ("paid_by", paid)):
            doc.fields.append(
                ExtractedField(
                    document_id=doc.id,
                    name=name,
                    value=f.value,
                    extracted_value=f.value,
                    confidence=round(f.confidence, 3),
                    method=f.method,
                )
            )
        done += 1
    db.commit()
    return done


def _shown_mapper(
    m: "NDArray[np.float64]", src: tuple[int, int], page: "Page"
) -> "Callable[[Box], Box | None]":
    from justif_api.pipeline.clean import map_box

    out = (page.width, page.height)
    return lambda box: map_box(m, box, src, out)


if __name__ == "__main__":
    main()
