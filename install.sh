#!/usr/bin/env bash
# Fotoalbum: install / update one instance (docs/admin.md). Idempotent.
#
#   sudo ./install.sh <instance> [port]      e.g. sudo ./install.sh summer-2024 8127
#
# Installs code + uv venv to /usr/local/lib/fotoalbum (shared by all instances),
# the service user `fotoalbum`, /etc/fotoalbum/<instance>.yaml (from the example,
# only if missing), the generated PhotoSync config, data dir, systemd units, the
# Apache location file and the /album/ directory page. Apache is not reloaded
# automatically (a reload may disturb other sites on the same server).
#
# Site-specific paths come from /etc/fotoalbum/install.env (optional, KEY=value):
#   APACHE_CONF_DIR   where Apache includes extra config  (default: none -> files are only
#                     written to /etc/fotoalbum/apache/ for you to include)
#   DOCROOT           web root for the /album/ directory page  (default /srv/www/htdocs)
#   BACKUP_DIR        backup target, one subdirectory per instance  (default /var/backups/fotoalbum)
#   PHOTOSYNC_CONFIG  PhotoSync's system config   (default /etc/photo-sync/config.yaml)
#   PHOTOSYNC_STATE   PhotoSync service home with the face models (default /var/lib/photo-sync)
set -euo pipefail
[ -f /etc/fotoalbum/install.env ] && . /etc/fotoalbum/install.env
APACHE_CONF_DIR=${APACHE_CONF_DIR:-}
DOCROOT=${DOCROOT:-/srv/www/htdocs}
PHOTOSYNC_CONFIG=${PHOTOSYNC_CONFIG:-/etc/photo-sync/config.yaml}
PHOTOSYNC_STATE=${PHOTOSYNC_STATE:-/var/lib/photo-sync}

INST=${1:?usage: sudo ./install.sh <instance> [port]}
PORT=${2:-8127}
[[ $INST =~ ^[a-z0-9][a-z0-9-]{0,40}$ ]] || { echo "bad instance name" >&2; exit 1; }
PREFIX=/usr/local/lib/fotoalbum
ETC=/etc/fotoalbum
STATE=/var/lib/fotoalbum
APP_USER=fotoalbum
SRC=$(cd "$(dirname "$0")" && pwd)
log() { printf '\033[1;33m[install]\033[0m %s\n' "$*" >&2; }
[ "$(id -u)" = 0 ] || { echo "run as root (sudo $0)" >&2; exit 1; }
for cmd in uv rsync exiftool sqlite3 setfacl; do command -v $cmd >/dev/null || { echo "missing: $cmd" >&2; exit 1; }; done

log "1) user $APP_USER"
getent passwd $APP_USER >/dev/null ||
    useradd --system --home-dir $STATE --shell /sbin/nologin --groups video,render $APP_USER
install -d -o $APP_USER -g $APP_USER -m 750 $STATE "$STATE/$INST"
install -d -m 755 $ETC

log "2) code -> $PREFIX"
install -d $PREFIX
rsync -a --delete --exclude .venv/ --exclude .git/ --exclude __pycache__/ --exclude 'data*/' \
      --exclude dev.yaml --exclude '*.local.yaml' --exclude tests/ --exclude .pytest_cache/ --exclude '*.egg-info/' "$SRC/" "$PREFIX/"
rm -rf "$PREFIX/tests"          # development only (excluded above, so --delete keeps old copies)
chown -R root:root $PREFIX

log "3) venv (uv-managed python, shared in /usr/local/lib/python)"
PYTHON_VERSION=${PYTHON_VERSION:-3.13}
UVPY=/usr/local/lib/python
UV_PYTHON_INSTALL_DIR=$UVPY uv python install --quiet --no-bin "$PYTHON_VERSION"
if ! grep -qs "^home = $UVPY/cpython-$PYTHON_VERSION-" "$PREFIX/.venv/pyvenv.cfg"; then
    UV_PYTHON_INSTALL_DIR=$UVPY uv venv --quiet --clear --managed-python --python "$PYTHON_VERSION" "$PREFIX/.venv"
fi
UV_PYTHON_INSTALL_DIR=$UVPY UV_NO_CONFIG=1 uv pip install --quiet --python "$PREFIX/.venv/bin/python" "$PREFIX"
rm -rf "$PREFIX/build" "$PREFIX"/*.egg-info   # build leftovers of the non-editable install
if command -v semanage >/dev/null; then   # SELinux: label the venv binaries so the service does not run as init_t
    semanage fcontext -a -t bin_t "/usr/lib/fotoalbum/\.venv/bin(/.*)?" 2>/dev/null ||
        semanage fcontext -m -t bin_t "/usr/lib/fotoalbum/\.venv/bin(/.*)?"
    restorecon -R "$PREFIX/.venv/bin" "$UVPY" || true
fi

log "4) config $ETC/$INST.yaml"
if [ ! -f "$ETC/$INST.yaml" ] && [ -f "$SRC/$INST.local.yaml" ]; then
    install -m 640 -g $APP_USER "$SRC/$INST.local.yaml" "$ETC/$INST.yaml"   # prepared, gitignored config
    log "   installed from $INST.local.yaml"
elif [ ! -f "$ETC/$INST.yaml" ]; then
    sed -e "s/summer-2024/$INST/g" -e "s/port: 8127/port: $PORT/" \
        "$SRC/config.example.yaml" > "$ETC/$INST.yaml"
    chmod 640 "$ETC/$INST.yaml"; chgrp $APP_USER "$ETC/$INST.yaml"
    log "   created - edit admin, users, mail.from before starting!"
fi

log "5) PhotoSync access (models, faces DB, geocode cache)"
if [ -f "$PHOTOSYNC_CONFIG" ]; then
    "$PREFIX/.venv/bin/fotoalbum" --config "$ETC/$INST.yaml" photosync-config --base "$PHOTOSYNC_CONFIG" --out "$ETC/$INST.photo-sync.yaml"
    [ -d $STATE/.insightface ] || { [ -d "$PHOTOSYNC_STATE/.insightface" ] && rsync -a "$PHOTOSYNC_STATE/.insightface" $STATE/; }
    chown -R $APP_USER:$APP_USER $STATE/.insightface 2>/dev/null || true
    mapfile -t DIRS < <("$PREFIX/.venv/bin/python" - "$ETC/$INST.photo-sync.yaml" <<'PY'
import sys, yaml
from pathlib import Path
c = yaml.safe_load(open(sys.argv[1]))
for p in {Path(c.get("faces", {}).get("db", "")).parent, Path(c.get("photon", {}).get("cache", "")).parent}:
    if str(p) not in ("", "."):
        print(p)
PY
)
    {
        echo "# written by fotoalbum install.sh: PhotoSync's shared state"
        echo "[Service]"
        for d in "${DIRS[@]}"; do
            owner=$(stat -c %U "$d")
            p=$(dirname "$d")
            while [ "$p" != / ]; do
                [ $(( 0$(stat -c %a "$p") & 1 )) -eq 1 ] || setfacl -m "u:$APP_USER:x" "$p"
                p=$(dirname "$p")
            done
            setfacl -R -m "u:$APP_USER:rwX,u:$owner:rwX" "$d"
            setfacl -R -d -m "u:$APP_USER:rwX,u:$owner:rwX" "$d"
            echo "ReadWritePaths=$d"
            log "   rw $d"
        done
    } > /tmp/fotoalbum-paths.conf
    install -d /etc/systemd/system/fotoalbum@.service.d
    install -m 644 /tmp/fotoalbum-paths.conf /etc/systemd/system/fotoalbum@.service.d/paths.conf
    rm -f /tmp/fotoalbum-paths.conf
else
    log "   no $PHOTOSYNC_CONFIG - uploads get no AI descriptions (photosync.enabled: false)"
fi

log "6) systemd units"
for u in fotoalbum@.service fotoalbum-backup@.service fotoalbum-backup@.timer fotoalbum-directory.path fotoalbum-directory.service; do
    install -m 644 "$SRC/deploy/$u" /etc/systemd/system/$u
done
systemctl daemon-reload
systemctl enable --now fotoalbum-directory.path "fotoalbum-backup@$INST.timer"
systemctl enable "fotoalbum@$INST.service"
systemctl restart "fotoalbum@$INST.service"

log "7) Apache config + /album/ directory page (reload Apache yourself)"
OUT=${APACHE_CONF_DIR:-$ETC/apache}
install -d "$OUT"
sed -e "s/@INSTANCE@/$INST/g" -e "s/@PORT@/$PORT/g" "$SRC/deploy/apache-location.conf.in" > "$OUT/fotoalbum-$INST.conf"
sed -e "s|@DOCROOT@|$DOCROOT|g" "$SRC/deploy/apache-directory.conf" > "$OUT/fotoalbum-directory.conf"
install -d -m 755 "$DOCROOT/album"
systemctl start fotoalbum-directory.service
if [ -n "$APACHE_CONF_DIR" ]; then
    apachectl configtest && log "   apache config OK - activate with: sudo systemctl reload apache2"
else
    log "   include $OUT/*.conf in your HTTPS vhost (or set APACHE_CONF_DIR), then reload Apache"
fi

sleep 2
curl -sf "http://127.0.0.1:$PORT/healthz" && echo && log "fotoalbum@$INST is up"
