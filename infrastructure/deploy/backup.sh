#!/usr/bin/env bash
# Dump the OwlCity database to a file, keep the last N, and verify the dump is
# readable before deleting anything older.
#
# The verification is the point. A pg_dump that nobody has ever restored is not
# a backup, it is a file. This does not perform a full restore on every run —
# that needs a spare database — but `pg_restore --list` fails loudly on a
# truncated or corrupt archive, which is the common failure.
#
# Run it from cron or a systemd timer:
#   0 3 * * *  /opt/owlcity/infrastructure/deploy/backup.sh >> /var/log/owlcity-backup.log 2>&1
#
# Test a real restore by hand at least once, and again whenever Postgres is
# upgraded:
#   createdb citydb_restore_test
#   pg_restore -d citydb_restore_test /var/backups/owlcity/citydb-<date>.dump
set -euo pipefail

DESTINATION="${OWLCITY_BACKUP_DIR:-/var/backups/owlcity}"
KEEP="${OWLCITY_BACKUP_KEEP:-14}"
CONTAINER="${OWLCITY_DB_CONTAINER:-owlcity-db-1}"
DATABASE="${POSTGRES_DB:-citydb}"
USERNAME="${POSTGRES_USER:-postgres}"

mkdir -p "$DESTINATION"
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
target="$DESTINATION/$DATABASE-$stamp.dump"

# Custom format (-Fc): compressed, and pg_restore can list and filter it.
# Write to .partial first so an interrupted run never leaves a file that looks
# like a complete backup.
docker exec "$CONTAINER" pg_dump -U "$USERNAME" -d "$DATABASE" -Fc > "$target.partial"
mv "$target.partial" "$target"

if ! pg_restore --list "$target" > /dev/null 2>&1; then
	echo "FAILED: $target is not a readable archive; keeping every older backup" >&2
	exit 1
fi

size="$(wc -c < "$target")"
# A dump this small means pg_dump produced an empty or header-only archive.
if [ "$size" -lt 100000 ]; then
	echo "FAILED: $target is only $size bytes; refusing to rotate" >&2
	exit 1
fi

echo "ok: $target ($size bytes)"

# Only now, with a verified new backup in hand, retire the old ones.
ls -1t "$DESTINATION/$DATABASE-"*.dump 2>/dev/null | tail -n "+$((KEEP + 1))" | while read -r old; do
	echo "removing $old"
	rm -f -- "$old"
done

echo "REMINDER: this host is not off-site. Copy $DESTINATION elsewhere." >&2
