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
| `backend/src/justif_api/pipeline/` | Image normalisation (EXIF rotation, metadata stripped), archive copy (crop, deskew, perspective, shadows removed: `clean.py`), OCR (RapidOCR, PP-OCRv6, CPU), rule-based extraction with a confidence per field, LU rule pack |
| `backend/scripts/evaluate.py` | Accuracy per field and per confidence level on the labelled photos in `../justif-data` |
| `frontend/` | React + TypeScript (Vite), served by nginx, which also forwards `/api` to the API |
| `infra/` | Service config (SeaweedFS S3 storage) |
| `compose.yaml` | The whole stack: `db` (PostgreSQL 16), `storage` (SeaweedFS, S3 API), `api`, `worker`, `web` |
| `compose.override.yaml` | Local only: exposes Postgres (5432) and S3 (8333) on 127.0.0.1 |

Real documents never go in this repo; the test set lives in `../justif-data` (see `labels/README.md` there).

## Development without rebuilding images

```bash
docker compose up -d db storage
cd backend && uv sync --extra pipeline && uv run alembic upgrade head && uv run uvicorn justif_api.main:app --reload
cd backend && uv run procrastinate --app=justif_api.worker.app worker   # reads uploaded documents
cd frontend && npm install && npm run dev      # http://localhost:5173, proxies /api to :8000
```

Checks (the same as CI): `make check`.

Extraction quality, after changing the rules: `cd backend && uv run python scripts/evaluate.py -v`
(`--split test` for the held-out photos; do not tune on them). OCR results are cached in
`../justif-data/ocr-cache`.

Images per page in storage: `original` (uploaded file, never modified, never served),
`page-0-clean.jpg` (archive, max 3500 px), display (1600 px) and thumbnail (400 px), both cleaned,
and an uncleaned display copy. All served images are re-encoded without metadata.
Documents processed before the cleanup step: `docker compose exec worker justif-api clean-images`.

The worker image is the API image plus the `pipeline` extra (OCR models included, about 1 GB);
the API image stays without it.

## Email ingestion

Forward a receipt or invoice (PDF or photo attached) to a mailbox dedicated to Justif;
the worker reads it over IMAP every minute and files the attachments like an upload.

1. Create a dedicated mailbox (e.g. a new Gmail account), turn on 2-step verification
   and create an app password.
2. In `.env`: `MAIL_IMAP_HOST=imap.gmail.com`, `MAIL_IMAP_USER`, `MAIL_IMAP_PASSWORD`,
   then `docker compose up -d`.
3. Only mail from an account's own address is accepted; list other sending addresses in
   `MAIL_SENDER_ALIASES` (`alias@x=account@y,...`). The sender must also pass DKIM/DMARC
   at the receiving server, so a forged `From:` is refused.

Read messages are moved to the `Justif` folder. Each one, accepted or refused, shows
under "Derniers mails reçus" in the inbox.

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
