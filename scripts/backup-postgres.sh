#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

if [[ -f .env ]]; then
  set -a
  source .env
  set +a
fi

POSTGRES_USER="${POSTGRES_USER:-career_radar}"
POSTGRES_DB="${POSTGRES_DB:-career_radar}"
BACKUP_DIR="${BACKUP_DIR:-backups}"
COMPOSE_FILE="${COMPOSE_FILE:-compose.prod.yaml}"
mkdir -p "$BACKUP_DIR"

backup_file="$BACKUP_DIR/career-radar-$(date -u +%Y%m%dT%H%M%SZ).sql.gz"
docker compose -f "$COMPOSE_FILE" exec -T db \
  pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" | gzip > "$backup_file"

printf 'Backup written to %s\n' "$backup_file"
