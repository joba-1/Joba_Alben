#!/usr/bin/env bash
# Backup of one fotoalbum instance (coding guidelines §13): consistent SQLite dump
# plus rsync of the library (originals + sidecars). derived/ is regenerable.
#   backup.sh <instance> [target-dir]
set -euo pipefail
INST=${1:?instance}
TARGET=${2:-/var/backups/fotoalbum/$INST}   # same tree as another app/the server
DATA=/var/lib/fotoalbum/$INST
mkdir -p "$TARGET/db"
STAMP=$(date +%F)
sqlite3 "$DATA/fotoalbum.sqlite3" ".backup '$TARGET/db/fotoalbum-$STAMP.sqlite3'"
gzip -f "$TARGET/db/fotoalbum-$STAMP.sqlite3"
find "$TARGET/db" -name 'fotoalbum-*.sqlite3.gz' -mtime +30 -delete
rsync -rlt --delete "$DATA/library/" "$TARGET/library/"   # NFS root squash: no owner/group
cp "/etc/fotoalbum/$INST.yaml" "$TARGET/config.yaml"
echo "backup of $INST done -> $TARGET"
