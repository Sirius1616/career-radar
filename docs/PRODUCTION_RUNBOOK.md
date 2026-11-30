# Production deployment runbook

This deployment targets one VPS with Docker Engine 26+, Docker Compose plugin, and two DNS names pointing at the VPS: an app name and an API name. No Kubernetes is required.

## One-time VPS setup

1. Install Docker Engine and the Compose plugin, then create a deploy user with access to the Docker group.
2. Clone this repository to `/opt/career-radar` and change into it.
3. Copy `.env.prod.example` to `.env` and fill in every empty value:
   - `POSTGRES_PASSWORD`: a long random password.
   - `DATABASE_URL`: the same password in the Postgres URL, using host `db`.
   - `AUTH_JWT_SECRET`: a long random secret.
   - `ANTHROPIC_API_KEY`: the production API key.
   - `APP_DOMAIN` and `API_DOMAIN`: the DNS names that point to this VPS.
   - `SCHEDULER_ADMIN_EMAILS`: comma-separated admin emails for workflow controls.
   - Optional: add `AI_DAILY_BUDGET_MICRO` and `AI_MONTHLY_BUDGET_MICRO` as integer micro-USD caps for non-critical AI calls.
4. If GHCR images are private, run `docker login ghcr.io` with a token that has package read access.
5. Deploy with the bundled Caddy TLS proxy:

```bash
docker compose -f compose.prod.yaml --profile tls pull
docker compose -f compose.prod.yaml --profile tls up -d
```

If TLS is terminated by another reverse proxy, omit `--profile tls` and proxy to `127.0.0.1:8000` for the API and `127.0.0.1:8080` for the frontend.

## CI image build

Pushes to `main` build and publish these images to GHCR:

- `ghcr.io/Sirius1616/career-radar/api:latest`
- `ghcr.io/Sirius1616/career-radar/frontend:latest`

Set the repository variable `VITE_API_URL` to `https://<API_DOMAIN>` before building the frontend image; it is baked into the static bundle. Pull requests build the same images locally in CI without pushing them.

## Normal deploy

```bash
cd /opt/career-radar
git fetch --tags
git pull --ff-only
docker compose -f compose.prod.yaml --profile tls pull
docker compose -f compose.prod.yaml --profile tls up -d
```

The one-shot `migrate` service runs `alembic upgrade head` before `api`, `worker`, and `scheduler` start. A failed migration stops the dependent services from starting.

## Health checklist

Confirm all of these after a deploy:

```bash
docker compose -f compose.prod.yaml --profile tls ps
curl -fsS https://api.example.com/healthz
curl -fsS https://app.example.com/healthz
docker compose -f compose.prod.yaml logs --tail=100 api worker scheduler
```

Expected result: `db`, `api`, `worker`, `scheduler`, `frontend`, and `caddy` are healthy or running; `/healthz` reports the database as connected; no service is restarting.

## Backups

Create a gzip-compressed SQL dump:

```bash
./scripts/backup-postgres.sh
```

The file is written to `BACKUP_DIR` (default `backups/`). Schedule it with cron or systemd timers and copy the files off the VPS.

Verify a backup is a complete SQL dump:

```bash
gunzip -t backups/<backup-file>.sql.gz
gunzip -c backups/<backup-file>.sql.gz | head -n 5
```

Restore into a fresh database, not over a live database without a snapshot:

```bash
CONFIRM_RESTORE=yes ./scripts/restore-postgres.sh backups/<backup-file>.sql.gz
```

After a restore, restart application services so idle connections do not point at the old database:

```bash
docker compose -f compose.prod.yaml restart api worker scheduler
```

## Rollback

Set `API_IMAGE` and `FRONTEND_IMAGE` in `.env` to previously published tagged images, then redeploy with the normal deploy commands. Keep the previous database backup alongside any schema-changing rollback.

## Security notes

- Never commit `.env`, API keys, JWT secrets, or database passwords.
- Keep the VPS firewall limited to ports 80 and 443; Compose binds API and frontend only to localhost.
- Keep Caddy enabled unless another TLS terminator is configured.
- Review rate-limit settings and admin emails in `.env` after every deploy.
