# 0023. Streaming speech-to-text: transcribe at pauses, end the turn with Smart Turn
Status: Proposed (proposed by the agent on #295; the user decides). Date: 2026-12-13.

## Context
Today a turn is transcribed only after it ends: WebRTC VAD (ADR 0016) waits
`end_silence_ms` (800) of silence, then the whole WAV goes to speaches (faster-whisper
`base.en`, int8, Pi CPU, #286) in one request. So every turn pays the silence wait plus the
STT of the whole utterance, and the threshold trades latency against cutting the user off
mid-sentence (ADR 0014; the re-press of #294 is the manual repair). #295 wants partial
transcripts while the user speaks, an end of turn decided by meaning rather than silence
alone, and an early start on a stable partial that is cancelled if the user goes on.

Constraints: Python agent on a Pi 5 CPU (aarch64, Python 3.14) that Ollama shares, or the
Hailo-10H (#285, shared with the LLM); the hot path never blocks; open licences; **English
and Danish** (the user is Danish; today's `base.en` is English-only).

Numbers below are published or community figures, not measured on our Pi.

## Options: speech-to-text
| Option | How partials come | Latency (published) | Accuracy EN / DA | Licence |
|---|---|---|---|---|
| **A. Batch Whisper via speaches (today)** | none, one request at the end | base.en: about 1 s for a 5 s command expected, unmeasured ([models.md](../models.md)) | DA (FLEURS WER, multilingual): tiny 82.0, base 57.6, small 32.8, medium 19.5, large-v2 13.8 [1] | MIT |
| **B. Whisper per pause (recommended)** | the segment since the last pause is transcribed at each short pause, prompted with the text so far | each audio second transcribed once (same total work as A, done while the user speaks); only the last segment is left at the end | as A, minus some context at segment edges (measure) | MIT |
| C. LocalAgreement-2 ([whisper_streaming](https://github.com/ufal/whisper_streaming), Machacek et al. 2023) | re-decode the growing buffer every chunk (about 1 s), confirm the prefix two runs agree on | 3.3 s with large-v2 on a GPU [2]; on a Pi CPU every second is decoded several times | as A | MIT; the author calls it outdated, replaced by SimulStreaming [2] |
| D. speaches Realtime API (`/v1/realtime?intent=transcription`) | `...transcription.completed` after its own server VAD sees speech stop [3] | as A plus its VAD | as A | MIT |
| E. whisper.cpp `stream` | sliding window re-decode (`--step`, `--length`) | Pi 5: tiny faster than real time, base about real time (community) [4] | as A | MIT |
| F. Moonshine v2 streaming | true streaming encoder | 50/148/258 ms (tiny/small/medium) after end of speech, on an M3, no Pi numbers in the paper [5]; vendor-quoted Pi 5: 237/527/802 ms [6] | EN WER 12.0/7.84/6.65 [5]; **no Danish**; non-English models are non-commercial [6] | MIT (English) |
| G. sherpa-onnx streaming zipformer | true streaming transducer | real time on a Pi 4 per the docs, RTF 0.04-0.125 on x86 [7] | EN only for the small models; **no Danish streaming model** | Apache-2.0; cp314 aarch64 wheel exists (2.0.4, checked) |
| H. Vosk/Kaldi | streaming | real time on a Pi | below modern models; **no Danish model** [8] | Apache-2.0 |
| I. NVIDIA Parakeet TDT 0.6B v3 (sherpa-onnx int8) | offline; chunked streaming in NeMo | RTF 0.03-0.09 on desktop CPUs, Pi 5 unknown; 640 MB int8 [9] | **DA 18.4** (FLEURS), 25 European languages [10]; Canary-1B-v2 same languages, larger | CC-BY-4.0 |
| J. Whisper on the Hailo-10H (hailo-apps) | none, 10 s window | base 0.4-0.8 s, small 1-2 s for a short sentence, almost no CPU [11] | multilingual tiny/base, `tiny.en` [12] | needs #285; NPU shared with the LLM |

Reading: Whisper is not a streaming model (it encodes a 30 s window), so streaming Whisper
means decoding again and again (C, E) or cutting the audio well (B). The real streaming
engines (F, G, H) have no Danish. Danish needs at least Whisper small (32.8) or Parakeet v3
(18.4); Whisper base (57.6) is unusable for Danish.

## Options: end of turn
| Option | Input | Cost | Danish | Licence |
|---|---|---|---|---|
| Silence threshold (today) | VAD frames | none | yes | - |
| **Smart Turn v3 (Pipecat, recommended)** | the turn's audio (last 8 s), prosody and words | 8 MB int8 ONNX, about 12 ms on a modern CPU, 60 ms on a small cloud CPU [13] | yes, 23 languages [14] | BSD-2-Clause, code and weights [14] |
| LiveKit turn detector | the transcript text | about 25 ms CPU, about 400 MB RAM (multilingual) [15] | no (14 languages) | LiveKit Model License (weights) |
| Ask the local LLM "is this complete?" | text | an LLM call per pause, on the hot path, against Ollama | yes | - |
| Text heuristics (trailing "and"/"og", Whisper's final punctuation) | text | none | per language | - |

## Decision (proposed)
1. **End of turn: Smart Turn v3 on a short pause, silence as the fallback.** When the VAD
   sees a short pause (`pause_ms`, start at 250), the turn's audio goes to Smart Turn
   (in a thread, not on the event loop). "Complete" ends the turn now; "incomplete" keeps
   listening, and `end_silence_ms` (raised to about 1500-2000) still ends it. Behind a
   `TurnDetector` interface next to `Vad` in `jarvis_agent.ears`; the model is a catalogue
   entry (ADR 0012, role `turn_detector`). New dependency: `onnxruntime` (cp314 aarch64
   wheel exists, about 23 MB); the Whisper log-mel features are computed with numpy
   (already in the image), not `transformers`. Pairs with Silero VAD (#308), which uses the
   same runtime.
2. **Partials: Whisper per pause (B), through the existing STT backend.** At each pause,
   the audio since the last committed segment (at least about 1 s, else it waits for the
   next pause) is transcribed in a background task with the committed text as the
   `prompt`; the result is committed and sent as a partial. At the end of the turn only the
   tail is transcribed. No new STT engine: it works with speaches today, with any Whisper
   language, and with Hailo's fixed 10 s window later (J). A `[listening]` switch can
   re-transcribe the whole utterance for the final if segmenting costs accuracy (measure).
3. **Early start: prepare on an uncertain pause, never act.** When Smart Turn is unsure (a
   band below its threshold), routing and tool selection may start on the committed text.
   If speech resumes it is cancelled the way a barge-in is (#294's machinery, outcome
   `continued`); if the turn then ends, the prepared route is used. Speaking and tools with
   side effects only start after the turn has ended.
4. **Danish is a separate model choice** (follow-up below): the mechanism above is the same
   for any Whisper model; `base.en` stays the default until Danish is measured.

Why: the biggest cost today is the silence wait and the cut-offs, and Smart Turn fixes
both without any streaming STT, in Danish too, at a few ms per pause. Transcribing per
pause gives live text and leaves only the last phrase for the end, with the same total
CPU as today, while Ollama is idle anyway (the user is still talking). Everything is
behind interfaces, so a true streaming engine can replace step 2 later.

## Alternatives
- **C. LocalAgreement-2 (whisper_streaming, SimulStreaming):** word-level partials, but it
  decodes the same audio many times; on a shared Pi CPU that is several times today's STT
  load, and its author already calls it outdated. Revisit on the NPU.
- **D. speaches Realtime API:** a second VAD we don't control, and it transcribes after
  speech stops, so no earlier text than B. Our pinned `0.9.0-rc.3` would also need checking.
- **E. whisper.cpp `stream`:** a new C++ service with its own re-decoding cost, base only
  about real time on the Pi; nothing B doesn't give through speaches.
- **F. Moonshine v2:** the best English streaming latency and accuracy for its size, but
  English only (other languages non-commercial, no Danish). The candidate for word-level
  English partials if B feels slow.
- **G. sherpa-onnx streaming zipformer:** cheap true streaming, but no Danish and weaker
  accuracy; the final transcript would still need Whisper. Same role as F.
- **H. Vosk:** no Danish, older accuracy.
- **I. Parakeet v3:** the strongest Danish option for its size (18.4 vs Whisper small's
  32.8), but 640 MB, not streaming in sherpa-onnx, CC-BY-4.0 (attribution), Pi speed
  unknown. A candidate for the Danish model choice, not for partials.
- **J. Hailo Whisper:** waits for #285, and the NPU holds the LLM first. B fits it as is.
- **LiveKit turn detector:** no Danish, restrictive model licence, needs a transcript
  first (so it adds STT latency before deciding).
- **LLM completeness check:** an LLM call per pause on the hot path, against Ollama.
- **Text heuristics alone:** per-language rules, brittle; at most a cheap tie-breaker.
- **Keep tuning the silence threshold (A):** the trade-off #295 exists to remove.

## Protocol change (additive, ADR 0008)
`transcript` gains an optional `final: boolean`. `final: false` frames carry the **whole
text so far** (replace, not append: a lost frame does no harm); the last frame of the turn
is `final: true`, and absent means `true`, so typed `say` and today's frames are unchanged.
All frames of a turn carry its `trace_id`. An older app would show every partial as a new
user turn, so **the app is released first** (it replaces the turn's text in place while
`final` is false) and the compatibility record names the first app that understands it.

## To measure on the Pi
- Smart Turn: ms per call on the Pi 5 CPU; false "complete" mid-sentence and missed ends on
  20+ English and 20+ Danish recordings with natural pauses; pick `pause_ms` and threshold.
- Turn latency (end of speech to first reply token) against the VAD-only baseline, from the
  turn spans (#148).
- STT per segment vs whole utterance: latency of the tail and WER difference (`base.en`).
- CPU: STT plus Smart Turn while speaking, with Ollama loaded; temperature.
- Danish WER on the same recordings: Whisper small and medium (multilingual, CPU),
  Parakeet v3 (sherpa-onnx), Hailo Whisper base (after #285).

## Consequences
- New runtime dependency `onnxruntime` and an 8 MB model in the catalogue.
- STT runs during the turn, so the STT backend may see several requests per turn.
- The app's transcript view changes (a live, replaced line), and the app ships first.
- The silence threshold stays, as the fallback; #294's re-press stays as the manual repair.

## Follow-up issues (to create, not created)
1. Semantic end of turn: `TurnDetector` with Smart Turn v3, numpy features, pause trigger,
   silence fallback, catalogue entry, a `measure` mode (agent).
2. Partials: per-pause STT with prompt carry-over, `transcript` `final` in the schema and the
   agent (agent, protocol).
3. Live partial transcript in the app (app, released before 2).
4. Early start on an uncertain pause with cancellation, no side effects before the end
   (agent loop, pairs with tool calling #128).
5. Danish speech-to-text: measure Whisper small/medium and Parakeet v3, add a `language`
   setting and catalogue entries (spike, agent).
6. Turn latency report against the VAD-only baseline (#148 spans).

## Revisit when
Per-pause partials feel too slow (then F or G for English word-level partials), the NPU is
free for STT (#285, then J and maybe C), or Smart Turn misjudges Danish turns on the Pi.

## Sources
1. Whisper paper, Table 13, WER on FLEURS: https://cdn.openai.com/papers/whisper.pdf
2. https://github.com/ufal/whisper_streaming
3. https://speaches.ai/usage/realtime-api/
4. https://thetechabc.com/offline-voice-transcription-on-a-raspberry-pi-5-what-whisper-cpp-can-actually-do/
5. Moonshine v2 paper, Tables 2-3: https://arxiv.org/html/2602.12241v1
6. https://github.com/moonshine-ai/moonshine-v2 and https://modelslab.com/blog/audio-generation/moonshine-vs-whisper-asr-real-time-speech-2026
7. https://k2-fsa.github.io/sherpa/onnx/pretrained_models/online-transducer/zipformer-transducer-models.html
8. https://github.com/alphacep/vosk-space/blob/master/models.md
9. https://k2-fsa.github.io/sherpa/onnx/pretrained_models/offline-transducer/nemo-transducer-models.html and https://deepwiki.com/groxaxo/parakeet-tdt-0.6b-v3-fastapi-openai/1.3-performance-benchmarks
10. https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3
11. https://community.hailo.ai/t/speech-to-text-does-not-work-well-upgrading-to-hailort-5-2-0-using-whisper-small/19003
12. https://github.com/hailo-ai/hailo-apps/blob/main/hailo_apps/python/standalone_apps/speech_recognition/README.md
13. https://www.daily.co/blog/announcing-smart-turn-v3-with-cpu-inference-in-just-12ms/
14. https://github.com/pipecat-ai/smart-turn
15. https://docs.livekit.io/agents/logic/turns/turn-detector/ and https://huggingface.co/livekit/turn-detector
