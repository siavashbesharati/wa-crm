# VPS context for LLMs — shared host `87.107.110.202`

**Purpose:** Single reference for agents working on deploy, nginx, Docker, git, or DNS.  
**Audience:** LLMs and humans; keep in sync when production changes.  
**Timezone:** `Asia/Tehran` (UTC+3:30).

---

## 1. Mental model — three local repos → one VPS

Developer machine (this layout): **`D:\projects\mine\VPS\`**

| Local folder (PC) | GitHub remote (typical) | Path on VPS | Public URL(s) |
|-------------------|-------------------------|-------------|----------------|
| **`wa-crm/`** (Bidar) | `https://github.com/siavashbesharati/wa-crm.git` (HTTPS + `gh` helper) | `/var/www/bidar` (`/var/www/wa-crm` symlink) | https://bidar-app.ir |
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

### Git authentication from the VPS (updated 2026-12-24)

The active verified path is **HTTPS with the `gh` credential helper**:

- `gh auth status` → logged in to `github.com` as `siavashbesharati` via `/root/.config/gh/hosts.yml`
  (token auto-refreshes; never print or paste the token).
- Repo config: `credential.helper = !gh auth git-credential`.
- Bidar (`wa-crm`) remote: `origin  https://github.com/siavashbesharati/wa-crm.git`.
- On 2026-12-24 push to `master` and deletion of 42 remote branches succeeded through this helper.

**Do not assume the old SSH aliases or deploy keys exist.** As of 2026-12-24 `/root/.ssh` contains only
`authorized_keys` and `known_hosts`; `/root/.ssh/config` and the previously documented private key files
(`github_wacrm_deploy`, `github_iranroom_deploy`, `id_ed25519_github_deploy`, etc.) are absent on disk.
Historical notes may still mention `git@github-wacrm:...`; that path is not the working Bidar path now.
Do not commit deploy keys, `.env`, or `/etc/iranexpedia/*.env` into any repo.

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

**Directory:** `/var/www/bidar` (the old `/var/www/wa-crm` path is a symlink to it)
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

### Deploy commands (updated 2026-12-24)

There is **no release pipeline and no CI**. The Windows desktop exe (`bidar-app.D<commit-count>.exe`)
is built on the operator's Windows machine and pushed by hand; see `platform/desktop/README.md`.

Server/web/API deploy is driven from the repo root on `master` with `deploy.sh`:

```bash
cd /var/www/bidar                 # branch master; only master remains on local + origin
bash deploy.sh --dry              # print git/docker steps without running
bash deploy.sh                    # commit staged work with -m, fetch/ff, push, build/recreate, verify
bash deploy.sh --no-push          # build/deploy local HEAD without pushing
```

`deploy.sh` refuses uncommitted edits or untracked files (if needed pass `-m "message"` for staged work),
fast-forwards from `origin/master`, pushes, calls `platform/desktop/deploy-server.sh`, and verifies that
the running web bundle contains `<commit-count>-<short-sha>` and `/api/health` returns `"ok":true`.
Latest verified deploy: commit `3da1d79` → served **`361-3da1d79`**; PR #6 merged `master` at `b9652bc`
(count **362**, same tree). A post-merge redeploy, if desired, will stamp `362-b9652bc`.

Before schema/build work take a DB dump and keep rollback references. Latest pre-deploy dump:
`/root/brain-backups/20261224-0713/db/crm-before-commercial-trial.dump` (277 objects readable with
container `pg_restore`), with prior images tagged `iranexpedia-{api,web}:pre-deploy-20261224-0713`.
Never run `docker compose down -v` (deletes volumes).

Health:

```bash
curl -sS https://bidar-app.ir/api/health
# {"ok":true,"env":"production","edition":"server",...}
```

### Commercial model, BYOK and web trial (2026-12-24)

- **Two independent products** (`platform/api/app/plans.py`):
  - `software_lifetime` — 50,000,000 IRR (5,000,000 toman), one-time perpetual software licence
    (`Licence`, keyed by normalized phone, `expires_at=None`); no licence renewal; ending monthly
    membership does not revoke it.
  - `membership_monthly` — 20,000,000 IRR (2,000,000 toman) per 30-day period
    (`CustomerMembership` + `MembershipPeriod`); includes VPN fixed IP, 3000 Server-AI calls/month,
    support, business/AI courses, and software updates while active.
- **AI billing separation:** Server AI uses platform infrastructure/keys with quota counted from
  `AiUsageEvent` where `membership_id` matches, `mode=server`, `billing_scope=platform`, `success=true`
  inside the active period. BYOK uses customer-supplied OpenAI-compatible/Gemini config with encrypted
  storage, HTTPS/SSRF checks, redacted keys, connection test and `/models` fetch; BYOK rows use
  `billing_scope=customer` and never consume membership or trial quota. Assistant settings/KB survive
  provider switches; web and desktop paths stay aligned.
- **Web-only trial:** `CustomerTrial` is a separate one-time record unique per normalized phone and
  `user_id`/org, server UTC 24h, default quota 3000 (`PricingPlan.trial_enabled/trial_hours/trial_ai_quota`).
  `GET /api/trial/status` and `POST /api/trial/start` (web owner only; desktop returns 404; admin/demo
  and membership-history accounts blocked; IP rate limited; repeated start never extends; transitions
  active → expired|converted are one-way). `AiUsageEvent.trial_id` tracks usage; web entitlement paths
  (`web_billing_status`/`require_web_server_ai`) include active trial with paid membership priority,
  while desktop router/entitlement checks remain paid-only. Trial includes web Server AI, AI
  settings/KB/playground and support/courses flags; **VPN, updates, software, lifetime licence and
  desktop access are intentionally excluded**. `grant_membership` marks an active trial `converted`
  and links the membership/period without disturbing settings or data.
- **Migrations/UI:** `_ensure_db_columns` adds the plan trial columns and `ai_usage_events.trial_id`;
  UI covers billing trial countdown/CTA, effective web entitlements, AI-settings quota state,
  shell plan label, super-admin plan controls and Playground.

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
| `/root/.ssh/` | Host SSH access (`authorized_keys`, `known_hosts`); no GitHub deploy-key files or `config` as of 2026-12-24 |

---

## 9. Quick diagnostic commands

```bash
# What is listening?
ss -tlnp

# Nginx test + reload
nginx -t && systemctl reload nginx

# Bidar containers
cd /var/www/bidar && docker compose ps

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
| `deploy.sh` | Commit/push/build/deploy/verify wrapper (`-m`, `--no-push`, `--dry`, `--to-master`) |
| `docker-compose.yml` | Full Bidar stack |
| `.env.example` | Optional production overrides |

For Iran Room-only changes, prefer `iran-room` repo `deploy/DEPLOY.md` and `deploy/AI.md` if present.

---

*Last aligned with production: 2026-12-24 — Bidar on https://bidar-app.ir via nginx → 3010/8000; master `b9652bc` (live stamp `361-3da1d79`); only `master` branch remains; iran-room on 8787/8790; iranexpedia.ir on 3000.*