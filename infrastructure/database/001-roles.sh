#!/usr/bin/env bash
set -euo pipefail

psql --set ON_ERROR_STOP=1 \
  --set api_password="$OWL_API_DB_PASSWORD" \
  --set worker_password="$OWL_WORKER_DB_PASSWORD" \
  --set reader_password="$OWL_READER_DB_PASSWORD" \
  --username "$POSTGRES_USER" \
  --dbname "$POSTGRES_DB" <<'SQL'
SELECT format('CREATE ROLE owlcity_api LOGIN PASSWORD %L', :'api_password')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'owlcity_api') \gexec
SELECT format('CREATE ROLE owlcity_worker LOGIN PASSWORD %L', :'worker_password')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'owlcity_worker') \gexec
SELECT format('CREATE ROLE owlcity_reader LOGIN PASSWORD %L', :'reader_password')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'owlcity_reader') \gexec

ALTER ROLE owlcity_api PASSWORD :'api_password';
ALTER ROLE owlcity_worker PASSWORD :'worker_password';
ALTER ROLE owlcity_reader PASSWORD :'reader_password';
SQL
