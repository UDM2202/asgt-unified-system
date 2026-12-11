#!/bin/sh
# Runs inside the "backup" service of docker-compose.prod.yml.
# Every night at BACKUP_HOUR (Lagos time) it writes a database dump and an archive of uploaded files to
# /backups (./backups on the server), then deletes copies older than BACKUP_KEEP_DAYS.
#   docker compose -f docker-compose.prod.yml exec backup /deploy/backup.sh now   # take one right away
set -eu

KEEP_DAYS="${BACKUP_KEEP_DAYS:-14}"
HOUR="${BACKUP_HOUR:-2}"
export PGPASSWORD="$POSTGRES_PASSWORD"

run_backup() {
  stamp="$(date +%Y%m%d-%H%M)"
  pg_dump -h db -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom --file "/backups/db-$stamp.dump.part"
  mv "/backups/db-$stamp.dump.part" "/backups/db-$stamp.dump"
  tar -czf "/backups/media-$stamp.tar.gz.part" -C /media .
  mv "/backups/media-$stamp.tar.gz.part" "/backups/media-$stamp.tar.gz"
  find /backups -maxdepth 1 \( -name 'db-*.dump' -o -name 'media-*.tar.gz' \) -mtime +"$KEEP_DAYS" -delete
  find /backups -maxdepth 1 -name '*.part' -delete
  echo "Backup $stamp written: db-$stamp.dump ($(wc -c < "/backups/db-$stamp.dump") bytes), media-$stamp.tar.gz ($(wc -c < "/backups/media-$stamp.tar.gz") bytes)"
}

if [ "${1:-}" = "now" ]; then
  run_backup
  exit 0
fi

echo "Nightly backups at $HOUR:00, keeping $KEEP_DAYS days."
while true; do
  now="$(date +%s)"
  next="$(date -d "$(date +%Y-%m-%d) $HOUR:00:00" +%s)"
  [ "$next" -le "$now" ] && next=$((next + 86400))
  sleep $((next - now))
  run_backup || echo "Backup FAILED at $(date)" >&2
done
