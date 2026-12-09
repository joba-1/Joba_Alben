#!/usr/bin/env bash
# Backup of one Joba_Alben instance: consistent SQLite dump
# plus rsync of the library (originals + sidecars). derived/ is regenerable.
#   backup.sh <instance> [target-dir]
set -euo pipefail
INST=${1:?instance}
[ -f /etc/joba-alben/install.env ] && . /etc/joba-alben/install.env
TARGET=${2:-${BACKUP_DIR:-/var/backups/joba-alben}/$INST}
DATA=/var/lib/joba-alben/$INST
mkdir -p "$TARGET/db"
STAMP=$(date +%F)
sqlite3 "$DATA/joba-alben.sqlite3" ".backup '$TARGET/db/joba-alben-$STAMP.sqlite3'"
gzip -f "$TARGET/db/joba-alben-$STAMP.sqlite3"
find "$TARGET/db" -name 'joba-alben-*.sqlite3.gz' -mtime +30 -delete
rsync -rlt --delete "$DATA/library/" "$TARGET/library/"   # no owner/group: works on NFS with root squash
cp "/etc/joba-alben/$INST.yaml" "$TARGET/config.yaml"
echo "backup of $INST done -> $TARGET"
