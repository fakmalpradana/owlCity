#!/usr/bin/env bash
# Import one CityGML file into the citydb schema with the official citydb-tool.
#
# Usage: scripts/citydb_import.sh <path> [extra citydb-tool args]
#   scripts/citydb_import.sh data/citygml/lod2_AS_18_A.gml --lineage <dataset-uuid>
#   scripts/citydb_import.sh storage/uploads/<id>/file.gml --lineage <dataset-uuid>
#
# The path must live under data/ or storage/, the two directories the tool
# container mounts. Credentials come from the compose service environment
# (CITYDB_* variables citydb-tool reads itself), never from the command line.
#
# ponytail: a wrapper, not an abstraction. We map one host path to its container
# path; every other flag is passed through so they stay the tool's, not ours.
set -euo pipefail

[[ $# -ge 1 ]] || { echo "usage: $0 <path-under-data-or-storage> [citydb-tool args]" >&2; exit 2; }
input="$1"
shift

root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$root"

absolute="$(cd "$(dirname "$input")" && pwd)/$(basename "$input")"
[[ -f "$absolute" ]] || { echo "not found: $input" >&2; exit 2; }

case "$absolute" in
  "$root"/data/*)    mounted="/data/${absolute#"$root"/data/}" ;;
  "$root"/storage/*) mounted="/workspace/storage/${absolute#"$root"/storage/}" ;;
  *) echo "path must be under data/ or storage/: $input" >&2; exit 2 ;;
esac

exec docker compose run --rm citydb-tool import citygml "$mounted" "$@"
