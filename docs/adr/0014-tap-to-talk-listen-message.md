# 0014. Tap to talk: a `listen` message starts listening
Status: Accepted. Date: 2026-12-12.

## Context
Jarvis 2 (Ears) captures the mic in the agent (#287). Something must start listening: push
to talk now, the wake word later (#290). The protocol (ADR 0008) already carries `state`
(incl. `listening`) and `transcript` to the app, but the app had no way to ask the agent to
listen. The agent's input seam already has `Wake` / `Utterance` / `Cancel`
(`loop/source.py`). ADR 0013 says direct local input goes through the app.

## Decision
- **Tap to talk: one `listen` message, app to agent, with an empty payload** (#288). A key
  tap (later a touch or a button) sends it; the agent starts listening the same way as the
  wake word (a `Wake`, a barge-in if Jarvis is speaking), and voice activity detection ends
  the turn. There is no stop message.
- **The end-of-turn silence is configurable** (config, ADR 0007), so a cut-off mid-sentence
  can be tuned (#287). Streaming speech-to-text that understands while you speak is the
  longer-term fix (#295).
- **A re-press after a cut-off continues the same turn** (#294): the new speech is joined to
  what was heard before, not treated as a new question.
- **Additive, no protocol version bump.** An older agent answers `error: unknown_type`, which
  the app tolerates. Release the agent first.

## Alternatives
- **B. Hold to talk: `listen` with `action: start | stop | cancel`.** Exact start and end
  (best for debugging STT and noisy rooms) and covers tap to talk too. Not chosen: a lost
  key-up (focus change) needs a timeout, and three actions to test; tap to talk plus a
  tunable silence and the re-press (#294) is enough for now. It can still be added later as
  an optional `action` field without breaking `listen`.
- **C. No protocol change, the agent reads the key itself** (evdev in the container, GPIO
  later). Rejected: the container would see every keystroke (least privilege, ADR 0009), it
  doesn't work in the devcontainer, and it goes against ADR 0013's "direct local input goes
  through the app". A physical button later is a separate, agent-side trigger.
- **D. The app captures the audio** (webview mic) and streams it. Rejected for now: binary
  audio in a JSON protocol (ADR 0008), WebKitGTK mic permissions, and the UI on the hot
  path, for no current need. Revisit for remote devices (a wall display with its own mic).

## Consequences
- The wake word (#290), a touch or a button call the same agent entry point
  (`start_listening()`, #287) as `listen`.
- A pause mid-sentence can end the turn early; the silence setting and the re-press cover it
  until streaming STT (#295).
- The schema and both sides change together (ADR 0008); the drift tests enforce it.

## Revisit when
Early cut-offs stay a problem after tuning and #294, or a noisy room needs an exact end:
then add hold to talk (B) as an optional `action`.
