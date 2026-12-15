# Pi first-time setup

`scripts/pi/setup.sh` sets up and hardens the Pi; this guide covers only what a script can't
do (accounts, keys, secrets). `<user>` is your Pi login, `<pi>` the Pi's Tailscale name.

**Why Tailscale:** GitHub's runners can't reach `jarvis.local` or a home/office IP. Tailscale
gives the Pi one fixed name (e.g. `jarvis.tail1234.ts.net`) on any network; the deploy job
joins your tailnet for a few minutes and SSHes to it. SSH is only open over Tailscale.

## 1. Tailscale account
1. Create a free account at [tailscale.com](https://tailscale.com) and install Tailscale on
   your PC. Admin console → **DNS**: keep **MagicDNS** on.
2. Admin console → **Access controls**: add the tags, let **only you** reach the Pi and CI
   reach SSH only (`you@github` = your login, top right). Do this before step 3: the Pi
   joins with `tag:jarvis`.
   ```json
   "tagOwners": { "tag:ci": ["autogroup:admin"], "tag:jarvis": ["autogroup:admin"] },
   "grants": [
     { "src": ["you@github"], "dst": ["tag:jarvis"], "ip": ["*"] },
     { "src": ["tag:ci"], "dst": ["tag:jarvis"], "ip": ["tcp:22"] }
   ]
   ```

## 2. Flash the Pi
Raspberry Pi Imager: **Raspberry Pi OS 64-bit (Trixie or newer)**. In OS customisation set
your user and Wi-Fi, and under Services **enable SSH with public-key authentication** (paste
your PC's public key). The script refuses key-only SSH until your login has a key.

## 3. Run the setup script
On the Pi (keyboard or `ssh <user>@<pi-lan-ip>`):
```sh
git clone https://github.com/faering/jarvis.git ~/src/jarvis && cd ~/src/jarvis
sudo scripts/pi/setup.sh          # prints a Tailscale login link on the first run: open it
```
It installs Docker, Tailscale, nftables and unattended-upgrades; creates the `deploy` user
and root-owned deploy scripts, `/opt/jarvis/` and sudoers; hardens SSH; turns on the
firewall; sets up the journal, shell history and updates; and creates the log folder
`/var/log/jarvis` (group `jarvis-log`, GID 2750, which your login joins), `jarvis-logs` and
its hourly prune timer ([logging](logging.md)); and `gh` with a daily-refreshed Sigstore
trusted root, so every release is verified offline before it's installed (#121); and keeps
the Wi-Fi up: power saving off, reconnecting forever, never giving up on the password, and
Raspberry Pi's Wi-Fi driver workarounds checked (#206, #212). Details are in the script.
- Exit **3** = steps it deferred to keep you from being locked out (no SSH key yet,
  Tailscale not up). It prints why; fix that and re-run.
- **Re-run any time** (e.g. after `git pull`); `--check` reports drift and changes nothing.
- **Log out and back in** after the first run: a login only gets the new `jarvis-log` group
  at a fresh login. Until then `jarvis-logs` can't read the logs (it says so).
- After step 3, LAN SSH is closed: use `ssh <user>@<pi>`. The keyboard and screen always work.

Check from your PC: `ssh <user>@<pi>`. The full name is in the admin console.

## 4. Deploy key and host key
On your PC:
```sh
ssh-keygen -t ed25519 -f jarvis-deploy -N "" -C github-deploy   # key pair only for deploys
scp jarvis-deploy.pub <user>@<pi>:
ssh -t <user>@<pi> 'cd ~/src/jarvis && sudo scripts/pi/setup.sh --deploy-key ~/jarvis-deploy.pub'
ssh-keyscan -t ed25519 <pi> > known_hosts                       # the Pi's host key
ssh-keygen -lf known_hosts   # must match `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` on the Pi
```
The key goes to root-owned `/etc/ssh/authorized_keys/deploy`, marked `restrict` (no
forwarding, no terminal). `deploy` is not in the `docker` group; sudo lets it run only
`jarvis-deploy-agent` and `jarvis-install-app`.

## 5. Let GitHub join the tailnet
Admin console → **Settings → Trust credentials** → new OAuth client with the **Auth Keys:
Write** scope and tag `tag:ci`. Keep the client ID and secret for step 6.

## 6. GitHub environment
Repo **Settings → Environments → New environment** `pi`, **Required reviewers:** you, and
these **environment secrets**:

| Secret | Value |
|---|---|
| `PI_SSH_HOST` | `<pi>`: the full Tailscale name, not an IP |
| `PI_SSH_USER` | `deploy` |
| `PI_SSH_KEY` | contents of `jarvis-deploy` (the private key) |
| `PI_SSH_KNOWN_HOSTS` | contents of `known_hosts` |
| `TS_OAUTH_CLIENT_ID` / `TS_OAUTH_SECRET` | the OAuth client from step 5 |

Then **Settings → Secrets and variables → Actions → Variables**: `PI_DEPLOY_ENABLED` = `true`.

## 7. Image access and test
After the first `agent-v*` release, make the `jarvis-agent` package **Public** (package
settings), or on the Pi `sudo docker login ghcr.io` with a `read:packages` PAT. Then
**Actions → deploy → Run workflow**, pick `agent` and a version, and approve it.

## 8. Notes vault
The Pi keeps a copy of your private notes repo, `jarvis-brain`, and sends what Jarvis saves in
`inbox/` straight to its `main` (#350). The setup makes a key only for that, and ends with
**still to do** until GitHub knows it:
1. Copy the key it prints (starts with `ssh-ed25519`), or on the Pi:
   `cat /etc/jarvis-brain/id_ed25519.pub`.
2. Open [jarvis-brain > Settings > Deploy keys > Add](https://github.com/faering/jarvis-brain/settings/keys/new).
   Title: the Pi's name. Paste the key, tick **Allow write access**, **Add key**.
3. Run the setup again: `sudo scripts/pi/setup.sh`.

The key opens no other repo, and the agent can't read it. Delete it there to cut the Pi off.

## Updating the setup
Changes to the setup files (`scripts/pi/`, the root deploy scripts, `scripts/lib/`,
`scripts/logs/`, `deploy/pi/`) reach the Pi only when you re-run the setup; a deploy never
does (ADR 0009):
```sh
cd ~/src/jarvis && git pull && sudo scripts/pi/setup.sh
```
- Each run records what it installed in `/usr/local/lib/jarvis/setup-version` (commit,
  setup level, a hash per file; root-owned, world-readable).
- `sudo scripts/pi/setup.sh --check` lists the setup files that changed since that run.
- Each deploy compares it with the deployed tag: an older setup is a **warning** in the job
  summary (with the files), and the deploy continues.
- **A release that needs the newer setup** (a new mount, service or sudo rule the deploy
  relies on): bump `SETUP_LEVEL` in `scripts/pi/setup-stamp.sh` in the same PR. Deploys
  of that release or later then **fail** until the Pi's setup has run with it. Files that
  `setup.sh` installs must be in that script's `FILES` list (a test checks it).

## Day to day
- **Shell:** the prompt shows the git branch (`✗` = uncommitted changes), like the
  devcontainer; `ll` is `ls -la`; `vim` is the editor. Open a new terminal after setup.
- **Agent config** (API keys, `JARVIS_*`, as in `.env.example`): `sudoedit /opt/jarvis/agent.env`.
- **Microphone:** the agent gets the Pi's sound devices (`/dev/snd`, `audio` group: the setup
  checks it is GID 29) and speech-to-text runs in the `speaches` container (#286). Docker
  hands the agent the devices present when it was created: after plugging the mic in, run
  `sudo docker compose -f /opt/jarvis/docker-compose.yml --env-file /var/lib/jarvis/agent.env up -d --force-recreate agent`.
  Check it: `docker exec jarvis-agent-1 python -m jarvis_agent.config` (hardware `mic`).
- **Logs:** Jarvis's own logs are in `/var/log/jarvis` (90 days, 20 GiB); read them with
  `jarvis-logs` ([logging](logging.md)): `jarvis-logs --since 1h`, `jarvis-logs -f`,
  `jarvis-logs --turn <id>`, `jarvis-logs usage`. Pruning: `systemctl list-timers
  jarvis-logs-prune.timer`, `journalctl -u jarvis-logs-prune`. Reading needs the
  `jarvis-log` group: log in again after the first setup run.
- **Notes sync:** every two minutes, as the user `jarvis-brain`. It commits only
  `inbox/*.md`, never force-pushes, and keeps notes on the Pi while offline. State:
  `sudo cat /var/lib/jarvis-brain/sync-status`; changes are logged
  (`jarvis-logs --component brain`). `conflict` means a note was edited here and on GitHub
  at once: nothing is lost, and the Pi stops sending until it's resolved. Sync now:
  `sudo systemctl start jarvis-brain-sync`.
- **System logs** (journald, kept on disk, 500 MB / 1 month): `journalctl CONTAINER_NAME=jarvis-agent-1 -f`,
  `journalctl -u docker`, last boot `journalctl -b -1`.
- **Updates:** Debian, Pi and Tailscale updates install daily. If one needs a reboot
  (kernel, libc), the Pi reboots at 04:00. Docker updates are manual: `sudo apt upgrade`.
- **The Jarvis app** starts full screen at login once it has been deployed (autostart in
  `/etc/xdg/autostart/jarvis.desktop`). Minimize it with Ctrl+M or by asking Jarvis
  ("minimize"), and bring it back from the taskbar. Close it with Alt+F4; start it again
  from the menu (windowed) or with `jarvis-app --fullscreen`.
- **Talk to Jarvis:** tap Space (tap to talk, ADR 0014); a "Listening" badge shows while it
  listens, and a pause ends your turn. Any other key opens the text input. Another key:
  build the app with `VITE_TALK_KEY` set to a `KeyboardEvent.code` (e.g. `F2`).
- **Bluetooth keyboard:** run `bluetoothctl`, then `power on`, `agent on`, `default-agent`,
  `scan on`; put the keyboard in pairing mode, then `pair <MAC>` (type the PIN shown on the
  keyboard + Enter), `trust <MAC>` (reconnects after reboots), `connect <MAC>`, `quit`.
  If it's blocked: `sudo rfkill unblock bluetooth`.
- **Moving networks:** nothing changes in GitHub. Add the new Wi-Fi first (`sudo nmtui`).
  Captive portals won't work; WPA2-Enterprise may need IT's details.
- **Wi-Fi watchdog:** about once a minute it pings the router. After 2 misses in a row it
  reconnects the Wi-Fi, then restarts NetworkManager, then reloads the Wi-Fi driver, then
  reboots (at most once an hour; a step that hangs reboots at once) (#207, #212). Check it
  with `systemctl list-timers jarvis-netwatch.timer` and `jarvis-logs --component system`;
  `fixed_by=` says which step brought it back. The first miss logs the link's state
  (`associated`, `bssid`, `signal_dbm`, packets moved since the last check, the router's
  `gw_neigh`, `internet`). A router that ignores ping while 1.1.1.1 answers is not down
  (logged once) (#232).
- **On screen:** below the agent pill, the app shows the Pi's own network from NetworkManager
  (`Wi-Fi: <name>`, `Wi-Fi: no internet`, `Offline` or `Ethernet`), and logs each change as
  `network status changed` (`jarvis-logs --component app`) (#229).
- **Browser:** Chromium uses no keyring (autologin can't unlock one) and saves no passwords
  (#211). Logins in it are only lightly protected on the SD card: don't stay logged in to
  anything sensitive there.
- **Reaching the Pi:** `ssh <user>@<pi>` or VS Code Remote-SSH from your tailnet, or
  [Raspberry Pi Connect](https://connect.raspberrypi.com) in a browser (not used by deploys).
