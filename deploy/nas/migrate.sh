#!/bin/sh
set -eu
docker compose --env-file .env -f compose.yml run --rm --no-deps app python -m alembic upgrade head
docker compose --env-file .env -f compose.yml run --rm --no-deps app python -m alembic -c alembic-evidence.ini upgrade head
