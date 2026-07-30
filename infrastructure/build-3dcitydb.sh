#!/usr/bin/env bash
set -euo pipefail

source_url='https://github.com/3dcitydb/3dcitydb/archive/refs/tags/v5.1.0.tar.gz'
source_ref='v5.1.0'
source_commit='a3abb765000184ca0dc25610979ec8a22f680a61'
source_sha256='3d9986f8c9fa2cacabcfb1d78e13f2824a5d9e5e907944a143d023ae70888e1b'
image='owlcity/3dcitydb-pg:5.1.0-arm64'
source_root="$(mktemp -d)"
container_id=''

cleanup() {
  if [[ -n "$container_id" ]]; then
    docker rm -f "$container_id" >/dev/null 2>&1 || true
  fi
  rm -rf "$source_root"
}
trap cleanup EXIT

archive="$source_root/3dcitydb-v5.1.0.tar.gz"
curl --fail --location --proto '=https' --output "$archive" "$source_url"
actual_sha256="$(shasum -a 256 "$archive" | awk '{print $1}')"
[[ "$actual_sha256" == "$source_sha256" ]] || {
  printf '3DCityDB archive SHA-256 mismatch: expected %s, got %s\n' \
    "$source_sha256" "$actual_sha256" >&2
  exit 1
}

remote_commit="$(git ls-remote https://github.com/3dcitydb/3dcitydb.git "refs/tags/$source_ref" | awk '{print $1}')"
[[ "$remote_commit" == "$source_commit" ]] || {
  printf '3DCityDB source ref mismatch: expected %s, got %s\n' \
    "$source_commit" "$remote_commit" >&2
  exit 1
}

tar -xzf "$archive" -C "$source_root"
docker build \
  --platform linux/arm64 \
  --build-arg BASEIMAGE_TAG=17-3.5 \
  --build-arg CITYDB_VERSION=5.1.0 \
  --tag owlcity/3dcitydb-pg:5.1.0-arm64 \
  "$source_root/3dcitydb-5.1.0"

architecture="$(docker image inspect --format '{{.Architecture}}' "$image")"
[[ "$architecture" == 'arm64' ]] || {
  printf 'Native image architecture mismatch: expected arm64, got %s\n' "$architecture" >&2
  exit 1
}

image_id="$(docker image inspect --format '{{.Id}}' "$image")"
container_id="$(docker run --detach --rm \
  --env POSTGRES_DB=citydb \
  --env POSTGRES_USER=postgres \
  --env POSTGRES_PASSWORD=owlcity-phase0 \
  --env SRID=4326 \
  "$image")"

for _ in {1..60}; do
  if docker exec "$container_id" pg_isready -U postgres -d citydb >/dev/null 2>&1; then
    break
  fi
  sleep 2
done
docker exec "$container_id" pg_isready -U postgres -d citydb >/dev/null

postgres_version="$(docker exec "$container_id" psql -U postgres -d citydb -Atqc 'SHOW server_version')"
postgis_version="$(docker exec "$container_id" psql -U postgres -d citydb -Atqc 'SELECT postgis_full_version()')"
[[ "$postgres_version" == 17.* ]] || {
  printf 'PostgreSQL version mismatch: expected major 17, got %s\n' "$postgres_version" >&2
  exit 1
}
[[ "$postgis_version" == *'POSTGIS="3.5.'* ]] || {
  printf 'PostGIS version mismatch: expected 3.5, got %s\n' "$postgis_version" >&2
  exit 1
}
mkdir -p storage/reports
export OWLCITY_REPORT_MODE='native-source-build'
export OWLCITY_REPORT_SOURCE_REF="$source_ref"
export OWLCITY_REPORT_SOURCE_SHA256="$source_sha256"
export OWLCITY_REPORT_IMAGE_ID="$image_id"
export OWLCITY_REPORT_ARCHITECTURE="$architecture"
export OWLCITY_REPORT_POSTGRES_VERSION="$postgres_version"
export OWLCITY_REPORT_POSTGIS_VERSION="$postgis_version"
python3 - <<'PY'
import json
import os
from pathlib import Path

fields = {
    "mode": "MODE",
    "sourceRef": "SOURCE_REF",
    "sourceSha256": "SOURCE_SHA256",
    "imageId": "IMAGE_ID",
    "architecture": "ARCHITECTURE",
    "postgresVersion": "POSTGRES_VERSION",
    "postgisVersion": "POSTGIS_VERSION",
}
report = {key: os.environ[f"OWLCITY_REPORT_{suffix}"] for key, suffix in fields.items()}
Path("storage/reports/phase0-3dcitydb-image.json").write_text(
    json.dumps(report, indent=2) + "\n",
    encoding="utf-8",
)
PY
