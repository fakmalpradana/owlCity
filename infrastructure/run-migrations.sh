#!/usr/bin/env bash
set -euo pipefail

MIGRATION_DATABASE_URL="$(
  docker compose config --format json |
    python3 -c '
import json
import sys
from urllib.parse import quote

environment = json.load(sys.stdin)["services"]["db"]["environment"]
user = quote(environment["POSTGRES_USER"], safe="")
password = quote(environment["POSTGRES_PASSWORD"], safe="")
database = quote(environment["POSTGRES_DB"], safe="")
print(f"postgresql+psycopg://{user}:{password}@db:5432/{database}")
'
)"
export MIGRATION_DATABASE_URL
exec docker compose run --rm --env MIGRATION_DATABASE_URL api alembic upgrade head
