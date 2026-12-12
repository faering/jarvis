"""``python -m jarvis_agent.tracing [-n N]``: the hot-path cost of one span, per mode.

Logging runs as in production (queue + listener thread) with a throwaway log folder, so
the numbers include the record hand-off but not the write, which happens off the loop.
"""

import argparse
import tempfile
import time

from jarvis_agent import logs, tracing


def _per_span_us(n: int) -> float:
    started = time.perf_counter()
    for _ in range(n):
        with tracing.span("bench", chars=12) as s:
            s.mark("first_token")
    return (time.perf_counter() - started) / n * 1e6


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m jarvis_agent.tracing")
    parser.add_argument("-n", type=int, default=5000, help="spans per mode (default 5000)")
    args = parser.parse_args(argv)
    with tempfile.TemporaryDirectory() as folder:
        logs.configure(logs.LogSettings(dir=folder), stderr=False)
        try:
            results = {}
            with logs.traced():
                tracing.configure(enabled=False)
                results["off"] = _per_span_us(args.n)
                tracing.configure(enabled=True)
                results["on"] = _per_span_us(args.n)
            results["on, outside a turn"] = _per_span_us(args.n)
        finally:
            logs.shutdown()
    for mode, us in results.items():
        print(f"{mode:>20}: {us:7.1f} us per span")
    print(f"{'turn of 10 spans':>20}: {results['on'] * 10 / 1000:7.3f} ms")


if __name__ == "__main__":
    main()
