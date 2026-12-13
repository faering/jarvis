# Architecture decisions

One short file per decision: `NNNN-kebab-title.md`. Don't edit a decision once accepted.
To change one, add a new ADR that supersedes it and update the old one's status.

| ADR | Decision | Status |
|-----|----------|--------|
| [0001](0001-frontend-stack.md) | Frontend: React/TS in the Tauri webview; native Rust GUI gated on a spike | Accepted |
| [0002](0002-websocket-client-in-webview.md) | The agent WebSocket client lives in TS, not Rust | Accepted |
| [0003](0003-openai-compatible-role-backends.md) | Model roles use OpenAI-compatible HTTP backends | Accepted |
| [0004](0004-independent-component-releases.md) | Independent per-component releases via release-please | Accepted |
| [0005](0005-local-sqlite-state-store.md) | Local SQLite state store with local-first providers | Accepted |
| [0006](0006-release-artifacts-and-pi-deploy.md) | Release artifacts + CI/compatibility-gated per-component Pi deploy | Accepted |
| [0007](0007-layered-config-and-capabilities.md) | Layered config + profiles, probed hardware, capability manifests | Accepted |
| [0008](0008-protocol-json-schema.md) | One JSON Schema is the agent↔app WebSocket contract | Accepted |
| [0009](0009-least-privilege-deploy.md) | Least-privilege deploys: no docker group, root actions via two audited scripts | Accepted |
| [0010](0010-presence-screen-catalogue.md) | Presence screens: a catalogue with one folder per screen, the face by default | Accepted |
| [0011](0011-log-format-and-levels.md) | Plain-text logs on the Pi, OpenTelemetry-shaped, one set of levels | Accepted |
| [0012](0012-model-catalogue.md) | A model catalogue, with the model per role chosen per device | Accepted |
| [0013](0013-agent-decides-app-executes.md) | The agent decides, the app executes: `command` messages from a closed list (initial: fixed phrases, #223) | Accepted |
| [0014](0014-tap-to-talk-listen-message.md) | Tap to talk: a `listen` message (app to agent) starts listening, VAD ends the turn | Accepted |
| [0015](0015-turn-tracing-spans-in-the-log.md) | Turn tracing: OTel-shaped spans written as log records, no SDK yet (interim until the observability hub) | Accepted |
| [0016](0016-mic-capture-and-vad.md) | Mic capture with sounddevice, end of turn with WebRTC VAD (Silero as the upgrade, #308) | Accepted |
| [0017](0017-wake-word-microwakeword.md) | Wake word with microWakeWord ("Hey Jarvis") on the Pi CPU, one shared mic stream, off until measured | Accepted |
| [0018](0018-handheld-hardware.md) | Handheld hardware: screen, speaker, SSD and battery, open for the user to choose | Proposed |
| [0019](0019-llm-tool-calling.md) | LLM tool calling on the hot path: one registry, switched per model, fixed phrases stay the fast path (limits to revisit, #361) | Accepted |
| [0020](0020-brain-retrieval-context-budget.md) | Brain retrieval within a context budget: filters, summaries first, agentic reads (options for the user, #364) | Proposed |
| [0021](0021-brain-memory-layers.md) | Memory layers for the brain: what's agreed, where episodes live, layers as research questions (open, #344) | Proposed |
| [0022](0022-guardrails-for-a-self-improving-jarvis.md) | Guardrails for a self-improving Jarvis: local hooks for feedback, server-side checks, CODEOWNERS and its own GitHub App as the gate | Proposed |
| [0023](0023-streaming-speech-to-text.md) | Streaming speech-to-text: Whisper per pause for partials, Smart Turn ends the turn, silence as the fallback | Proposed |
| [0024](0024-capability-self-description.md) | The LLM's self-description from the resolved capabilities, and tools gated by capability | Proposed |

Template:

```markdown
# NNNN. Title
Status: Proposed, Accepted or Superseded by NNNN. Date: YYYY-MM-DD.

## Context
## Decision
## Alternatives
## Consequences
## Revisit when
```
