#!/usr/bin/env bash
set -euo pipefail
umask 077
destination="${1:?Provide a private backup directory outside the repository}"
mkdir -p -- "$destination"
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
docker compose --env-file .env.cloud -f compose.cloud.yml exec -T db \
  pg_dump -U stratix -d stratix -Fc > "$destination/stratix-$stamp.dump"
test -s "$destination/stratix-$stamp.dump"
printf 'PostgreSQL backup created: %s\n' "$destination/stratix-$stamp.dump"
