#!/bin/sh
set -eu
cd "$(dirname "$0")"
exec 9> .update.lock
flock -n 9 || exit 0
repo=$(git rev-parse --show-toplevel)
git -C "$repo" fetch origin nas-deploy
old=$(cat .deployed-sha)
new=$(git -C "$repo" rev-parse origin/nas-deploy)
[ "$old" != "$new" ] || exit 0
if git -C "$repo" diff --name-only "$old" "$new" | grep -E 'backend/(alembic|evidence_alembic)/'; then
  echo 'Migration changes require manual deployment'
  exit 1
fi
git -C "$repo" merge --ff-only "$new"
docker compose --env-file .env -f compose.yml build app
docker compose --env-file .env -f compose.yml up -d app
printf '%s\n' "$new" > .deployed-sha
