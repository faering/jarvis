# Models

Every model Jarvis knows is in [`catalogue.toml`](../agent/src/jarvis_agent/models/catalogue.toml)
([ADR 0012](adr/0012-model-catalogue.md)). A device picks one per role; the playground
tries models first. Results go in [`experiments/`](experiments/).

## Playground on the Pi
Needs agent ≥ 0.4.0 for `ollama:<name>` (check: `curl -s 127.0.0.1:8000/version`).
```sh
# a lab Ollama next to the deployment; its models survive in the volume
docker run -d --name ollama-lab --network jarvis-net -v ollama-lab:/root/.ollama ollama/ollama:0.34.3
docker start ollama-lab          # after a reboot (it doesn't restart by itself)
docker rm -f ollama-lab          # when done (models stay in the ollama-lab volume)

# shorthand for this shell
m() { docker exec -it jarvis-agent-1 python -m jarvis_agent.models "$@"; }
LAB="--base-url http://ollama-lab:11434/v1"

m list                                   # the catalogue, and this device's model per role
m pull ollama:gemma3:1b $LAB             # download (any Ollama model: ollama:<name>)
m pull faster-whisper-tiny-en            # a speaches (STT) model, into the Pi's speaches
m pull --assigned                        # the models this device uses (the deploy runs this)
m chat ollama:gemma3:1b $LAB             # talk to it; /reset, /quit
m bench ollama:gemma3:1b ollama:llama3.2:3b $LAB                                  # compare
docker exec jarvis-agent-1 python -m jarvis_agent.models bench \
  ollama:gemma3:1b ollama:llama3.2:3b --base-url http://ollama-lab:11434/v1 --markdown > bench.md
```
In dev: `cd agent`, `docker compose up -d ollama`, then
`JARVIS_RUNTIME_OLLAMA_URL=http://ollama:11434/v1 uv run python -m jarvis_agent.models …`.

## Speech-to-text on the Pi
The Pi stack runs speaches (faster-whisper) on the CPU, STT only: no TTS voice until the Pi
has a speaker. The `home` profile uses **`faster-whisper-base-en`** (Whisper base.en, int8),
the same model as dev (#286). Why that size, on a Pi 5 CPU, which Ollama shares:
- `tiny.en` (39M) is the fastest but makes noticeably more mistakes on short commands and
  names. It's in the catalogue as the fallback (`faster-whisper-tiny-en`).
- `base.en` (74M) is expected to transcribe a 5 s command in about a second, warm.
- `small.en` (244M) and larger are expected to need several seconds per command: too slow
  for the hot path.

These are expectations, not measurements. Measure on the Pi, warm (the second run), and
record the result in a dated note in [`experiments/`](experiments/):
```sh
arecord -l                                            # the USB mic's card number
arecord -D plughw:<card>,0 -f S16_LE -r 16000 -c 1 -d 5 /tmp/cmd.wav   # say a command
docker cp /tmp/cmd.wav jarvis-speaches-1:/tmp/cmd.wav
stt() { docker exec jarvis-speaches-1 curl -s -o /dev/null -w '%{time_total}s\n' \
  -F file=@/tmp/cmd.wav -F model="$1" http://127.0.0.1:8000/v1/audio/transcriptions; }
stt Systran/faster-whisper-base.en; stt Systran/faster-whisper-base.en      # cold, warm
docker exec jarvis-speaches-1 curl -s -F file=@/tmp/cmd.wav \
  -F model=Systran/faster-whisper-base.en http://127.0.0.1:8000/v1/audio/transcriptions
m pull faster-whisper-tiny-en                          # to compare (m: see above)
stt Systran/faster-whisper-tiny.en; stt Systran/faster-whisper-tiny.en
```
Under 1.5 s warm for a 5 s command keeps base.en; otherwise switch `home` to tiny.en. STT may
later move to the Hailo-10H (spike #285); that would be a new catalogue entry and runtime.

## Wake word
`micro-hey-jarvis` (microWakeWord, ADR 0017) runs inside the agent on the Pi CPU and
listens for **"Hey Jarvis"**. It is off until measured; turn it on with
`[wake_word] enabled = true` (or `JARVIS_WAKE_WORD=on`). `threshold` (empty = the model's
0.97; `JARVIS_WAKE_THRESHOLD`) trades misses against false accepts; `cooldown_s` (2) keeps
one "Hey Jarvis" one turn. Measure on the Pi with the agent's wake word off (it holds the
mic otherwise) and record the result in a dated note in [`experiments/`](experiments/):
```sh
a() { docker exec -it jarvis-agent-1 "$@"; }
a python -m jarvis_agent.ears.measure live --seconds 600   # CPU %, and what it hears
# recordings: 20+ clips of "Hey Jarvis" (different voices, distances), 1 h+ without it
mkdir -p wake other
for i in $(seq -w 1 20); do arecord -D plughw:<card>,0 -f S16_LE -r 16000 -c 1 -d 3 wake/$i.wav; done
arecord -D plughw:<card>,0 -f S16_LE -r 16000 -c 1 -d 3600 other/room-tv.wav
docker cp wake jarvis-agent-1:/tmp/wake && docker cp other jarvis-agent-1:/tmp/other
a python -m jarvis_agent.ears.measure files --wake /tmp/wake --other /tmp/other
```
`live`: say "Hey Jarvis" N times (misses = N minus detections), then leave it with the TV or
talk for false accepts; ignore the first CPU line (startup). `files` prints misses and
false accepts per hour per threshold, and the CPU per second of audio. Aim for under 1 false
accept per hour and under 10% misses; pick the threshold from the table. A bare "Jarvis"
needs a model trained with the [microWakeWord notebook](https://github.com/OHF-Voice/micro-wake-word),
catalogued with `source` = its `.json` manifest.

## Reading `bench`
| Column | Meaning |
|---|---|
| LOAD s | cold model load (bench unloads first; `--warm` skips that) |
| FIRST TOKEN s | median time to the first word |
| TOK/S | median generation speed (`~` = approximate, non-Ollama) |
| IN MEMORY | size loaded |
| CPU °C | before → after; around 80 °C the Pi throttles |

Thinking models answer without thinking unless `--think`. `--markdown` adds every answer.
Prompts: [`bench_prompts.toml`](../agent/src/jarvis_agent/models/bench_prompts.toml) (or `--prompts file.toml`).

## Tool calling: which model picks tools reliably?
Tool calling ([ADR 0018](adr/0018-llm-tool-calling.md)) is off for a model until it is
measured. `tools` offers the built-in tools as the voice loop does and scores each model's
first choice on [`tool_prompts.toml`](../agent/src/jarvis_agent/models/tool_prompts.toml):
half the prompts need a tool, half need none.
```sh
m tools qwen2.5-1.5b --runs 3                       # m: see "Playground on the Pi"
m tools ollama:qwen2.5:3b ollama:llama3.2:3b $LAB --runs 3
```
ACCURACY = right tool, or none when none was asked for. FALSE CALL (a tool nobody asked
for) is the worst on the hot path: the window minimizes mid-chat. A model without tool
support counts as ERROR (Ollama answers 400). Record the result in
[`experiments/`](experiments/); if a model is good enough, set `tools = true` on it in the
catalogue (or `[tools] enabled = "on"` on one device, `JARVIS_TOOLS=on`).

## Use a model on a device
Add it to the catalogue, then in the device profile:
```toml
[models]
llm = "qwen2.5-1.5b"
stt = "faster-whisper-base-en"
[runtimes.ollama]
base_url = "http://ollama:11434/v1"
[runtimes.speaches]
base_url = "http://speaches:8000/v1"
```
`models pull --assigned` (and so the deploy) downloads Ollama and speaches models.
Or env: `JARVIS_MODEL_LLM=<id>`, `JARVIS_RUNTIME_OLLAMA_URL=<url>`.
