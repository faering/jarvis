"""``python -m jarvis_agent.ears [--wav in.wav] [--out heard.wav]``: listen for one turn.

For tuning on the Pi: it uses the ``[listening]`` config (e.g. ``JARVIS_LISTEN_END_SILENCE_MS``)
and the real mic (or ``--wav``), prints how the turn ended and saves what was heard.
"""

import argparse
import asyncio
import sys
from pathlib import Path

from jarvis_agent.config import ConfigError, load_config
from jarvis_agent.ears.config import ListenSettings
from jarvis_agent.ears.device import MicDevice, SoundDeviceMic, WavMic
from jarvis_agent.ears.source import MicSource
from jarvis_agent.loop.source import Cancel, Utterance


async def listen_once(device: MicDevice, settings: ListenSettings, out: Path | None) -> int:
    source = MicSource(device, settings)
    print(f"listening (end after {settings.end_silence_ms} ms of silence)...", file=sys.stderr)
    source.start_listening()
    try:
        async for event in source.events():
            if isinstance(event, Utterance):
                turn = source.last_turn
                assert turn is not None and event.audio is not None
                print(f"heard {turn.duration_ms} ms, ended by {turn.reason.value}")
                if out:
                    out.write_bytes(event.audio)
                    print(f"saved {out}")
                return 0
            if isinstance(event, Cancel):
                print("nothing heard (timeout or mic error, see the log)")
                return 1
    finally:
        await source.aclose()
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m jarvis_agent.ears", description=__doc__)
    parser.add_argument("--wav", type=Path, help="play this 16 kHz mono WAV instead of the mic")
    parser.add_argument("--out", type=Path, help="save the heard utterance as a WAV")
    args = parser.parse_args(argv)
    try:
        settings = load_config().listening
    except ConfigError as exc:
        print(exc, file=sys.stderr)
        return 1
    device = WavMic(args.wav, realtime=True) if args.wav else SoundDeviceMic(settings.mic_device)
    return asyncio.run(listen_once(device, settings, args.out))


if __name__ == "__main__":
    sys.exit(main())
