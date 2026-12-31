#!/bin/sh
# Runs walkthroughs one after the other, each on a clean Banco and a clean database: e2e/run.sh menus method
# PLAYWRIGHT_PYTHON is a Python with playwright. Pictures go to E2E_OUT, or to /tmp/banco-e2e-out.
set -u
here=$(cd "$(dirname "$0")" && pwd)
python=${PLAYWRIGHT_PYTHON:-python3}
out=${E2E_OUT:-/tmp/banco-e2e-out}
mkdir -p "$out"
"$python" "$here/scripted_claude.py" >"$out/scripted_claude.log" 2>&1 & first=$!
"$python" "$here/scripted_plan.py" >"$out/scripted_plan.log" 2>&1 & second=$!
trap 'kill $first $second 2>/dev/null; docker rm -f banco-e2e-db >/dev/null 2>&1' EXIT
case " $* " in *" ide "*) docker build -q -t banco-e2e-sample "$here/ticketing-api" >/dev/null || exit 1 ;; esac
# Each script that writes in the database has its own: what one changed, the next one would read.
database() {
  docker rm -f banco-e2e-db >/dev/null 2>&1
  docker run -d --name banco-e2e-db -p 127.0.0.1:5544:5432 -e POSTGRES_USER=banco -e POSTGRES_PASSWORD=secret -e POSTGRES_DB=postgres \
    -v "$here/schema.sql:/docker-entrypoint-initdb.d/schema.sql:ro" postgres:16-alpine >/dev/null || return 1
  for _ in $(seq 60); do docker exec banco-e2e-db pg_isready -q -h 127.0.0.1 && return; sleep .5; done
  echo "FAIL the database does not start"; return 1
}
failed=0
for name in "$@"; do
  echo "== $name"
  case $name in tools2 | pictures) database || exit 1 ;; esac
  "$here/reset.sh" || exit 1
  (cd "$out" && "$python" "$here/$name.py" 2>&1) | tee "$out/$name.log"
  # Some scripts catch their failure to take a picture: they say it in words.
  if grep -qE '^FAIL|Traceback|timeout|PAGE ' "$out/$name.log"; then failed=1; fi
done
exit $failed
