"""The notes vault: reading, searching and saving notes (#349, #351)."""

import re
from pathlib import Path

import pytest
from vaults import put

from jarvis_agent.backends.config import BackendSettings, HeavyRoleSettings, RoleSettings
from jarvis_agent.brain import (
    Brain,
    BrainSettings,
    LooksSecret,
    all_local,
    note_request,
    open_brain,
)
from jarvis_agent.brain.vault import parse
from jarvis_agent.config import load_config

pytestmark = pytest.mark.anyio

# ---- searching -------------------------------------------------------------------------


async def test_search_ranks_titles_first_and_returns_each_note_once(brain: Brain) -> None:
    hits = await brain.search("What did I decide about the tap to talk listening?")
    assert [h.note.name for h in hits] == ["tap-to-talk", "ears"]
    assert "press" in hits[0].snippet or "Silence" in hits[0].snippet


async def test_search_matches_word_forms_and_names_the_section(brain: Brain) -> None:
    (hit,) = await brain.search("silences")
    assert (hit.note.name, hit.heading) == ("tap-to-talk", "Decisions")


async def test_wifi_finds_wi_fi(brain: Brain, vault: Path) -> None:
    put(vault, "resources/net.md", "# Network\n\nThe Wi-Fi drops on channel 108.")
    for query in ("wifi", "Wi-Fi", "wi fi"):
        assert [h.note.name for h in await brain.search(query)] == ["net"]


async def test_secret_notes_are_never_found_or_read(brain: Brain) -> None:
    assert await brain.search("zanzibar") == []
    assert await brain.read("hidden") is None
    assert await brain.read("people/hidden.md") is None


async def test_only_notes_are_searched(brain: Brain) -> None:
    names = {h.note.name for h in await brain.search("listening", limit=20)}
    assert names == {"tap-to-talk", "ears"}


@pytest.mark.parametrize("query", ['"', "NOT", "a AND (", "title:x*", "!!", "-", "the"])
async def test_odd_queries_are_just_words(brain: Brain, query: str) -> None:
    await brain.search(query)  # no FTS5 syntax error


async def test_changes_on_disk_are_picked_up(brain: Brain, vault: Path) -> None:
    assert await brain.search("enclosure") == []
    put(vault, "projects/case.md", "# Enclosure")
    assert [h.note.name for h in await brain.search("enclosure")] == ["case"]
    put(vault, "projects/case.md", "# Enclosure, now secret", sensitivity="secret")
    assert await brain.search("enclosure") == []
    put(vault, "projects/case.md", "# Enclosure, open again and longer", sensitivity="open")
    assert len(await brain.search("enclosure")) == 1
    (vault / "projects/case.md").unlink()
    assert await brain.search("enclosure") == []


async def test_links_out_of_the_vault_are_not_followed(
    brain: Brain, vault: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    outside = tmp_path_factory.mktemp("outside")
    put(outside, "notes/x.md", "# Outside wombat")
    (vault / "projects/link.md").symlink_to(outside / "notes/x.md")
    (vault / "linked").symlink_to(outside / "notes")
    assert await brain.search("wombat") == []


@pytest.mark.parametrize(
    ("front", "secret"),
    [
        ("sensitivity: private", False),
        ("sensitivity: open   # fine to share", False),
        ("tags: []", False),
        ('sensitivity: "secret"', True),
        ("sensitivity: Secret", True),
        ("sensitivity: secrt", True),  # a typo must not publish it
        ("sensitivity:", True),
        ("sensitivity: secret\nsensitivity: open", True),
    ],
)
def test_sensitivity_fails_closed(front: str, secret: bool) -> None:
    assert parse("a/x.md", f"---\n{front}\n---\n# X\n\ntext").secret is secret


def test_unfinished_frontmatter_is_secret_and_keeps_no_text() -> None:
    note = parse("a/x.md", "---\nid: 1\n# X\n\ntext")
    assert note.secret and note.sections == () and note.title == ""


def test_a_hash_in_a_code_block_is_not_a_heading() -> None:
    note = parse("a/x.md", "# X\n\n```sh\n# a comment\n```\n\n## Real\nyes")
    assert [s.heading for s in note.sections] == ["", "Real"]


# ---- which models may read notes ----------------------------------------------------------


def llm(url: str, model: str = "m") -> RoleSettings:
    return RoleSettings(backend="openai", base_url=url, model=model)


@pytest.mark.parametrize(
    ("url", "local"),
    [
        ("http://ollama:11434/v1", True),
        ("http://localhost:8001/v1", True),
        ("http://127.0.0.1:8001/v1", True),
        ("http://[::1]:8001/v1", True),
        ("http://192.168.1.20:8000/v1", True),
        ("http://100.101.102.103:8000/v1", True),
        ("http://vps.tail1234.ts.net/v1", True),
        ("https://api.openai.com/v1", False),
        ("https://localhost.evil.com/v1", False),
        ("http://8.8.8.8/v1", False),
    ],
)
def test_notes_stay_on_owned_devices(url: str, local: bool) -> None:
    assert all_local(BackendSettings(llm=llm(url))) is local


def test_a_remote_heavy_llm_or_an_ollama_cloud_model_counts_as_remote() -> None:
    heavy = HeavyRoleSettings(backend="openai", base_url="https://api.x.com/v1", model="m")
    assert all_local(BackendSettings())
    assert not all_local(BackendSettings(heavy_llm=heavy))
    assert not all_local(BackendSettings(llm=llm("http://ollama:11434/v1", "big:120b-cloud")))


# ---- saving a note -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("said", "note"),
    [
        ("Note that the case needs a USB port.", "The case needs a USB port."),
        ("Jarvis, please note that I need M3 screws", "I need M3 screws"),
        ("Hey Jarvis, could you note that I need M3 screws?", "I need M3 screws."),
        ("Remember that the filament is in the attic.", "The filament is in the attic."),
        ("Write down that, um, we moved.", "Um, we moved."),
        ("Take a note: buy solder", "Buy solder"),
        ("make a note of the 4 ohm speaker", "The 4 ohm speaker"),
        ("Note: buy\n solder \N{EN DASH} thin", "Buy solder - thin"),
    ],
)
def test_note_requests(said: str, note: str) -> None:
    assert note_request(said) == note


@pytest.mark.parametrize(
    "said",
    [
        "what did I note that day",
        "Do you remember that movie?",
        "Remember that film we saw?",
        "note that",
        "take a note",
        "I should note that this is hard",
        "noted that already",
        "",
    ],
)
def test_not_a_note_request(said: str) -> None:
    assert note_request(said) is None


async def test_a_note_is_a_new_inbox_file_with_the_vaults_fields(brain: Brain, vault: Path) -> None:
    taken = await brain.take_note("The case needs a USB port.", turn="abcd1234")
    assert taken.path == vault / "inbox/2026-12-15-140237-the-case-needs-a-usb-port.md"
    assert taken.path.read_text(encoding="utf-8") == (
        "---\nid: 20261215-1402\nvoice: mattias\ncreated: 2026-12-15\nderived_from: []\n"
        "tags: [inbox]\nsensitivity: private\n---\n# The case needs a USB port\n\n"
        "The case needs a USB port.\n\n"
        "Told to Jarvis on 2026-12-15 at 14:02 (turn abcd1234).\n"
    )
    assert [h.note.path for h in await brain.search("USB")] == [
        taken.path.relative_to(vault).as_posix()
    ]


async def test_the_same_note_twice_never_overwrites(brain: Brain, vault: Path) -> None:
    put(vault, "sessions/s.md", "# S", id="20261215-1402")
    paths = {(await brain.take_note("Buy solder")).path for _ in range(3)}
    assert len(paths) == 3
    ids = {re.search(r"^id: (.+)$", p.read_text(), re.M)[1] for p in paths}  # type: ignore[index]
    assert ids == {"20261215-1402-2", "20261215-1402-3", "20261215-1402-4"}


@pytest.mark.parametrize(
    "text",
    [
        "The wifi password is hunter two",
        "My pin code is 1 2 3 4",
        "api key: abc",
        "token=abcdef",
        "Use sk-abcdefgh12345",
        "The card is 4111 1111 1111 1111",
    ],
)
async def test_credentials_are_not_saved(brain: Brain, vault: Path, text: str) -> None:
    with pytest.raises(LooksSecret):
        await brain.take_note(text)
    assert not (vault / "inbox").exists()


async def test_hardware_pins_are_not_credentials(brain: Brain) -> None:
    await brain.take_note("The pin header is 2.54 mm and the GPIO pin is 18")


async def test_open_brain(vault: Path) -> None:
    assert await open_brain(BrainSettings()) is None
    assert await open_brain(BrainSettings(dir=str(vault / "nope"))) is None
    assert load_config({"JARVIS_BRAIN_DIR": str(vault)}).brain.dir == str(vault)
    opened = await open_brain(BrainSettings(dir=str(vault)))
    assert opened is not None and await opened.refresh() == 3
    opened.close()
