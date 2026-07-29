#!/usr/bin/env bash
set -euo pipefail

read -r image platform < <(
  docker compose config --format json |
    python3 -c 'import json, sys; db = json.load(sys.stdin)["services"]["db"]; print(db["image"], db["platform"])'
)

case "$image|$platform" in
  'owlcity/3dcitydb-pg:5.1.0-arm64|linux/arm64' | \
    '3dcitydb/3dcitydb-pg:5.1.0@sha256:d24431923fb0b97253b5bcfba821056140976afe65ad87fe818c9cc49195fedb|linux/amd64')
    ;;
  *)
    printf 'Unsupported CITYDB_IMAGE/CITYDB_PLATFORM pair: %s / %s\n' \
      "$image" "$platform" >&2
    exit 1
    ;;
esac
