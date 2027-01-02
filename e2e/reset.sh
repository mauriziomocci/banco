#!/bin/sh
# A clean Banco on port 8799, with its own home, next to the real one.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
work=/tmp/banco-e2e
plugins=$HOME/.docker/cli-plugins
export HOME=/tmp/banco-e2e-home BANCO_HOME=/tmp/bh BANCO_PORT=8799 BANCO_USER=dev BANCO_PASSWORD=correct-horse-9
# menus.py and focus.py make a second account, which is closed otherwise.
export BANCO_SIGNUP=1
export FAKE_KUBECTL_LOG=/tmp/kubectl.log PATH="$here/bin:$PATH"
mkdir -p "$HOME/.docker"
# On a Mac, "docker compose" is a plugin of the home: only this comes from the real one, no login.
[ ! -d "$plugins" ] || ln -sfn "$plugins" "$HOME/.docker/cli-plugins"
[ -d /tmp/bh ] && "$here/../banco" stop || true
rm -rf /tmp/bh "$work"
mkdir -p "$work"
cp -R "$here/ticketing-api" "$work/"
cd "$work/ticketing-api"
git init -q -b main && git config user.email dev@example.com && git config user.name Dev
git add -A && git commit -qm "chore: start"
# The python3 of the machine may be too old for Django: use the one of Banco, and keep the result.
venv=${E2E_VENV:-/tmp/banco-e2e-venv}
# A Mac empties /tmp of what nobody read for three days, file by file: ruff alone says nothing of the rest.
if ! "$venv/bin/python" -c "import django, pytest, pytest_django" 2>/dev/null || [ ! -x "$venv/bin/ruff" ]; then
  # Never empty a folder that somebody else chose.
  [ -z "${E2E_VENV:-}" ] || { echo "E2E_VENV is not complete: install django, pytest, pytest-django and ruff there" >&2; exit 1; }
  "$here/../.venv/bin/python" -m venv --clear "$venv"
  "$venv/bin/python" -m pip -q install "django>=5" pytest pytest-django ruff
fi
ln -s "$venv" .venv
cd "$here/.."
nohup ./banco >/tmp/banco-e2e.log 2>&1 &
for _ in $(seq 60); do curl -fs -o /dev/null http://localhost:8799/ && exit 0; sleep 1; done
cat /tmp/banco-e2e.log; exit 1
