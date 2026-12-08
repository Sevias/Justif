# Justif

Turns photos of receipts and invoices into checked, categorized records for the accountant.
Luxembourg first (French UI), then Belgium and France. See [PLAN.md](PLAN.md).

## Quick start

```bash
cp .env.example .env              # then change the passwords
make up                           # docker compose up -d --build
make user EMAIL=you@example.com ORG="Ma société"
```

Open http://localhost:8080 and log in.

## Layout

| Folder | What |
|---|---|
| `backend/` | FastAPI API, SQLAlchemy models, Alembic migrations, Procrastinate worker (`justif_api.worker`) |
| `frontend/` | React + TypeScript (Vite), served by nginx, which also forwards `/api` to the API |
| `infra/` | Service config (SeaweedFS S3 storage) |
| `compose.yaml` | The whole stack: `db` (PostgreSQL 16), `storage` (SeaweedFS, S3 API), `api`, `worker`, `web` |
| `compose.override.yaml` | Local only: exposes Postgres (5432) and S3 (8333) on 127.0.0.1 |

Real documents never go in this repo; the test set lives in `../justif-data` (see `labels/README.md` there).

## Development without rebuilding images

```bash
docker compose up -d db storage
cd backend && uv sync && uv run alembic upgrade head && uv run uvicorn justif_api.main:app --reload
cd frontend && npm install && npm run dev      # http://localhost:5173, proxies /api to :8000
```

Checks (the same as CI): `make check`.

## Deploying on Coolify (`apps` VM, Tailscale only)

1. Push the repo to a git host Coolify can read (the current `origin` is a placeholder).
2. In Coolify: **New resource → Docker Compose**, point it at this repo, compose file `compose.yaml`.
3. Set the environment variables from `.env.example` with real secrets.
4. Expose only the `web` service.
5. HTTPS without a domain: enable MagicDNS + HTTPS certificates in the Tailscale admin console, then use
   `https://apps.<tailnet>.ts.net` (certificate from `tailscale cert`) and set `COOKIE_SECURE=true`.
   Plain HTTP over Tailscale also works; keep `COOKIE_SECURE=false` in that case.
6. Create the owner account from the `api` container's terminal:
   `justif-api create-user --email you@example.com --org "Ma société"`.

Backups (to set up before real use): `pg_dump` of `db` and a copy of the `storage-data` volume.
