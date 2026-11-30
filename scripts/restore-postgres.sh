#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

if [[ -f .env ]]; then
  set -a
  source .env
  set +a
fi

if [[ $# -ne 1 ]]; then
  printf 'Usage: %s BACKUP_FILE.sql.gz\n' "$0" >&2
  exit 2
fi

backup_file="$1"
if [[ ! -f "$backup_file" ]]; then
  printf 'Backup file not found: %s\n' "$backup_file" >&2
  exit 2
fi

if [[ "${CONFIRM_RESTORE:-}" != "yes" ]]; then
  printf 'Set CONFIRM_RESTORE=yes to restore into the configured database.\n' >&2
  exit 2
fi

POSTGRES_USER="${POSTGRES_USER:-career_radar}"
POSTGRES_DB="${POSTGRES_DB:-career_radar}"
COMPOSE_FILE="${COMPOSE_FILE:-compose.prod.yaml}"

gunzip -c "$backup_file" | docker compose -f "$COMPOSE_FILE" exec -T db \
  psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"

printf 'Restore completed from %s\n' "$backup_file"
