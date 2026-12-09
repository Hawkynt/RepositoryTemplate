#!/usr/bin/env bash
# version.pl reads and stamps pyproject.toml: only the [project] table's version, idempotently, and a
# project whose version is dynamic is left alone.
set -euo pipefail

script="$(cd "$(dirname "$0")" && pwd)/version.pl"
work="$(mktemp -d "${RUNNER_TEMP:-${HOME}}/version-python.XXXXXX")"
trap 'rm -rf "$work"' EXIT

fail() { echo "FAIL: $*" >&2; exit 1; }

cd "$work"
git init -q
git config user.name test
git config user.email test@example.invalid

mkdir -p static dynamic
cat > static/pyproject.toml <<'EOF'
[build-system]
requires = ["setuptools>=64"]

[tool.decoy]
version = "9.9.9"

[project]
name = "static"
version = '1.2.3'
dependencies = ["requests>=2"]

[project.optional-dependencies]
test = ["pytest"]

[tool.other]
version = "8.8.8"
EOF
cat > dynamic/pyproject.toml <<'EOF'
[project]
name = "dynamic"
dynamic = ["version"]
EOF
git add -A && git commit -qm one
echo x > static/extra && git add -A && git commit -qm two

listed="$(perl "$script" --list)"
echo "$listed"
grep -q "static/pyproject.toml	1.2.3.2$" <<<"$listed" || fail "static project not listed as 1.2.3.2"
grep -q "dynamic/pyproject.toml" <<<"$listed" && fail "dynamic project must not be listed"

perl "$script" --stamp
grep -q "^version = '1.2.3.2'$" static/pyproject.toml || fail "[project] version not stamped"
grep -q '^version = "9.9.9"$' static/pyproject.toml || fail "[tool.decoy] version was touched"
grep -q '^version = "8.8.8"$' static/pyproject.toml || fail "[tool.other] version was touched"

before="$(cat static/pyproject.toml)"
perl "$script" --stamp
[ "$before" = "$(cat static/pyproject.toml)" ] || fail "stamping is not idempotent"

echo "version.pl python: ok"
