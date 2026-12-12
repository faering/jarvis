# Board status

The [Project board](https://github.com/users/faering/projects/3)'s **Status is the source of
truth**; the `status:*` labels mirror it. [`board-status.yml`](../.github/workflows/board-status.yml)
runs [`scripts/board/board_status.py`](../scripts/board/board_status.py) (#174). Move work by
moving the card; a label changed by hand is put back on the next run (and logged).

## Rules
| Board Status | Label |
|--------------|-------|
| Todo | `status:backlog` (an existing `status:ready` is kept) |
| In Progress | `status:in-progress`, or `status:review` while an open PR closes the issue |
| Done | `status:done` |
| (none) | left alone |

A closed issue is always `status:done`. If its card isn't Done yet (the built-in "Item
closed" workflow sometimes misses one), the run moves it to Done. Every closed issue gets
Target date = its close date (roadmap rule 3).

## When it runs
- **Every 30 minutes**, and on demand (Actions → board-status → Run workflow). Board
  changes can't trigger it: GitHub's `projects_v2_item` event exists only for org-owned
  projects and isn't an Actions trigger, so labels lag the board by up to 30 minutes.
- **Issue closed / reopened:** the label changes at once (`status:done` / `status:backlog`),
  no board access needed.
- **`start-issue`** runs the same sync locally (`GH_TOKEN` for labels, `GITHUB_PAT` for the board):
  ```bash
  python3 scripts/board/board_status.py reconcile --dry-run   # drop --dry-run to apply
  ```

The board's built-in workflows stay on: **Item closed**, **Item reopened**, **Auto-add**.

## Setup (once)
The board lives in the user's account, which the workflow's `GITHUB_TOKEN` can't read or
write, so the sync needs a personal token with the `project` scope.

1. **Create the token:** https://github.com/settings/tokens/new (Settings → Developer
   settings → Personal access tokens → Tokens (classic) → Generate new token (classic)).
   Note `jarvis board-status`, expiration 90 days, scope **`project`** only. Generate and copy.
2. **Add it as a repo secret** named `PROJECT_TOKEN`:
   `gh secret set PROJECT_TOKEN --repo faering/jarvis` (paste when prompted), or
   repo Settings → Secrets and variables → Actions → New repository secret.
3. **Check it:** Actions → board-status → Run workflow. The log lists what it fixed, or
   "labels match the board".

Without `PROJECT_TOKEN` the scheduled run fails with a pointer here; close/reopen labels
still work. Rotate the token before it expires (steps 1-2).
