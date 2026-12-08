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
    args = parser.parse_args()
    if args.command == "create-user":
        create_user(args.email, args.org, args.country)


if __name__ == "__main__":
    main()
