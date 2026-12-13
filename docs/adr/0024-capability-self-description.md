# 0024. The LLM's self-description and tools gated by capability
Status: Proposed (proposed by the agent on #74). Date: 2026-12-13.

## Context
The capability resolver (ADR 0007) knows what Jarvis can do on this device, but the model
didn't: asked to look at something on a laptop, it could promise a camera that isn't there
(#74). Tool calling (ADR 0019) offered every built-in tool, whatever the device has. Every
word in the hot prompt costs a 1-4B model on the Pi CPU time on every turn.

## Decision
- **Resolve at startup:** the runtime probes the hardware, resolves the capabilities and
  keeps the report (`Runtime.capabilities`).
- **Two sentences in the system prompt:** "You can now: ... You can't now: X (reason); ...
  If asked for one, say why." Each capability has a short `summary` ("see"); unmet
  requirements are worded for the user ("no camera", "the home server isn't connected",
  "switched off"). Measured with the qwen2.5 tokenizer: 49 tokens on a fully equipped Pi,
  62 on a laptop, 69 with a store domain on an unreachable home server. A test caps the
  length.
- **Tools declare the capabilities they need** (`Tool.requires`); `ToolRegistry.only()`
  drops the others at startup. Tools that depend on the moment (an app that announced its
  screens, #144) say so with `Tool.available`, checked per turn, and may narrow a
  parameter to per-turn `choices` (sent as an `enum`).
- **Unmet capability to issue:** `issue_draft()` turns a disabled capability into a
  new-issue title and body, the hook for the self-extension pipeline. Nothing files it yet.

## Alternatives
- **A `what_can_you_do` tool instead of prompt text:** no tokens until asked, but only works
  with tool calling on (off for the current hot-path model), and the model still promises
  what it can't do unless it thinks to call it.
- **The full report in the prompt (providers, layers, technical reasons):** more accurate
  for debugging, but 3-4 times the tokens and reasons the user can't act on. The full report
  stays in the log and `python -m jarvis_agent.config`.
- **Listing the tools in the prompt too:** the `tools` request already carries them.
- **Re-resolving per turn:** hardware doesn't change while running; app-dependent tools use
  `available` instead.

## Consequences
- Capabilities that change at runtime (an MCP server going away, #68) need the description
  rebuilt; today it is fixed at startup.
- Every hot turn pays the description's tokens, with tool calling on or off.
- The built-in tools need no capability yet; the filter matters once tools need one (vision,
  faelab).

## Revisit when
Capabilities come and go at runtime (#68), the prompt budget gets tight on the Pi, or the
self-extension pipeline starts filing the drafts.
