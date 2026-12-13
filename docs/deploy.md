# Deployment

Dev in the devcontainer; CI gates; release-please cuts per-component releases; GitHub
Actions ships a compatibility-matched set to the Pi over SSH.

```mermaid
flowchart LR
  subgraph DEV["💻 Dev (devcontainer)"]
    DC["docker-outside-of-docker<br/>compose, jarvis-net"]
  end
  subgraph GH["🐙 GitHub"]
    direction TB
    CI["✅ Actions CI<br/>lint, test, build"]
    RP["🏷️ release-please<br/>agent-v* / app-v*"]
    REL["📦 Release + artifacts<br/>GHCR image, Tauri bundle"]
  end
  subgraph PI["🤖 Raspberry Pi 5 (on-device)"]
    STACK["compose stack + native Tauri app"]
  end

  DC -->|push / PR| CI
  CI --> RP --> REL
  REL -->|SSH deploy, matched set| STACK
  REL -.->|release detected| SELF["🔁 self-deploy<br/>(human in loop)"] -.-> STACK

  classDef dev fill:#DBEAFE,stroke:#2563EB,color:#1E3A8A;
  classDef gh fill:#EDE9FE,stroke:#7C3AED,color:#4C1D95;
  classDef pi fill:#DCFCE7,stroke:#16A34A,color:#14532D;
  classDef future fill:#F1F5F9,stroke:#94A3B8,color:#334155,stroke-dasharray:5 3;
  class DC dev
  class CI,RP,REL gh
  class STACK pi
  class SELF future
  style DEV fill:#F8FAFC,stroke:#2563EB,color:#1E3A8A
  style GH fill:#F8FAFC,stroke:#7C3AED,color:#4C1D95
  style PI fill:#F8FAFC,stroke:#16A34A,color:#14532D
```

- The hardware inference path (Hailo, IMX500, GPIO) is **Pi-only** - never in the devcontainer.
- **Deploy** = GitHub Actions → SSH to the Pi with a compatibility-matched agent+app set.
- **Stretch:** Jarvis detects a new release and self-deploys, with a human approving.

## Release artifacts and deploy
- **Artifacts** (`release-artifacts.yml`, on each published release): `agent-v*` pushes
  `ghcr.io/faering/jarvis-agent:<DOCKER_TAG>` (amd64 + arm64); `app-v*` attaches
  `Jarvis_<version>_{amd64,arm64}.deb`. Each release also gets a `manifest.json` (version,
  revision, protocol; the agent's image digest). Nothing builds unless the tagged commit's
  `ci-ok` passed. Every artifact gets a signed build-provenance attestation (Sigstore), with
  its bundle attached as `<artifact>.sigstore.json`. The Pi verifies it offline before
  installing (#121): the app's `.deb` against its bundle, the agent image by digest (the
  deploy stages its raw manifest and bundle; docker then pulls exactly that digest). No
  evidence or a failed check = no install, and the running version stays. A release built
  before #121 has none: rebuild it (Actions → release-artifacts → Run workflow → its tag). Check one by hand: `gh attestation verify <file> --repo faering/jarvis`.
- **Integration test** (`integration` job in `ci-ok`; `scripts/integration-test.sh`, add
  `IT_NETWORK=1` in the devcontainer): the app's real `AgentClient` against the agent
  container, plus each side against the other's latest release (agent: GHCR image, else
  built from its tag). It includes a voice turn (#291): `listen`, the agent's WAV fixture as
  its mic through the real VAD, mock STT and LLM, then `state: listening`, the `transcript`
  and the `reply` on the client (about 3 s); skipped for an agent or client from before it.
- **Deploy** (`deploy.yml`) runs after the artifacts, or by hand for one component + version.
  It rolls out only that component, and refuses a pair that fails
  [COMPATIBILITY.md](../COMPATIBILITY.md). The agent must turn healthy and report the
  expected version; the app's installed package version must match.
- **Models:** before replacing the agent, the deploy starts the Pi's `ollama` (LLM) and
  `speaches` (speech-to-text) services and pulls the models the new agent is assigned
  (`models pull --assigned`, [models](models.md)). If that fails, the deploy stops and the
  running agent is left as it was. A compose file with `ollama` but no `speaches` (from
  before #286) fails the deploy: re-run the Pi setup.
- **Rollback** is automatic on a failed rollout (previous image or `.deb`). To go back on
  purpose, run `deploy` by hand with the older version. A failed *first* agent deploy
  removes the container instead. The app `.deb` is staged in `~/jarvis/incoming/` and
  becomes `~/jarvis/app/current.deb` only once installed (the old one → `previous.deb`).
- **The running app restarts itself** into a newly installed version once Jarvis has been
  quiet for 10 s (not talking, not typing, no reply on screen), full screen as before (#183).
  To force it: Alt+F4, then `jarvis-app --fullscreen` on the Pi's desktop, or a reboot.
- **Enable it:** follow the [Pi first-time setup](pi-setup.md) (Tailscale,
  deploy key, the `pi` environment and its secrets, then `PI_DEPLOY_ENABLED=true`).
- **Pi prerequisites:** Pi OS Trixie or newer (64-bit; the `.deb` is built on Ubuntu 24.04),
  Docker with Compose v2, reachable over SSH from GitHub runners, and a public GHCR package
  (or `sudo docker login ghcr.io`: root pulls the image).

### Privilege model ([ADR 0009](adr/0009-least-privilege-deploy.md))
- The SSH key logs in as `deploy`, which is **not** in the `docker` group (that is
  root-equivalent). Its only root access is two root-owned scripts, via sudoers:
  `/usr/local/sbin/jarvis-deploy-agent` and `/usr/local/sbin/jarvis-install-app`.
- `jarvis-deploy-agent deploy <tag> <version> <protocol>` accepts only a `DOCKER_TAG` of
  `ghcr.io/faering/jarvis-agent` and runs the root-owned `/opt/jarvis/docker-compose.yml`
  (from `deploy/pi/`); deploys never upload a compose file. `… state` prints the agent state.
- Root-owned on the Pi: runtime config `/opt/jarvis/agent.env` (600), agent state
  `/var/lib/jarvis/agent.env`. The app's state and `.deb`s stay in `~deploy/jarvis/`.
- The root scripts and compose file change only when an admin re-runs the Pi setup.
  Each deploy reads the Pi's setup stamp (read-only) and compares it with the deployed
  tag's setup files: an older setup is a warning in the job summary, or fails the deploy
  when the tag's `SETUP_LEVEL` is higher ([updating the setup](pi-setup.md#updating-the-setup), #179).
- The agent container's only host device is `/dev/snd` (the USB mic; `rw`, no `mknod`),
  through the `audio` group (GID 29). That also covers HDMI audio and the ALSA control
  nodes: narrowing it to the capture node alone would need fixed card numbers.
- Deploys log to `/var/log/jarvis/jarvis-deploy-<date>.log` (`jarvis-logs --component
  deploy`) and stderr. The app's rollback decisions show only in the job output: `deploy` is
  not in `jarvis-log`, so it can't write or delete logs.

## Cut a Jarvis release
Milestones are goals ("Ears", "Observatory"); a Jarvis release ("Jarvis N - <Codename>",
tag `jarvis-vN.M`) is cut by choosing which reached milestones ship, and pins a tested pair
of component releases (#162, #317). The number, codename and milestones live in the manifest
`releases/jarvis-N.toml`, never in milestone titles. Components keep releasing and deploying
on their own in between. `jarvis-vN.0` is the first set of Jarvis N; `N.1`, `N.2`, … are
later tested sets with the same codename and milestones.

1. Close the chosen milestones' issues (or move the leftovers to another milestone), merge
   the component release PRs you want in the set, and wait for their artifacts
   (`manifest.json` on each release).
2. Draft on a branch (agent and app default to the newest complete releases):
   ```sh
   git switch -c release/jarvis-2 origin/main
   scripts/release/jarvis-release draft --milestone Ears --milestone Observatory \
     --codename "<name>"        # optional: --agent 0.4.0 --app 0.1.1
   ```
   The number is the next free one (or the pending draft's); `--number 1` drafts Jarvis 1.1
   with Jarvis 1's milestones. A milestone another Jarvis number shipped is refused. This
   writes `releases/jarvis-2.toml` (the manifest), `releases/jarvis-2.md` (notes from each
   milestone's closed issues, a section per milestone, plus every non-chore commit since the
   previous Jarvis release, grouped Agent / App / Pi and repo) and the README roadmap block
   (each milestone with its due date, progress and the release that shipped it), and warns
   about open issues. Where changes are recorded: agent and app changes in their
   `CHANGELOG.md`; everything else (Pi setup, deploy, CI, protocol, docs) only in the Jarvis
   release notes.
3. Edit the notes if needed; never write "closes/fixes #n" (CI refuses closing keywords).
   Commit with `cz commit` (`chore(repo): release Jarvis 2 - <name>`), push, open a PR. Its
   `jarvis release (pinned set)` check validates the manifest, the compatibility gate and the
   integration test on exactly the published agent image x the released app.
4. Merge. `jarvis-release.yml` waits for `ci-ok` on main, tags `jarvis-v2.0`, publishes the
   release with the notes and manifest, marks it **Latest** and closes its milestones.
   Component releases published later don't take Latest from it.
