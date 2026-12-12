#!/usr/bin/env bash
# Tests for scripts/secret-scan.sh, with a stub `betterleaks` that records its arguments
# (the real scanner is exercised by the hooks and the CI `secrets` job).
# Usage: scripts/test_secret_scan.sh   (exits non-zero on any failure)
set -euo pipefail

script="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/secret-scan.sh"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

# The stub never runs git, but keep hook context out anyway (.claude/rules/git-in-tests.md).
unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE
unset PRE_COMMIT_FROM_REF PRE_COMMIT_TO_REF SECRET_SCAN_CONFIG SECRET_SCAN_IGNORE_DIR

mkdir "$tmp/bin"
cat >"$tmp/bin/betterleaks" <<'EOF'
#!/usr/bin/env bash
printf '%s\n' "$@" >"$STUB_ARGS"
exit "${STUB_EXIT:-0}"
EOF
chmod +x "$tmp/bin/betterleaks"
export PATH="$tmp/bin:$PATH" STUB_ARGS="$tmp/args"

pass=0
fail=0
check() { # check <name> <command...>: passes when the command succeeds
  local name="$1"
  shift
  if "$@"; then
    pass=$((pass + 1))
    echo "ok   - $name"
  else
    fail=$((fail + 1))
    echo "FAIL - $name"
    sed 's/^/       /' "$STUB_ARGS" 2>/dev/null || true
  fi
}
has() { grep -qxF -- "$1" "$STUB_ARGS"; }
lacks() { ! grep -qF -- "$1" "$STUB_ARGS"; }
after() { grep -A1 -xF -- "$1" "$STUB_ARGS" | tail -1 | grep -qxF -- "$2"; }

# Pre-push / CI: a commit range.
PRE_COMMIT_FROM_REF=aaa PRE_COMMIT_TO_REF=bbb "$script" >/dev/null
check "range: git scan of the repo" after git .
check "range: log-opts limit the scan to from..to" \
  after --log-opts "--full-history --diff-filter=tuxdb aaa..bbb"
check "range: inline allow markers ignored" has --ignore-gitleaks-allow
check "range: secrets redacted" has --redact
check "range: repo config by default" after --config .betterleaks.toml
check "range: ignore file from the repo root by default" after --gitleaks-ignore-path .

# No range: full history, Betterleaks' default log options.
"$script" >/dev/null
check "no range: no log-opts (full history)" lacks --log-opts
PRE_COMMIT_FROM_REF=aaa "$script" >/dev/null
check "half a range counts as none: no log-opts" lacks --log-opts

# CI: the base branch's config and ignore file.
SECRET_SCAN_CONFIG=/base/cfg.toml SECRET_SCAN_IGNORE_DIR=/base "$script" >/dev/null
check "config override" after --config /base/cfg.toml
check "ignore dir override" after --gitleaks-ignore-path /base

# A finding fails the hook.
check "a finding fails" bash -c '! STUB_EXIT=1 "$0" >/dev/null' "$script"

echo "$pass passed, $fail failed"
((fail == 0))
