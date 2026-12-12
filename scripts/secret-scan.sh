#!/usr/bin/env bash
# Scan commits for secrets with Betterleaks (docs/development.md "Secret scanning").
# The pre-push hook and the CI `secrets` job both run this, so a human's push and an
# autonomous agent's push get the same check.
#
# Range: PRE_COMMIT_FROM_REF..PRE_COMMIT_TO_REF (set by pre-commit on pre-push and by
# `pre-commit run --from-ref X --to-ref Y`). Without a range (first push of a new root,
# `pre-commit run --all-files`), it scans the full history of all refs.
#
# SECRET_SCAN_CONFIG / SECRET_SCAN_IGNORE_DIR override the config and the directory holding
# .betterleaksignore (CI points them at the PR base's copies). Inline
# "betterleaks:allow" / "gitleaks:allow" markers are never honored, anywhere: an allowlist
# entry goes in .betterleaks.toml, reviewed in its own PR.
set -euo pipefail

args=(
  git .
  --no-banner
  --redact
  --verbose
  --ignore-gitleaks-allow
  --config "${SECRET_SCAN_CONFIG:-.betterleaks.toml}"
  --gitleaks-ignore-path "${SECRET_SCAN_IGNORE_DIR:-.}"
)

from="${PRE_COMMIT_FROM_REF:-}"
to="${PRE_COMMIT_TO_REF:-}"
if [[ -n "$from" && -n "$to" ]]; then
  echo "secret-scan: commits $from..$to"
  # Custom --log-opts replace Betterleaks' defaults, so keep its history and diff filters.
  args+=(--log-opts "--full-history --diff-filter=tuxdb $from..$to")
else
  echo "secret-scan: no commit range, scanning the full history"
fi

exec betterleaks "${args[@]}"
