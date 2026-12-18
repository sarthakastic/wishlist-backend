# wishlist-backend

FastAPI + Postgres API for Wisho.

```bash
python -m venv venv && venv/bin/pip install -r requirements.txt -r requirements-dev.txt
cp .env.example .env        # then fill it in
venv/bin/uvicorn app.main:app --reload
venv/bin/pytest
```

## Production

Runs on Vercel (Python functions, region `sin1`) with a Neon Postgres database in
Singapore. `pyproject.toml` and `vercel.json` hold the deployment settings; secrets are
set as Vercel environment variables (see `.env.example`). Tables are created on start.
