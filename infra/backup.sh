#!/bin/sh
# One dump a day, kept for 14 days. Copy the backups folder to another machine as well.
while true; do
  file="/backups/dispatch-$(date +%F).dump"
  if pg_dump -h postgres -Fc -f "$file.part" && mv "$file.part" "$file"; then
    echo "Backup written: $file"
    find /backups -name 'dispatch-*.dump' -mtime +14 -delete
  else
    echo "ERROR: backup failed" >&2
  fi
  sleep 86400
done
