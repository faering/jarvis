"""Tests for scripts/release/jarvis-release (stdlib only, no network: `gh` is faked).

Run: python3 -m unittest discover -s scripts/release
"""

import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
FIXTURES = json.loads((HERE / "fixtures" / "github.json").read_text(encoding="utf-8"))


def _load():
    loader = importlib.machinery.SourceFileLoader("jarvis_release", str(HERE / "jarvis-release"))
    spec = importlib.util.spec_from_loader("jarvis_release", loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["jarvis_release"] = mod  # dataclasses look the module up
    loader.exec_module(mod)
    return mod


jr = _load()

README = """# Jarvis

## Roadmap

<!-- roadmap:start -->
old
<!-- roadmap:end -->

## Next
"""

MANIFEST = """number = 1
version = "1.0"
codename = "Captain America"
milestone = "Jarvis 1: Lives on the Pi"

[components]
agent = "0.4.0"
app = "0.1.1"
"""

# A release after #317: it ships the milestones it lists.
MANIFEST_2 = """number = 2
version = "2.0"
codename = "Thor"
milestones = ["Ears", "Observatory: logs off the Pi"]

[components]
agent = "0.4.0"
app = "0.1.1"
"""


def fake_gh(*args):
    """The gh calls jarvis-release makes, answered from fixtures/github.json."""
    if args[:2] == ("release", "download"):
        return json.dumps(FIXTURES[f"release download {args[2]}"])
    path = next(a for a in args if a.startswith("repos/")).split("?")[0]
    items = FIXTURES[path]
    if path.endswith("/issues"):  # fixture issues without a milestone are milestone 1's
        number = int(re.search(r"milestone=(\d+)", " ".join(args)).group(1))
        items = [i for i in items if (i.get("milestone") or {"number": 1})["number"] == number]
    return "".join(json.dumps(i) + "\n" for i in items)


# A git hook (pre-push) runs these tests with GIT_DIR etc. set for the real repo; neither
# the scratch repo nor the tool under test may inherit them, or git acts on the real repo.
for _var in [k for k in os.environ if k.startswith("GIT_")]:
    del os.environ[_var]
CLEAN_ENV = dict(os.environ)


def git(root, *args):
    subprocess.run(
        ["git", "-C", str(root), *args], check=True, capture_output=True, text=True, env=CLEAN_ENV
    )


class RepoCase(unittest.TestCase):
    """A scratch git repo with a README, as ROOT; gh answers from fixtures."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        env = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
        patches = [
            mock.patch.dict(os.environ, {**env, "JARVIS_REPO": "faering/jarvis"}),
            mock.patch.object(jr, "ROOT", self.root),
            mock.patch.object(jr, "gh", side_effect=fake_gh),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)
        git(self.root, "init", "-q")
        git(self.root, "config", "user.email", "t@example.com")
        git(self.root, "config", "user.name", "t")
        git(self.root, "config", "commit.gpgsign", "false")
        git(self.root, "config", "tag.gpgsign", "false")
        (self.root / "README.md").write_text(README, encoding="utf-8")
        (self.root / "releases").mkdir()

    def commit_and_tag(self, tag):
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", f"release {tag}")
        git(self.root, "tag", tag)

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = jr.main(list(argv))
        return code, out.getvalue(), err.getvalue()


class ManifestTest(unittest.TestCase):
    def test_parse_and_dump_round_trip(self):
        m = jr.parse_manifest(MANIFEST)
        self.assertEqual((m.number, m.version, m.agent, m.app), (1, "1.0", "0.4.0", "0.1.1"))
        self.assertEqual(jr.parse_manifest(m.dumps()), m)
        self.assertEqual(m.tag, "jarvis-v1.0")
        self.assertEqual(m.title, "Jarvis 1 - Captain America")

    def test_legacy_single_milestone_reads_as_a_list(self):
        m = jr.parse_manifest(MANIFEST)
        self.assertEqual(m.milestones, ("Jarvis 1: Lives on the Pi",))
        self.assertIn('milestones = ["Jarvis 1: Lives on the Pi"]', m.dumps())

    def test_a_release_ships_several_milestones(self):
        m = jr.parse_manifest(MANIFEST_2)
        self.assertEqual(m.milestones, ("Ears", "Observatory: logs off the Pi"))
        self.assertEqual(m.title, "Jarvis 2 - Thor")
        self.assertEqual(jr.parse_manifest(m.dumps()), m)

    def test_milestones_must_be_a_list_once(self):
        for bad, msg in (
            (MANIFEST_2.replace("milestones = [", 'milestone = "x"\nmilestones = ['), "not both"),
            (MANIFEST_2.replace('["Ears", "Observatory: logs off the Pi"]', "[]"), "non-empty"),
            (MANIFEST_2.replace('"Observatory: logs off the Pi"', '"Jarvis 9: Ears"'), "twice"),
            (MANIFEST_2.replace('["Ears", "Observatory: logs off the Pi"]', '"Ears"'), "list"),
        ):
            with self.assertRaises(jr.Error) as e:
                jr.parse_manifest(bad)
            self.assertIn(msg, str(e.exception))

    def test_goal_drops_the_legacy_prefix(self):
        self.assertEqual(jr.goal("Jarvis 1: Lives on the Pi"), "Lives on the Pi")
        self.assertEqual(jr.goal("Observatory: logs off the Pi"), "Observatory: logs off the Pi")
        mss = FIXTURES["repos/faering/jarvis/milestones"]
        self.assertEqual(jr.find_milestone(mss, "Jarvis 2: Ears")["number"], 2)  # renamed
        self.assertEqual(jr.find_milestone(mss, "Lives on the Pi")["number"], 1)  # not yet
        self.assertIsNone(jr.find_milestone(mss, "Hands"))

    def test_minor_release_title_shows_the_version(self):
        m = jr.parse_manifest(MANIFEST.replace('"1.0"', '"1.1"'))
        self.assertEqual(m.title, "Jarvis 1.1 - Captain America")

    def test_invalid_manifest_lists_every_problem(self):
        bad = MANIFEST.replace('"1.0"', '"2.0"').replace('"0.4.0"', '"latest"')
        bad = bad.replace('codename = "Captain America"', 'codename = ""')
        with self.assertRaises(jr.Error) as e:
            jr.parse_manifest(bad)
        msg = str(e.exception)
        self.assertIn("does not start with number 1", msg)
        self.assertIn("components.agent", msg)
        self.assertIn("codename", msg)

    def test_invalid_toml(self):
        with self.assertRaises(jr.Error):
            jr.parse_manifest("number = ")

    def test_next_version(self):
        tags = ["jarvis-v1.0", "jarvis-v1.1", "jarvis-v2.0", "jarvis-vx"]
        self.assertEqual(jr.next_version(1, tags), "1.2")
        self.assertEqual(jr.next_version(2, tags), "2.1")
        self.assertEqual(jr.next_version(3, tags), "3.0")

    def test_next_number_is_the_pending_draft_or_one_past_the_newest(self):
        one, two = jr.parse_manifest(MANIFEST), jr.parse_manifest(MANIFEST_2)
        self.assertEqual(jr.next_number([], []), 1)
        self.assertEqual(jr.next_number([one], []), 1)  # drafted, not tagged: redraft
        self.assertEqual(jr.next_number([one], ["jarvis-v1.0"]), 2)
        self.assertEqual(jr.next_number([one, two], ["jarvis-v1.0"]), 2)
        self.assertEqual(jr.next_number([one, two], ["jarvis-v1.0", "jarvis-v2.0"]), 3)

    def test_clashes_codename_and_shipped_milestones(self):
        one = jr.parse_manifest(MANIFEST)
        two = jr.parse_manifest(
            MANIFEST_2.replace("Thor", "captain america").replace('"Ears"', '"Lives on the Pi"')
        )
        problems = jr.clashes(two, [one, two])
        self.assertIn("codename 'captain america' is already Jarvis 1's", problems)
        self.assertIn("milestone 'Lives on the Pi' already ships in Jarvis 1", problems)
        self.assertEqual(jr.clashes(jr.parse_manifest(MANIFEST_2), [one]), [])


class NotesTest(unittest.TestCase):
    def setUp(self):
        self.mss = FIXTURES["repos/faering/jarvis/milestones"]
        self.ms = self.mss[0]
        self.issues = self.issues_of(1)
        self.man = jr.parse_manifest(MANIFEST)
        self.shipped = [(self.ms, self.issues)]

    def issues_of(self, number):
        return [
            i
            for i in FIXTURES["repos/faering/jarvis/issues"]
            if "pull_request" not in i and (i.get("milestone") or {"number": 1})["number"] == number
        ]

    def test_sections_from_labels(self):
        notes = jr.render_notes(self.man, self.shipped)
        added = notes.split("## Added")[1].split("##")[0]
        self.assertIn("#37", added)
        self.assertIn("#158", added)  # stories are Added too
        self.assertIn("#140", notes.split("## Changed")[1].split("##")[0])
        self.assertIn("#141", notes.split("## Deprecated")[1].split("##")[0])
        self.assertIn("#185", notes.split("## Fixed")[1])
        self.assertNotIn("#145", notes)  # tasks aren't listed
        self.assertNotIn("#150", notes)  # not planned
        self.assertNotIn("#162", notes)  # still open
        order = [notes.index(f"## {s}") for s in jr.SECTIONS]
        self.assertEqual(order, sorted(order))

    def test_header_components_and_changelogs(self):
        notes = jr.render_notes(self.man, self.shipped)
        self.assertTrue(notes.startswith("**Jarvis 1 - Captain America**: Lives on the Pi"))
        self.assertIn("Jarvis runs on the Pi from a CI deploy.", notes)
        self.assertNotIn("Codename:", notes)
        self.assertIn(
            "https://github.com/faering/jarvis/blob/agent-v0.4.0/agent/CHANGELOG.md", notes
        )
        self.assertIn(
            "https://github.com/faering/jarvis/blob/app-v0.1.1/frontend/CHANGELOG.md", notes
        )
        self.assertIn("https://github.com/faering/jarvis/releases/tag/app-v0.1.1", notes)
        self.assertTrue(
            notes.endswith(
                "Milestone: [Jarvis 1: Lives on the Pi](https://github.com/faering/jarvis/"
                "milestone/1). Manifest attached; component fixes keep shipping between "
                "Jarvis releases.\n"
            )
        )

    def test_several_milestones_get_a_section_each(self):
        man = jr.parse_manifest(MANIFEST_2)
        shipped = [(self.mss[1], self.issues_of(2)), (self.mss[3], self.issues_of(4))]
        notes = jr.render_notes(man, shipped)
        self.assertTrue(
            notes.startswith("**Jarvis 2 - Thor**: Ears, Observatory: logs off the Pi\n")
        )
        ears, obs = notes.split("## Ears")[1].split("## Observatory: logs off the Pi")
        self.assertIn("Jarvis listens.", ears)
        self.assertIn("### Added\n- Push-to-talk listens on the USB mic ([#287]", ears)
        self.assertNotIn("#288", notes)  # still open
        self.assertIn("Every Jarvis reports to a hub.", obs)
        self.assertIn("### Fixed\n- Logs reach the hub ([#309]", obs)
        self.assertIn(
            "Milestones: [Ears](https://github.com/faering/jarvis/milestone/2), "
            "[Observatory: logs off the Pi](https://github.com/faering/jarvis/milestone/4).",
            notes,
        )
        self.assertLess(notes.index("| agent |"), notes.index("## Ears"))

    def test_previous_versions_shown(self):
        prev = jr.parse_manifest(MANIFEST.replace('"0.4.0"', '"0.3.0"'))
        notes = jr.render_notes(self.man, self.shipped, prev)
        self.assertIn("0.4.0 (was 0.3.0)", notes)
        self.assertNotIn("0.1.1 (was", notes)

    def test_notes_never_contain_closing_keywords(self):
        notes = jr.render_notes(self.man, self.shipped)
        self.assertEqual(jr.closing_keywords(notes), [])
        self.assertIn("fixes issue #12", notes)

    def test_plain_text_has_no_middle_dot_or_long_dashes(self):
        text = "docs: ADR 0008 \u2014 1\u20134B \u00b7 fixes #3"
        self.assertEqual(jr.plain(text), "docs: ADR 0008 - 1-4B , fixes issue #3")

    def test_closing_keyword_detection(self):
        for text in (
            "Closes #1",
            "fixed: #2",
            "Resolves faering/jarvis#3",
            "fix https://github.com/faering/jarvis/issues/4",
        ):
            self.assertTrue(jr.closing_keywords(text), text)
            self.assertFalse(jr.closing_keywords(jr.defuse(text)), text)
        for text in ("Refs #1", "#2 fixed", "prefix #3", "Fixes the bug"):
            self.assertFalse(jr.closing_keywords(text), text)


class ChangesTest(RepoCase):
    """All changes since the previous Jarvis release (#237)."""

    def commit(self, subject, *paths):
        for path in paths:
            f = self.root / path
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(f"{subject}\n", encoding="utf-8")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", subject)

    def test_grouped_by_path_chores_skipped_since_the_previous_tag(self):
        self.commit("feat(agent): before the release", "agent/a.py")
        git(self.root, "tag", "jarvis-v1.0")
        self.commit("feat(agent): talks", "agent/a.py", "docs/a.md")
        self.commit("fix(app): shows", "frontend/src/a.ts")
        self.commit("feat(repo): both", "agent/b.py", "frontend/b.ts")
        self.commit("fix(repo): Pi setup, fixes #12", "scripts/pi/setup.sh")
        self.commit("chore(main): release agent 1.2.3", "agent/CHANGELOG.md")
        self.commit("docs(repo): readme", "README.md")

        since = jr.previous_jarvis_tag(before="1.1")
        self.assertEqual(since, "jarvis-v1.0")
        changes = jr.changes_since(since)
        self.assertEqual(
            [(c.subject, c.areas) for c in changes],
            [
                ("feat(agent): talks", ("Agent",)),
                ("fix(app): shows", ("App",)),
                ("feat(repo): both", ("Agent", "App")),
                ("fix(repo): Pi setup, fixes #12", ("Pi and repo",)),
                ("docs(repo): readme", ("Pi and repo",)),
            ],
        )
        text = "\n".join(jr.render_changes(changes, since))
        self.assertIn("## All changes since jarvis-v1.0", text)
        self.assertIn("<details><summary>Agent (2)</summary>", text)
        self.assertIn("<details><summary>App (2)</summary>", text)
        self.assertIn("<details><summary>Pi and repo (2)</summary>", text)
        self.assertIn(f"https://github.com/faering/jarvis/commit/{changes[0].sha}", text)
        self.assertEqual(jr.closing_keywords(text), [])  # "fixes issue #12"
        self.assertNotIn("before the release", text)

    def test_first_release_covers_all_history(self):
        self.commit("feat(agent): one", "agent/a.py")
        self.assertIsNone(jr.previous_jarvis_tag(before="1.0"))
        self.assertEqual([c.subject for c in jr.changes_since(None)], ["feat(agent): one"])
        text = "\n".join(jr.render_changes(jr.changes_since(None), None))
        self.assertIn("## All changes since the start", text)
        self.assertNotIn("App (", text)  # empty groups are left out

    def test_previous_tag_is_the_newest_older_one(self):
        for tag in ("jarvis-v1.0", "jarvis-v1.2", "jarvis-v2.0"):
            self.commit(tag, f"{tag}.txt")
            git(self.root, "tag", tag)
        self.assertEqual(jr.previous_jarvis_tag(before="2.0"), "jarvis-v1.2")
        self.assertEqual(jr.previous_jarvis_tag(before="1.10"), "jarvis-v1.2")
        self.assertEqual(jr.previous_jarvis_tag(), "jarvis-v2.0")


class ReadmeTest(unittest.TestCase):
    def test_block_from_milestones_and_manifests(self):
        mss = FIXTURES["repos/faering/jarvis/milestones"]
        block = jr.roadmap_block(mss, [jr.parse_manifest(MANIFEST)])
        self.assertTrue(block.startswith(jr.START) and block.endswith(jr.END))
        timeline = block.split("```mermaid\n")[1].split("```")[0]
        self.assertEqual(
            timeline.splitlines()[2:],
            [
                "  section Jarvis 1 - Captain America, jarvis-v1.0",
                "    Lives on the Pi : due 2026-10-18 : 7/8 issues closed",
                "  section Not released yet",
                "    Observatory - logs off the Pi : done : 1/1 issues closed",  # done first
                "    Ears : due 2026-11-15 : 1/2 issues closed",
                "    Guardrails : no due date : 0/0 issues closed",
            ],
        )

    def test_release_groups_the_milestones_it_ships(self):
        mss = FIXTURES["repos/faering/jarvis/milestones"]
        # Jarvis 1's milestone renamed to its goal: still found and shown as released.
        mss = [{**mss[0], "title": "Lives on the Pi"}, *mss[1:]]
        manifests = [jr.parse_manifest(MANIFEST_2), jr.parse_manifest(MANIFEST)]
        timeline = jr.roadmap_block(mss, manifests).split("```mermaid\n")[1].split("```")[0]
        self.assertEqual(
            timeline.splitlines()[2:],
            [
                "  section Jarvis 1 - Captain America, jarvis-v1.0",
                "    Lives on the Pi : due 2026-10-18 : 7/8 issues closed",
                "  section Jarvis 2 - Thor, jarvis-v2.0",
                "    Ears : due 2026-11-15 : 1/2 issues closed",
                "    Observatory - logs off the Pi : done : 1/1 issues closed",
                "  section Not released yet",
                "    Guardrails : no due date : 0/0 issues closed",
            ],
        )

    def test_replace_block_keeps_the_rest(self):
        out = jr.replace_block(README, f"{jr.START}\nnew\n{jr.END}")
        self.assertIn("new", out)
        self.assertNotIn("old", out)
        self.assertTrue(out.endswith("## Next\n"))

    def test_missing_block(self):
        with self.assertRaises(jr.Error):
            jr.replace_block("# no block\n", "x")


class DraftTest(RepoCase):
    def test_draft_writes_manifest_notes_and_readme(self):
        code, out, _ = self.run_cli(
            "draft", "--milestone", "Jarvis 1: Lives on the Pi", "--codename", "Captain America"
        )
        self.assertEqual(code, 0)
        man = jr.load_manifest(self.root / "releases" / "jarvis-1.toml")
        # Latest *complete* releases: agent-v0.10.0 is a draft, app-v0.1.2 lacks manifest.json.
        self.assertEqual((man.version, man.agent, man.app), ("1.0", "0.4.0", "0.1.1"))
        self.assertEqual(man.milestones, ("Jarvis 1: Lives on the Pi",))
        self.assertIn("## Added", (self.root / "releases" / "jarvis-1.md").read_text())
        self.assertIn(
            "section Jarvis 1 - Captain America, jarvis-v1.0", (self.root / "README.md").read_text()
        )
        self.assertIn("warning: #162 is still open", out)

    def test_draft_needs_a_codename_and_a_milestone(self):
        code, _, err = self.run_cli("draft", "--milestone", "Ears")
        self.assertEqual(code, 1)
        self.assertIn("no codename", err)
        code, _, err = self.run_cli("draft", "--codename", "Thor")
        self.assertEqual(code, 1)
        self.assertIn("no milestones", err)
        code, _, err = self.run_cli("draft", "--milestone", "Hands", "--codename", "Thor")
        self.assertEqual(code, 1)
        self.assertIn("no milestone titled 'Hands'", err)

    def test_draft_chooses_several_milestones_for_the_next_number(self):
        self.run_cli("draft", "--milestone", "Jarvis 1: Lives on the Pi", "--codename", "Cap")
        self.commit_and_tag("jarvis-v1.0")
        code, out, err = self.run_cli(
            "draft",
            "--milestone",
            "Jarvis 2: Ears",  # the old title still finds the renamed milestone
            "--milestone",
            "Observatory: logs off the Pi",
            "--codename",
            "Thor",
        )
        self.assertEqual(code, 0, err)
        man = jr.load_manifest(self.root / "releases/jarvis-2.toml")
        self.assertEqual((man.version, man.codename), ("2.0", "Thor"))
        self.assertEqual(man.milestones, ("Ears", "Observatory: logs off the Pi"))
        notes = (self.root / "releases/jarvis-2.md").read_text()
        self.assertIn("## Ears", notes)
        self.assertIn("### Fixed\n- Logs reach the hub", notes)
        self.assertIn("warning: #288 is still open in Ears", out)
        self.assertIn("section Jarvis 2 - Thor, jarvis-v2.0", (self.root / "README.md").read_text())
        # Redrafting the pending Jarvis 2 keeps its number, codename and milestones.
        code, _, err = self.run_cli("draft", "--agent", "0.3.0")
        self.assertEqual(code, 0, err)
        again = jr.load_manifest(self.root / "releases/jarvis-2.toml")
        self.assertEqual((again.version, again.codename, again.agent), ("2.0", "Thor", "0.3.0"))
        self.assertEqual(again.milestones, man.milestones)

    def test_draft_refuses_a_milestone_another_release_shipped(self):
        self.run_cli("draft", "--milestone", "Jarvis 1: Lives on the Pi", "--codename", "Cap")
        self.commit_and_tag("jarvis-v1.0")
        code, _, err = self.run_cli(
            "draft", "--milestone", "Lives on the Pi", "--milestone", "Ears", "--codename", "Thor"
        )
        self.assertEqual(code, 1)
        self.assertIn("already ships in Jarvis 1", err)

    def test_draft_refuses_unpublished_versions(self):
        code, _, err = self.run_cli(
            "draft", "--milestone", "Ears", "--codename", "Thor", "--app", "0.1.2"
        )
        self.assertEqual(code, 1)
        self.assertIn("app-v0.1.2 is not a complete published release", err)

    def test_second_set_is_minor_with_the_same_codename(self):
        self.run_cli(
            "draft", "--milestone", "Jarvis 1: Lives on the Pi", "--codename", "Captain America"
        )
        self.commit_and_tag("jarvis-v1.0")
        code, _, err = self.run_cli("draft", "--number", "1", "--codename", "Iron Man")
        self.assertEqual(code, 1)
        self.assertIn("one codename per number", err)
        code, _, err = self.run_cli("draft", "--number", "1", "--agent", "0.3.0")
        self.assertEqual(code, 0, err)
        man = jr.load_manifest(self.root / "releases/jarvis-1.toml")
        self.assertEqual((man.version, man.codename), ("1.1", "Captain America"))
        self.assertEqual(man.milestones, ("Jarvis 1: Lives on the Pi",))  # reused
        self.assertIn("0.3.0 (was 0.4.0)", (self.root / "releases/jarvis-1.md").read_text())


class CheckTest(RepoCase):
    def write(self, manifest=MANIFEST, notes="Clean notes, see #12.\n", name="jarvis-1"):
        path = self.root / "releases" / f"{name}.toml"
        path.write_text(manifest, encoding="utf-8")
        if notes is not None:
            path.with_suffix(".md").write_text(notes, encoding="utf-8")
        return path

    def test_check_prints_env_for_ci(self):
        code, out, err = self.run_cli("check", str(self.write()), "--published")
        self.assertEqual(code, 0, err)
        env = dict(line.split("=", 1) for line in out.splitlines())
        self.assertEqual(env["TAG"], "jarvis-v1.0")
        self.assertEqual(env["TITLE"], "Jarvis 1 - Captain America")
        self.assertEqual((env["AGENT"], env["APP"]), ("0.4.0", "0.1.1"))
        self.assertEqual((env["AGENT_PROTOCOL"], env["APP_PROTOCOL"]), ("2", "2"))
        self.assertIn("::warning::#162 is still open", err)
        self.assertEqual(json.loads(env["MILESTONES"]), ["Jarvis 1: Lives on the Pi"])

    def test_check_a_release_of_several_milestones(self):
        self.write()
        self.commit_and_tag("jarvis-v1.0")
        path = self.write(MANIFEST_2, name="jarvis-2")
        code, out, err = self.run_cli("check", str(path), "--published")
        self.assertEqual(code, 0, err)
        env = dict(line.split("=", 1) for line in out.splitlines())
        self.assertEqual(json.loads(env["MILESTONES"]), ["Ears", "Observatory: logs off the Pi"])
        self.assertIn("::warning::#288 is still open in Ears", err)
        self.assertNotIn("#162", err)  # Jarvis 1's milestone isn't this release's

    def test_check_refuses_a_milestone_already_shipped(self):
        self.write()
        two = MANIFEST_2.replace('"Ears"', '"Lives on the Pi"')
        code, _, err = self.run_cli("check", str(self.write(two, name="jarvis-2")))
        self.assertEqual(code, 1)
        self.assertIn("milestone 'Lives on the Pi' already ships in Jarvis 1", err)

    def test_check_refuses_closing_keywords_in_notes(self):
        code, _, err = self.run_cli("check", str(self.write(notes="Fixes #12\n")))
        self.assertEqual(code, 1)
        self.assertIn("closing keywords", err)

    def test_check_refuses_missing_notes_and_wrong_name(self):
        code, _, err = self.run_cli("check", str(self.write(notes=None)))
        self.assertEqual(code, 1)
        self.assertIn("missing notes", err)
        code, _, err = self.run_cli("check", str(self.write(name="jarvis-7")))
        self.assertEqual(code, 1)
        self.assertIn("must be named jarvis-1.toml", err)

    def test_check_refuses_existing_or_skipped_tag(self):
        path = self.write()
        self.commit_and_tag("jarvis-v1.0")
        code, _, err = self.run_cli("check", str(path))
        self.assertEqual(code, 1)
        self.assertIn("jarvis-v1.0 already exists", err)
        self.write(MANIFEST.replace('"1.0"', '"1.2"'))
        code, _, err = self.run_cli("check", str(path))
        self.assertEqual(code, 1)
        self.assertIn("the next is 1.1", err)

    def test_check_keeps_the_codename_per_number(self):
        path = self.write()
        self.commit_and_tag("jarvis-v1.0")
        self.write(MANIFEST.replace('"1.0"', '"1.1"').replace("Captain America", "Thor"))
        code, _, err = self.run_cli("check", str(path))
        self.assertEqual(code, 1)
        self.assertIn("one codename per number", err)

    def test_check_refuses_a_reused_codename(self):
        self.write()
        two = MANIFEST.replace("number = 1", "number = 2").replace('"1.0"', '"2.0"')
        two = two.replace("Jarvis 1:", "Jarvis 2:")
        code, _, err = self.run_cli("check", str(self.write(two, name="jarvis-2")))
        self.assertEqual(code, 1)
        self.assertIn("already Jarvis 1's", err)

    def test_check_published_refuses_incomplete_releases(self):
        path = self.write(MANIFEST.replace('"0.1.1"', '"0.1.2"'))
        code, _, err = self.run_cli("check", str(path), "--published")
        self.assertEqual(code, 1)
        self.assertIn("app-v0.1.2 is not a complete published release", err)

    def test_pending_lists_untagged_manifests(self):
        self.write()
        code, out, _ = self.run_cli("pending")
        self.assertEqual((code, out), (0, "releases/jarvis-1.toml\n"))
        self.commit_and_tag("jarvis-v1.0")
        self.assertEqual(self.run_cli("pending"), (0, "", ""))

    def test_readme_check_detects_drift(self):
        code, _, err = self.run_cli("readme", "--check")
        self.assertEqual(code, 1)
        self.assertIn("stale", err)
        self.assertEqual(self.run_cli("readme")[0], 0)
        self.assertEqual(self.run_cli("readme", "--check")[0], 0)


if __name__ == "__main__":
    unittest.main()
