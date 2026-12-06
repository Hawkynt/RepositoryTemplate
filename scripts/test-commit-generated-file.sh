#!/usr/bin/env bash
# Self-test of commit-generated-file.sh against a fake `gh`: where it commits, and which gate workflow
# it dispatches afterwards so the new head can board the merge train.
set -euo pipefail
script="$(cd "$(dirname "$0")" && pwd)/commit-generated-file.sh"
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
mkdir -p "$work/bin" "$work/repo"
cat > "$work/bin/gh" <<'FAKE'
#!/usr/bin/env bash
echo "gh $*" >> "$CALLS"
case "$*" in
  *"--jq .default_branch"*) echo main;;
  *"actions/workflows/smoke.yml"*) [ -n "$HAS_SMOKE" ] || exit 1;;
  *"contents/f.txt?ref"*) exit 1;;
  "api -X PUT"*) cat >/dev/null; echo "committed 12345678, verified=true";;
esac
FAKE
chmod +x "$work/bin/gh"
cd "$work/repo" && git init -q && git -c commit.gpgsign=false -c user.name=t -c user.email=t@t commit -q --allow-empty -m init
failures=0
check() { # name branch has-smoke dispatch-input expected-dispatch-line
  echo new > f.txt
  : > "$work/calls"
  env PATH="$work/bin:$PATH" CALLS="$work/calls" GH_TOKEN=x GITHUB_REPOSITORY=o/r GITHUB_REF_NAME="$2" \
      GITHUB_HEAD_REF= FILE=f.txt MESSAGE='+ gen' HAS_SMOKE="$3" DISPATCH="$4" bash "$script" > /dev/null
  actual=$(grep -o 'workflow run .*' "$work/calls" || true)
  if [ "$actual" = "$5" ]; then echo "ok   $1"; else echo "FAIL $1: expected '$5', got '$actual'"; failures=$((failures + 1)); fi
}
check 'a commit dispatches smoke.yml on the branch'        topic       1 smoke.yml 'workflow run smoke.yml --repo o/r --ref topic'
check 'without smoke.yml it dispatches ci.yml'             topic       '' smoke.yml 'workflow run ci.yml --repo o/r --ref topic'
check 'an empty dispatch input dispatches nothing'         topic       1 ''        ''
check 'merge-train is left alone, nothing is dispatched'   merge-train 1 smoke.yml ''
exit "$failures"
