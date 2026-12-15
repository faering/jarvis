"""The agent runtime: backends, router, speech, state store and the voice loop.

``start_runtime()`` builds everything from the layered config (``load_config()``: profile,
``JARVIS_CONFIG`` file, env), including the ``[models]`` role assignment (#56); ``lifespan``
ties it to the FastAPI app. With a log folder (``[logging] dir``), the log budget watcher
runs too (``jarvis_agent.logs.watch``). Audio output defaults to
``NullSink``: the real speaker sink is Pi hardware. The mic (``MicSource``) is attached
when the ``mic`` hardware is present (or ``[listening] mic_device`` is ``wav:<path>``, a
file as the mic for tests); ``Runtime.start_listening()`` starts a turn. With
``[wake_word] enabled``, the wake word detector shares the mic stream and calls it too.
With tool calling on (``[tools]``, ADR 0019), the loop offers the built-in tools whose
capabilities resolved. With ``[brain] dir``, "note that ..." is saved to the notes vault and,
while every LLM is local, the note tools join them (epic #343). The capability report
(ADR 0007) also becomes the LLM's self-description in the system prompt (#74).

``start_logging()`` configures logging from the ``[logging]`` config section; ``lifespan``
calls it unless the entrypoint (``python -m jarvis_agent``) already did.
"""

import logging
import os
from collections.abc import AsyncIterator, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

from fastapi import FastAPI

from jarvis_agent import logs, tracing
from jarvis_agent.backends import Backends, BackendSettings, build_backends
from jarvis_agent.brain import Brain, BrainSettings, all_local, open_brain
from jarvis_agent.capabilities import Available, CapabilityReport, describe, resolve
from jarvis_agent.config import ConfigError, JarvisConfig, load_config
from jarvis_agent.ears import (
    ListenSettings,
    MicDevice,
    MicSource,
    SharedMic,
    SoundDeviceMic,
    WavMic,
)
from jarvis_agent.ears.wake import WakeEngine, WakeWordDetector, build_engine
from jarvis_agent.hardware import detect
from jarvis_agent.logs import LogSettings, kv
from jarvis_agent.logs.setup import Logging
from jarvis_agent.logs.watch import LogBudgetWatcher
from jarvis_agent.loop import VoiceLoop
from jarvis_agent.loop.voice import DEFAULT_SYSTEM_PROMPT
from jarvis_agent.models import ModelEntry, load_catalogue
from jarvis_agent.routing import Router, build_router
from jarvis_agent.speech import AudioSink, NullSink, SpeechQueue
from jarvis_agent.store import State, StoreSettings, open_state
from jarvis_agent.tools import ToolRegistry, ToolSettings, builtin_tools
from jarvis_agent.tools.notes import note_tools
from jarvis_agent.version import build_info

log = logging.getLogger(__name__)
WAV_MIC = "wav:"  # [listening] mic_device prefix: a WAV file as the mic (#291)
LOG_ENV = ("JARVIS_LOG_DIR", "JARVIS_LOG_LEVEL", "JARVIS_TRACING")


def log_settings(environ: Mapping[str, str] | None = None) -> tuple[LogSettings, list[str]]:
    """The ``[logging]`` config, plus the config's problems if it is invalid: logging then
    still starts, from the logging env vars alone (or the defaults)."""
    env = os.environ if environ is None else environ
    try:
        return load_config(env).logging, []
    except ConfigError as exc:
        problems = exc.problems
    try:
        return load_config({k: env[k] for k in LOG_ENV if k in env}).logging, problems
    except ConfigError as exc:
        return LogSettings(), problems + exc.problems


def start_logging(environ: Mapping[str, str] | None = None) -> Logging:
    settings, problems = log_settings(environ)
    installed = logs.configure(settings, version=build_info()["version"])
    tracing.configure(enabled=settings.tracing)
    if problems:
        log.error(
            "invalid config, logging from env and defaults", extra=kv(problems="; ".join(problems))
        )
    log.info(
        "agent starting",
        extra=kv(
            **{"service.version": build_info()["version"]},
            log_dir=settings.dir or "",
            log_level=settings.level,
            tracing=settings.tracing,
        ),
    )
    return installed


@dataclass
class Runtime:
    backends: Backends
    router: Router
    speech: SpeechQueue
    state: State
    loop: VoiceLoop
    _stack: AsyncExitStack
    mic: MicSource | None = None
    logs: LogBudgetWatcher | None = None
    wake: WakeWordDetector | None = None
    capabilities: CapabilityReport | None = None

    def start_listening(self, trace_id: str | None = None) -> bool:
        """Tap to talk (#288) and the wake word (#290): start a listening turn (under
        ``trace_id``, the wake word's). False if there is no mic or it is already listening."""
        return self.mic.start_listening(trace_id) if self.mic is not None else False

    async def aclose(self) -> None:
        """Shut down in reverse start order: loop, offloaded work, speech, store, clients."""
        await self._stack.aclose()


async def start_runtime(
    *,
    backend_settings: BackendSettings | None = None,
    store_settings: StoreSettings | None = None,
    sink: AudioSink | None = None,
    mic: MicDevice | None = None,
    log_settings: LogSettings | None = None,
) -> Runtime:
    """Build and start everything; if any step fails, what already started is closed.

    Settings not passed in come from ``load_config()``; an invalid config raises
    ``ConfigError`` (listing every problem) before anything starts. ``mic``: the mic device;
    None = the system mic if the config was loaded and the ``mic`` hardware is present.
    """
    config: JarvisConfig | None = None
    if backend_settings is None or store_settings is None or log_settings is None:
        config = load_config()
        backend_settings = backend_settings or config.backend_settings()
        store_settings = store_settings or config.store_settings()
        log_settings = log_settings or config.logging
    async with AsyncExitStack() as stack:
        backends = build_backends(backend_settings)
        stack.push_async_callback(backends.aclose)
        state = await open_state(store_settings)
        stack.push_async_callback(state.aclose)
        speech = SpeechQueue(backends.tts, sink or NullSink())
        speech.start()
        stack.push_async_callback(speech.aclose)
        router = build_router(backends)
        stack.push_async_callback(router.aclose)
        listening = config.listening if config is not None else ListenSettings()
        capabilities = _capabilities(config)
        brain = await open_brain(config.brain if config is not None else BrainSettings())
        if brain is not None:
            stack.callback(brain.close)
        loop = VoiceLoop(
            router,
            speech,
            backends.stt,
            state.memory,
            system_prompt=system_prompt(capabilities),
            continue_window_s=listening.continue_window_s,
            tools=_tools(config, capabilities, brain),
            max_tool_rounds=(config.tools if config else ToolSettings()).max_rounds,
            brain=brain,
        )
        loop.start()
        stack.push_async_callback(loop.aclose)
        source, stream = _attach_mic(loop, mic, config)
        if source is not None:
            stack.push_async_callback(source.aclose)
        wake = _wake_word(config, source, stream)
        if wake is not None:
            stack.push_async_callback(wake.aclose)
        watcher = LogBudgetWatcher.from_settings(log_settings)
        if watcher is not None:
            watcher.start()
            stack.push_async_callback(watcher.aclose)
        runtime = Runtime(
            backends,
            router,
            speech,
            state,
            loop,
            stack.pop_all(),
            mic=source,
            logs=watcher,
            wake=wake,
            capabilities=capabilities,
        )
        if wake is not None:
            wake.start(runtime.start_listening)  # the same entry as tap to talk
        return runtime


def _capabilities(config: JarvisConfig | None) -> CapabilityReport | None:
    """Probe the hardware and resolve the capabilities (ADR 0007); None without a config."""
    if config is None:
        return None
    hardware = detect(config.hardware.model_dump())
    report = resolve(Available.from_config(config, hardware), config.capabilities)
    log.info(
        "capabilities resolved",
        extra=kv(enabled=",".join(report.enabled), disabled=",".join(report.disabled)),
    )
    return report


def system_prompt(capabilities: CapabilityReport | None) -> str:
    """The persona plus, once resolved, what Jarvis can and can't do now (#74)."""
    if capabilities is None:
        return DEFAULT_SYSTEM_PROMPT
    description = describe(capabilities)
    log.info("self-description", extra=kv(chars=len(description), text=description))
    return f"{DEFAULT_SYSTEM_PROMPT} {description}" if description else DEFAULT_SYSTEM_PROMPT


def _tools(
    config: JarvisConfig | None,
    capabilities: CapabilityReport | None = None,
    brain: Brain | None = None,
) -> ToolRegistry | None:
    """The built-in tools, if tool calling is on for this device's LLM (ADR 0019), without
    those whose capabilities aren't enabled (#74); plus the note tools if there is a brain
    and no LLM is remote (private notes stay on owned devices, #353)."""
    enabled = config is not None and config.tool_calling()
    log.info("tool calling", extra=kv(enabled=enabled))
    if config is None or not enabled:
        return None
    registry = builtin_tools(timeout_s=config.tools.timeout_s)
    if capabilities is not None:
        registry = registry.only(capabilities.enabled)
    if brain is not None:
        if all_local(config.backend_settings()):
            for tool in note_tools(brain):
                registry.register(tool)
        else:
            log.warning("note tools not offered: an LLM is remote and notes are private")
    return registry


def _attach_mic(
    loop: VoiceLoop, device: MicDevice | None, config: JarvisConfig | None
) -> tuple[MicSource | None, SharedMic | None]:
    """The mic as the loop's audio source, and its shared capture stream (opened while a
    turn or the wake word reads it)."""
    settings = config.listening if config is not None else None
    if device is None and config is not None:
        device = _wav_mic(config)
    if device is None and config is not None:
        mic = detect({"mic": config.hardware.mic})["mic"]
        log.info("mic probed", extra=kv(present=mic.present, reason=mic.reason))
        if mic.present:
            device = SoundDeviceMic(config.listening.mic_device)
    if device is None:
        return None, None
    stream = SharedMic(device)
    source = MicSource(stream, settings)
    loop.attach(source)
    return source, stream


def _wav_mic(config: JarvisConfig) -> WavMic | None:
    """``[listening] mic_device = "wav:<path>"``: that file is the mic (each turn replays
    it), unless the ``mic`` hardware is off. A missing or wrong file fails startup."""
    name = config.listening.mic_device or ""
    if not name.startswith(WAV_MIC) or config.hardware.mic == "off":
        return None
    path = Path(name.removeprefix(WAV_MIC))
    log.info("mic is a wav file", extra=kv(path=str(path)))
    return WavMic(path, realtime=True)


def wake_engine(entry: ModelEntry) -> WakeEngine:
    """Load the wake word model (a seam: tests replace it with a fake engine)."""
    return build_engine(entry)


def _wake_word(
    config: JarvisConfig | None, source: MicSource | None, stream: SharedMic | None
) -> WakeWordDetector | None:
    """The wake word detector, if ``[wake_word] enabled`` and there is a mic. A model that
    can't be loaded is logged, not fatal: tap to talk works without it."""
    if config is None or not config.wake_word.enabled:
        return None
    if source is None or stream is None:
        log.warning("wake word enabled but there is no mic")
        return None
    model = config.wake_model()
    try:
        engine = wake_engine(load_catalogue().model[model])
    except Exception:
        log.error("cannot load the wake word model", extra=kv(model=model), exc_info=True)
        return None
    return WakeWordDetector(
        stream, engine, config.wake_word, paused=lambda: source.listening, model=model
    )


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    owns_logging = logs.active() is None  # plain `uvicorn jarvis_agent.main:app`, tests
    if owns_logging:
        start_logging()
    try:
        try:
            runtime = await start_runtime()
        except Exception:
            log.critical("cannot start the runtime", exc_info=True)
            raise
        app.state.runtime = runtime
        log.info("agent ready")
        try:
            yield
        finally:
            del app.state.runtime
            await runtime.aclose()
            log.info("agent stopped")
    finally:
        if owns_logging:
            logs.shutdown()
