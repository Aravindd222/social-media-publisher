# Social Media Publisher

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

## 4. Running Tests

```bash
cd backend
pytest -v -W default
```
