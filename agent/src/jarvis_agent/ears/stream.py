"""``SharedMic``: one capture stream from the mic, shared by every reader (#290).

The wake word detector reads the mic all the time and a listening turn reads it at the same
time; a USB mic can only be opened once, so ``SharedMic`` opens the real device while at
least one reader is reading and hands every chunk to each of them. It is itself a
``MicDevice``, so ``MicSource`` doesn't know it is shared.

Each reader has its own bounded queue: a slow reader drops its own chunks (logged when it
stops), never another reader's. If the device fails or ends (a WAV file), every reader gets
that error or end; the next reader opens the device again.
"""

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator

from jarvis_agent.ears.device import BACKLOG_CHUNKS, MicDevice
from jarvis_agent.logs import kv

log = logging.getLogger(__name__)


class _End:
    """The device stopped delivering audio (a file ended)."""


type _Item = bytes | BaseException | _End


class SharedMic:
    def __init__(self, device: MicDevice, *, backlog: int = BACKLOG_CHUNKS) -> None:
        self._device = device
        self._backlog = backlog
        self._readers: dict[asyncio.Queue[_Item], int] = {}  # queue -> chunks dropped
        self._pump: asyncio.Task[None] | None = None

    @property
    def readers(self) -> int:
        return len(self._readers)

    @property
    def open(self) -> bool:
        """Whether the device is being read now."""
        return self._pump is not None

    async def chunks(self) -> AsyncIterator[bytes]:
        queue: asyncio.Queue[_Item] = asyncio.Queue(maxsize=self._backlog)
        self._readers[queue] = 0
        if self._pump is None:
            self._pump = asyncio.create_task(self._run(), name="mic-stream")
        try:
            while True:
                item = await queue.get()
                if isinstance(item, _End):
                    return
                if isinstance(item, BaseException):
                    raise item
                yield item
        finally:
            dropped = self._readers.pop(queue, 0)
            if dropped:
                log.warning("mic audio dropped", extra=kv(chunks=dropped))
            if not self._readers and self._pump is not None:
                pump, self._pump = self._pump, None
                pump.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await pump

    async def _run(self) -> None:
        try:
            async with contextlib.aclosing(self._device.chunks()) as chunks:
                async for chunk in chunks:
                    for queue in self._readers:
                        self._put(queue, chunk)
            end: _Item = _End()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # opening or reading failed: every reader hears it
            end = exc
        if self._pump is asyncio.current_task():
            self._pump = None  # the next reader opens the device again
        for queue in self._readers:
            self._put(queue, end, force=True)

    def _put(self, queue: asyncio.Queue[_Item], item: _Item, *, force: bool = False) -> None:
        if queue.full():
            if not force:
                self._readers[queue] += 1
                return
            queue.get_nowait()  # an error or the end must arrive: drop the oldest chunk
            self._readers[queue] += 1
        queue.put_nowait(item)
