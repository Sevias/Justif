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
One mailbox serves both environments: production reads `INBOX`, the test environment
reads its own folder, filled by a filter on a `+test` address. Each side only ever sees
its own messages.

| | Send to | Folder read (`MAIL_IMAP_FOLDER`) | Moved to once handled (`MAIL_DONE_FOLDER`) |
|---|---|---|---|
| Production | `justif@gmail.com` | `INBOX` | `Justif` |
| Test | `justif+test@gmail.com` | `Justif-test` | `Justif-test-done` |

### 1. Mailbox (once)

1. Create a dedicated Gmail account (e.g. `justif@gmail.com`), turn on 2-step verification,
   then create an app password (myaccount.google.com/apppasswords).
2. Gmail settings → *Forwarding and POP/IMAP* → IMAP enabled. Under *Labels*, keep
   "Show in IMAP" ticked for the labels below.
3. Create a filter: *To* `justif+test@gmail.com` → **Skip the Inbox** and
   **Apply the label** `Justif-test` (create it). Skipping the inbox is what keeps test
   mail away from production. Do not tick "Mark as read" (harmless, but not needed).
4. The `Justif` and `Justif-test-done` labels are created by the worker on first run.
   Use ASCII folder names only.

### 2. Test environment (`.env` on your laptop)

```
MAIL_IMAP_HOST=imap.gmail.com
MAIL_IMAP_USER=justif@gmail.com
MAIL_IMAP_PASSWORD=<app password>
MAIL_IMAP_FOLDER=Justif-test
MAIL_DONE_FOLDER=Justif-test-done
MAIL_ADDRESS=justif+test@gmail.com
```

Then `docker compose up -d` (or `make up`). The app shows `justif+test@gmail.com` as the
address to forward to.

### 3. Production (Coolify environment variables)

Same host, user and password; `MAIL_IMAP_FOLDER=INBOX`, `MAIL_DONE_FOLDER=Justif`,
`MAIL_ADDRESS` empty. Never give production the test folder, nor the test environment
`INBOX`: whichever reads a message first moves it, and the other never sees it.

### 4. Sending a document

1. From the email address of your Justif account (or an address added under
   *Mon compte › Expéditeurs acceptés*), forward the receipt with its PDF or
   photo attached. Bank statements (CAMT.053 XML, CSV) are accepted too.
   For reconciliation, put *relevé*, *réconciliation*, *rapprochement* or *mouvement* in the
   subject: every PDF of that message is then imported as a card statement, never as a
   receipt (the card PDF needs a text layer: the issuer's download, not a scan).
2. Within a minute or two it appears in the inbox, with the result under
   "Derniers mails reçus". The message leaves the folder (`Justif-test` → `Justif-test-done`).
3. Statuses: `accepted`; `no_attachment` (no PDF/photo, or only small images such as
   signature logos; receipts written in the email body are not read yet);
   `unknown_sender`; `not_authenticated` (the sender's domain failed DKIM/DMARC, so a forged
   `From:` is refused).

Opening a message in Gmail before the worker reads it does not matter: everything still
in the folder is read. Each message is read once: the done folder, a log by Message-ID,
and a file hash per organization (the same PDF sent twice gives "déjà reçu").

### 5. Checking and troubleshooting

- Worker log: `docker compose logs -f worker | grep justif.mail`
  (one line per message: `mail <uid> from <sender>: <status>`).
- A message that stays in the folder is one that failed: its error is in the log, and it is
  retried every minute.
- To read a message again **in the same environment**, re-forwarding is the way (a new
  Message-ID); moving it back from the done folder is ignored, since it is already logged.

### 6. Replaying test mail into production

Production keeps its own log, so it has never seen the test messages. In Gmail, select
messages under `Justif-test-done`, remove that label and **Move to Inbox**: production
imports them at its next poll, with its own pipeline. Only the raw mail is replayed:
corrections, crops and validations made in the test environment are not carried over.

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
