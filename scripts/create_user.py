"""Create or update one OwlCity account.

There is deliberately no public registration route: on a demo host that would be
an open door. The first admin is made here, on the machine, by whoever already
has the database password.

    DATABASE_URL="postgresql+psycopg://owlcity_api:...@127.0.0.1:5432/citydb" \
        python3 scripts/create_user.py --email you@example.com --role admin

The password is read from the terminal without echo, or from OWLCITY_PASSWORD
when there is no terminal (an installer script, a CI job). It is never a
command-line argument, because that would put it in the process list and in
shell history.
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from pathlib import Path

from sqlalchemy import create_engine, text

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps" / "api"))

from app import auth  # noqa: E402


def read_password() -> str:
    from_environment = os.environ.get("OWLCITY_PASSWORD")
    if from_environment:
        return from_environment
    if not sys.stdin.isatty():
        raise SystemExit("No terminal: set OWLCITY_PASSWORD instead")
    password = getpass.getpass("Password (min 12 characters): ")
    if password != getpass.getpass("Repeat: "):
        raise SystemExit("Passwords do not match")
    return password


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--email", required=True)
    parser.add_argument("--role", required=True, choices=auth.ROLES)
    arguments = parser.parse_args()

    url = os.environ.get("DATABASE_URL")
    if not url:
        raise SystemExit("DATABASE_URL must be set (the owlcity_api role)")

    try:
        email = auth.normalise_email(arguments.email)
        password_hash = auth.hash_password(read_password())
    except auth.AuthError as error:
        raise SystemExit(str(error)) from None

    engine = create_engine(url)
    try:
        with engine.begin() as connection:
            # Re-running with the same address is how a password gets reset, so
            # this upserts rather than failing on the unique constraint.
            existed = connection.execute(
                text("SELECT 1 FROM app.user WHERE email = :email"), {"email": email}
            ).first() is not None
            if existed:
                connection.execute(
                    text("UPDATE app.user SET password_hash = :hash, role = :role "
                         "WHERE email = :email"),
                    {"hash": password_hash, "role": arguments.role, "email": email},
                )
            else:
                connection.execute(
                    text("""INSERT INTO app.user (user_id, email, password_hash, role)
                            VALUES (gen_random_uuid(), :email, :hash, :role)"""),
                    {"email": email, "hash": password_hash, "role": arguments.role},
                )
    finally:
        engine.dispose()

    print(f"{'Updated' if existed else 'Created'} {email} with role {arguments.role}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
