# 0016. Mic capture with sounddevice, end of turn with WebRTC VAD
Status: Accepted by the user on 2026-12-12 after review (proposed by the agent on #287). Date: 2026-12-12.

## Context
Tap to talk (ADR 0014) needs the agent to record the USB mic and notice when the user has
stopped speaking, in the agent container on a Pi 5 (aarch64, Python 3.14), without a heavy
ML runtime on the hot path. Neither exists in the agent yet.

## Decision
- **Capture: `sounddevice`** (Python bindings to PortAudio, `libportaudio2` in the agent
  image). Imported only when listening starts, so the devcontainer and CI need no PortAudio.
- **Voice activity detection: `webrtcvad-wheels`** (Google's WebRTC VAD, no dependencies,
  wheels for 3.14 on aarch64), behind a `Vad` interface in `jarvis_agent.ears`. Its frame
  decisions are smoothed: speech starts at 80% voiced over 300 ms, the turn ends after
  `[listening] end_silence_ms` of silence.

## Alternatives
- **Silero VAD:** more accurate in noise, but needs torch or onnxruntime plus numpy (hundreds
  of MB). Rejected for now; **the planned upgrade** when room noise or a speaker (barge-in,
  Jarvis 4) makes WebRTC VAD miss turn ends (#308). The `Vad` interface makes it a swap.
- **`pyalsaaudio`:** Linux-only and lower level; PortAudio also runs on the dev machines.
- **VAD on the Hailo-10H:** possible later, depends on the spike #285.

## Consequences
- Two new runtime dependencies in the agent and one system library in its image.
- WebRTC VAD is weaker in noise: a noisy room can keep a turn open until `max_utterance_s`.

## Revisit when
Turns end late or early in real rooms on the Pi (measure with `python -m jarvis_agent.ears`),
or the speaker lands and barge-in needs a better VAD: move to Silero (#308).
