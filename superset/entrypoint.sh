#!/bin/sh
set -eu
: "${SUPERSET_SECRET_KEY:?SUPERSET_SECRET_KEY must be set}"

echo "[superset] migrating metadata database"
superset db upgrade

echo "[superset] initializing permissions"
superset init

echo "[superset] ensuring admin and ClickHouse connection"
python /app/bootstrap.py

echo "[superset] starting web server"
exec gunicorn \
    --bind "0.0.0.0:${SUPERSET_PORT:-8088}" \
    --workers 2 \
    --timeout 120 \
    "superset.app:create_app()"
