"""Admin commands. MVP has no sign-up page: the owner account is created here."""

import argparse
import getpass
import os
import sys

from sqlalchemy import select

from justif_api.db import get_sessionmaker
from justif_api.models import Membership, Organization, Role, User
from justif_api.security import hash_password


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
    args = parser.parse_args()
    if args.command == "create-user":
        create_user(args.email, args.org, args.country)
    elif args.command == "clean-images":
        clean_images()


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


if __name__ == "__main__":
    main()
