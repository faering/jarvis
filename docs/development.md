# Develop

Everything runs in the devcontainer (Python, Node, Rust, Tauri, Docker via the host).
Open the repo in VS Code → **Reopen in Container**.

## The model stack (agent + local models)
```sh
docker compose up -d
```
Starts the agent plus Ollama (LLM, `qwen2.5:1.5b`) and speaches (Whisper STT, Piper TTS),
reachable on `jarvis-net` only. The first run pulls the images (~12 GB unpacked) and
~1.2 GB of models. CPU by default; for an NVIDIA GPU, uncomment the `deploy:` snippet in
`docker-compose.yml`. Which model fills each role: [models.md](models.md).
End-to-end check: `cd agent && uv run --frozen --extra test pytest -m models`.

## The app
```sh
corepack enable && pnpm install
pnpm --dir frontend dev          # in a browser: http://localhost:5173 (?demo=1 for the demo)
cd frontend && cargo tauri dev   # or the native window
```
Point the UI at another agent with `VITE_AGENT_WS_URL`; the URL must also be allowed by the
CSP in `tauri.conf.json` (see `frontend/.env.example`).

## Tests and checks
```sh
pnpm turbo run lint typecheck test build                 # frontend + packages
cd agent && uv run --frozen --extra test pytest -q        # agent
scripts/ci-local.sh                                       # CI locally (act)
IT_NETWORK=1 scripts/integration-test.sh                  # agent × app, in the devcontainer
```
pre-commit runs format and lint on commit, tests on push. How we work (commits, releases,
PRs): [AGENTS.md](../AGENTS.md).

**Pins:** actions, hook repos and images are pinned by commit SHA or digest, with the
version as a comment (`@<sha> # v1.2.3`, `rev: <sha> # frozen: v1.2.3`, `image:tag@sha256:...`);
the `pinned-*` hooks reject anything else. Dependabot bumps them weekly. To pin by hand:
`pre-commit autoupdate --freeze` for hooks, `gh api repos/<owner>/<repo>/commits/<tag> --jq .sha`
for an action, `docker buildx imagetools inspect <image:tag>` (the index `Digest:`) for an image.
CI's Python tools (pre-commit, commitizen) install from `ci/requirements.txt` with
`pip --require-hashes`; edit `ci/requirements.in` and regenerate it with the command in its
header. In workflows, `pinned-pip` rejects any other `pip install`, and any `pipx`, `uv tool`
or `npm -g` install.

## Secret scanning
The repo is public, so a secret must never leave the machine. [Betterleaks](https://github.com/betterleaks/betterleaks)
(pinned in `.pre-commit-config.yaml`, v1 stable line) checks every layer, the same way for a
human and an autonomous agent:

| Layer | Scans | Skippable? |
|-------|-------|------------|
| pre-commit hook `betterleaks` | staged changes | locally (`--no-verify`, `SKIP`) |
| pre-push hook `betterleaks-push` (`scripts/secret-scan.sh`) | the commits being pushed | locally |
| CI job `secrets` (in `ci-ok`, so it gates the merge) | every commit of the PR, or of the push to `main` | no |
| GitHub push protection | every push | no |

- **Config:** `.betterleaks.toml` (built-in rules plus a narrow allowlist). CI uses the
  **base** commit's copy, so an allowlist entry takes effect only once merged: put it in its
  own PR. Inline `betterleaks:allow` / `gitleaks:allow` markers are ignored everywhere.
- **Full history, by hand:** `pre-commit run betterleaks-push --hook-stage pre-push --all-files`.
- **Bumping:** Dependabot proposes new versions; take v2 only once it is final (it is a
  release candidate).

### When a secret is found
1. **Only staged or only committed locally (never pushed):** remove it from the files (load
   it from the environment or `.env`, which is git-ignored), then `git commit --amend` or
   `git rebase -i` to drop it from the local commits. It never left the machine: done.
2. **Pushed, even to a branch or for a second:** treat it as leaked (public repo, forks and
   caches). **Rotate first:** revoke it at the provider and issue a new one. Only then
   clean up.
3. **Then rewrite history** (optional once rotated; GitHub's
   [removing sensitive data](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/removing-sensitive-data-from-a-repository)):
   ```sh
   git clone --mirror https://github.com/faering/jarvis.git jarvis-clean && cd jarvis-clean
   printf '%s==>REMOVED\n' 'the-secret-value' > ../replace.txt   # never commit this file
   uvx git-filter-repo --sensitive-data-removal --replace-text ../replace.txt
   git push --force --mirror origin   # the main ruleset may need a temporary bypass
   ```
   Then everyone re-clones, and if `.git/filter-repo/changed-refs` lists `refs/pull/*`,
   ask GitHub Support to purge them (give the repo and the first changed commit, never the
   value).
