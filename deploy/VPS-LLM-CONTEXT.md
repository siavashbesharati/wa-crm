# VPS context for LLMs — shared host `87.107.110.202`

**Purpose:** Single reference for agents working on deploy, nginx, Docker, git, or DNS.  
**Audience:** LLMs and humans; keep in sync when production changes.  
**Timezone:** `Asia/Tehran` (UTC+3:30).

---

## 1. Mental model — three local repos → one VPS

Developer machine (this layout): **`D:\projects\mine\VPS\`**

| Local folder (PC) | GitHub remote (typical) | Path on VPS | Public URL(s) |
|-------------------|-------------------------|-------------|----------------|
| **`wa-crm/`** (Bidar) | `git@github-wacrm:siavashbesharati/wa-crm.git` | `/var/www/wa-crm` | https://bidar-app.ir |
| **`iranroom.ir/`** | `git@github.com:siavashbesharati/iranroom.ir.git` | `/var/www/iranexpedia-platform` | https://iran-room.ir , https://app.iran-room.ir |
| **`iranexpedia/`** | `https://github.com/siavashbesharati/iranexpedia.ir.git` | `/var/www/iranexpedia-platform/site` | https://iranexpedia.ir |

Parent readme on PC: `D:\projects\mine\VPS\README.md`

Naming note: Docker Compose for Bidar uses project name `iranexpedia` and container prefix `iranexpedia-*` (historical). That stack is **Bidar CRM**, not the company marketing site.

---

## 2. SSH access

| Item | Value |
|------|--------|
| Host | `87.107.110.202` |
| User | `root` (typical admin) |
| Hostname (provider) | `vm12811-13679.vpsmarket.org` |
| OS | Ubuntu, kernel 5.15 x86_64 |

Example:

```bash
ssh root@87.107.110.202
```

### Git over SSH from the VPS

GitHub is reached on **port 443** (`ssh.github.com`) because outbound 22 may be blocked.

| SSH host alias | Identity file | Used for |
|----------------|---------------|----------|
| `github.com` | `/root/.ssh/github_iranroom_deploy` | Clone/pull **iran-room** (`iranroom.ir`) |
| `github-wacrm` | `/root/.ssh/github_wacrm_deploy` | Clone/pull **bidar-app** (`wa-crm`) |

Config: `/root/.ssh/config.d/99-github-deploy.conf` (includes `IdentitiesOnly yes`).

**bidar-app** remote on server:

```text
origin  git@github-wacrm:siavashbesharati/wa-crm.git
```

**iran-room** remote on server:

```text
origin  git@github.com:siavashbesharati/iranroom.ir.git
```

**iranexpedia** (`site/`) uses HTTPS origin to `iranexpedia.ir` (nested under the same parent folder as iran-room on VPS; separate git root).

Do not commit deploy keys, `.env`, or `/etc/iranexpedia/*.env` into any repo.

---

## 3. Nginx — one listener, many vhosts

Nginx binds **only** `0.0.0.0:80` and `0.0.0.0:443`. There is **no** per-app nginx port conflict; routing is by `server_name`.

Enabled sites (`/etc/nginx/sites-enabled/`):

| Symlink | Domain(s) | Upstream (loopback) |
|---------|-----------|---------------------|
| `bidar-app.ir.ssl.conf` | `bidar-app.ir`, `www.bidar-app.ir` | Web `127.0.0.1:3010`, API `127.0.0.1:8000` |
| `app.iran-room.ir.ssl.conf` | `app.iran-room.ir` | App `127.0.0.1:8787`, LiveKit path → `127.0.0.1:7880` |
| `iran-room.ir.ssl.conf` | `iran-room.ir`, `www.iran-room.ir` | Landing `127.0.0.1:8790` |
| `iranexpedia` | `iranexpedia.ir`, `www.iranexpedia.ir` | Company Next.js `127.0.0.1:3000` |

ACME webroot (shared): `/var/www/certbot` (path `/.well-known/acme-challenge/`).

### TLS (Let's Encrypt)

Managed with **certbot**. Certificate paths follow `/etc/letsencrypt/live/<name>/`.

| Certificate name | Identifiers |
|------------------|-------------|
| `bidar-app.ir` | `bidar-app.ir`, `www.bidar-app.ir` |
| `app.iran-room.ir` | `app.iran-room.ir` |
| `iran-room.ir` | `iran-room.ir`, `www.iran-room.ir` |
| `iranexpedia.ir` | `iranexpedia.ir`, `www.iranexpedia.ir` |

Also present: `app.iranexpedia.ir` (legacy/extra hostname).

Bidar nginx template in repo: `deploy/nginx-bidar.letsencrypt.conf`  
Cloudflare Origin CA alternative: `deploy/nginx-bidar.example.conf` (uses `/etc/nginx/ssl/bidar.crt`).

---

## 4. Loopback port map (do not collide)

| Port | Bind | Service | Repo / stack |
|------|------|---------|----------------|
| **3000** | `*:3000` | Next.js company site | **iranexpedia** → `site/` |
| **3010** | `127.0.0.1` | Bidar web (Next.js in Docker) | **bidar-app** |
| **8000** | `127.0.0.1` | Bidar API (FastAPI in Docker) | **bidar-app** |
| **8787** | `0.0.0.0` | Iran Room LMS (Node/Hono) | **iran-room** → `app/` |
| **8790** | `0.0.0.0` | Landing + blog CMS | **iran-room** → `landing/` |
| **7880** / **7881** | `*` | LiveKit server | **iran-room** deploy (`deploy/livekit/`) |
| **5432** | `127.0.0.1` | Host PostgreSQL (non-Docker) | Separate from Bidar DB |
| **22** | `*` | sshd | — |

Connectors (WA, Divar, Bale) listen **inside** Docker only (`8090`–`8092`), not on the host.

**Rule for Bidar:** Never publish Docker web on host port **3000** on this VPS. Use `docker-compose.override.yml` → `127.0.0.1:3010:3000` (see `deploy/docker-compose.override.example.yml`). Nginx must proxy to **3010**, not 3000.

---

## 5. bidar-app — Docker stack

**Directory:** `/var/www/wa-crm`  
**Compose files:** `docker-compose.yml` + server-only `docker-compose.override.yml`  
**Project name:** `iranexpedia` (Compose `name:` field)

### Containers

| Compose service | Container name | Host ports |
|-----------------|----------------|------------|
| `db` | `iranexpedia-db` | none (internal 5432) |
| `redis` | `iranexpedia-redis` | none |
| `api` | `iranexpedia-api` | `127.0.0.1:8000→8000` |
| `worker` | `iranexpedia-worker` | none |
| `web` | `iranexpedia-web` | `127.0.0.1:3010→3000` (override) |
| `wa-connector` | `iranexpedia-wa` | none |
| `divar-connector` | `iranexpedia-divar` | none |
| `bale-connector` | `iranexpedia-bale` | none |

### Database (Bidar only)

- Image: `pgvector/pgvector:pg16`
- Credentials in compose: user/db `crm`, password `crm` (override via `.env` for production hardening)
- Volume: Docker volume `pgdata`
- Exec: `docker compose exec db psql -U crm -d crm`

Redis: `redis:7-alpine`, volume `redisdata`.

### Environment

- Defaults in `docker-compose.yml` (`PUBLIC_BASE_URL`, `CORS_ORIGINS`, … → `https://bidar-app.ir`)
- Optional overrides: copy `.env.example` → `.env` in repo root on VPS

### Deploy commands

There is **no release pipeline**. The CircleCI tooling (`.circleci/`, `platform/desktop/ci/`) was
removed and the old GitHub Actions build was deleted; the only workflow left is
`.github/workflows/test-windows.yml`, a `workflow_dispatch` probe that compiles a throwaway exe to
check the Windows runner — it ships nothing. The `bidar-app.D<commit-count>.exe` is built on a
Windows machine and pushed by hand; see `platform/desktop/README.md`.

Manual deploy of server code (web/API):

```bash
cd /var/www/wa-crm
git pull   # via git@github-wacrm:…
bash platform/desktop/deploy-server.sh
```

One-liner from your PC:

```bash
ssh root@87.107.110.202 "cd /var/www/wa-crm && bash platform/desktop/deploy-server.sh"
```

Health:

```bash
curl -sS https://bidar-app.ir/api/health
# {"ok":true,"env":"production",...}
```

### One-time nginx (Bidar)

```bash
cp deploy/nginx-bidar.letsencrypt.conf /etc/nginx/sites-available/bidar-app.ir.ssl.conf
ln -sf /etc/nginx/sites-available/bidar-app.ir.ssl.conf /etc/nginx/sites-enabled/
nginx -t && systemctl reload nginx
```

---

## 6. iran-room — systemd + Node

**Directory:** `/var/www/iranexpedia-platform`  
**Detailed human deploy doc:** `deploy/DEPLOY.md` in that repo.

| systemd unit | Working tree | Port |
|--------------|--------------|------|
| `iranexpedia-landing.service` | `landing/` | 8790 |
| `iranexpedia-app.service` | `app/` | 8787 |
| `iranexpedia-livekit.service` | `deploy/livekit/` | 7880, 7881 |

**Env files (not in git):** `/etc/iranexpedia/landing.env`, `/etc/iranexpedia/app.env`

**Databases:** SQLite — `landing/data/blog.db`, `app/data/iranexpeida.db` (paths per repo README).

**LiveKit:** Docker container `iranexpedia-livekit` (`livekit/livekit-server:v1.9.4`). Nginx exposes it under `https://app.iran-room.ir/livekit/`.

Restart after env/code changes:

```bash
systemctl restart iranexpedia-landing iranexpedia-app
# LiveKit: see deploy/livekit/ and docker compose there
```

---

## 7. iranexpedia — company site

**Directory:** `/var/www/iranexpedia-platform/site`  
**Process:** Standalone Next.js (`next-server`), listens on **3000** (all interfaces).  
**Nginx:** `iranexpedia` site → `proxy_pass http://127.0.0.1:3000`.

Do not stop or repurpose port 3000 when deploying Bidar.

---

## 8. Miscellaneous paths

| Path | Role |
|------|------|
| `/var/www/bidar-soon` | Old static «به‌زودی» HTML (replaced by live Bidar app on nginx) |
| `/var/www/certbot` | ACME challenges |
| `/etc/iranexpedia/` | Iran Room production env |
| `/root/.ssh/` | Deploy keys and GitHub SSH config |

---

## 9. Quick diagnostic commands

```bash
# What is listening?
ss -tlnp

# Nginx test + reload
nginx -t && systemctl reload nginx

# Bidar containers
cd /var/www/wa-crm && docker compose ps

# Iran Room services
systemctl status iranexpedia-landing iranexpedia-app

# Certs
certbot certificates
```

---

## 10. Common mistakes (for agents)

1. Pointing **bidar-app.ir** nginx at **3000** — breaks or hijacks **iranexpedia.ir**.
2. Assuming Bidar Postgres is host `5432` — Bidar uses **Docker** `iranexpedia-db` only.
3. Confusing **iran-room** repo folder name `iranexpedia-platform` on disk with the **iranexpedia.ir** marketing repo inside `site/`.
4. Using `deploy/nginx-bidar.example.conf` without Cloudflare Origin certs in `/etc/nginx/ssl/`.
5. Forgetting `docker-compose.override.yml` on the VPS after a fresh clone (web port reverts toward 3001 in base compose; production uses **3010**).

---

## 11. Related files in **bidar-app** repo

| File | Purpose |
|------|---------|
| `deploy/nginx-bidar.letsencrypt.conf` | Production Bidar vhost (Let’s Encrypt) |
| `deploy/nginx-bidar.example.conf` | Cloudflare Origin CA variant |
| `deploy/docker-compose.override.example.yml` | Host port 3010 for web |
| `deploy/bootstrap-vps.sh` | One-shot Docker + nginx helper (customize before use) |
| `docker-compose.yml` | Full Bidar stack |
| `.env.example` | Optional production overrides |

For Iran Room-only changes, prefer `iran-room` repo `deploy/DEPLOY.md` and `deploy/AI.md` if present.

---

*Last aligned with production: Bidar on https://bidar-app.ir via nginx → 3010/8000; iran-room on 8787/8790; iranexpedia.ir on 3000.*