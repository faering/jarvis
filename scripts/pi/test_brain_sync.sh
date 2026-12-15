#!/usr/bin/env bash
# Tests for scripts/pi/jarvis-brain-sync against local repos: no network, no key.
# Usage: scripts/pi/test_brain_sync.sh   (exits non-zero on any failure)
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# Never the caller's repo: hooks export GIT_DIR (.claude/rules/git-in-tests.md).
while read -r v; do unset "$v"; done < <(compgen -e | grep '^GIT_' || true)
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_SYSTEM=/dev/null
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

pass=0 fail=0
check() { # check <desc> <cmd...>
  local desc="$1"
  shift
  if "$@"; then
    pass=$((pass + 1)) && echo "  ok: $desc"
  else
    fail=$((fail + 1)) && echo "  FAIL: $desc" && sed 's/^/      | /' <<<"$out"
  fi
}
not() { ! "$@"; }

# new <name>: GitHub ($H, bare), the user's clone ($U) and a Pi ($P) as setup leaves it.
new() {
  local d="$tmp/$1"
  H="$d/github.git" U="$d/user" P="$d/pi"
  git init -q --bare -b main "$H"
  git init -q -b main "$U"
  git -C "$U" config user.name u && git -C "$U" config user.email u@example.invalid
  git -C "$U" config commit.gpgsign false
  git -C "$U" remote add origin "$H"
  mkdir -p "$U/inbox" "$U/projects" && echo about >"$U/inbox/README.md"
  echo one >"$U/projects/a.md"
  user "start"
  mkdir -p "$P/vault/inbox"
  git init -q -b main "$P/vault"
  git -C "$P/vault" remote add origin "$H"
}
user() { # user <message>: the user commits everything and pushes
  git -C "$U" pull -q --rebase origin main 2>/dev/null || true
  git -C "$U" add -A && git -C "$U" commit -q -m "$1" && git -C "$U" push -q origin main
}
edit() { # like user, but pulls before the edit: edit <file> <text> <message>
  git -C "$U" pull -q --rebase origin main
  echo "$2" >"$U/$1" && user "$3"
}
run() { rc=0 && out="$(JARVIS_BRAIN_TEST="$P" JARVIS_LOG_LIB='' "$here/jarvis-brain-sync" 2>&1)" || rc=$?; }
state() { grep -qx "state=$1" "$P/sync-status"; }
waiting() { grep -qx "waiting=$1" "$P/sync-status"; }
on_github() { grep -qx "$2" <<<"$(git -C "$H" show "main:$1" 2>/dev/null)"; }
commits() { [[ "$(git -C "$H" rev-list --count main)" == "$1" ]]; }

echo "first sync"
new first
echo early >"$P/vault/inbox/early.md" # saved before the key was added
run
check "succeeds" test "$rc" -eq 0
check "brings the notes" grep -qx one "$P/vault/projects/a.md"
check "sends a note saved before it" on_github inbox/early.md early
check "state ok, nothing waiting" eval 'state ok && waiting 0'
head="$(git -C "$H" rev-parse main)"
run
check "a second run changes nothing" test "$head" == "$(git -C "$H" rev-parse main)"
check "... and logs nothing" test -z "$out"
check "the author is the device" test "$(git -C "$H" log -1 --format=%an main)" == jarvis-pi

echo "both sides changed"
edit projects/a.md two "user edit"
echo n2 >"$P/vault/inbox/n2.md"
run
check "the Pi has the edit" grep -qx two "$P/vault/projects/a.md"
check "GitHub has the note" on_github inbox/n2.md n2
check "history stays linear" test -z "$(git -C "$H" rev-list --merges main)"
git -C "$U" pull -q --rebase origin main
mv "$U/inbox/n2.md" "$U/projects/n2.md" && user "sort the inbox"
run
check "a note the user moved leaves the inbox" eval '[[ ! -e "$P/vault/inbox/n2.md" && -e "$P/vault/projects/n2.md" ]]'
rm "$P/vault/inbox/early.md"
run
check "a note taken back is removed on GitHub" not on_github inbox/early.md early

echo "only the inbox"
echo x >"$P/vault/projects/new.md" && echo x >"$P/vault/inbox/run.sh"
before="$(git -C "$H" rev-parse main)"
run
check "other files are never sent" test "$before" == "$(git -C "$H" rev-parse main)"
new refused
run
echo bad >"$P/vault/projects/a.md"
git -C "$P/vault" -c user.name=x -c user.email=x@x.invalid commit -qam "not from here"
run
check "a commit outside the inbox is refused" eval 'state refused && [[ $rc -eq 1 ]]'
check "... and not pushed" on_github projects/a.md one

echo "offline"
new offline
run
mv "$H" "$H.gone"
echo n >"$P/vault/inbox/n.md"
run
check "isn't an error" eval '[[ $rc -eq 0 ]] && state offline'
check "the note is committed and waiting" waiting 1
run
check "is logged once" test -z "$out"
mv "$H.gone" "$H"
run
check "is sent when GitHub is back" eval 'state ok && on_github inbox/n.md n'

echo "conflict"
new conflict
echo mine >"$P/vault/inbox/n.md"
run
edit inbox/n.md theirs "user edits the note"
echo changed >"$P/vault/inbox/n.md"
run
check "is reported" eval 'state conflict && [[ $rc -eq 1 ]]'
check "loses nothing on the Pi" grep -qx changed "$P/vault/inbox/n.md"
check "leaves GitHub alone" on_github inbox/n.md theirs
check "leaves no rebase behind" test ! -d "$P/vault/.git/rebase-merge"

echo "main's history was rewritten"
new rewritten
edit projects/secret.md hunter2 "oops"
run
git -C "$U" reset -q --hard HEAD~1 && echo clean >"$U/projects/b.md"
git -C "$U" add -A && git -C "$U" commit -qm "clean" && git -C "$U" push -qf origin main
echo n >"$P/vault/inbox/n.md"
run
check "the removed note doesn't come back" eval 'not on_github projects/secret.md hunter2 && [[ ! -e "$P/vault/projects/secret.md" ]]'
check "the Pi's own note is sent" on_github inbox/n.md n
check "only that commit is added" commits 3

echo "a race, and a run cut off"
new race
run
echo n >"$P/vault/inbox/n.md"
# GitHub moves between the Pi's fetch and its push, once.
cat >"$P/vault/.git/hooks/pre-push" <<HOOK
#!/usr/bin/env bash
rm -- "\$0"
unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_PREFIX
echo two >"$U/projects/a.md"
git -C "$U" -c user.name=u -c user.email=u@example.invalid commit -qam race
git -C "$U" push -q origin main
HOOK
chmod +x "$P/vault/.git/hooks/pre-push"
run
check "both changes land" eval 'state ok && on_github projects/a.md two && on_github inbox/n.md n'
touch "$P/vault/.git/index.lock" && echo m >"$P/vault/inbox/m.md"
run
check "a stale lock is cleared" eval 'state ok && on_github inbox/m.md m'

echo "no access"
new denied
cat >"$tmp/ssh" <<'SSH'
#!/usr/bin/env bash
echo "git@github.com: Permission denied (publickey)." >&2
exit 255
SSH
chmod +x "$tmp/ssh"
mkdir -p "$tmp/bin" && mv "$tmp/ssh" "$tmp/bin/ssh"
git -C "$P/vault" remote set-url origin git@github.com:faering/jarvis-brain.git
PATH="$tmp/bin:$PATH" run
check "is reported as such" eval 'state no_access && [[ $rc -eq 1 ]]'

echo "$pass passed, $fail failed"
[[ $fail -eq 0 ]]
