# Logging

One log format and one set of levels for every Jarvis component (agent, app, deploy
scripts) and for Faelab to adopt. Plain text for people; every field maps to the
[OpenTelemetry log data model](https://opentelemetry.io/docs/specs/otel/logs/data-model/),
so a collector can ingest the files later. Decision: [ADR 0011](adr/0011-log-format-and-levels.md).

## Line format

```
[<timestamp>] [<LEVEL>] [<component>] [<logger>] [<turn>] <message>  <key>=<value> ...
```

| Slot | Content | OTel field |
|------|---------|------------|
| timestamp | UTC, millisecond precision: `2026-09-27 15:44:38.123Z` | `Timestamp` |
| LEVEL | `TRACE` `DEBUG` `INFO ` `WARN ` `ERROR` `FATAL`, padded to 5 | `SeverityText` (+ `SeverityNumber`) |
| component | `agent`, `app`, `deploy`, … (Faelab: its own names) | resource `service.name` |
| logger | where in the code, dotted: `voice.stt`, `speech.tts`, `presence` | instrumentation scope name |
| turn | first 8 hex chars of the trace id, or `--------` | `TraceId` |
| message | one line, human-readable; newlines escaped as `\n` | `Body` |
| attributes | two spaces, then `key=value` pairs | `Attributes` |

- **Attribute keys** are `snake_case`, dotted for OTel semantic conventions (`error.type`,
  `http.route`). Values containing a space, `=` or `"` are double-quoted with `\"` and `\\`
  escaped.
- **ERROR and FATAL** add indented continuation lines (4 spaces): `at <file>:<line> in
  <function>`, then the stack trace. A line that doesn't start with `[` belongs to the record
  above it.
- **The full trace id** (32 hex, W3C) is logged once, as `trace_id=` on the line that starts
  a turn or request; every later line of that turn carries its 8-char prefix.
- **A header line** is written whenever a process opens its file:
  `... [INFO ] [agent] [log] [--------] log opened  service.version=0.2.0 pid=1`.

### Examples

[`logging-examples.log`](logging-examples.log) is the shared test fixture: every writer's
formatter and the `jarvis-logs` parser are tested against it. Extend it with any new edge case.

```
[2026-09-27 15:44:38.101Z] [INFO ] [agent] [voice.loop] [4bf92f35] turn started  trace_id=4bf92f3577b34da6a3ce929d0e0e4736 source=wake_word
[2026-09-27 15:44:38.435Z] [DEBUG] [agent] [voice.stt] [4bf92f35] transcribed  duration_ms=312 chars=27
[2026-09-27 15:44:39.301Z] [WARN ] [agent] [routing] [4bf92f35] slow first token, falling back  backend=local latency_ms=2100
[2026-09-27 15:44:39.310Z] [INFO ] [app] [presence] [4bf92f35] state changed  state=thinking
[2026-09-27 15:44:40.002Z] [ERROR] [agent] [speech.tts] [4bf92f35] synthesis failed  error.type=TimeoutError
    at jarvis_agent/speech/tts.py:88 in synthesize
    Traceback (most recent call last): ...
[2026-09-27 16:02:11.740Z] [WARN ] [deploy] [rollback] [--------] health check failed, rolling back  attempt=2
```

## Levels

Following [dash0: log levels](https://www.dash0.com/knowledge/log-levels) and the OTel
severity numbers. On a single-user device, "action" means what Jarvis does.

| Level | When to use | Action | SeverityNumber |
|-------|-------------|--------|----------------|
| TRACE | Granular execution flow (loop steps, large payloads) | None | 1 |
| DEBUG | Diagnostic state for specific contexts | None | 5 |
| INFO | A standard business or operational event occurred | None | 9 |
| WARN | Functioning, but with degradation risk | Daily summary; Jarvis offers to file an issue | 13 |
| ERROR | A request or operation failed; the app still runs | Jarvis tells you on spikes/trends | 17 |
| FATAL | Cannot start, or must terminate immediately | Alert immediately, from outside the dying process (#65) | 21 |

Per runtime:

| Runtime | TRACE | DEBUG | INFO | WARN | ERROR | FATAL |
|---------|-------|-------|------|------|-------|-------|
| Python `logging` | custom level 5 | `DEBUG` | `INFO` | `WARNING` | `ERROR` | `CRITICAL` |
| TS (app) | `trace` | `debug` | `info` | `warn` | `error` | `fatal` (logs, then exits) |
| Rust `log` | `trace!` | `debug!` | `info!` | `warn!` | `error!` | `error!` + exit, text `FATAL` |
| bash | `log TRACE` | `log DEBUG` | `log INFO` | `log WARN` | `log ERROR` | `log FATAL` + `exit` |

The text is always the OTel name (`WARN`, `FATAL`), never `WARNING` or `CRITICAL`.

- **Defaults:** INFO in production, DEBUG in dev; levels are set per logger in config
  (ADR 0007). TRACE is never on by default.
- **Never logged:** secrets, tokens, API keys, auth headers, user audio. User text (what
  you said, what Jarvis replied) appears only at TRACE.

## Agent configuration

The `[logging]` section of the agent config ([ADR 0007](adr/0007-layered-config-and-capabilities.md)); env
wins over the file, and an empty env var counts as unset.

| Key | Env | Default | Meaning |
|-----|-----|---------|---------|
| `dir` | `JARVIS_LOG_DIR` | unset | Log folder (`/var/log/jarvis` on the Pi). Unset: stderr only |
| `level` | `JARVIS_LOG_LEVEL` | `INFO` (`DEBUG` in the `dev` profile) | Root level; OTel or Python names |
| `levels` | | `{}` | Level per logger, by the name in the line |
| `daily_cap_mb` | | `500` | Per-day file cap in MiB |
| `tracing` | `JARVIS_TRACING` | `true` | Write turn spans (see [Tracing](#tracing)); `off` / `false` disables |
| `budget_gb` | | `20` | Folder budget in GiB (for the watcher) |
| `alert_pct` | | `80` | Watcher alerts at this % of a budget |
| `clear_pct` | | `70` | ... and again only after dropping below this % |
| `watch_interval_s` | | `60` | Seconds between watcher checks |

```toml
[logging]
level = "INFO"

[logging.levels]
"loop.voice" = "DEBUG"   # the logger slot as it appears in the line
"uvicorn.access" = "INFO" # default WARN, so the health check stays out
```

- **In code:** `log = logging.getLogger(__name__)`; attributes via
  `log.info("transcribed", extra=kv(duration_ms=312))` (`from jarvis_agent.logs import kv`);
  TRACE via `log.log(TRACE, ...)`. Each voice turn and `say` request runs under a trace id;
  its frames carry `trace_id`.
- **Dev:** `JARVIS_LOG_DIR=logs uv run python -m jarvis_agent` (from `agent/`) writes
  `agent/logs/jarvis-agent-YYYY-MM-DD.log` (git-ignored).

## Files and budget

- **Where:** `/var/log/jarvis/jarvis-<component>-YYYY-MM-DD.log` on the Pi, one file per
  component per UTC day (`logs/` in the repo in dev, git-ignored). Each component also
  writes the same lines to stderr, so crashes before logging starts still reach the journal.
- **Access:** the folder is `root:jarvis-log`, mode `2775`; files are `0640`. The agent
  container (`group_add` of the group's fixed GID **2750**), the app's user (your login, which
  runs the display) and the root deploy scripts write there; the `deploy` SSH user does not.
  `scripts/pi/setup.sh` creates the group and folder; the app gets `JARVIS_LOG_DIR` from
  `/etc/environment.d/60-jarvis-logs.conf`.
- **Bash:** scripts log through `scripts/lib/log.sh` (installed root-owned to
  `/usr/local/lib/jarvis/log.sh`): `log WARN rollback "health check failed" attempt=2`.
  Root scripts source it only when root owns it, and it never writes through a symlink.
- **Retention:** 90 days.
- **Budget:** 20 GiB for the folder; 500 MiB per component per day. Set generously on the
  256 GB card so nothing useful is dropped; revisit once `jarvis-logs usage` shows real
  daily and monthly volumes. At the daily cap a
  writer keeps only WARN and above and logs one ERROR saying so; at 110% it stops writing
  until the next day.
- **Pruning:** `jarvis-logs prune` (hourly `jarvis-logs-prune.timer`, as a throwaway user
  with only the log group) deletes files older than 90 days, then the oldest files until the
  folder is under budget. It touches only `jarvis-*-YYYY-MM-DD.log` files and never today's
  (they're open, so deleting frees nothing). `--dry-run` shows what it would delete.
- **Watcher:** the agent checks the folder every minute (`jarvis_agent.logs.watch`, off
  the event loop). At **80%** of the folder budget, or of a component's file for today vs.
  the daily cap, it logs a WARN (`log budget at 80%`) and sends an `alert` (`log_budget`)
  to the app, which shows it as a banner, top left on every screen (spoken too once the
  notification policy, #71, lands). The app logs it at WARN; one dismissed stays hidden
  until it ends. A client that connects later still gets it (shown once). Once usage has dropped below 70% it
  sends the same alert with `active: false`, so the app drops the banner, and that budget
  can alert again. Off when `dir` is unset.

## Reading logs

`jarvis-logs` merges every component's files into one timeline (continuation lines stay
with their record) and filters them:

```bash
jarvis-logs --since 1h                      # everything from the last hour
jarvis-logs --turn 4bf92f35                 # one turn, across agent and app
jarvis-logs --level WARN --component agent  # WARN and above from the agent
jarvis-logs -f                              # last 10 records, then follow, like tail -f
jarvis-logs --local --since 1h              # timestamps in local time: 19:45:27.333+02:00
jarvis-logs usage                           # size per component per day and month, vs budget
```

`--since` takes `30m`, `1h`, `2d` or an ISO time (UTC unless it has an offset; local time
with `--local`); `--local` shows each timestamp in the system time zone with its offset
(DST-aware; the files stay UTC, it changes only the display); `--turn`
takes the 8-char id or the full trace id; `-n N` keeps the last N records; `--dir` defaults
to `$JARVIS_LOG_DIR`, else `/var/log/jarvis`.

### Jarvis reads its logs

The `read_logs` tool (#127, [tool calling](adr/0019-llm-tool-calling.md)) lets the model answer
"what went wrong just now?": `read_logs(component?, level?, since?, turn?, contains?, limit?)`
(defaults: all components, `WARN` and above, `1h`, 8 lines; `since` at most `7d`).

- **Source: the log folder, not the journal.** The agent container already mounts
  `/var/log/jarvis` (`[logging] dir`) and every component writes its records there, so no
  journal mount or helper service is needed. A container that dies before logging starts
  is only in the journal (`journalctl` on the Pi).
- **Reader:** `jarvis_agent.logs.read`, the `jarvis-logs` parser in the agent (the script
  isn't in the image; a test keeps both parsers in step on the shared fixture).
- **Read-only and bounded:** no path argument; only regular `jarvis-*-YYYY-MM-DD.log` files
  in the folder, opened with `O_NOFOLLOW`; at most 4 MiB read per call, from the newest
  end, off the event loop.
- **Result:** counts per level, then the newest matching records, one short line each,
  within the 2000-char tool result. TRACE is never read; secrets are redacted again.
- **Sensitive:** refused until the confirmation flow exists, since pattern redaction can't
  promise that nothing private gets through and the model may run on a remote endpoint.

## Tracing

Answers "why was that answer slow?". Each voice turn and each WebSocket request is a trace
(its `trace_id` is the turn's), with one span per stage, on the
[OTel trace data model](https://opentelemetry.io/docs/specs/otel/trace/api/#span) but
written by a small in-house helper ([ADR 0015](adr/0015-turn-tracing-spans-in-the-log.md)).
A finished span is one `INFO` record of logger `span`, so it shares the log file, budget,
retention and `--turn` filter, and is written off the hot path by the logging thread:

```
[2026-09-27 15:44:38.912Z] [INFO ] [agent] [span] [4bf92f35] llm  span_id=00f067aa0ba902b7 parent_id=53995c3f42cd8ad8 start=2026-09-27T15:44:38.402113Z duration_ms=509.8 status=ok provider=llm layer=cpu model=qwen2.5-1.5b first_token_ms=212.4 chars=48
```

- **Fields:** `span_id`, `parent_id` (none on a root), `start` (UTC, microseconds),
  `duration_ms`, `status` (`ok`, `error` + `error.type`, `cancelled` on a barge-in), then
  the span's own attributes. The line's timestamp is when the span ended.
- **Spans:** `turn` (root: wake or utterance until Idle; `source`, `outcome`), `stt`,
  `route`, `llm` (`provider`, `layer`, `model`, `first_token_ms`, `chars`; with tools on,
  one per round with `tools` offered and `tool_calls` made), `tool` per tool call (`tool`,
  `outcome`, `chars`), `heavy_llm`,
  `tts` and `playback` per spoken chunk, `ws.request` per WebSocket frame, `wake` per wake
  word detection (`model`, `score`, `threshold`, `started`; its turn continues the trace).
  An offloaded reply spoken later is a second `turn` root (`source=offloaded`) in the same
  trace.
- **In code:** `with tracing.span("vad", frames=n) as s: ...; s.set(k=v)`;
  `s.mark("first_token")` records `first_token_ms`. Parents nest through the context,
  so asyncio tasks inherit them; work in another task takes `parent=tracing.current()`.
  Outside a turn, or with tracing off, spans are free no-ops.
- **Cost:** about 20 us per span on the hot path in the devcontainer (`python -m
  jarvis_agent.tracing` measures it), under 0.3 ms for a turn's spans.
- **Read a turn:** `jarvis-logs timeline 4bf92f35` prints its spans as a waterfall
  (offset and duration in ms, children indented).
