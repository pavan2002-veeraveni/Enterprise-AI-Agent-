# CI/CD Pipeline & Docker Deployment Guide

## 1. CI/CD Pipeline Overview

Workflow definition: [`.github/workflows/ci-cd.yml`](../.github/workflows/ci-cd.yml)

Triggers:
- `push` to `main` or semver tags `v*`
- `pull_request` targeting `main`
- `workflow_dispatch` (manual trigger)

```mermaid
flowchart LR
    B["backend-ci<br/>compileall + pytest + traces"] --> S["security-gate<br/>prod secret fail-fast + demo off + audit verify + npm audit"]
    F["frontend-ci<br/>npm ci + tsc + vite build"] --> S
    S --> D["docker-ci<br/>compose config + build + live smoke test"]
    D --> P["publish-images<br/>push GHCR (main / v* tags)"]
    P --> CD["deploy-production<br/>GitHub Environment approval gate"]
```

### Job Breakdown

1. **`backend-ci`:** Installs pinned `backend/requirements.txt` on Python 3.13, runs `python -m compileall -q app tests`, executes the full isolated `pytest` suite (`conftest.py`), and validates all JSON trace schemas in `traces/`.
2. **`frontend-ci`:** Installs with `npm ci` on Node 22, runs strict `npx tsc --noEmit`, executes `npm run build`, and uploads `frontend/dist` as a 7-day artifact.
3. **`security-gate`:**
   - Confirms `app.auth` **refuses to start** when `ENTERPRISE_ENV=prod` and `ENTERPRISE_JWT_SECRET` is empty.
   - Confirms `/api/auth/personas`, `/api/auth/token`, `/api/audit/simulate-tamper`, and `/api/audit/reset` return `403` when `ENTERPRISE_DEMO_MODE=false`.
   - Verifies the checked-in `backend/data/audit_chain.jsonl` against its `.head.json` anchor.
   - Runs advisory `npm audit --audit-level=high` on the frontend lockfile.
4. **`docker-ci`:** Validates both `docker-compose.yml` and `docker-compose.prod.yml`, builds both multi-stage images, starts the stack with `--wait`, probes `/api/health`, `/healthz`, proxied `/api/health`, and confirms `/api/flags` returns `401` unauthenticated, then tears down with `if: always()`.
5. **`publish-images`:** Runs only on pushes to `main` or `v*` tags; logs into `ghcr.io` with `GITHUB_TOKEN` (`packages: write` scoped strictly to this job) and pushes backend/frontend images tagged with branch, semver, and `sha-<short>`.
6. **`deploy-production`:** Runs inside the protected GitHub `production` environment (for manual reviewer approval) and publishes the exact pull/deploy command summary.

---

## 2. Docker Architecture

### Backend (`backend/Dockerfile`)
- **Stage 1 (`builder`):** `python:3.13-slim`, creates `/opt/venv` and installs `requirements.txt`.
- **Stage 2 (`runtime`):** Copies only `/opt/venv` and `app/` (no tests, caches, or local data), creates non-root user `appuser` (UID `10001`), mounts `/app/backend/data` as a volume, configures a Python HTTP `HEALTHCHECK` against `127.0.0.1:8000/api/health`, and runs `uvicorn`.

### Frontend (`frontend/Dockerfile` + `frontend/nginx.conf`)
- **Stage 1 (`builder`):** `node:22-alpine`, runs `npm ci && npm run build` with `VITE_API_BASE=""`.
- **Stage 2 (`runtime`):** `nginx:1.27-alpine`, serves static `dist/` with:
  - Security headers: `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, and strict `Content-Security-Policy`.
  - `/healthz` liveness endpoint.
  - `/api/` reverse proxy to `http://backend:8000/api/`.
  - SPA fallback routing (`try_files $uri $uri/ /index.html`).

---

## 3. Running with Docker Compose

### Local / Demo Stack
```bash
docker compose up -d --build --wait
```
- Governance Console: `http://localhost:8080`
- Backend API (also exposed for direct debugging): `http://localhost:8000/docs`
- Data persists across restarts in the named volume `enterprise_data`.

Tear down:
```bash
docker compose down          # keep data volume
docker compose down -v       # wipe data volume too
```

### Hardened Production Stack
```bash
export ENTERPRISE_JWT_SECRET="$(openssl rand -hex 32)"
export CORS_ORIGINS="https://governance.your-domain.com"

docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build --wait
```
Production overrides enforced by `docker-compose.prod.yml`:
- `ENTERPRISE_ENV=prod` and `ENTERPRISE_DEMO_MODE=false`
- Mandatory `ENTERPRISE_JWT_SECRET` and `CORS_ORIGINS`
- Backend port `8000` **not** published externally (reachable only via Nginx inside `app_net`)
- `read_only: true` root filesystem with `/tmp` tmpfs
- `security_opt: [no-new-privileges:true]` and `restart: always`

---

## 4. Operational Runbooks

### Emergency Kill Switch (< 1 second)
Call as `platform_operator` or `billing_admin`:
```bash
curl -X POST http://localhost:8080/api/flags/kill-switch \
  -H "Authorization: Bearer $OPS_JWT"
```
State persists in `/app/backend/data/flags.json`, so restarts **do not** re-enable the agent.

### Rollback to Safe Baseline (`v1.1.0-safe`)
```bash
curl -X POST http://localhost:8080/api/flags/rollback \
  -H "Authorization: Bearer $OPS_JWT"
```

### Audit Tamper Incident Response
1. Call `POST /api/audit/verify` as `security_auditor` to identify `corrupted_line`.
2. Activate kill switch immediately if tampering is unexpected.
3. Preserve `/app/backend/data/audit_chain.jsonl` and `audit_chain.head.json` for forensic inspection before taking any remediation action.
4. Rotate `ENTERPRISE_JWT_SECRET` and invalidate active tokens if unauthorized access is suspected.
