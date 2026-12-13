# Agent state machine

The brain: the always-on voice loop. Speech output never blocks - it runs on a
producer/consumer queue and yields at turn boundaries, so a barge-in wins instantly.

```mermaid
stateDiagram-v2
  [*] --> Idle
  Idle --> Listening: wake word / touch / listen (tap to talk)
  Listening --> Idle: timeout / cancel
  Listening --> Routing: turn boundary (end of utterance)
  Routing --> Listening: re-press (continue the turn)
  Routing --> Speaking: local response (1-4B)
  Routing --> Offloaded: heavy task
  Offloaded --> Idle: dispatched (async)
  Offloaded --> Speaking: result ready (notify)
  Speaking --> Listening: barge-in / expects reply
  Speaking --> Idle: done
```

## States
- **Idle** - always-on wake detection.
- **Listening** - capture the utterance until the turn boundary.
- **Routing** - pick the compute layer: NPU-local vs async cloud/larger model.
- **Speaking** - non-blocking TTS; interruptible.
- **Offloaded** - heavy task runs async; the loop stays responsive; its result re-enters at Speaking.

## Invariants
- Speaking never blocks the loop (producer/consumer queue).
- A barge-in during Speaking jumps straight back to Listening.
- A re-press soon after a cut-off continues that turn (see Listening).

## Implementation
`jarvis_agent.loop.VoiceLoop` runs it: one actor task owns the state; input comes from an
`AudioSource` (mic + wake word + VAD, Pi-only) as `Wake` / `Utterance` / `Cancel`, or as
text. Hot replies stream from the local LLM into speech; heavy ones go to
`Router.offload()` and are spoken once no turn is in progress and the user is not
talking. At most 4 heavy tasks are in flight; past that Jarvis says it is busy. Recent
turns from conversation memory are the LLM context. A `degraded` reply (heavy wanted, local
answered) is spoken as-is and only flagged to the UI.
`runtime.py` builds it all in the FastAPI lifespan (audio out: `NullSink` off-device).

## Listening (tap to talk)
`jarvis_agent.ears.MicSource` is the mic's `AudioSource`, attached when the `mic` hardware
is present. `Runtime.start_listening()` (the app's `listen`, #288, and the wake word, #290)
sends `Wake`, opens the mic and runs WebRTC VAD on 30 ms frames: speech starts when 80% of
300 ms is voiced (300 ms before that is kept), and the turn ends after
`[listening] end_silence_ms` (default 800, `JARVIS_LISTEN_END_SILENCE_MS`) of silence, or
at `max_utterance_s`. The WAV goes to STT as the `Utterance`; no speech within
`listen_timeout_s` is a `Cancel`. A press while listening is ignored. Tune on the Pi with
`python -m jarvis_agent.ears --out heard.wav`. `[listening] mic_device = "wav:<path>"`
(`JARVIS_MIC_DEVICE`) makes a WAV file the mic, replayed on every turn and paced like real
capture: the integration test's voice turn (#291) runs the real VAD path on it.

**Continuing a cut-off turn (#294):** a press while the reply to a voice turn is routed or
spoken, less than `[listening] continue_window_s` (default 6, `JARVIS_LISTEN_CONTINUE_WINDOW_S`,
0 = off) after that turn ended, barges in (turn outcome `continued`) and joins the next
utterance to it: one `transcript` with both parts (the app shows it as one user turn),
routed once, replacing the cut-off turn in memory. Its trace is a new `turn` with
`source=continuation` and `continues=<trace id>`; a `join` span wraps the STT (the earlier
part is transcribed again if its STT was cut). Later than that, after the reply was heard
(Idle), after an app command or a heavy (offloaded) route, a press starts a new turn and
memory keeps the earlier one as context. The loop tracks the transcript per utterance
itself, so a typed `say` is never taken for a voice turn. Listening starts at the press
either way: the mic opens before the loop has wound down the cancelled reply.

The wake word (#290, ADR 0017, `[wake_word] enabled`, off by default) reads the same capture
stream (`SharedMic`), skips inference while a turn listens, and calls
`Runtime.start_listening()` on "Hey Jarvis" inside a `wake` span; the turn continues that
trace. Tap to talk works with it off or failing. Measure it: [models.md](models.md#wake-word).

WebSocket (envelope v0, additive): client `say` {text, deep?} and `listen` {} (tap to
talk, `Runtime.start_listening()`; VAD ends the turn, ADR 0014; `error: unavailable` without
a mic, `busy` when input is backed up, ignored while listening); agent `state` {state},
`transcript` {text}, `reply` {delta, done: false, degraded} while streaming, then
`reply` {text, done: true, degraded, spoken?}. `done` means the reply is complete; storing
it in memory is best-effort (a failure is logged). `spoken: false` means the speech queue
refused or dropped it, or its TTS/playback had already failed, so it was shown but not
(fully) said. Speech plays on after `done`; later failures are only logged. A new client gets `hello`, then the current
`state`. The agent may also send `command` {name, screen?} (ADR 0013), after a fixed
phrase such as "minimize" or "show the orb" (only screens the app announced in `screens`)
or a tool call, and `alert` {code, message} outside a turn (the
log budget, [logging.md](logging.md#files-and-budget)); a new client also gets the alerts
still active, and `alert` {code, message, active: false} ends one.

## Speech output
`jarvis_agent.speech.SpeechQueue` implements Speaking.
- **Producers** call sync `begin_turn`/`feed`/`end_turn`/`say`; they never await TTS.
- **Segmentation:** text is cut at sentence ends (and clauses in long sentences), so TTS
  starts before the reply is complete. The next chunk is synthesized while one plays.
- **Barge-in:** `interrupt()` stops the sink, cancels in-flight TTS and drops all queued
  turns; chunks carry a turn id, so stale audio never plays.
- **Backpressure:** pending text chunks and in-flight turns are both bounded; when full,
  the new chunk or turn is dropped and logged (a dropped turn reports `interrupted`)
  rather than blocking the loop. Audio output is the `AudioSink` seam (Pi speaker later).
