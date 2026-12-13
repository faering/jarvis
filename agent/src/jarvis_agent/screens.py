"""The presence screens the app can show (ADR 0010), as the connected apps announced them.

The app owns the screen catalogue; the agent never hardcodes it. Each app sends ``screens``
{available, active} on connect and whenever the shown screen changes (#144). The agent
keeps one entry per connection and uses the latest announcement of a still-connected app:
the fixed phrases ("show the orb") and the ``show_presence`` tool only offer those ids.
"""

import re
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field

# A screen id is a short word: it goes into replies and the tool's enum, so nothing else is
# accepted from the socket.
SCREEN_ID = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
MAX_SCREENS = 16


@dataclass(frozen=True)
class Screens:
    available: tuple[str, ...]
    active: str | None = None


class ScreensPayload(BaseModel):
    """``screens`` (app -> agent). Unknown fields are ignored (additive)."""

    model_config = ConfigDict(extra="ignore")

    available: list[str] = Field(max_length=MAX_SCREENS)
    active: str | None = None

    def screens(self) -> Screens:
        """Only well-formed ids, without repeats; an ``active`` not among them is dropped."""
        ids = tuple(dict.fromkeys(s for s in self.available if SCREEN_ID.match(s)))
        return Screens(ids, self.active if self.active in ids else None)


class AppScreens:
    """Per connection, what each app announced; ``current`` is the latest of those still
    connected."""

    def __init__(self) -> None:
        self._by_client: dict[object, Screens] = {}

    def announce(self, client: object, screens: Screens) -> None:
        self._by_client.pop(client, None)  # re-insert: the dict's order is the recency
        self._by_client[client] = screens

    def forget(self, client: object) -> None:
        self._by_client.pop(client, None)

    @property
    def current(self) -> Screens | None:
        latest = next(reversed(self._by_client.values()), None)
        return latest if latest is not None and latest.available else None
