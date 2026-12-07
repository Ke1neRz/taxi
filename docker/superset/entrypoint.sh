#!/bin/sh
set -eu

echo "[superset] migrating metadata database"
superset db upgrade

echo "[superset] initializing permissions"
superset init

echo "[superset] ensuring admin and ClickHouse connection"
python /app/bootstrap.py

echo "[superset] starting web server"
exec /app/docker/entrypoints/run-server.sh