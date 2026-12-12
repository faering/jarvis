---
name: jarvis-release
description: Cut a named Jarvis release ("Jarvis N - <Codename>") by choosing which milestones ship - check they're ready, draft the manifest and notes, open the release PR for the user to merge, then verify what got published. Use when the user asks to release Jarvis N or cut a Jarvis release.
---

# jarvis-release

A Jarvis release names a tested agent+app pair and the milestones it ships (#162, #317).
Milestones are goals ("Ears"); the release number and codename live in
`releases/jarvis-N.toml`. It builds and deploys nothing. Only the user's merge of the
release PR publishes it. How it works:
[docs/deploy.md "Cut a Jarvis release"](../../../docs/deploy.md#cut-a-jarvis-release).

## Steps
1. **Readiness** (report; ask before changing anything):
   - which milestones ship: the user's call; propose the reached ones (all issues closed)
   - each chosen milestone's open issues: closed or moved to another milestone, the user's call
   - the codename: ask the user; one per major number
   - the component releases to pin: default the newest with `manifest.json`; say which, and
     whether they're what's deployed on the Pi
2. **Draft in a temporary worktree**, never the user's checkout:
   ```bash
   git worktree add -b release/jarvis-<N> <tmp> origin/main && cd <tmp>
   scripts/release/jarvis-release draft --milestone "<goal>" [--milestone "<goal>" ...] \
     --codename "<name>"
   scripts/release/jarvis-release check releases/jarvis-<N>.toml
   ```
   Show the user the notes (`releases/jarvis-<N>.md`) and the pinned versions.
3. **Open the PR** (`chore(repo): release Jarvis <N> - <Codename>`). The body gives the
   shipped milestones, the pinned versions, a link to the notes, and `Refs` for the
   milestones' issues. **No closing keywords anywhere**: CI refuses them in the notes.
   Remove the worktree.
4. **Hand over.** The user merges; never merge, and don't wait on CI
   ([[feedback-never-merge-prs]], [[feedback-dont-wait-for-ci]]).
5. **After the merge, when asked:** verify that
   - tag `jarvis-vN.M` exists
   - the GitHub release is titled "Jarvis N - <Codename>" with its notes and manifest, and is Latest
   - its milestones are closed
   - the README roadmap is current (`scripts/release/jarvis-release readme --check`)

## Notes
- `N.1`, `N.2`: a later tested pair for the same release keeps the codename and milestones:
  `draft --number N` picks the next free minor.
- A milestone ships in one Jarvis number only; `draft` and `check` refuse a second.
- Deploying a Jarvis release as one set is #163. Until then, each component deploys on its own.
