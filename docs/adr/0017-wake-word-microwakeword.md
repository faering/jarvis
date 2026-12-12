# 0017. Wake word with microWakeWord, on the Pi CPU inside the agent
Status: Accepted by the user on 2026-12-13 after review ("Hey Jarvis" for now; proposed by the agent on #290). Date: 2026-12-12.

## Context
Jarvis 2 (Ears) starts a turn by tap to talk (ADR 0014) and then by a wake word (#290). The
detector listens all the time, so it must be open source, run locally at low load on a
Pi 5 CPU in the agent container (aarch64, Python 3.14), have "Jarvis" pre-trained or be
trainable, and its code and model weights must have a licence a public MIT-style repo can
ship. It must share the one USB mic with a tap-to-talk turn.

## Decision
- **Engine: microWakeWord** through `pymicro-wakeword` (Open Home Foundation, Apache-2.0).
  The wheel bundles a TFLite runtime and the "Hey Jarvis" model; the model weights are
  Apache-2.0 too (esphome/micro-wake-word-models NOTICE). Built for ESP32 microcontrollers,
  so a Pi 5 core barely notices it (about 0.2-0.7% of one x86 core in the devcontainer;
  measure on the Pi). New dependencies: `pymicro-wakeword`, `pymicro-features`, `numpy`.
- **Behind a `WakeEngine` interface** (`jarvis_agent.ears.wake`): score audio, reset. The
  engine is imported only when the wake word is on; swapping it is one class.
- **The model is a catalogue entry** (ADR 0012, role `wake_word`, runtime
  `micro_wake_word`): `micro-hey-jarvis`. A custom model (a bare "Jarvis", trained with the
  microWakeWord notebook) is a new entry whose `source` is its `.json` manifest.
- **One capture stream** (`SharedMic`): the detector and the listening turn read the same
  mic; while a turn is listening the detector skips inference and resets after.
- **Off by default** (`[wake_word] enabled = false`) until misses, false accepts and CPU are
  measured on the Pi (`python -m jarvis_agent.ears.measure`). Threshold and cooldown in config.

## Alternatives
- **openWakeWord:** good accuracy and a "hey jarvis" model, but its pre-trained models are
  CC BY-NC-SA 4.0 (non-commercial, share-alike), and the package pins `tflite-runtime`,
  which has no Python 3.14 wheels. Custom models could be trained and licensed ourselves.
- **sherpa-onnx keyword spotting:** open vocabulary, so a bare "Jarvis" without training,
  Apache-2.0 code, wheels for 3.14 aarch64. About 15 MB of native code plus a downloaded
  model, more CPU, and the KWS model's training-data licence needs checking. The runner-up
  if "Hey Jarvis" is not wanted and training a model is not either.
- **Vosk with a one-word grammar:** no training, Apache-2.0, but a 40 MB+ speech model
  running continuously (much more CPU) and more false accepts on similar words.
- **Porcupine (Picovoice):** accurate and has "Jarvis", but closed source and needs an
  access key. Rejected.
- **Snowboy, Mycroft Precise:** unmaintained. Rejected.
- **On the Hailo-10H:** possible later; the NPU is for the LLM first (spike #285).

## Consequences
- Three new runtime dependencies in the agent image (numpy is most of the size, about 40 MB).
- The wake phrase is "Hey Jarvis" until a custom "Jarvis" model is trained and catalogued.
- With the wake word on, the mic stays open; tap to talk then starts without opening it.

## Revisit when
Misses or false accepts measured on the Pi are too high, a bare "Jarvis" is wanted (train a
microWakeWord model, or move to sherpa-onnx), or the speaker lands (echo of Jarvis's own
voice, barge-in) and the detector needs echo cancellation.
