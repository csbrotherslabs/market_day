#!/bin/sh
# Disposable only. Never call against a supplied database or reused project.
set -eu
cd "$(dirname "$0")/.."
export MD13_FIXTURE_PASSWORD="$(python -c 'import secrets; print(secrets.token_hex(32))')"
project="md13-$(python -c 'import secrets; print(secrets.token_hex(6))')"
compose() { docker compose -p "$project" -f compose.md13.yaml "$@"; }
trap 'compose down -v' EXIT
compose up -d --wait
export DJANGO_ENV=test DJANGO_SETTINGS_MODULE=marketflow_project.settings DB_ENGINE=postgresql
export POSTGRES_HOST=127.0.0.1 POSTGRES_PORT=55413 POSTGRES_DB=md13_spatial POSTGRES_USER=md13_fixture
export POSTGRES_PASSWORD="$MD13_FIXTURE_PASSWORD"
export DJANGO_SECRET_KEY="$(python -c 'import secrets; print(secrets.token_hex(40))')"
python manage.py migrate --noinput
python manage.py configure_md7_postgis --apply
python manage.py check_geospatial_integrity --require-postgresql --require-postgis
python manage.py md13_spatial_sample
