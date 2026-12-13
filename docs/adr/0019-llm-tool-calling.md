# 0019. LLM tool calling on the hot path, switched per model
Status: Accepted by the user on 2026-12-13 as the current approach, with the limits marked
for revisiting (#361); proposed by the agent on #128. Date: 2026-12-13.

## Context
Until now the voice loop only chats; the one action Jarvis takes (minimize, ADR 0013) comes
from fixed phrases matched before the model runs. "Give me a terminal" or "read your logs"
need the model to pick an action from what the user said (#128). Whether the on-device
model does that reliably is unknown: qwen2.5 1.5B on the Pi CPU today, maybe a bigger model
on the Hailo NPU later (#285). Tools from MCP servers come later (#68).

## Decision
- **The OpenAI `tools` API**, on the backends we already have (ADR 0003): the hot-path LLM
  streams as before, and the tool calls it makes are assembled from the same stream
  (`OpenAILLM.stream_turn`). Text before a call is spoken right away.
- **One registry** (`jarvis_agent.tools`): per tool a name, a description, typed parameters
  (a pydantic model: its JSON schema is what the model sees, the model's arguments are
  validated against it), an async handler, a timeout and a `sensitive` flag. MCP tools
  (#68) register into the same one.
- **The loop runs the calls** in the turn task, never the actor, so barge-in cancels them
  like the rest of the turn. Errors (unknown tool, bad arguments, timeout, a failing tool)
  go back to the model as the tool's result. At most `max_rounds` rounds with calls
  (default 2); a last round without tools must answer in words. Each round is an `llm`
  span and each call a `tool` span.
- **Switched per model.** The catalogue says whether a model gets tools (`tools = true`,
  default false). `[tools] enabled = "auto"` follows it; `on` and `off` override it.
  A server that answers 400 to `tools` gets a plain stream from then on.
- **Fixed phrases stay the fast path**, matched before the model: they cost no model turn.
  #223 decides whether they go once the model picks reliably.
- **Commands stay gated** (ADR 0013): `minimize_window` sends the existing
  `window.minimize` command; the app still runs only names it knows.
- **Trust**: tool output is untrusted data (#69). It only goes back in a `tool` message, cut
  to 2000 characters, never into the system prompt. Sensitive tools are refused until a
  confirmation flow (spoken or on screen) exists; none of the first tools is sensitive.
- **Measured, not assumed**: `python -m jarvis_agent.models tools <id>..` scores each
  model's tool choice on a fixed prompt set (right tool, wrong tool, a call when none was
  asked for, a miss, bad arguments). Its result decides `tools = true`.

## Alternatives
- **Prompted JSON instead of the `tools` API:** works on any model, but we'd parse free
  text ourselves; Ollama already parses qwen2.5's tool format and serves it in the OpenAI
  shape.
- **A separate "which tool?" classifier call before answering:** an extra model turn on
  every utterance, even plain chat; the `tools` API costs one turn when no tool is used.
- **Non-streaming calls while tools are offered:** simpler, but a plain answer would wait
  for the whole reply before speech starts.
- **Tools on by default for qwen2.5 1.5B:** a small CPU model may call tools when not asked
  (ADR 0013); every turn also pays for the tool schemas in the prompt. Off until measured.
- **An agent framework (LangChain, an OpenAI SDK agent):** a large dependency for a loop
  of about 100 lines, and ADR 0003 already chose plain `httpx`.

## Consequences
- A new built-in tool is a pydantic model, a handler and a `Tool(...)` entry; its schema
  and validation come with it.
- With tools on, each hot turn sends the tool schemas (about 100 tokens for the first two
  tools) and a tool turn costs a second model call.
- Slow tools (beyond a few seconds) don't fit the hot path's timeout; they need the offload
  route, which isn't wired for tools yet.
- The heavy (offloaded) route doesn't get tools yet.

## Revisit when
- **The limits (#361):** at most 2 tool rounds per question and 3 s per tool call are
  starting values for two trivial tools. The user expects them to be too low as Jarvis
  gains capabilities (brain search then read then summarise, MCP tools over the network,
  slow tools); revisit them when those tools land.
- `models tools` shows the hot-path model picks reliably (then flip it in the catalogue),
MCP tools arrive (#68), the first sensitive or slow tool is added, or #223 decides the
fixed phrases.
