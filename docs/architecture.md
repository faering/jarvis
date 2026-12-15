# Architecture

Work routes across three compute layers; the Dockerized agent and the native Tauri display
talk over one WebSocket.

```mermaid
flowchart TB
  subgraph HW["🧩 Raspberry Pi 5 - hardware"]
    direction LR
    CAM["📷 AI Camera<br/>IMX500"]
    HAT["⚡ AI HAT+ 2<br/>Hailo NPU, 40 TOPS"]
    MIC["🎙️ USB mic / speaker"]
    SCR["🖥️ Touchscreen"]
  end
  subgraph DOCKER["🐳 Docker stack (jarvis-net)"]
    AGENT["🧠 Agent / API (Python)<br/>CPU orchestrator + tools"]
  end
  subgraph APP["🖼️ Tauri app (native, on-device)"]
    UI["Frontend (TS/React)"]
    RUST["Tauri backend (Rust)"]
  end
  CLOUD["☁️ Cloud / larger models"]

  CAM -->|frames| HAT
  HAT <-->|inference, features| AGENT
  MIC -->|audio| AGENT
  AGENT <-->|WebSocket| UI
  RUST --- UI --- SCR
  AGENT -.->|async, heavy tasks| CLOUD

  classDef hw fill:#CCFBF1,stroke:#0D9488,color:#134E4A;
  classDef acc fill:#FFE4E6,stroke:#E11D48,color:#881337;
  classDef agent fill:#DBEAFE,stroke:#2563EB,color:#1E3A8A;
  classDef app fill:#DCFCE7,stroke:#16A34A,color:#14532D;
  classDef cloud fill:#E2E8F0,stroke:#475569,color:#0F172A,stroke-dasharray:4 3;
  class CAM,MIC,SCR hw
  class HAT acc
  class AGENT agent
  class UI,RUST app
  class CLOUD cloud
  style HW fill:#F8FAFC,stroke:#0D9488,color:#134E4A
  style DOCKER fill:#F8FAFC,stroke:#2563EB,color:#1E3A8A
  style APP fill:#F8FAFC,stroke:#16A34A,color:#14532D
```

## Hardware: target vs. owned
The diagram is the **target** handheld. What the device has today (2026-12) decides what each
milestone can build; the hardware probe (ADR 0007) makes a missing part a disabled
capability, not an error.

| Part | Status | Milestone |
|---|---|---|
| Raspberry Pi 5 (16GB), AI HAT+ 2 (Hailo-10H) | owned, on the Pi | Ears |
| USB microphone | owned | Ears |
| Dev screen: official Raspberry Pi Monitor (HDMI) | owned, development only | - |
| Handheld screen (under 7", touch), speaker, NVMe SSD (USB 3), battery | to choose: [screen](hardware/screen.md), [speaker](hardware/speaker.md), [battery](hardware/battery.md) ([ADR 0018](adr/0018-handheld-hardware.md)) | Mouth |
| Cellular modem (LTE or 5G, own SIM), the uplink anywhere (#213) | to choose: [cellular](hardware/cellular.md) ([ADR 0018](adr/0018-handheld-hardware.md)) | - |
| AI Camera (IMX500) | to buy, out of stock | Eyes |
| Freenove FNK0115 (ESP32-S3, 5") | owned; no video input, so the wall display (#165), not the Pi's screen | - |

The SSD stays on USB: the HAT takes the Pi 5's only PCIe lane. The HAT needs airflow, so
the enclosure can't be sealed.

## Code layout
Four layers: **hardware** (probed) → **backends** (model serving) → **capabilities**
(user-facing abilities, each with a local or remote provider) → **tools** (MCP). Jarvis core
runs anywhere (Pi, VPS, laptop); what it can do is resolved at startup from config and
probing. Ecosystem tools will come over **MCP** and pushed events over **MQTT**, with Jarvis
always connecting outbound.

```
agent/src/jarvis_agent/
  loop/          the voice loop (turns, state)       routing/       picks a model per request
  backends/      model-serving clients              models/        model catalogue + playground
  capabilities/  manifests + providers              hardware/      device probes (Pi-only drivers)
  config/        layered config; profiles/ (TOML)   store/         local state (SQLite)
  speech/        speech output queue                logs/          logging (docs/logging.md)
  ears/          mic capture + VAD (listening)    brain/         the notes vault: search, save
frontend/src/    the app: agent client, presence screens, conversation, logging
frontend/src-tauri/  the app's Rust side (window, log file)
packages/        shared TypeScript: protocol (the WebSocket schema), config
deploy/pi/       the Pi's compose stack (agent, Ollama, speaches)
scripts/         pi/ setup, deploy/ root scripts, release/ tools, logs/ jarvis-logs
.claude/         agent skills and rules; .devcontainer/; .github/ workflows
```
Planned: `tools/` (MCP client), `discovery/` (catalogs, mDNS, trust), `events/` (MQTT) in
the agent; `ui` in `packages/`.

## Compute layers
`agent/src/jarvis_agent/routing/` places each backend on a layer - **camera** (IMX500),
**NPU** (Hailo), **CPU** (Pi orchestrator), **remote** (cloud / larger model) - and picks
the first available one. Off-device the camera/NPU slots are empty, so work lands on CPU.
- **Policy** (explicit, no model): the caller's route wins; else `deep` or a prompt over
  ~4k chars → **heavy**; else **hot** (local 1-4B `llm`, NPU before CPU).
- **Heavy** runs on `heavy_llm` via `Router.offload()`, which returns an `asyncio.Task`
  at once; the reply re-enters later (Offloaded → Speaking), never on the hot path.
- **Fallback:** heavy unconfigured, failing or timed out (120 s) → the local `llm` answers
  and the reply is marked `degraded`.

## Role backends
The agent talks to models only through role interfaces (`agent/src/jarvis_agent/backends/`);
every role has a deterministic mock, the default in tests, CI and the devcontainer.

| Role | Interface | Dev backend | Pi backend |
|---|---|---|---|
| LLM | `chat`, `stream` | OpenAI-compatible HTTP → Ollama | Hailo-Ollama¹ |
| STT | `transcribe` | OpenAI-compatible HTTP → speaches (Whisper) | same, Whisper base.en on the CPU (#286); maybe Hailo later (#285) |
| TTS | `synthesize` | OpenAI-compatible HTTP → speaches (Piper) | Piper (CPU) |
| Heavy LLM | `chat`, `stream` | none (→ LLM) or OpenAI-compatible HTTP → vLLM / cloud | same |
| Vision | `detect` | mock only | IMX500 / Hailo (#35, #60) |

¹ Speaks Ollama's API; its OpenAI `/v1` compatibility is unverified until tested on the Pi.
**Which model fills each role is config, backed by a model catalogue**
(`agent/src/jarvis_agent/models/catalogue.toml`, #56): every model Jarvis knows, with its
roles (llm, heavy_llm, stt, tts, vlm, wake_word, embed, vision), runtime and pinned source.
A device picks one per role (`[models] llm = "<id>"` in its profile, or
`JARVIS_MODEL_<ROLE>`) and says where each runtime is (`[runtimes.<name>] base_url`, or
`JARVIS_RUNTIME_<NAME>_URL`). `JARVIS_<ROLE>_BACKEND|_BASE_URL|_MODEL` (or
`[backends.<role>]`) still override single fields for experiments. Dev ↔ Pi is a config
change, not a code change. Trying models: [models.md](models.md).

## Configuration & capabilities
One validated config (`agent/src/jarvis_agent/config/`), layered, later wins: **defaults →
profile preset** (`JARVIS_PROFILE=home|work|dev`, files in `config/profiles/`) **→ local
TOML file** (`JARVIS_CONFIG`, e.g. `/data/jarvis.toml`) **→ env vars** (the `JARVIS_*`
names above, plus `JARVIS_HW_<NAME>` / `JARVIS_CAP_<NAME>` = `on|off|auto`). Invalid config
fails startup with every problem listed ([ADR 0007](adr/0007-layered-config-and-capabilities.md)).
- **Hardware** (`hailo`, `imx500`, `mic`, `speaker`, `display`): `auto` probes `/dev`, `/sys`,
  `/proc` at startup; off-device nothing is detected.
- **Capabilities** (`voice`, `vision`, `notes`, `todo`, `calendar`, `heavy_reasoning`) declare
  needs on hardware / backends / tools / state; the first satisfiable provider in `prefer`
  order wins, else the capability is disabled with a reason, never a crash.
- **Self-description** ([ADR 0024](adr/0024-capability-self-description.md)): at startup the
  report becomes two sentences in the system prompt, what Jarvis can do now and what it
  can't, with plain reasons ("see (no camera, no AI accelerator)"), about 50-70 tokens. Tools
  that need a disabled capability aren't offered.
- `python -m jarvis_agent.config` prints the resolved config (secrets masked), the report and
  the self-description.

## Boundaries
- **Python** = agent/API + tools (Docker). **TS/React** = frontend. **Rust** = Tauri backend only.
- The display is a **native Tauri app** (not in Docker); it reaches the stack over **WebSocket**.

## WebSocket bridge
The TS client in the webview (`frontend/src/agent/`) connects to the agent's `/ws`; Rust
does not proxy it. Frames are envelope v0 `{v, type, id, payload}`. The agent's `hello`
carries its protocol: a mismatch shows **incompatible** and stops retrying until a manual
Retry. Ping every 15s (pong within 5s), else reconnect with jittered backoff (≤10s). The
Tauri CSP `connect-src` must list the agent URL (`VITE_AGENT_WS_URL`).

See [state-machine.md](state-machine.md) for the agent loop, [deploy.md](deploy.md) for delivery.

## State
Jarvis keeps its own state in one local SQLite file (`agent/src/jarvis_agent/store/`,
`JARVIS_STATE_DB`), so it works standalone ([ADR 0005](adr/0005-local-sqlite-state-store.md)).
- **Local (Jarvis-owned):** conversation memory, preferences/capability config and caches
  (key-value), queued notifications, and notes / todos / calendar by default.
- **Faelab-owned, never copied locally:** 3D-print queue, ideas, weather, and notes / todos /
  calendar when `JARVIS_<NOTES|TODO|CALENDAR>_PROVIDER=faelab`.
- Every domain is an async provider interface; snapshots (SQLite online backup, typically
  well under 10 MB) cover only the local file and back promote/rollback (#67). Additive
  migrations keep the file readable by the previous release.

## Protocol
The WebSocket contract is one JSON Schema, `packages/protocol/protocol.schema.json`: the
version `v`, and one `$defs` entry per message type ([ADR 0008](adr/0008-protocol-json-schema.md)).
The app imports types and guards from `@jarvis/protocol`, and the agent keeps
`jarvis_agent/protocol.py`. A test on each side fails if its code drifts from the schema. To
add a message type, add it to the schema first, then use it on either side. Bump `v` only for
a breaking change.

**The gate** ([ADR 0013](adr/0013-agent-decides-app-executes.md)): the agent decides, the app
executes. The agent sends `command` {name, screen?} from a closed list (`window.minimize`,
`presence.show`); the app runs only names it knows, through its Rust side, and ignores the
rest. Local input (Ctrl+M) may trigger the same actions directly. The agent picks commands
from fixed phrases first (the fast path, #223); with tool calling on, the model can also send
them through a tool. The app announces its presence screens (`screens` {available, active}),
so "show the orb" and the `show_presence` tool offer only those ids (#144).

**Tool calling** ([ADR 0019](adr/0019-llm-tool-calling.md), Proposed): the hot-path LLM can
be offered tools from one registry (`jarvis_agent.tools`: `current_time`, `minimize_window`,
`read_logs` (sensitive, [reads the log folder](logging.md#jarvis-reads-its-logs)), `show_presence`)
in the OpenAI `tools` format. The loop runs the calls in the turn task, under a timeout, and
feeds results and errors back, for at most `[tools] max_rounds` rounds. It is switched per
model: `tools = true` in the catalogue, or `[tools] enabled = "on" | "off"`
(`JARVIS_TOOLS`). Off for qwen2.5 1.5B until `models tools` measures it.

## Brain
Jarvis's long-term memory is a vault of Markdown notes, the private `jarvis-brain` repo (epic
#343). `[brain] dir` (`JARVIS_BRAIN_DIR`) points at a clone of it; unset = no brain. The agent
(`jarvis_agent.brain`) only reads and writes files there. On the Pi, the host syncs the clone
with GitHub every two minutes (#350): its own user holds the only key, the container gets the
vault read-only except `inbox/`, and only inbox notes are pushed, straight to `main`
([setup](pi-setup.md#8-notes-vault)).

- **Save:** "note that ...", "remember that ..." or "take a note: ..." is matched before the
  model runs and becomes a new file in `inbox/` (#351). Text that looks like a password, PIN,
  key or card number is refused. Continuing a cut-off note keeps only the whole one.
- **Find:** with tool calling on, the model gets `search_notes` (names and excerpts) and
  `read_note` (one note or section) (#349). Search is by keyword, an in-memory SQLite FTS5
  index that follows the files; search by meaning joins once its store is chosen (#347,
  [ADR 0020](adr/0020-brain-retrieval-context-budget.md), Proposed).
- **Privacy:** `sensitivity: secret` notes are never indexed or returned, and an unreadable
  level counts as secret. The note tools are offered only while the LLM and the heavy LLM
  both run on owned devices (a local, tailnet or compose address, not an Ollama cloud model),
  until the egress guard (#353) can check each request.
