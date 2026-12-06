#!/usr/bin/env bash
# POSKasir V2 - Interactive One-Command Installer untuk Server aaPanel (Ubuntu/Debian Linux)
# Menyiapkan PostgreSQL 16, backend/.env, Alembic schema, build frontend + PWA Offline Shell,
# Systemd service (:8000), backup harian timer, dan file konfigurasi Nginx siap pakai.

set -euo pipefail

echo "=================================================================="
echo "  POSKASIR V2 - INSTALLER SERVER AAPANEL (ONLINE + OFFLINE SYNC)  "
echo "=================================================================="
echo ""

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEFAULT_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"

read -rp "Domain / Subdomain POSKasir (contoh: pos.tokosaya.com): " INPUT_DOMAIN
DOMAIN="${INPUT_DOMAIN// /}"
if [ -z "$DOMAIN" ]; then
  echo "[ERROR] Domain wajib diisi (misal: pos.domainanda.com)."
  exit 1
fi

read -rp "Folder instalasi [Enter = $DEFAULT_ROOT]: " INPUT_ROOT
APP_ROOT="${INPUT_ROOT:-$DEFAULT_ROOT}"
APP_ROOT="${APP_ROOT%/}"

read -rp "Nama Database PostgreSQL [Enter = poskasir_v2]: " INPUT_DB_NAME
DB_NAME="${INPUT_DB_NAME:-poskasir_v2}"

read -rp "Username PostgreSQL [Enter = poskasir_user]: " INPUT_DB_USER
DB_USER="${INPUT_DB_USER:-poskasir_user}"

read -rsp "Password PostgreSQL [Enter = auto-generate acak kuat]: " INPUT_DB_PASS
echo ""
if [ -n "$INPUT_DB_PASS" ]; then
  DB_PASS="$INPUT_DB_PASS"
else
  DB_PASS="$(openssl rand -hex 16)"
fi

BACKEND_DIR="$APP_ROOT/backend"
FRONTEND_DIR="$APP_ROOT/pos-app"

if [ ! -d "$BACKEND_DIR" ] || [ ! -d "$FRONTEND_DIR" ]; then
  echo "[ERROR] Folder backend/ atau pos-app/ tidak ditemukan di $APP_ROOT"
  exit 1
fi

echo ""
echo "[1/7] Memastikan PostgreSQL user & database tersedia..."
if ! command -v psql >/dev/null 2>&1; then
  echo "[ERROR] PostgreSQL client (psql) belum terinstall. Install PostgreSQL 16 terlebih dahulu via aaPanel atau apt."
  exit 1
fi

if command -v sudo >/dev/null 2>&1; then
  PSQL_PREFIX=(sudo -u postgres psql)
else
  PSQL_PREFIX=(psql -U postgres)
fi

"${PSQL_PREFIX[@]}" -v ON_ERROR_STOP=1 <<SQL
DO \$\$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = '${DB_USER}') THEN
    EXECUTE format('CREATE USER %I WITH PASSWORD %L', '${DB_USER}', '${DB_PASS}');
  END IF;
END
\$\$;
SQL

DB_EXISTS="$("${PSQL_PREFIX[@]}" -tAc "SELECT 1 FROM pg_database WHERE datname='${DB_NAME}'")"
if [ "$DB_EXISTS" != "1" ]; then
  "${PSQL_PREFIX[@]}" -v ON_ERROR_STOP=1 -c "CREATE DATABASE \"${DB_NAME}\" OWNER \"${DB_USER}\" ENCODING 'UTF8' TEMPLATE template0 LC_COLLATE 'C' LC_CTYPE 'C';"
fi

echo "[OK] Database '${DB_NAME}' & user '${DB_USER}' siap."

echo ""
echo "[2/7] Menyiapkan backend/.env..."
API_SECRET_KEY=""
if [ -f "$BACKEND_DIR/.env" ]; then
  echo "[INFO] backend/.env sudah ada — tidak ditimpa."
  API_SECRET_KEY="$(grep -E '^API_SECRET_KEY=' "$BACKEND_DIR/.env" | head -n 1 | cut -d'=' -f2- | tr -d '\r\n')"
fi

if [ ! -f "$BACKEND_DIR/.env" ]; then
  API_SECRET_KEY="$(openssl rand -hex 24)"
  JWT_SECRET="$(openssl rand -hex 32)"
  cat > "$BACKEND_DIR/.env" <<EOF
APP_ENV=production
HOST=127.0.0.1
PORT=8000

DATABASE_URL=postgresql+psycopg://${DB_USER}:${DB_PASS}@127.0.0.1:5432/${DB_NAME}

API_SECRET_KEY=${API_SECRET_KEY}
JWT_SECRET=${JWT_SECRET}
JWT_EXPIRES_MINUTES=1440
ALLOW_LEGACY_PLAINTEXT_UPGRADE=true

CORS_ORIGINS=https://${DOMAIN},http://${DOMAIN}
UPLOAD_DIR=uploads
BACKUP_DIR=backups
FRONTEND_URL=https://${DOMAIN}

LICENSE_ENFORCE=true
LICENSE_TRIAL_DAYS=14
LICENSE_SERVER_URL=https://sl.arscomcopy.com
LICENSE_MACHINE_SEED=
UPDATE_MANIFEST_URL=
GITHUB_REPO=antounba/poskasir2-release

GOOGLE_CLIENT_ID=
GOOGLE_CLIENT_SECRET=
GOOGLE_REDIRECT_URI=
GOOGLE_TOKEN_ENCRYPTION_KEY=

DANA_PUBLIC_KEY=
EOF
  chmod 600 "$BACKEND_DIR/.env"
  echo "[OK] backend/.env berhasil dibuat."
fi

echo ""
echo "[3/7] Mengatur konfigurasi frontend (${DOMAIN})..."
if [ -f "$FRONTEND_DIR/package.json" ]; then
  cat > "$FRONTEND_DIR/.env.production" <<EOF
VITE_API_URL=https://${DOMAIN}/api
VITE_API_KEY=${API_SECRET_KEY}
EOF
  chmod 600 "$FRONTEND_DIR/.env.production"
fi

if [ -d "$FRONTEND_DIR/public" ]; then
  cat > "$FRONTEND_DIR/public/config.js" <<EOF
// Konfigurasi Runtime POSKasir V2 (digenerate oleh install_aapanel_v2.sh)
window.__POS_CONFIG__ = {
  API_URL: 'https://${DOMAIN}/api',
  API_KEY: '${API_SECRET_KEY}'
};
EOF
fi

echo ""
echo "[4/7] Menyiapkan Python virtual environment, migrasi Alembic, & seed awal..."
cd "$BACKEND_DIR"
if [ ! -d ".venv" ]; then
  python3 -m venv .venv
fi
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m alembic upgrade head
if [ -f "$BACKEND_DIR/scripts/seed_initial_data.py" ]; then
  .venv/bin/python scripts/seed_initial_data.py
fi
mkdir -p "$BACKEND_DIR/uploads" "$BACKEND_DIR/backups"

echo ""
echo "[5/7] Menyiapkan Frontend Static (dist/)..."
cd "$FRONTEND_DIR"
if [ -f "$FRONTEND_DIR/package.json" ] && command -v npm >/dev/null 2>&1; then
  npm ci
  npm run build
else
  echo "[INFO] Memakai pos-app/dist pre-built dari paket rilis (tidak perlu npm/Node.js di VPS)."
fi

mkdir -p "$FRONTEND_DIR/dist"
cat > "$FRONTEND_DIR/dist/config.js" <<EOF
// Konfigurasi Runtime POSKasir V2 (digenerate oleh install_aapanel_v2.sh)
window.__POS_CONFIG__ = {
  API_URL: 'https://${DOMAIN}/api',
  API_KEY: '${API_SECRET_KEY}'
};
EOF

if id www >/dev/null 2>&1; then
  RUN_USER="www"
elif id www-data >/dev/null 2>&1; then
  RUN_USER="www-data"
else
  RUN_USER="root"
fi

chown -R "${RUN_USER}:${RUN_USER}" "$BACKEND_DIR"
chown -R "${RUN_USER}:${RUN_USER}" "$FRONTEND_DIR/dist" 2>/dev/null || true
chown -R "${RUN_USER}:${RUN_USER}" "$APP_ROOT/deploy" "$APP_ROOT/pos-print-agent" 2>/dev/null || true
if [ -d "$APP_ROOT/.git" ]; then
  chown -R "${RUN_USER}:${RUN_USER}" "$APP_ROOT/.git" 2>/dev/null || true
fi

echo ""
echo "[6/7] Memasang Systemd Service & Backup Timer..."
SERVICE_SRC="$APP_ROOT/deploy/systemd/poskasir-v2-backend.service"
BACKUP_SVC_SRC="$APP_ROOT/deploy/systemd/poskasir-v2-backup.service"
BACKUP_TMR_SRC="$APP_ROOT/deploy/systemd/poskasir-v2-backup.timer"

if command -v systemctl >/dev/null 2>&1 && [ -f "$SERVICE_SRC" ]; then
  sed -e "s|/www/wwwroot/poskasir_v2|${APP_ROOT}|g" \
      -e "s|^User=www$|User=${RUN_USER}|g" \
      -e "s|^Group=www$|Group=${RUN_USER}|g" \
      "$SERVICE_SRC" | sudo tee /etc/systemd/system/poskasir-v2-backend.service >/dev/null
  sed -e "s|/www/wwwroot/poskasir_v2|${APP_ROOT}|g" \
      -e "s|^User=www$|User=${RUN_USER}|g" \
      -e "s|^Group=www$|Group=${RUN_USER}|g" \
      "$BACKUP_SVC_SRC" | sudo tee /etc/systemd/system/poskasir-v2-backup.service >/dev/null
  sudo cp "$BACKUP_TMR_SRC" /etc/systemd/system/poskasir-v2-backup.timer
  sudo systemctl daemon-reload
  sudo systemctl enable poskasir-v2-backend.service
  sudo systemctl restart poskasir-v2-backend.service
  sudo systemctl enable --now poskasir-v2-backup.timer
fi

echo ""
echo "[7/7] Membuat file konfigurasi Nginx siap pakai untuk aaPanel..."
GENERATED_NGINX="$APP_ROOT/deploy/nginx/generated-${DOMAIN}.conf"
sed -e "s|pos.domainanda.com|${DOMAIN}|g" \
    -e "s|/www/wwwroot/poskasir_v2|${APP_ROOT}|g" \
    "$APP_ROOT/deploy/nginx/poskasir-v2.conf" > "$GENERATED_NGINX"

STATUS_JSON=""
for i in $(seq 1 20); do
  STATUS_JSON="$(curl -fsS --max-time 2 http://127.0.0.1:8000/api/system/status 2>/dev/null || true)"
  [ -n "$STATUS_JSON" ] && break
  sleep 1
done

echo ""
echo "=================================================================="
echo "  INSTALASI SERVER AAPANEL SELESAI!"
echo "=================================================================="
echo "Service User   : ${RUN_USER}"
echo "Backend Health : ${STATUS_JSON:-'(gagal terhubung ke 127.0.0.1:8000)'}"
if [ -z "$STATUS_JSON" ] && command -v journalctl >/dev/null 2>&1; then
  echo "--- Log Terakhir poskasir-v2-backend.service ---"
  sudo journalctl -u poskasir-v2-backend.service -n 25 --no-pager || true
fi
echo "Nginx Config   : $GENERATED_NGINX"
echo ""
echo "Langkah terakhir di Panel aaPanel:"
echo "1. Buka aaPanel -> Website -> PHP Project -> Add Site:"
echo "   - Domain       : ${DOMAIN}"
echo "   - Document Root: ${APP_ROOT}/pos-app/dist"
echo "   - PHP Version  : Pure Static"
echo "2. Klik Site Settings -> Config, lalu tempel isi blok server dari:"
echo "   $GENERATED_NGINX"
echo "   (Pastikan location = /api/qris/stream mempertahankan proxy_buffering off;)"
echo "3. Aktifkan SSL (Let's Encrypt) di tab SSL aaPanel atau arahkan via Cloudflare."
echo "4. Di setiap PC Windows Kasir, jalankan Setup-POSKasir-V2.exe dan isi URL:"
echo "   https://${DOMAIN}"
echo "=================================================================="
