# 0015. Turn tracing: OTel-shaped spans written as log records, no SDK yet
Status: Accepted by the user on 2026-12-12 as an interim choice (proposed by the agent on #148). Date: 2026-12-12.

## Context
Jarvis 2 adds mic capture, STT and later a Hailo LLM backend, and we need per-stage latency
for each turn to hold the latency budget and to compare before/after numbers (#148). Spans
must stay on the Pi next to the logs and share their trace id (ADR 0011); there is no
collector or backend until Faelab has one. The issue asked to check OpenTelemetry Python
on 3.14 first: `opentelemetry-sdk` 1.46.1 supports 3.10-3.15, so the SDK was an option.

## Decision
- A thin in-house helper, `jarvis_agent.tracing`: `span()` context manager, `start_span()`,
  `mark()`, explicit `parent=` across tasks. The trace id is the existing logging
  contextvar; parents nest through a second contextvar.
- Each finished span is one log record (logger `span`) with the OTel span fields (trace id,
  span id, parent id, name, start, duration, status, attributes). It goes through the
  non-blocking logging queue into the daily file, so place, budget, retention and the
  `jarvis-logs --turn` filter are the logs'. `jarvis-logs timeline` renders a waterfall.
- On by default; `[logging] tracing = false` or `JARVIS_TRACING=off` turns it off.

## Alternatives
- **OpenTelemetry SDK + a file exporter:** standard API and ready for OTLP, but with no
  collector its processors and exporters go unused, it keeps its own context (a custom id
  generator would be needed to reuse our trace ids), and it adds three packages to the image.
- **A separate span file (JSON Lines):** machine-first, but a second format, a second
  budget for the prune and watcher, and no shared `--turn` view.
- **Durations as attributes on existing log lines:** no new API, but no hierarchy and no
  consistent stage names.

## Consequences
- About 8-15 extra INFO lines per turn in the agent log; at the daily cap (WARN only) spans
  stop with the other INFO lines.
- A WebSocket `say` trace has two roots (`ws.request`, then `turn`): the loop only gets the
  trace id, not the request's span.
- New stages (wake word, capture, VAD in #287) add spans with the same API.

## Revisit when
- Faelab runs a collector: switch to the OTel SDK with an OTLP exporter (the field mapping
  is one to one), or have the collector parse the `span` lines.
- Span volume shows up in `jarvis-logs usage`, or per-span cost on the Pi is not negligible.
