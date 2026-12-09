#!/usr/bin/env bash
# Backup of one fotoalbum instance: consistent SQLite dump
# plus rsync of the library (originals + sidecars). derived/ is regenerable.
#   backup.sh <instance> [target-dir]
set -euo pipefail
INST=${1:?instance}
[ -f /etc/fotoalbum/install.env ] && . /etc/fotoalbum/install.env
TARGET=${2:-${BACKUP_DIR:-/var/backups/fotoalbum}/$INST}
DATA=/var/lib/fotoalbum/$INST
mkdir -p "$TARGET/db"
STAMP=$(date +%F)
sqlite3 "$DATA/fotoalbum.sqlite3" ".backup '$TARGET/db/fotoalbum-$STAMP.sqlite3'"
gzip -f "$TARGET/db/fotoalbum-$STAMP.sqlite3"
find "$TARGET/db" -name 'fotoalbum-*.sqlite3.gz' -mtime +30 -delete
rsync -rlt --delete "$DATA/library/" "$TARGET/library/"   # no owner/group: works on NFS with root squash
cp "/etc/fotoalbum/$INST.yaml" "$TARGET/config.yaml"
echo "backup of $INST done -> $TARGET"
