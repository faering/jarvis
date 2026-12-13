# 0022. Guardrails for a self-improving Jarvis: local hooks for feedback, the server for the gate
Status: Proposed (proposed by the agent on #316; the user decides). Date: 2026-12-13.

## Context
Jarvis will one day pull its own code, change it and push, with no human until the PR
(self-deploy, #38). A careful human doesn't skip hooks, weaken CI or touch deploy keys; an
autonomous agent must not be able to either. Today's guardrails were built for a human (plus
supervised Claude Code sessions) using the user's own GitHub identity.

**Inventory (2026-12-13).** "Skip locally" means the committer can avoid it on their machine
(`git commit --no-verify`, `SKIP=<id>`, not installing the hooks, or editing
`.pre-commit-config.yaml`).

| Stage | What runs today | Protects | Skip locally? | Re-checked server side? |
|-------|-----------------|----------|---------------|--------------------------|
| pre-commit | whitespace, EOF, YAML/JSON, merge markers, files > 1 MB, Betterleaks (staged), ruff, prettier, eslint + tsc, cargo fmt + clippy, `no-middle-dot` (also em/en dash), `pinned-actions/hooks/images/pip` | hygiene, secrets, style, pinned supply chain | yes | yes, CI `lint` (`--all-files`) and the component jobs |
| commit-msg | commitizen (Conventional Commits), `no-ai-attribution` | release routing, no attribution | yes | yes, CI `commits` (`cz check` over the PR range, attribution in commits, PR title and body) |
| pre-push | Betterleaks over the pushed range, pytest, vitest, script and skill unit tests | secrets that left the index, correctness | yes | yes, CI `secrets` (base commit's `.betterleaks.toml`), `lint` (pre-push stage), `agent`, `app` |
| CI (`ci.yml`) | `detect`, `lint`, `commits`, `secrets`, `agent`, `app`, `integration`, `jarvis-release`, aggregated by `ci-ok` | everything above, on GitHub's runners | no, but **a PR can edit `ci.yml` or `.pre-commit-config.yaml`** and its own `pull_request` run uses the edited files | - |
| Ruleset `main protection` | PR required, rebase only, linear history, no force push or delete, threads resolved, required check `ci-ok` from GitHub Actions only, no bypass actors, 0 approvals | `main` | no | is the server side |
| Ruleset `pr-branches-linear-history` | linear history on every other branch | rebase-only merges | no | is the server side |
| Merge | the user, by hand (agents never merge) | the final judgement | - | - |
| Deploy | `pi` environment: `faering` as required reviewer, branch policy | the Pi | - | - |
| Agent harness | `.claude/settings.json` denies merge, branch update, file push via MCP, `gh pr merge`, repo delete; attribution off | supervised Claude Code sessions | the agent's own config | no |

**The gaps that matter for an unsupervised agent:**
1. Every local hook is skippable, and the agent controls its own environment. Hooks are
   fast feedback, never the gate.
2. A `pull_request` run executes the PR's own `ci.yml`, `.pre-commit-config.yaml` and the
   scripts they call (`scripts/secret-scan.sh`, `ci/requirements.txt`). A PR that adds a
   job named `ci-ok` that exits 0, or drops a hook, still produces a green `ci-ok` from
   GitHub Actions, the pinned source. Only `.betterleaks.toml` is already read from the base.
3. With 0 required approvals, any identity with write access that can call the merge API
   can merge a green PR. Today that's only the user's own token, used by supervised agents
   that are told never to merge; an autonomous Jarvis would need a real barrier.
4. Jarvis would commit as the user (the same PAT or `gh` token), so its commits, approvals
   and pushes are indistinguishable from the user's, and the user can't review "his own" PR.

**Platform limits (user-owned public repo, verified):** push rulesets ("Restrict file
paths", file size) are for private and internal repos only; "Require workflows to pass" is
org/Enterprise only; the path-based "required reviewers" rule needs teams, so it is not on
user-owned repos; a PR author can't approve their own PR. What does work: CODEOWNERS (read
from the base branch) with "require review from Code Owners", ruleset bypass "for pull
requests only", the required-check source pin, and the GitHub App `workflows` permission,
which the git server enforces on every push touching `.github/workflows/`.

## Decision
**The server is the gate; local hooks are fast feedback.** Everything a hook enforces is
re-checked on GitHub, on files the PR can't rewrite without the user's review, and only the
user can merge.

**Identity.** Jarvis commits, pushes and opens PRs as its own GitHub App (working name
`jarvis-dev`, installed on `faering/jarvis` only), never with the user's PAT:
- Permissions: Contents write, Pull requests write, Issues write, Metadata read. **No**
  Workflows, Administration, Actions write, Secrets, Environments or Deployments.
- Short-lived installation tokens (1 h); the App key lives on the Pi, readable only by the
  agent service user, like the deploy key in ADR 0009.
- Commits show as `jarvis-dev[bot]`; made through the API they are Verified by GitHub.
- On no ruleset's bypass list, and not a code owner.

**Protected paths: never changed without the user.** `.github/` (workflows, CODEOWNERS,
dependabot), `.pre-commit-config.yaml`, `.betterleaks.toml`, `.betterleaksignore`,
`deploy/`, `scripts/pi/`, `.claude/settings.json`, plus what CI and hooks execute:
`ci/`, `scripts/secret-scan.sh`, `scripts/test_pinned_hooks.py`. Jarvis may change
everything else (`agent/`, `frontend/`, `packages/`, `docs/`, other `scripts/`) through PRs.
Enforced by:
- `.github/CODEOWNERS` assigning these paths to `@faering`, with "require review from Code
  Owners" on, so a PR touching them can't merge without the user's approval.
- The App lacking the Workflows permission: GitHub refuses the push outright, before CI.

**Per stage.**

| Stage | Keep | Add |
|-------|------|-----|
| pre-commit | all of today's hooks | `no-commit-to-branch` (main) |
| commit-msg | commitizen, `no-ai-attribution` | an issue reference (`Refs #n` or a closing keyword) in the body |
| pre-push | Betterleaks range, tests | nothing new; size stays with `check-added-large-files` (1 MB) |
| CI | every job, aggregated by `ci-ok` | the issue-reference check in `commits` |
| Rulesets | `main protection` as is | a new ruleset `review required` on `main`: 1 approval, code owner review, approval of the most recent push, stale reviews dismissed; bypass: the Repository admin role, **for pull requests only** |
| Merge | the user merges, always | Jarvis's PRs need the user's approval first |

The separate `review required` ruleset is what makes this work for a solo owner: the user
can't approve his own PRs, so he merges those through the pull-request-only bypass (visible
in the PR), while Jarvis's PRs need his approval, and `ci-ok` still applies to everyone
(it stays in `main protection`, which has no bypass). "Approval of the most recent push"
stops Jarvis pushing after the user approved.

**Agent harness (feedback, not the gate).** Jarvis's own Claude Code settings deny
`--no-verify`, `SKIP=`, `git config` and edits to the protected paths (deny rules plus a
PreToolUse hook), so it fails fast and says why instead of finding out at review.

## Alternatives
- **Trust local hooks** (plus agent instructions): rejected, any of `--no-verify`, `SKIP`, an
  uninstalled hook or an edited config skips them, and the agent owns its machine.
- **Push rulesets restricting file paths**: the cleanest block, rejected only because they
  need a private repo on a paid plan. Revisit if the repo goes private or into an org.
- **Required workflows from a pinned ref** (ruleset "Require workflows to pass"): would stop
  a PR rewriting its own CI, but org/Enterprise only.
- **A `pull_request_target` guard job** (runs the base branch's workflow, lists changed
  paths via the API, fails on protected paths from the bot): works on this plan; not now,
  because CODEOWNERS plus the missing Workflows permission cover it with no code to
  maintain, and `pull_request_target` is a well-known foot-gun if it ever checks out PR code.
  Keep it as the fallback if CODEOWNERS proves too coarse.
- **Run the hooks from the base commit's config in CI** (like `.betterleaks.toml` today):
  closes gap 2 for hooks even without review; rejected as the main control since
  `ci.yml` itself is still the PR's, but cheap to add later for defense in depth.
- **Jarvis uses the user's PAT or `gh` token**: rejected, it inherits admin, merge and
  workflow rights, and the user can't approve its PRs.
- **A machine user account**: rejected, it needs a second account and a long-lived token;
  an App is scoped, short-lived and is how GitHub intends bots to act.
- **Required signed commits**: rejected, the rebase-only merge produces new commits GitHub
  doesn't sign, so it blocks merges; App commits made via the API are Verified anyway, and
  identity is enforced by the token, not the signature.
- **Required approvals for everyone, no bypass**: rejected, the user could then never merge
  his own PRs.
- **CODEOWNERS on the whole repo**: rejected for now, it's the same as "review every PR",
  which the `review required` ruleset already does for Jarvis; paths keep the intent visible.

## Consequences
- Jarvis can propose any change, but can't weaken its own checks, touch deploy or merge
  anything without the user's approval; the user's own flow stays as today plus a visible
  bypass click.
- Supervised agents that push with the user's token keep working unchanged until Jarvis
  gets its App.
- Follow-up issues (to file, not filed by this ADR):
  1. Create the `jarvis-dev` GitHub App with least-privilege permissions, installed on
     faering/jarvis only
  2. Add `.github/CODEOWNERS` for the protected paths, owned by @faering
  3. Ruleset `review required`: 1 approval, code owner review, last-push approval, admin
     bypass for pull requests only
  4. Require an issue reference in every commit (commit-msg hook and CI `commits`)
  5. Add `no-commit-to-branch` for main to the pre-commit stage
  6. Jarvis's Claude Code settings: deny `--no-verify`, `SKIP=`, `git config` and edits to
     the protected paths (deny rules and a PreToolUse hook)
  7. Document the guardrails (stage table and protected paths) in `docs/development.md`
  8. Optional: CI runs the hook stages from the base commit's `.pre-commit-config.yaml`

## Revisit when
The repo goes private or into an org (push rulesets, required workflows), Jarvis gets a
second human reviewer, or CODEOWNERS on paths proves too coarse.

## Sources
- [Available rules for rulesets](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/available-rules-for-rulesets) (required checks source, code owner review, last-push approval, required reviewers not on user-owned repos)
- [About rulesets](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/about-rulesets) and [push rules GA](https://github.blog/changelog/2024-09-10-push-rules-are-now-generally-available-and-updates-to-custom-properties/) (push rules: private and internal repos)
- [Requiring workflows with repository rules](https://github.com/orgs/community/discussions/69595) (org/Enterprise only)
- [Ruleset bypass modes and exemptions](https://blog.github.com/changelog/2025-09-10-github-ruleset-exemptions-and-repository-insights-updates/) and [REST rules API](https://docs.github.com/rest/repos/rules)
- [About code owners](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/about-code-owners) (base branch's file, protect `.github/CODEOWNERS`)
- [Approving a PR with required reviews](https://docs.github.com/en/pull-requests/collaborating-with-pull-requests/reviewing-changes-in-pull-requests/approving-a-pull-request-with-required-reviews) ("Pull request authors cannot approve their own pull requests")
- [About protected branches](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches) (status check source, signed commits)
- [Workflows permission for GitHub Apps](https://dev.to/kalemi/refusing-to-allow-a-github-app-to-create-or-update-workflow-files-m4g) (push refused without it)
- [Verified commits from a GitHub App](https://github.com/orgs/community/discussions/50055)
- [pre-commit: temporarily disabling hooks](https://pre-commit.com/#temporarily-disabling-hooks) (`SKIP`, `--no-verify`)
- [Branch protection alone won't stop an agent with bypass](https://medium.com/@theshaheermalik/branch-protection-alone-wont-stop-an-agent-with-bypass-be0630a5718e)
