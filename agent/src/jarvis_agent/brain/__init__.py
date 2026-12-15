"""Jarvis's memory: a folder of Markdown notes, the ``jarvis-brain`` vault (epic #343).

``[brain] dir`` points at a clone of it; unset = no brain. ``open_brain()`` gives a
``Brain``: ``take_note()`` saves "note that ..." to ``inbox/`` (#351), ``search()`` finds
notes by keyword and ``read()`` returns one (#349). Search by meaning comes with the indexer
(#348), and git sync with #350: this package only reads and writes files.

Notes marked ``sensitivity: secret`` are never indexed, returned or named. ``private`` ones
stay on owned devices: the runtime offers the note tools only while every LLM is local
(``jarvis_agent.brain.egress``), until the egress guard (#353) exists.
"""

from jarvis_agent.brain.capture import LooksSecret, Taken, note_request
from jarvis_agent.brain.config import BrainSettings
from jarvis_agent.brain.core import Brain, open_brain
from jarvis_agent.brain.egress import all_local

__all__ = [
    "Brain",
    "BrainSettings",
    "LooksSecret",
    "Taken",
    "all_local",
    "note_request",
    "open_brain",
]
