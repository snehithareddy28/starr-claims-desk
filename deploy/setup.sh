#!/bin/bash
# Set up a fresh Ubuntu 24.04 server, or update one. Safe to run again.
#   sudo bash setup.sh <github repo url> <public hostname>
set -euo pipefail
REPO=$1 HOST=$2 APP=/opt/starr

if [ ! -f /swapfile ]; then  # spare memory, in case OCR needs more than the server has
  fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
  echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi
apt-get update -q
apt-get install -yq git python3-venv libgl1 libglib2.0-0 caddy
id starr &>/dev/null || useradd --system --home $APP starr  # the app never runs as root

[ -d $APP/.git ] || git clone "$REPO" $APP
git -C $APP pull --ff-only
[ -d $APP/.venv ] || python3 -m venv $APP/.venv
$APP/.venv/bin/pip install -q -r $APP/requirements.txt
mkdir -p /var/lib/starr && chown starr /var/lib/starr  # data lives outside the code

if [ ! -f /etc/starr.env ]; then
  sed -e "s|^SESSION_SECRET=.*|SESSION_SECRET=$(openssl rand -hex 32)|" -e "s|^PUBLIC_URL=.*|PUBLIC_URL=https://$HOST|" \
      -e "s|^DATA_DIR=.*|DATA_DIR=/var/lib/starr|" $APP/.env.example > /etc/starr.env
  chmod 600 /etc/starr.env
fi

cat > /etc/systemd/system/starr.service <<UNIT
[Unit]
Description=Starr Claims Copilot
After=network-online.target
[Service]
User=starr
WorkingDirectory=$APP
EnvironmentFile=/etc/starr.env
ExecStart=$APP/.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 9000 --proxy-headers
Restart=always
RestartSec=3
[Install]
WantedBy=multi-user.target
UNIT
printf '%s {\n  request_body {\n    max_size 200MB\n  }\n  reverse_proxy 127.0.0.1:9000\n}\n' "$HOST" > /etc/caddy/Caddyfile
systemctl daemon-reload
systemctl enable -q starr caddy
systemctl restart starr caddy
sleep 6 && curl -fsS http://127.0.0.1:9000/health
