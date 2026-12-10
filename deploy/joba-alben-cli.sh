#!/bin/sh
# Joba_Alben admin CLI from any login: runs as the service user with the installed venv
# (installed as /usr/local/bin/joba-alben by install.sh; docs/admin.md), e.g.
#   joba-alben instances        joba-alben --instance summer-2024 todo
# Paths given to it (import <folder>) must be absolute and readable by joba-alben.
BIN=/usr/local/lib/joba-alben/.venv/bin/joba-alben
[ "$(id -un)" = joba-alben ] && exec "$BIN" "$@"
exec sudo -u joba-alben "$BIN" "$@"
