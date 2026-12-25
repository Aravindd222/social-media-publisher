# Social Media Publisher

[![CI](https://github.com/Aravindd222/social-media-publisher/actions/workflows/ci.yml/badge.svg)](https://github.com/Aravindd222/social-media-publisher/actions/workflows/ci.yml)

A full-stack Social Media Management Platform built with **FastAPI**, **Celery + Beat**, **Redis**, **PostgreSQL**, and **React (Vite)**.

---

## 1. Docker Compose Quickstart (Production-Style)

1. Copy the environment templates and fill in real secrets:

```bash
cp .env.example .env
cp backend/.env.example backend/.env
cp frontend/.env.example frontend/.env
```

2. Generate a Fernet key for `TOKEN_ENCRYPTION_KEY` in `backend/.env`:

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

3. Build and start all services (`postgres`, `redis`, `migration`, `backend`, `worker`, `beat`, `frontend`):

```bash
docker compose up --build -d
```

- Frontend (Nginx): `http://localhost:5173`
- Backend API: `http://localhost:8000`
- Health probes: `GET /health/live`, `GET /health/ready`
- Prometheus metrics: `GET /metrics` (restrict to internal scraping in production)

---

## 2. Database Migrations (Alembic)

### Fresh Database

```bash
cd backend
alembic upgrade head
```

### Existing Database Previously Created by `create_all`

If your database already has tables created before Alembic was introduced:

```bash
cd backend
alembic stamp 0001_baseline
alembic upgrade head
python -m app.scripts.encrypt_tokens --dry-run
python -m app.scripts.encrypt_tokens
```

---

## 3. Local Development Setup

### Backend & Celery

```bash
python -m venv myvenv
myvenv\Scripts\Activate.ps1
pip install -r backend/requirements.txt -r backend/requirements-dev.txt

cd backend
uvicorn app.main:app --reload
```

In separate terminals (from `backend/`):

```bash
celery -A app.celery_app worker --loglevel=info
celery -A app.celery_app beat --loglevel=info --schedule=/tmp/celerybeat-schedule
```

### Frontend

```bash
cd frontend
npm install
npm run dev
```

---

## 4. Running Tests & Linting

```bash
cd backend
ruff check app tests
pytest -v -W default
```

To run the PostgreSQL `FOR UPDATE SKIP LOCKED` concurrency test locally against a running Postgres instance:

```bash
cd backend
TEST_POSTGRES_URL=postgresql://postgres:yourpassword@localhost:5432/social_publisher_db pytest -v tests/test_postgres_concurrency.py
```

---

## 5. CI/CD (GitHub Actions)

- **CI (`.github/workflows/ci.yml`)**: Runs on pushes and PRs to `main`:
  - `backend-lint-and-test`: Ruff lint, Alembic `upgrade head` on PostgreSQL 15, Pytest suite with `--cov-fail-under=75`, and `test_postgres_concurrency.py`.
  - `frontend-lint-and-build`: ESLint (`npm run lint`) and Vite production build (`npm run build`).
  - `docker-verify`: Verifies no `.env` files are tracked in Git, validates `docker compose config --quiet`, and builds `backend` and `frontend` Docker images.
- **CD (`.github/workflows/cd.yml`)**: Manual `workflow_dispatch` workflow to build and push tagged `backend` and `frontend` images to Docker Hub using `DOCKERHUB_USERNAME` and `DOCKERHUB_TOKEN` secrets.

---

## 6. Architecture & Reliability Tradeoffs

```mermaid
flowchart LR
    UI["React + Nginx (frontend)"] --> API["FastAPI (backend)"]
    API --> PG["PostgreSQL 15"]
    API --> RD["Redis 7 (Rate Limit & OAuth Nonces)"]
    Beat["Celery Beat (1 replica, FOR UPDATE SKIP LOCKED)"] --> PG
    Beat --> RD
    RD --> Worker["Celery Worker"]
    Worker --> PG
    Worker --> LI["LinkedIn API"]
    Worker --> IG["Instagram Graph API"]
    Worker --> CL["Cloudinary"]
```

### Reliability & Architecture Tradeoffs

- **DB-polling Beat dispatcher (`FOR UPDATE SKIP LOCKED`) vs. Celery `apply_async(eta=...)`**: Long-horizon `eta` tasks in Redis are vulnerable to `visibility_timeout` redelivery and difficult to cancel/reschedule cleanly. Polling PostgreSQL every 15s with `SKIP LOCKED` keeps DB state as the single source of truth.
- **Fast-fail on `AmbiguousPublishError`**: A read timeout on a non-idempotent publish `POST` means the platform may already have accepted the post. Marking it `failed` for manual review avoids duplicate posts.
- **`MultiFernet` key rotation**: `TOKEN_ENCRYPTION_KEY` accepts comma-separated Fernet keys (first key encrypts; any listed key decrypts), enabling zero-downtime key rotation:
  1. Prepend the new key: `TOKEN_ENCRYPTION_KEY=<new_key>,<old_key>` and restart services.
  2. Run `python -m app.scripts.encrypt_tokens --rotate --dry-run` then `python -m app.scripts.encrypt_tokens --rotate`.
  3. Remove `<old_key>` from `TOKEN_ENCRYPTION_KEY` and restart.
