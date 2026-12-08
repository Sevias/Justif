# justif-api

Backend for Justif: FastAPI + PostgreSQL + Procrastinate worker + S3 storage (MinIO).

```bash
uv sync
uv run alembic upgrade head
uv run uvicorn justif_api.main:app --reload
uv run justif-api create-user --email you@example.com --org "Ma société"
uv run procrastinate --app=justif_api.worker.app worker
```
