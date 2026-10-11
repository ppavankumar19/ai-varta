#!/usr/bin/env bash
# Install on Ubuntu 22.04/24.04. Run as root (or with sudo) from the project directory:
#   sudo bash deploy/install.sh
set -euo pipefail

APP_DIR=/opt/ai-news-agent
SRC_DIR="$(cd "$(dirname "$0")/.." && pwd)"

apt-get update -y
apt-get install -y python3 python3-venv python3-pip rsync

id -u ainews >/dev/null 2>&1 || useradd --system --home "$APP_DIR" --shell /usr/sbin/nologin ainews

mkdir -p "$APP_DIR"
rsync -a --delete --exclude '.venv' --exclude '.env' --exclude 'data/' --exclude 'logs/' \
      --exclude '__pycache__' --exclude '*.egg-info' "$SRC_DIR"/ "$APP_DIR"/
mkdir -p "$APP_DIR/data" "$APP_DIR/logs"

python3 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install --upgrade pip
"$APP_DIR/.venv/bin/pip" install -r "$APP_DIR/requirements.txt"
"$APP_DIR/.venv/bin/pip" install -e "$APP_DIR"

if [ ! -f "$APP_DIR/.env" ]; then
  cp "$APP_DIR/.env.example" "$APP_DIR/.env"
  echo ">> Created $APP_DIR/.env - edit it now (token, channel id, admin ids)."
fi
chown -R ainews:ainews "$APP_DIR"
chmod 600 "$APP_DIR/.env"

cp "$APP_DIR/deploy/ainews.service" /etc/systemd/system/ainews.service
systemctl daemon-reload
echo
echo "Next steps:"
echo "  1) sudo nano $APP_DIR/.env"
echo "  2) sudo -u ainews env AINEWS_HOME=$APP_DIR $APP_DIR/.venv/bin/ainews check-sources"
echo "  3) sudo systemctl enable --now ainews && journalctl -u ainews -f"
