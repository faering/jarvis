# Board status

One owner keeps the `status:*` labels and the [Project board](https://github.com/users/faering/projects/3)'s
Status in step: [`board-status.yml`](../.github/workflows/board-status.yml) running
[`scripts/board/board_status.py`](../scripts/board/board_status.py) (#174). The board's
built-in status workflows are off, so nothing else moves cards.

## Rules
| When | Label | Board Status |
|------|-------|--------------|
| Issue closed (by a PR merge or by hand) | `status:done` | Done, Target date = close date |
| Issue reopened | `status:backlog` | Todo |
| `status:*` label set by hand | the new one replaces any other | follows the label |
| PR opened with `Closes #n` | `status:review` (draft PR: `status:in-progress`) | In Review, or In Progress without that column |
| PR closed unmerged | `status:review` issues back to `status:in-progress` | In Progress |
| PR closed | - | the PR's own card, if on the board: Done |

Open issues follow their label (`backlog`/`ready` → Todo, `in-progress` → In Progress,
`review` → In Review). **Done means closed:** `status:done` on an open issue is reset to
`status:backlog`; close the issue instead. A PR never moves an issue backwards.

Safety net: a daily run (and Actions → board-status → Run workflow) reconciles every board
item, and `start-issue` runs the same locally:
```bash
python3 scripts/board/board_status.py reconcile --dry-run   # drop --dry-run to apply
```
Locally it uses `GH_TOKEN` for labels and `GITHUB_PAT` for the board.

## Setup (once)
1. **Create the token:** https://github.com/settings/tokens/new (Settings → Developer
   settings → Personal access tokens → Tokens (classic) → Generate new token (classic)).
   Note `jarvis board-status`, expiration 90 days, scope **`project`** only. Generate and copy.
   (A classic token, because the board is user-owned.)
2. **Add it as a repo secret** named `PROJECT_TOKEN`:
   `gh secret set PROJECT_TOKEN --repo faering/jarvis` (paste when prompted), or
   repo Settings → Secrets and variables → Actions → New repository secret.
3. **Check it:** Actions → board-status → Run workflow. The log lists what it fixed, or
   "board and labels in step".
4. **Turn off the built-in workflows** once step 3 is green: open the board → `...` (top
   right) → Workflows. Turn off **Item closed**, **Item reopened** and **Pull request
   linked to issue**; keep the **Auto-add** workflows on.
5. **Optional In Review column:** board → Status column header → Edit field (or the
   project's Settings → Status) → add option **In Review** between In Progress and Done.
   The script picks it up on the next run; without it, `status:review` shows as In Progress.

Without `PROJECT_TOKEN` the event runs still fix labels and warn that the board was
skipped; the daily reconcile fails until the secret exists. Rotate the token before it
expires (same steps 1-2).
