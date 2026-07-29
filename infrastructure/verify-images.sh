#!/usr/bin/env bash
set -euo pipefail

verify_digest() {
  local ref="$1"
  local expected="$2"
  local actual
  actual="$(docker buildx imagetools inspect "$ref" | awk '/^Digest:/ {print $2; exit}')"
  [[ "$actual" == "$expected" ]] || {
    printf 'Image digest mismatch for %s: expected %s, got %s\n' \
      "$ref" "$expected" "$actual" >&2
    exit 1
  }
}

verify_digest \
  '3dcitydb/citydb-tool:1.3.2' \
  'sha256:c2e367dae1ebbe7389f0c5ca55f48ccb349f7d446611fea743cbe1566394f196'
verify_digest \
  '3dcitydb/3dcitydb-pg:5.1.0' \
  'sha256:d24431923fb0b97253b5bcfba821056140976afe65ad87fe818c9cc49195fedb'
