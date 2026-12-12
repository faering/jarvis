"""Ears: the mic, voice activity detection and the listening turn (Jarvis 2).

``MicSource`` is the voice loop's ``AudioSource`` for the mic; ``start_listening()`` starts
a turn (tap to talk now, the wake word later). The device (``MicDevice``) and the VAD
(``Vad``) are seams: PortAudio and WebRTC VAD on the Pi, a WAV file and fakes in tests.
"""

from jarvis_agent.ears.config import ListenSettings
from jarvis_agent.ears.device import MicDevice, SoundDeviceMic, WavMic
from jarvis_agent.ears.source import HeardTurn, MicSource
from jarvis_agent.ears.vad import Endpointer, EndReason, Vad, WebRtcVad

__all__ = [
    "EndReason",
    "Endpointer",
    "HeardTurn",
    "ListenSettings",
    "MicDevice",
    "MicSource",
    "SoundDeviceMic",
    "Vad",
    "WavMic",
    "WebRtcVad",
]
