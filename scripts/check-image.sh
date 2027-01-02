#!/usr/bin/env bash
# Builds the image for the live server, starts it on an empty local database, and checks it.
# shellcheck disable=SC2317  # it can't see that `check` and `trap` run the functions below
set -euo pipefail
cd "$(dirname "$0")/.."

image=casedesk-api:check
name=casedesk-check-$$
db=casedesk_check_$$
failed=0

sql() { docker compose exec -T postgres psql -qU postgres -c "$1"; }
# Role and password. Locally both are the same word.
address() { echo "postgresql://$1:$2@postgres/$db"; }
cleanup() {
	docker rm -f "$name" "$name-bad" >/dev/null 2>&1 || true
	sql "DROP DATABASE IF EXISTS $db WITH (FORCE)" >/dev/null 2>&1 || true
}
trap cleanup EXIT
check() { # what, then a command that must succeed
	if "${@:2}" >/dev/null 2>&1; then echo "ok      $1"; else
		echo "FAILED  $1" >&2
		failed=1
	fi
}
fails() { ! "$@"; }
inside() { docker exec "$name" "$@"; }
ready() {
	for _ in $(seq 60); do
		inside python -c "import urllib.request as r; r.urlopen('http://127.0.0.1:9000/ready')" && return
		sleep 0.5
	done
	return 1
}

gave_up() {
	for _ in $(seq 40); do
		[[ "$(docker inspect --format '{{.State.Status}} {{.State.ExitCode}}' "$name-bad")" =~ ^exited\ [1-9] ]] && return
		sleep 0.5
	done
	return 1
}

docker build --quiet --tag "$image" api >/dev/null
sql "CREATE DATABASE $db OWNER migrator"

network=$(docker inspect --format '{{range $n, $_ := .NetworkSettings.Networks}}{{$n}}{{end}}' \
	"$(docker compose ps -q postgres)")
settings=(--network "$network" --env PORT=9000 --env RENDER_GIT_COMMIT=0123456789abcdef --env "DATABASE_URL=$(address api api)")

docker run --detach --name "$name" --memory 512m "${settings[@]}" \
	--env "MIGRATION_DATABASE_URL=$(address migrator migrator)" "$image" >/dev/null
check "starts on an empty database, on the port it is given" ready
says_version() {
	inside python -c "import urllib.request as r; assert r.urlopen('http://127.0.0.1:9000/awake').headers['X-Version'] == '0123456'"
}
check "says which version it is" says_version
check "doesn't run as root" test "$(inside id -u)" = 10001
check "can't change its own files" fails inside sh -c 'touch /app/new || touch /app/.venv/new'
# Process 1 is the API. Who can read this can see every setting it was given.
check "the API has its own database address" inside grep -q 'DATABASE_URL=postgresql://api:' /proc/1/environ
check "the API doesn't have the address for changing tables" fails inside grep -qi migrat /proc/1/environ
check "can read PDFs" inside python -c 'import pypdfium2'
check "holds no tests, notes, settings or tools for development" \
	test -z "$(inside sh -c 'ls -A /app; ls /app/.venv/bin' | grep -vxE '\.venv|migrations|pyproject\.toml|start\.sh' | grep -iE 'test|\.env|^\.|\.md$|ruff|mypy|^uv$')"
check "no password in its log" fails sh -c "docker logs $name 2>&1 | grep -qE 'api:api|migrator:'"
docker stop --time 15 "$name" >/dev/null
check "stops cleanly when told to" test "$(docker inspect --format '{{.State.ExitCode}}' "$name")" = 0

docker run --detach --name "$name-bad" "${settings[@]}" \
	--env "MIGRATION_DATABASE_URL=$(address migrator wrong)" "$image" >/dev/null
check "doesn't serve if the database can't be brought up to date" gave_up

echo "size: $(($(docker image inspect --format '{{.Size}}' "$image") / 1000000)) MB"
exit "$failed"
