#!/usr/bin/env bash
# Export one dataset from the citydb schema with the official citydb-tool.
#
# Usage: scripts/citydb_export.sh <citygml|cityjson> <lineage-uuid> <out-path>
#   scripts/citydb_export.sh citygml <dataset-uuid> storage/exports/<id>/city.gml
#
# The output path must live under storage/, the directory the tool container
# mounts for writing. Credentials come from the compose service environment.
#
# The lineage filter is CQL2, and the only value interpolated into it is a UUID
# this script validates itself: nothing from a browser reaches the command.
set -euo pipefail

[[ $# -eq 3 ]] || { echo "usage: $0 <citygml|cityjson> <lineage-uuid> <out-path>" >&2; exit 2; }
format="$1"
lineage="$2"
output="$3"

case "$format" in
  citygml|cityjson) ;;
  *) echo "unsupported format: $format" >&2; exit 2 ;;
esac
[[ "$lineage" =~ ^[0-9a-fA-F-]{36}$ ]] || { echo "not a uuid: $lineage" >&2; exit 2; }

root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$root"

mkdir -p "$(dirname "$output")"
absolute="$(cd "$(dirname "$output")" && pwd)/$(basename "$output")"
case "$absolute" in
  "$root"/storage/*) mounted="/workspace/storage/${absolute#"$root"/storage/}" ;;
  *) echo "output must be under storage/: $output" >&2; exit 2 ;;
esac

exec docker compose run --rm citydb-tool export "$format" \
  --output "$mounted" \
  --filter "lineage = '$lineage'"
