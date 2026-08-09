#!/usr/bin/env bash
set -euo pipefail

# compose.yaml no longer supplies fallback passwords, so an unset variable would
# reach `CREATE ROLE ... PASSWORD ''` and produce a login role anyone can use.
# Fail during initdb instead, where it is loud and nothing is running yet.
for variable in OWL_API_DB_PASSWORD OWL_WORKER_DB_PASSWORD \
                OWL_READER_DB_PASSWORD OWL_TOOL_DB_PASSWORD; do
  if [ -z "${!variable:-}" ]; then
    echo "FATAL: $variable is empty; set it in .env before first start" >&2
    exit 1
  fi
done

psql --set ON_ERROR_STOP=1 \
  --set api_password="$OWL_API_DB_PASSWORD" \
  --set worker_password="$OWL_WORKER_DB_PASSWORD" \
  --set reader_password="$OWL_READER_DB_PASSWORD" \
  --set tool_password="$OWL_TOOL_DB_PASSWORD" \
  --username "$POSTGRES_USER" \
  --dbname "$POSTGRES_DB" <<'SQL'
SELECT format('CREATE ROLE owlcity_api LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION PASSWORD %L', :'api_password')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'owlcity_api') \gexec
SELECT format('CREATE ROLE owlcity_worker LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION PASSWORD %L', :'worker_password')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'owlcity_worker') \gexec
SELECT format('CREATE ROLE owlcity_reader LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION PASSWORD %L', :'reader_password')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'owlcity_reader') \gexec
SELECT format('CREATE ROLE owlcity_tool LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION PASSWORD %L', :'tool_password')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'owlcity_tool') \gexec

ALTER ROLE owlcity_api WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION PASSWORD :'api_password';
ALTER ROLE owlcity_worker WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION PASSWORD :'worker_password';
ALTER ROLE owlcity_reader WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION PASSWORD :'reader_password';
ALTER ROLE owlcity_tool WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION PASSWORD :'tool_password';
SQL
