#!/usr/bin/env bash
# Everything that must pass before a commit: lint, types, then every test file in api/tests/DONE.
# A finished test file joins that list and stays on it, so it can't be broken or lost unnoticed.
set -euo pipefail
cd "$(dirname "$0")/.."

list=api/tests/DONE
tests=()
while read -r file || [[ -n "$file" ]]; do
	[[ -z "$file" || "$file" == \#* ]] && continue
	if [[ ! -f "api/$file" ]]; then
		echo "listed in $list but missing: $file" >&2
		exit 1
	fi
	tests+=("$file")
done <"$list"
if [[ ${#tests[@]} -eq 0 ]]; then
	echo "no tests listed in $list" >&2
	exit 1
fi

make lint typecheck
uv --directory api run --frozen pytest "${tests[@]}"

# A reminder, not a failure: a test is written before the code that makes it pass.
(cd api && find tests -name 'test_*.py') | sort | while read -r file; do
	grep -qxF "$file" "$list" || echo "not listed yet: $file"
done
