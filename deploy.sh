#!/bin/sh
# On a fresh Ubuntu/Debian VPS: unzip this project, point your domain's DNS A record at the server, then run:
#   sh deploy/deploy.sh yourdomain.com
set -e
[ -n "$1" ] || { echo "usage: sh deploy/deploy.sh yourdomain.com"; exit 1; }
command -v docker >/dev/null || curl -fsSL https://get.docker.com | sh
[ -f .env ] || printf "DOMAIN=%s\nSECRET_KEY=%s\n" "$1" "$(head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n')" > .env
docker compose up -d --build
echo "Open https://$1, register (first account = admin), then Admin > API keys."
