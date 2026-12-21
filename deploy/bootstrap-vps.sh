#!/usr/bin/env bash
# One-time VPS bootstrap + deploy. Run from repo root as root:
#   sudo bash deploy/bootstrap-vps.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

echo "==> Installing Nginx site (bidar-app.ir) if missing..."
if [ ! -f /etc/nginx/sites-available/bidar-app.ir.ssl.conf ]; then
  cp deploy/nginx-bidar.letsencrypt.conf /etc/nginx/sites-available/bidar-app.ir.ssl.conf
  ln -sf /etc/nginx/sites-available/bidar-app.ir.ssl.conf /etc/nginx/sites-enabled/bidar-app.ir.ssl.conf
  nginx -t
  systemctl reload nginx
  echo "    Nginx site installed."
else
  echo "    Nginx site already exists — skipping."
fi

echo "==> Starting Docker stack..."
export NEXT_PUBLIC_APP_VERSION="D$(git rev-list --count HEAD)"
docker compose up -d --build

echo "==> Done. Check:"
echo "    curl -s https://bidar-app.ir/api/health"
echo "    On this shared VPS, copy deploy/docker-compose.override.example.yml → docker-compose.override.yml (web port 3010)."