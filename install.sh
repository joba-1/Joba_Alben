#!/usr/bin/env bash
# Joba_Alben: install / update one album instance (docs/admin.md). Idempotent.
#
#   sudo ./install.sh <album> [port]      e.g. sudo ./install.sh summer-2024 8129
#   sudo ./install.sh portal [port]       the start page of all albums, e.g. port 8128
#
# Installs code + uv venv to /usr/local/lib/joba-alben (shared by all instances), the admin
# command /usr/local/bin/joba-alben (runs the CLI as the service user),
# the service user `joba-alben`, /etc/joba-alben/<instance>.yaml (created from the example on
# the first run, which then stops so you can edit it), the generated Joba_Fotoarchiv config, data dir, systemd units, the
# Apache location file. `install.sh portal` sets up the start page instead. Apache is not reloaded
# automatically (a reload may disturb other sites on the same server).
#
# Site-specific paths come from /etc/joba-alben/install.env (optional, KEY=value):
#   APACHE_CONF_DIR   where Apache includes extra config  (default: none -> files are only
#                     written to /etc/joba-alben/apache/ for you to include)
#   BACKUP_DIR        backup target, one subdirectory per instance  (default /var/backups/joba-alben)
#   FOTOARCHIV_CONFIG  Joba_Fotoarchiv's system config   (default /etc/joba-fotoarchiv/config.yaml)
#   FOTOARCHIV_STATE   Joba_Fotoarchiv service home with the face models (default /var/lib/joba-fotoarchiv)
set -euo pipefail
[ -f /etc/joba-alben/install.env ] && . /etc/joba-alben/install.env
APACHE_CONF_DIR=${APACHE_CONF_DIR:-}
FOTOARCHIV_CONFIG=${FOTOARCHIV_CONFIG:-/etc/joba-fotoarchiv/config.yaml}
FOTOARCHIV_STATE=${FOTOARCHIV_STATE:-/var/lib/joba-fotoarchiv}

INST=${1:?usage: sudo ./install.sh <album>|portal [port]}
PORT=${2:-8127}
[[ $INST =~ ^[a-z0-9][a-z0-9-]{0,40}$ ]] || { echo "bad album name" >&2; exit 1; }
PREFIX=/usr/local/lib/joba-alben
ETC=/etc/joba-alben
STATE=/var/lib/joba-alben
APP_USER=joba-alben
SRC=$(cd "$(dirname "$0")" && pwd)
log() { printf '\033[1;33m[install]\033[0m %s\n' "$*" >&2; }
[ "$(id -u)" = 0 ] || { echo "run as root (sudo $0)" >&2; exit 1; }
for cmd in uv rsync exiftool sqlite3 setfacl; do command -v $cmd >/dev/null || { echo "missing: $cmd" >&2; exit 1; }; done

log "1) user $APP_USER"
getent passwd $APP_USER >/dev/null ||
    useradd --system --home-dir $STATE --shell /sbin/nologin --groups video,render $APP_USER
install -d -o $APP_USER -g $APP_USER -m 750 $STATE
[ "$INST" = portal ] || install -d -o $APP_USER -g $APP_USER -m 750 "$STATE/$INST"   # the start page has no data dir
install -d -m 755 $ETC

log "2) code -> $PREFIX"
install -d $PREFIX
rsync -a --delete --exclude .venv/ --exclude .git/ --exclude __pycache__/ --exclude 'data*/' \
      --exclude dev.yaml --exclude tests/ --exclude .pytest_cache/ --exclude '*.egg-info/' "$SRC/" "$PREFIX/"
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
install -m 755 "$SRC/deploy/joba-alben-cli.sh" /usr/local/bin/joba-alben   # the CLI as the service user, from any login
if command -v semanage >/dev/null; then   # SELinux: label the venv binaries so the service does not run as init_t
    semanage fcontext -a -t bin_t "/usr/lib/joba-alben/\.venv/bin(/.*)?" 2>/dev/null ||
        semanage fcontext -m -t bin_t "/usr/lib/joba-alben/\.venv/bin(/.*)?"
    restorecon -R "$PREFIX/.venv/bin" "$UVPY" || true
fi

if [ "$INST" = portal ]; then
    log "4) start page: $ETC/portal.yaml"
    if [ ! -f "$ETC/portal.yaml" ]; then
        sed -e "s/port: 8128/port: $PORT/" "$SRC/portal.example.yaml" > "$ETC/portal.yaml"
        chmod 640 "$ETC/portal.yaml"; chgrp $APP_USER "$ETC/portal.yaml"
        log "   created $ETC/portal.yaml from the example. Edit it (public_origin, admin, mail.from), then run this again."
        exit 0
    fi
    install -m 644 "$SRC/deploy/joba-alben-portal.service" /etc/systemd/system/joba-alben-portal.service
    systemctl daemon-reload
    systemctl enable joba-alben-portal.service
    systemctl restart joba-alben-portal.service
    OUT=${APACHE_CONF_DIR:-$ETC/apache}
    install -d "$OUT"
    sed -e "s/@PORT@/$PORT/g" "$SRC/deploy/apache-portal.conf.in" > "$OUT/joba-alben-portal.conf"
    if [ -n "$APACHE_CONF_DIR" ]; then
        apachectl configtest && log "   apache config OK - activate with: sudo systemctl reload apache2"
    else
        log "   include $OUT/*.conf in your HTTPS vhost (or set APACHE_CONF_DIR), then reload Apache"
    fi
    sleep 2
    curl -sf "http://127.0.0.1:$PORT/_/healthz" && echo && log "joba-alben-portal is up"
    exit 0
fi

log "4) config $ETC/$INST.yaml"
if [ ! -f "$ETC/$INST.yaml" ]; then
    sed -e "s/summer-2024/$INST/g" -e "s/port: 8127/port: $PORT/" "$SRC/config.example.yaml" > "$ETC/$INST.yaml"
    chmod 640 "$ETC/$INST.yaml"; chgrp $APP_USER "$ETC/$INST.yaml"
    log "   created $ETC/$INST.yaml from the example."
    log "   Edit it (title, visibility, admin, users, mail.from, public_origin), then run this again."
    exit 0
fi

log "5) Joba_Fotoarchiv access (models, faces DB, geocode cache)"
if [ -f "$FOTOARCHIV_CONFIG" ]; then
    "$PREFIX/.venv/bin/joba-alben" --config "$ETC/$INST.yaml" fotoarchiv-config --base "$FOTOARCHIV_CONFIG" --out "$ETC/$INST.fotoarchiv.yaml"
    [ -d $STATE/.insightface ] || { [ -d "$FOTOARCHIV_STATE/.insightface" ] && rsync -a "$FOTOARCHIV_STATE/.insightface" $STATE/; }
    chown -R $APP_USER:$APP_USER $STATE/.insightface 2>/dev/null || true
    mapfile -t DIRS < <("$PREFIX/.venv/bin/python" - "$ETC/$INST.fotoarchiv.yaml" <<'PY'
import sys, yaml
from pathlib import Path
c = yaml.safe_load(open(sys.argv[1]))
for p in {Path(c.get("faces", {}).get("db", "")).parent, Path(c.get("photon", {}).get("cache", "")).parent}:
    if str(p) not in ("", "."):
        print(p)
PY
)
    {
        echo "# written by joba-alben install.sh: Joba_Fotoarchiv's shared state"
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
    } > /tmp/joba-alben-paths.conf
    install -d /etc/systemd/system/joba-alben@.service.d
    install -m 644 /tmp/joba-alben-paths.conf /etc/systemd/system/joba-alben@.service.d/paths.conf
    rm -f /tmp/joba-alben-paths.conf
else
    log "   no $FOTOARCHIV_CONFIG - uploads get no AI descriptions (fotoarchiv.enabled: false)"
fi

log "6) systemd units"
for u in joba-alben@.service joba-alben-backup@.service joba-alben-backup@.timer; do
    install -m 644 "$SRC/deploy/$u" /etc/systemd/system/$u
done
systemctl daemon-reload
systemctl enable --now "joba-alben-backup@$INST.timer"
systemctl enable "joba-alben@$INST.service"
systemctl restart "joba-alben@$INST.service"

log "7) Apache config (reload Apache yourself)"
OUT=${APACHE_CONF_DIR:-$ETC/apache}
install -d "$OUT"
sed -e "s/@INSTANCE@/$INST/g" -e "s/@PORT@/$PORT/g" "$SRC/deploy/apache-location.conf.in" > "$OUT/joba-alben-$INST.conf"
if [ -n "$APACHE_CONF_DIR" ]; then
    apachectl configtest && log "   apache config OK - activate with: sudo systemctl reload apache2"
else
    log "   include $OUT/*.conf in your HTTPS vhost (or set APACHE_CONF_DIR), then reload Apache"
fi

sleep 2
curl -sf "http://127.0.0.1:$PORT/healthz" && echo && log "joba-alben@$INST is up"
systemctl is-active --quiet joba-alben-portal.service || log "no start page yet: sudo ./install.sh portal 8128"
