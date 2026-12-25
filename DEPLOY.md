# Production Deployment Runbook

## 1. Reverse Proxy & TLS (Caddy Example)

Place a TLS-terminating reverse proxy in front of `frontend` (`:80`) and `backend` (`:8000`), and **block public access to `/metrics`**:

```caddyfile
app.example.com {
    reverse_proxy frontend:80
}

api.example.com {
    @metrics path /metrics*
    respond @metrics 403

    reverse_proxy backend:8000
}
```

Set the following in `backend/.env` for HTTPS production:

```env
TRUST_PROXY_HEADERS=True
COOKIE_SECURE=True
CORS_ORIGINS=https://app.example.com
BACKEND_URL=https://api.example.com
FRONTEND_URL=https://app.example.com
```

---

## 2. Production Environment Checklist

- Generate strong unique values for:
  - `POSTGRES_PASSWORD` (`.env` and `backend/.env`)
  - `SECRET_KEY` (at least 32 random bytes)
  - `TOKEN_ENCRYPTION_KEY` (`python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`)
- Enable Redis authentication (`--requirepass`) if Redis is reachable outside an isolated private network.
- Keep `beat` at **1 replica** so `dispatch_due_posts` runs on a single scheduler.

---

## 3. Docker Hub CD (`.github/workflows/cd.yml`)

1. In GitHub Repository **Settings → Secrets and variables → Actions**, add:
   - `DOCKERHUB_USERNAME`
   - `DOCKERHUB_TOKEN`
2. Trigger **Actions → CD (Manual Docker Publish) → Run workflow** with an optional `image_tag`.

---

## 4. Database Backup, Restore & Migrations

### Backup & Restore

```bash
# Backup
docker compose exec -T postgres pg_dump -U postgres social_publisher_db > backup.sql

# Restore
docker compose exec -T postgres psql -U postgres social_publisher_db < backup.sql
```

### Migration Rollout Order

1. Back up PostgreSQL.
2. Run `docker compose run --rm migration` (`alembic upgrade head`).
3. Roll out `backend`, `worker`, `beat`, and `frontend`.

---

## 5. Zero-Downtime `MultiFernet` Key Rotation

1. Prepend the new Fernet key: `TOKEN_ENCRYPTION_KEY=<new_key>,<old_key>` and restart `backend`, `worker`, and `beat`.
2. Dry-run and execute rotation:
   ```bash
   docker compose exec backend python -m app.scripts.encrypt_tokens --rotate --dry-run
   docker compose exec backend python -m app.scripts.encrypt_tokens --rotate
   ```
3. Remove `<old_key>` from `TOKEN_ENCRYPTION_KEY` and restart.

---

## 6. Optional Monitoring Stack

```bash
docker compose -f docker-compose.yml -f docker-compose.monitoring.yml up -d
```

- Prometheus: `http://localhost:9090` (scrapes `backend:8000/metrics` and `worker:9101/metrics`)
- Grafana: `http://localhost:3000` (default local dev credentials `admin` / `admin`; override `GRAFANA_ADMIN_USER` / `GRAFANA_ADMIN_PASSWORD` in `.env`)
