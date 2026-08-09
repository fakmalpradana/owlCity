#!/usr/bin/env bash
# Bring up the LLM demo: PostGIS + Redis in Compose, Ollama and the API on the host.
#
# ponytail: the API runs on the host instead of in Compose because the api/web
# images are not built yet. Switch to `make setup` once they are.
set -euo pipefail

cd "$(dirname "$0")/.."
[ -f .env.demo ] || { echo "missing .env.demo (copy from docs/demo runbook)"; exit 1; }
set -a; . ./.env.demo; set +a
PORT="${API_PORT:-8010}"
OLLAMA_BIN="${OLLAMA_BIN:-/Applications/Ollama.app/Contents/Resources/ollama}"

echo "==> database and redis"
docker compose up -d db redis
# A container that survives a Docker restart can come back without its published
# port, and then the API cannot reach a database that looks healthy. Recreate it
# rather than letting the demo fail with an empty dataset list.
if ! docker compose port db 5432 >/dev/null 2>&1; then
  echo "    db has no host port; recreating (data lives in the named volume)"
  docker compose up -d --force-recreate db
fi
until docker compose exec -T db pg_isready -U postgres -d "${POSTGRES_DB:-citydb}" >/dev/null 2>&1; do
  sleep 1
done

if [ -z "${SESSION_SECRET:-}" ]; then
  echo "ERROR: SESSION_SECRET is not set in .env.demo." >&2
  echo "  Generate one:  python3 -c 'import secrets; print(secrets.token_urlsafe(48))'" >&2
  echo "  Auth routes return 503 without it, so nobody can sign in." >&2
  exit 1
fi
if [ -z "${TOOL_DATABASE_URL:-}" ]; then
  echo "ERROR: TOOL_DATABASE_URL is not set in .env.demo (the owlcity_tool role)." >&2
  echo "  Import and delete run the CLI scripts under it instead of postgres." >&2
  exit 1
fi

echo "==> ollama"
if ! curl -sf --max-time 2 "${OLLAMA_BASE_URL}/api/tags" >/dev/null; then
  nohup "$OLLAMA_BIN" serve >/tmp/ollama-serve.log 2>&1 &
  until curl -sf --max-time 2 "${OLLAMA_BASE_URL}/api/tags" >/dev/null; do sleep 1; done
fi
curl -sf "${OLLAMA_BASE_URL}/api/tags" | grep -q "${OLLAMA_MODEL}" \
  || echo "WARNING: ${OLLAMA_MODEL} not installed; run: $OLLAMA_BIN pull ${OLLAMA_MODEL}"

# Pay the ~11 s first prefill of the system prompt and tool schemas now, so the
# first question of the demo does not.
echo "==> warming ${OLLAMA_MODEL} (first prefill costs ~11s, once)"
PYTHONPATH=apps/api python3 scripts/warm_ollama.py || true

echo "==> worker"
# On the host, not in Compose: build_tiles.py runs `docker run pg2b3dm`, and a
# container that can reach the Docker socket can take over the host.
pkill -f "python3 -m worker.main" 2>/dev/null || true
WORKER_DATABASE_URL="${WORKER_DATABASE_URL:-postgresql+psycopg://owlcity_worker:${OWL_WORKER_DB_PASSWORD:-owlcity-worker-dev}@127.0.0.1:${POSTGRES_PORT:-5432}/${POSTGRES_DB:-citydb}}"
PYTHONPATH=apps/api:apps/worker \
  PYTHONUNBUFFERED=1 \
  DATABASE_URL="$WORKER_DATABASE_URL" \
  CITYDB_TOOL_DATABASE_URL="$TOOL_DATABASE_URL" \
  WORKER_CONCURRENCY=1 \
  nohup perl -e 'use POSIX; setsid; exec @ARGV' -- \
  python3 -m worker.main >>/tmp/owlcity-worker.log 2>&1 &

echo "==> api on http://127.0.0.1:${PORT}"
pkill -f "uvicorn app.main:create_app" 2>/dev/null || true
# setsid via perl: macOS has no setsid(1), and a plain background job dies with
# the caller's process group.
PYTHONPATH=apps/api:apps/worker PYTHONUNBUFFERED=1 nohup perl -e 'use POSIX; setsid; exec @ARGV' -- \
  python3 -m uvicorn app.main:create_app \
  --factory --host 127.0.0.1 --port "$PORT" >>/tmp/owlcity-api.log 2>&1 &
until curl -sf "http://127.0.0.1:${PORT}/api/v1/health" >/dev/null; do sleep 1; done

echo
curl -s "http://127.0.0.1:${PORT}/api/v1/health"
echo
curl -s "http://127.0.0.1:${PORT}/api/v1/copilot/providers"
echo
echo "UI: http://127.0.0.1:${PORT}/ui/"
echo "worker log: /tmp/owlcity-worker.log"
echo
echo "No account yet? Create one:"
echo "  DATABASE_URL=\"\$DATABASE_URL\" python3 scripts/create_user.py --email you@example.com --role admin"
