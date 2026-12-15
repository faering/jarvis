#!/usr/bin/env bash
# The setup stamp (#179): which version of the setup files a Pi's last setup run installed.
# scripts/pi/setup.sh writes it to /usr/local/lib/jarvis/setup-version (root-owned, 644);
# deploy.yml reads it over SSH and compares it with the deployed tag. A deploy never runs the
# setup (ADR 0009): an older setup is a warning, or a failure once SETUP_LEVEL says so.
#
#   setup-stamp.sh stamp <repo>            print the stamp for the setup files in <repo>
#   setup-stamp.sh compare <stamp> <repo>  is the stamp older than <repo>'s setup files?
#
# compare exits 0 = up to date, 1 = files differ (warn), 3 = <repo> needs a newer setup
# (its SETUP_LEVEL is higher than the stamp's: fail), 2 = usage. It prints what differs.
set -euo pipefail

# Bump when releases from now on NEED the newer setup (a new mount, service or sudo rule
# the deploy relies on): a deploy then fails on a device set up before the bump.
SETUP_LEVEL=0

# Every repo file setup.sh installs or reads (test_setup_stamp.sh checks the list is complete).
FILES=(
  scripts/pi/setup.sh
  scripts/pi/setup-stamp.sh
  scripts/pi/jarvis-netwatch
  scripts/pi/jarvis-brain-sync
  scripts/pi/jarvis-shell.sh
  scripts/deploy/jarvis-deploy-agent
  scripts/deploy/jarvis-install-app
  scripts/lib/log.sh
  scripts/lib/verify.sh
  scripts/lib/refresh-trusted-root
  scripts/logs/jarvis-logs
  deploy/pi/docker-compose.yml
)

usage() {
  sed -n '7,8s/^# \{0,1\}//p' "$0" >&2
  exit 2
}

file_lines() { # file_lines <repo>: "file <sha256|-> <path>", "-" for a missing file
  local f
  for f in "${FILES[@]}"; do
    if [[ -f "$1/$f" ]]; then
      printf 'file %s %s\n' "$(sha256sum <"$1/$f" | cut -d' ' -f1)" "$f"
    else
      printf 'file - %s\n' "$f"
    fi
  done
}

commit_of() { # commit_of <repo>: HEAD, "-dirty" if the setup files have local edits
  (
    # Never the caller's repo: hooks export GIT_DIR (.claude/rules/git-in-tests.md).
    while read -r v; do unset "$v"; done < <(compgen -e | grep '^GIT_' || true)
    # Root (sudo) in the operator's checkout: trust it for this call only. No optional
    # locks, so a root `git status` never rewrites the operator's index.
    g=(git -c "safe.directory=$1" --no-optional-locks -C "$1")
    sha="$("${g[@]}" rev-parse HEAD 2>/dev/null)" || {
      echo unknown
      exit 0
    }
    [[ -z "$("${g[@]}" status --porcelain -- "${FILES[@]}" 2>/dev/null)" ]] || sha+=-dirty
    echo "$sha"
  )
}

stamp() {
  local lines
  lines="$(file_lines "$1")"
  echo "# managed by jarvis scripts/pi/setup.sh: the setup files its last run installed (#179)"
  echo "commit=$(commit_of "$1")"
  echo "level=$SETUP_LEVEL"
  echo "hash=$(sha256sum <<<"$lines" | cut -d' ' -f1)"
  echo "$lines"
}

compare() { # compare <stamp> <repo>
  local have="" want level="" changed
  if [[ -r "$1" ]]; then
    have="$(grep '^file ' "$1" || true)"
    level="$(sed -n 's/^level=\([0-9]\{1,9\}\)$/\1/p' "$1" | head -n1)"
  fi
  want="$(file_lines "$2")"
  level=$((10#${level:-0}))
  if [[ -z "$have" ]]; then
    echo "no setup stamp on the device: its setup predates #179, or never ran"
  else
    echo "device setup: commit $(sed -n 's/^commit=//p' "$1" | head -n1), level $level"
  fi
  # A path whose line is in only one of the two lists changed (or was added or removed).
  changed="$(sort <(echo "$have") <(echo "$want") | uniq -u | awk 'NF == 3 { print $3 }' | sort -u)"
  if ((SETUP_LEVEL > level)); then
    echo "needs setup level $SETUP_LEVEL, the device has $level"
  fi
  if [[ -n "$changed" ]]; then
    echo "setup files that differ:"
    sed 's/^/  /' <<<"$changed"
  fi
  ((SETUP_LEVEL > level)) && return 3
  [[ -z "$changed" ]] || return 1
  echo "setup is up to date"
}

case "${1:-}" in
  stamp) [[ $# -eq 2 ]] || usage && stamp "$2" ;;
  compare) [[ $# -eq 3 ]] || usage && compare "$2" "$3" ;;
  *) usage ;;
esac
