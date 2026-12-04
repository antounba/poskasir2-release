#!/usr/bin/env bash
# POSKasir V2 - Idempotent Staging / Production Deploy Script (aaPanel + Systemd + Nginx)
# Aman dijalankan berulang tanpa menimpa file .env atau data database yang sudah ada.

set -euo pipefail

APP_ROOT="${APP_ROOT:-/www/wwwroot/poskasir_v2}"
BACKEND_DIR="$APP_ROOT/backend"
FRONTEND_DIR="$APP_ROOT/pos-app"
SERVICE_NAME="${SERVICE_NAME:-poskasir-v2-backend.service}"
SKIP_BACKUP="${SKIP_BACKUP:-0}"

echo "=========================================================="
echo "  POSKASIR V2 - DEPLOY STAGING / PRODUCTION               "
echo "=========================================================="
echo "APP_ROOT     : $APP_ROOT"
echo "SERVICE_NAME : $SERVICE_NAME"

if [ ! -f "$BACKEND_DIR/.env" ]; then
  echo "[ERROR] File $BACKEND_DIR/.env belum ditemukan!"
  echo "        Salin dari $BACKEND_DIR/.env.example dan isi kredensial production terlebih dahulu."
  exit 1
fi

echo ""
echo "[1/6] Menyiapkan Python virtual environment & dependencies..."
cd "$BACKEND_DIR"
if [ ! -d ".venv" ]; then
  python3 -m venv .venv
fi
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt

if [ "$SKIP_BACKUP" != "1" ]; then
  echo ""
  echo "[2/6] Mengambil backup pre-deploy database PostgreSQL..."
  .venv/bin/python scripts/pg_backup_restore.py backup --keep 14
else
  echo ""
  echo "[2/6] Melewati backup pre-deploy (SKIP_BACKUP=1)"
fi

echo ""
echo "[3/6] Menjalankan migrasi schema Alembic (alembic upgrade head)..."
.venv/bin/python -m alembic upgrade head

echo ""
echo "[4/6] Membangun frontend React + Vite..."
cd "$FRONTEND_DIR"
if [ ! -f ".env.production" ] && [ ! -f "dist/config.js" ]; then
  echo "[PERINGATAN] Pastikan VITE_API_URL / dist/config.js sudah sesuai alamat domain API publik Anda."
fi
npm ci
npm run build

echo ""
echo "[5/6] Memuat ulang service backend systemd & Nginx..."
if command -v systemctl >/dev/null 2>&1; then
  sudo systemctl daemon-reload
  sudo systemctl restart "$SERVICE_NAME"
  sudo systemctl is-active --quiet "$SERVICE_NAME"
fi

if command -v nginx >/dev/null 2>&1; then
  sudo nginx -t
  sudo systemctl reload nginx
fi

echo ""
echo "[6/6] Memeriksa health check backend (http://127.0.0.1:8000/api/system/status)..."
sleep 2
STATUS_JSON="$(curl -fsS --max-time 8 http://127.0.0.1:8000/api/system/status)"
echo "Respons status: $STATUS_JSON"
echo "=========================================================="
echo "  DEPLOY POSKASIR V2 SELESAI DENGAN SUKSES"
echo "=========================================================="
