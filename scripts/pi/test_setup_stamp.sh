#!/usr/bin/env bash
# Tests for scripts/pi/setup-stamp.sh (#179): the stamp, the comparison and its outcomes,
# and that its file list covers every repo file setup.sh installs.
# Usage: scripts/pi/test_setup_stamp.sh   (exits non-zero on any failure)
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
src="$(cd "$here/../.." && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
# Git only in scratch repos: hooks export GIT_DIR/GIT_WORK_TREE (.claude/rules/git-in-tests.md).
while read -r v; do unset "$v"; done < <(compgen -e | grep '^GIT_' || true)

pass=0 fail=0
check() { # check <desc> <cmd...>
  local desc="$1"
  shift
  if "$@"; then
    pass=$((pass + 1))
    echo "  ok: $desc"
  else
    fail=$((fail + 1))
    echo "  FAIL: $desc"
    while IFS= read -r line; do printf '      | %s\n' "$line"; done <<<"${out:-}"
  fi
}
run() { # run <args...>; output in $out, exit code in $rc
  rc=0
  out="$(bash "$REPO/scripts/pi/setup-stamp.sh" "$@" 2>&1)" || rc=$?
}
files() { sed -n '/^FILES=(/,/^)/{/^  /s/^  //p}' "$1"; }

new_repo() { # new_repo <name>: a copy of the setup files in $REPO
  REPO="$tmp/$1"
  local f
  while read -r f; do
    [[ -f "$src/$f" ]] || continue
    mkdir -p "$REPO/$(dirname "$f")"
    cp "$src/$f" "$REPO/$f"
  done < <(files "$here/setup-stamp.sh")
}

echo "the file list covers everything setup.sh installs"
missing="$(grep -o '"\$repo/[^"]*"' "$here/setup.sh" | sed 's/^"\$repo\///; s/"$//' | sort -u |
  grep -vxF -f <(files "$here/setup-stamp.sh") || true)"
out="$missing"
check "every \$repo/... file in setup.sh is listed" test -z "$missing"
check "setup.sh itself is listed" grep -qx scripts/pi/setup.sh <(files "$here/setup-stamp.sh")

echo "stamp"
new_repo plain
run stamp "$REPO"
check "exit 0" test "$rc" -eq 0
check "not a git repo: commit unknown" grep -qx "commit=unknown" <<<"$out"
check "level line" grep -qx "level=0" <<<"$out"
check "hash line" grep -Eqx "hash=[0-9a-f]{64}" <<<"$out"
check "one line per listed file" test "$(grep -c '^file ' <<<"$out")" -eq "$(files "$REPO/scripts/pi/setup-stamp.sh" | wc -l)"
check "sha256 of setup.sh" grep -qx "file $(sha256sum <"$REPO/scripts/pi/setup.sh" | cut -d' ' -f1) scripts/pi/setup.sh" <<<"$out"
rm "$REPO/scripts/lib/verify.sh"
run stamp "$REPO"
check "a missing file is '-'" grep -qx "file - scripts/lib/verify.sh" <<<"$out"

echo "stamp in a git checkout: commit, then -dirty"
new_repo git
git init -q -b main "$REPO"
git -C "$REPO" config user.email t@example.com
git -C "$REPO" config user.name test
git -C "$REPO" config commit.gpgsign false
git -C "$REPO" add -A
git -C "$REPO" commit -qm init
sha="$(git -C "$REPO" rev-parse HEAD)"
run stamp "$REPO"
check "records HEAD" grep -qx "commit=$sha" <<<"$out"
touch "$REPO/unrelated"
run stamp "$REPO"
check "an unrelated file doesn't make it dirty" grep -qx "commit=$sha" <<<"$out"
echo "# edit" >>"$REPO/scripts/pi/jarvis-shell.sh"
run stamp "$REPO"
check "an edited setup file makes it dirty" grep -qx "commit=$sha-dirty" <<<"$out"

echo "compare"
new_repo cmp
bash "$REPO/scripts/pi/setup-stamp.sh" stamp "$REPO" >"$tmp/stamp"
run compare "$tmp/stamp" "$REPO"
check "same files: exit 0" test "$rc" -eq 0
check "says up to date" grep -q "setup is up to date" <<<"$out"

echo "# newer" >>"$REPO/deploy/pi/docker-compose.yml"
run compare "$tmp/stamp" "$REPO"
check "a changed file: exit 1 (warn)" test "$rc" -eq 1
check "names it" grep -qx "  deploy/pi/docker-compose.yml" <<<"$out"
check "names only it" test "$(grep -c '^  ' <<<"$out")" -eq 1

rm "$REPO/scripts/logs/jarvis-logs"
run compare "$tmp/stamp" "$REPO"
check "a removed file is named too" grep -qx "  scripts/logs/jarvis-logs" <<<"$out"

run compare "$tmp/none" "$REPO"
check "no stamp on the device: exit 1 (warn)" test "$rc" -eq 1
check "says there is no stamp" grep -q "no setup stamp on the device" <<<"$out"

echo "compare: the repo needs a newer setup level"
new_repo level
bash "$REPO/scripts/pi/setup-stamp.sh" stamp "$REPO" >"$tmp/stamp0"
sed -i 's/^SETUP_LEVEL=0$/SETUP_LEVEL=2/' "$REPO/scripts/pi/setup-stamp.sh"
run compare "$tmp/stamp0" "$REPO"
check "level 2 > device's 0: exit 3 (fail)" test "$rc" -eq 3
check "says which level" grep -q "needs setup level 2, the device has 0" <<<"$out"
check "still names the files" grep -qx "  scripts/pi/setup-stamp.sh" <<<"$out"
run compare "$tmp/none" "$REPO"
check "no stamp counts as level 0: exit 3" test "$rc" -eq 3
bash "$REPO/scripts/pi/setup-stamp.sh" stamp "$REPO" >"$tmp/stamp2"
sed -i 's/^SETUP_LEVEL=2$/SETUP_LEVEL=1/' "$REPO/scripts/pi/setup-stamp.sh"
run compare "$tmp/stamp2" "$REPO"
check "a device ahead of the repo's level only warns: exit 1" test "$rc" -eq 1

echo "usage"
run compare "$tmp/stamp"
check "wrong arguments: exit 2" test "$rc" -eq 2

echo
echo "passed: $pass, failed: $fail"
((fail == 0))
