#!/bin/sh
# Обновление на сервере: ./deploy/deploy.sh [ssh-host]
set -e
HOST=${1:-kidwatch-test}
cd "$(dirname "$0")/.."
rsync -az --delete --exclude .venv --exclude __pycache__ --exclude .pytest_cache --exclude .env --exclude certs --exclude .playwright-mcp --exclude .git --exclude .DS_Store ./ "$HOST":/opt/est-mesto/
ssh "$HOST" 'set -e; cd /opt/est-mesto
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install -q --disable-pip-version-check -r requirements.txt
chown -R mesto:mesto /opt/est-mesto
for u in mesto mesto-ws; do cmp -s deploy/$u.service /etc/systemd/system/$u.service || { cp deploy/$u.service /etc/systemd/system/$u.service; systemctl daemon-reload; }; done
systemctl enable -q mesto mesto-ws
systemctl restart mesto; sleep 3; systemctl restart mesto-ws; sleep 2; systemctl is-active mesto mesto-ws; curl -fsS 127.0.0.1:3200/health; curl -fsS 127.0.0.1:3201/health'
