#!/bin/sh
# A clean Banco on port 8799, with its own home, next to the real one.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
work=/tmp/banco-e2e
export HOME=/tmp/banco-e2e-home BANCO_HOME=/tmp/bh BANCO_PORT=8799 BANCO_USER=dev BANCO_PASSWORD=correct-horse-9
export FAKE_KUBECTL_LOG=/tmp/kubectl.log PATH="$here/bin:$PATH"
mkdir -p "$HOME"
[ -d /tmp/bh ] && "$here/../banco" stop || true
rm -rf /tmp/bh "$work"
mkdir -p "$work"
cp -R "$here/ticketing-api" "$work/"
cd "$work/ticketing-api"
git init -q -b main && git config user.email dev@example.com && git config user.name Dev
git add -A && git commit -qm "chore: start"
if [ -n "${E2E_VENV:-}" ]; then ln -s "$E2E_VENV" .venv; else python3 -m venv .venv && .venv/bin/pip -q install "django>=5" pytest pytest-django ruff; fi
cd "$here/.."
nohup ./banco >/tmp/banco-e2e.log 2>&1 &
for _ in $(seq 60); do curl -fs -o /dev/null http://localhost:8799/ && exit 0; sleep 1; done
cat /tmp/banco-e2e.log; exit 1
