#!/bin/sh
# Restore a backup made by deploy/backup.sh. Run on the server from the repository folder:
#   deploy/restore.sh backups/db-20261211-0200.dump [backups/media-20261211-0200.tar.gz]
# The app is stopped while the database (and, if given, the uploaded files) are replaced.
set -eu
cd "$(dirname "$0")/.."
COMPOSE="docker compose -f docker-compose.prod.yml"

DB_DUMP="${1:?Give the database dump to restore, like backups/db-20261211-0200.dump}"
MEDIA_ARCHIVE="${2:-}"
[ -f "$DB_DUMP" ] || { echo "No such file: $DB_DUMP" >&2; exit 1; }
[ -z "$MEDIA_ARCHIVE" ] || [ -f "$MEDIA_ARCHIVE" ] || { echo "No such file: $MEDIA_ARCHIVE" >&2; exit 1; }

echo "This replaces the live database${MEDIA_ARCHIVE:+ and uploaded files} with the backup."
printf "Type RESTORE to continue: "
read -r answer
[ "$answer" = "RESTORE" ] || { echo "Nothing changed."; exit 1; }

$COMPOSE stop web worker beat
$COMPOSE exec -T db sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --no-owner' < "$DB_DUMP"
if [ -n "$MEDIA_ARCHIVE" ]; then
  $COMPOSE exec -T backup sh -c 'find /media -mindepth 1 -delete && tar -xzf - -C /media' < "$MEDIA_ARCHIVE"
fi
$COMPOSE start web worker beat
echo "Restored. Check the site, then tell the team."
