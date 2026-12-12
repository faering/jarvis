"""``python -m jarvis_agent.ears.measure``: misses, false accepts and CPU load of the wake word.

    files --wake DIR --other DIR   score recordings: misses and false accepts per threshold
    live [--seconds N]             the real mic: say "Hey Jarvis", count what it hears, CPU %

``files`` takes 16 kHz mono 16-bit WAVs: in ``--wake`` one clip per "Hey Jarvis" (a miss is
a clip that never scores above the threshold), in ``--other`` long recordings without it
(the room, the TV, talking; every detection is a false accept). It prints a row per
threshold and the CPU time per second of audio. ``live`` prints each detection and, every
``--every`` seconds, this process's CPU load (capture plus detector). Run it with the agent's
wake word off, or the agent holds the mic. Recipe: docs/models.md "Wake word".
"""

import argparse
import asyncio
import logging
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from jarvis_agent.config import ConfigError, load_config
from jarvis_agent.ears.config import WakeWordSettings
from jarvis_agent.ears.device import CHUNK_MS, SAMPLE_RATE, SAMPLE_WIDTH, SoundDeviceMic, read_pcm
from jarvis_agent.ears.wake import WakeEngine, WakeWordDetector, build_engine
from jarvis_agent.models import load_catalogue

CHUNK_BYTES = SAMPLE_RATE * CHUNK_MS // 1000 * SAMPLE_WIDTH
TAIL = b"\x00" * (SAMPLE_RATE * SAMPLE_WIDTH)  # 1 s of silence after a clip: let it finish
THRESHOLDS = (0.5, 0.6, 0.7, 0.8, 0.9, 0.95, 0.97, 0.99)


@dataclass
class Scored:
    """One recording's per-chunk scores, and the CPU time scoring it took."""

    path: Path
    scores: list[float]
    cpu_s: float

    @property
    def audio_s(self) -> float:
        return len(self.scores) * CHUNK_MS / 1000


def score_file(engine: WakeEngine, path: Path, *, tail: bytes = b"") -> Scored:
    """Score a WAV from a fresh engine state, one ``CHUNK_MS`` chunk at a time (as the mic
    delivers it)."""
    engine.reset()
    pcm = read_pcm(path) + tail
    started = time.process_time()
    scores = [engine.score(pcm[i : i + CHUNK_BYTES]) for i in range(0, len(pcm), CHUNK_BYTES)]
    return Scored(path, scores, time.process_time() - started)


def count_accepts(scores: Sequence[float], threshold: float, cooldown_s: float) -> int:
    """Detections in a score timeline, as the detector counts them (with its cooldown)."""
    cooldown = round(cooldown_s * 1000 / CHUNK_MS)
    accepts, quiet = 0, 0
    for score in scores:
        if quiet > 0:
            quiet -= 1
        elif score > threshold:
            accepts += 1
            quiet = cooldown
    return accepts


def report(
    wake: list[Scored],
    other: list[Scored],
    thresholds: Sequence[float],
    configured: float,
    cooldown_s: float,
) -> str:
    hours = sum(s.audio_s for s in other) / 3600
    lines = [
        f"{len(wake)} wake clips, {hours * 60:.1f} min of other audio, cooldown {cooldown_s} s",
        f"{'threshold':>10}  {'misses':>14}  {'false accepts':>13}  {'per hour':>8}",
    ]
    for t in sorted({*thresholds, configured}):
        missed = sum(1 for s in wake if max(s.scores, default=0.0) <= t)
        accepts = sum(count_accepts(s.scores, t, cooldown_s) for s in other)
        miss = f"{missed}/{len(wake)} ({missed / len(wake):.0%})" if wake else "-"
        per_hour = f"{accepts / hours:.2f}" if hours else "-"
        mark = "  <- config" if t == configured else ""
        lines.append(f"{t:>10.2f}  {miss:>14}  {accepts:>13}  {per_hour:>8}{mark}")
    scored = wake + other
    audio_s = sum(s.audio_s for s in scored)
    if audio_s:
        cpu = sum(s.cpu_s for s in scored) / audio_s
        lines.append(f"CPU: {cpu * 1000:.1f} ms per second of audio ({cpu:.1%} of one core)")
    return "\n".join(lines)


def _wavs(folder: Path | None) -> list[Path]:
    return sorted(folder.glob("*.wav")) if folder else []


def files(engine: WakeEngine, args: argparse.Namespace, settings: WakeWordSettings) -> int:
    wake = [score_file(engine, p, tail=TAIL) for p in _wavs(args.wake)]
    other = [score_file(engine, p) for p in _wavs(args.other)]
    if not wake and not other:
        print("no WAV files found (--wake DIR and/or --other DIR)", file=sys.stderr)
        return 1
    configured = settings.threshold or engine.default_threshold
    print(report(wake, other, args.thresholds or THRESHOLDS, configured, settings.cooldown_s))
    return 0


async def live(engine: WakeEngine, args: argparse.Namespace, mic_device: str | None) -> int:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")  # mic errors
    settings = WakeWordSettings(enabled=True, threshold=args.threshold)
    detector = WakeWordDetector(SoundDeviceMic(mic_device), engine, settings, paused=lambda: False)
    started_wall, started_cpu = time.monotonic(), time.process_time()

    def heard(trace_id: str | None) -> bool:
        print(f"{time.monotonic() - started_wall:8.1f} s  heard (score {detector.last_score:.3f})")
        return True

    print(f"listening for {args.seconds} s, threshold {detector.threshold}; Ctrl-C stops")
    detector.start(heard)
    try:
        last_wall, last_cpu = started_wall, started_cpu
        while (elapsed := time.monotonic() - started_wall) < args.seconds:
            await asyncio.sleep(min(args.every, args.seconds - elapsed))
            wall, cpu = time.monotonic(), time.process_time()
            load = (cpu - last_cpu) / (wall - last_wall)
            print(f"{wall - started_wall:8.1f} s  CPU {load:.1%} of one core")
            last_wall, last_cpu = wall, cpu
    finally:
        await detector.aclose()
        wall = time.monotonic() - started_wall
        load = (time.process_time() - started_cpu) / wall
        print(f"{detector.detections} detections in {wall:.0f} s, mean CPU {load:.1%} of one core")
    return 0


def _thresholds(text: str) -> list[float]:
    return [float(t) for t in text.split(",") if t.strip()]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m jarvis_agent.ears.measure", description=__doc__
    )
    parser.add_argument("--model", help="catalogue wake_word model (default: this device's)")
    sub = parser.add_subparsers(dest="command", required=True)
    f = sub.add_parser("files", help="score recordings")
    f.add_argument("--wake", type=Path, help="folder of clips with one wake word each")
    f.add_argument("--other", type=Path, help="folder of recordings without the wake word")
    f.add_argument("--thresholds", type=_thresholds, help="comma-separated, e.g. 0.8,0.9")
    lv = sub.add_parser("live", help="the real mic")
    lv.add_argument("--seconds", type=float, default=300.0)
    lv.add_argument("--every", type=float, default=30.0, help="print the CPU load this often")
    lv.add_argument("--threshold", type=float, help="default: [wake_word] threshold or the model's")
    args = parser.parse_args(argv)
    try:
        config = load_config()
    except ConfigError as exc:
        print(exc, file=sys.stderr)
        return 1
    model = args.model or config.wake_model()
    entry = load_catalogue().model.get(model)
    if entry is None or "wake_word" not in entry.roles:
        print(f"{model!r} is not a wake_word model in the catalogue", file=sys.stderr)
        return 1
    engine = build_engine(entry)
    print(f"model {model} ({entry.source})")
    if args.command == "files":
        try:
            return files(engine, args, config.wake_word)
        finally:
            engine.close()
    if args.threshold is None:
        args.threshold = config.wake_word.threshold
    try:
        return asyncio.run(live(engine, args, config.listening.mic_device))
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
