"""Ears: the mic, voice activity detection and the listening turn (Jarvis 2).

``MicSource`` is the voice loop's ``AudioSource`` for the mic; ``start_listening()`` starts
a turn (tap to talk, or the wake word: ``ears.wake``). Both read one capture stream
(``SharedMic``). The device (``MicDevice``), the VAD (``Vad``) and the wake word engine
(``WakeEngine``) are seams: PortAudio, WebRTC VAD and microWakeWord on the Pi, a WAV file and
fakes in tests.
"""

from jarvis_agent.ears.config import ListenSettings, WakeWordSettings
from jarvis_agent.ears.device import MicDevice, SoundDeviceMic, WavMic
from jarvis_agent.ears.source import HeardTurn, MicSource
from jarvis_agent.ears.stream import SharedMic
from jarvis_agent.ears.vad import Endpointer, EndReason, Vad, WebRtcVad

__all__ = [
    "EndReason",
    "Endpointer",
    "HeardTurn",
    "ListenSettings",
    "MicDevice",
    "MicSource",
    "SharedMic",
    "SoundDeviceMic",
    "Vad",
    "WavMic",
    "WakeWordSettings",
    "WebRtcVad",
]
