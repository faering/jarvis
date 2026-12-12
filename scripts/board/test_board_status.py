"""Tests for board_status.py with a fake GitHub (stdlib only, no network).

Run: python3 -m unittest discover -s scripts/board
"""

import contextlib
import io
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import board_status as bs  # noqa: E402

REPO = "faering/jarvis"
OPTIONS = {"Todo": "o-todo", "In Progress": "o-prog", "Done": "o-done"}


class FakeGitHub:
    """Records writes; answers GraphQL reads from canned data."""

    def __init__(self, items=None):
        self.repo_token = "r"
        self.project_token = "p"
        self.items = items or []
        self.rest_calls = []
        self.board_writes = []

    def rest(self, method, path, body=None):
        self.rest_calls.append((method, path, body))

    def graphql(self, query, variables=None, project=False):
        assert project, "board reads and writes use the project token"
        variables = variables or {}
        if "fields(first:50)" in query:
            status = {"id": "f-status", "name": "Status"}
            status["options"] = [{"id": v, "name": k} for k, v in OPTIONS.items()]
            fields = [status, {"id": "f-target", "name": "Target date"}, {}]
            return {"user": {"projectV2": {"id": "P", "fields": {"nodes": fields}}}}
        if "updateProjectV2ItemFieldValue" in query:
            self.board_writes.append((variables["i"], variables["f"], variables["v"]))
            return {}
        if "items(first:100" in query:
            page = {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": self.items}
            return {"user": {"projectV2": {"items": page}}}
        raise AssertionError(query)


def run(gh, fn, dry_run=False):
    s = bs.Syncer(gh, bs.Board(gh, "faering", 3), REPO, dry_run=dry_run)
    with contextlib.redirect_stdout(io.StringIO()):
        fn(s)
    return s


def labels_url(number=7, name=""):
    base = f"/repos/{REPO}/issues/{number}/labels"
    return f"{base}/{name.replace(':', '%3A')}" if name else base


def swap(number, old, new):
    calls = [("DELETE", labels_url(number, old), None)] if old else []
    return calls + [("POST", labels_url(number), {"labels": [new]})]


class RulesTest(unittest.TestCase):
    def test_todo(self):
        self.assertEqual(bs.desired_label("Todo", False, ["status:in-progress"], False), "backlog")
        self.assertEqual(bs.desired_label("Todo", False, ["status:ready"], False), "ready")

    def test_in_progress(self):
        self.assertEqual(bs.desired_label("In Progress", False, [], False), "in-progress")
        self.assertEqual(bs.desired_label("In Progress", False, [], True), "review")

    def test_done_and_closed(self):
        self.assertEqual(bs.desired_label("Done", False, [], False), "done")
        self.assertEqual(bs.desired_label("Todo", True, ["status:ready"], False), "done")

    def test_no_status_leaves_labels(self):
        self.assertIsNone(bs.desired_label(None, False, ["status:ready"], False))

    def test_label_changes(self):
        labels = ["type:task", "status:backlog", "status:ready"]
        self.assertEqual(bs.label_changes(labels, "ready"), (["status:backlog"], None))
        self.assertEqual(bs.label_changes(["type:task"], "done"), ([], "status:done"))


def issue_event(action, labels):
    issue = {"number": 7, "labels": [{"name": n} for n in labels]}
    return {"action": action, "issue": issue}


class EventTest(unittest.TestCase):
    def test_closed_sets_done_label_without_board(self):
        gh = FakeGitHub()
        run(gh, lambda s: s.handle_event("issues", issue_event("closed", ["status:review"])))
        self.assertEqual(gh.rest_calls, swap(7, "status:review", "status:done"))
        self.assertEqual(gh.board_writes, [])

    def test_reopened_sets_backlog(self):
        gh = FakeGitHub()
        run(gh, lambda s: s.handle_event("issues", issue_event("reopened", ["status:done"])))
        self.assertEqual(gh.rest_calls, swap(7, "status:done", "status:backlog"))

    def test_other_events_ignored(self):
        gh = FakeGitHub()
        run(gh, lambda s: s.handle_event("issues", issue_event("labeled", ["status:done"])))
        run(gh, lambda s: s.handle_event("pull_request", {"action": "opened"}))
        self.assertEqual(gh.rest_calls, [])


def board_item(item_id, content, status=None, target=None):
    values = [{}]
    if status:
        values.append({"name": status, "field": {"name": "Status"}})
    if target:
        values.append({"date": target, "field": {"name": "Target date"}})
    return {"id": item_id, "content": content, "fieldValues": {"nodes": values}}


def issue(number, state, labels, closed_at=None, open_pr=False, repo=REPO):
    return {
        "__typename": "Issue",
        "number": number,
        "state": state,
        "closedAt": closed_at,
        "repository": {"nameWithOwner": repo},
        "labels": {"nodes": [{"name": n} for n in labels]},
        "closedByPullRequestsReferences": {"nodes": [{"state": "OPEN"}] if open_pr else []},
    }


class ReconcileTest(unittest.TestCase):
    def test_labels_follow_board(self):
        items = [
            # label set by hand, board disagrees: the label goes back
            board_item("a", issue(1, "OPEN", ["status:in-progress"]), "Todo"),
            # in step: nothing
            board_item("b", issue(2, "OPEN", ["status:ready"]), "Todo"),
            board_item("c", issue(3, "OPEN", ["status:in-progress"]), "In Progress"),
            # open PR closes it: review
            board_item("d", issue(4, "OPEN", ["status:in-progress"], open_pr=True), "In Progress"),
            # PR gone: back to in-progress
            board_item("e", issue(5, "OPEN", ["status:review"]), "In Progress"),
            # board Done on an open issue
            board_item("f", issue(6, "OPEN", ["status:in-progress"]), "Done"),
            # no Status on the board: labels untouched
            board_item("g", issue(8, "OPEN", ["status:ready"])),
            # other repos, drafts and PRs are left alone
            board_item("h", issue(9, "OPEN", [], repo="x/y"), "Todo"),
            board_item("i", {"__typename": "DraftIssue"}, "Todo"),
            board_item("j", {"__typename": "PullRequest"}, "Todo"),
        ]
        gh = FakeGitHub(items)
        run(gh, lambda s: s.reconcile())
        self.assertEqual(
            gh.rest_calls,
            swap(1, "status:in-progress", "status:backlog")
            + swap(4, "status:in-progress", "status:review")
            + swap(5, "status:review", "status:in-progress")
            + swap(6, "status:in-progress", "status:done"),
        )
        self.assertEqual(gh.board_writes, [])

    def test_closed_issue_moves_to_done_with_close_date(self):
        items = [
            # missed by the built-in "Item closed" workflow
            board_item(
                "a",
                issue(1, "CLOSED", ["status:in-progress"], "2026-09-20T10:00:00Z"),
                "In Progress",
            ),
            # Done, but no Target date yet
            board_item("b", issue(2, "CLOSED", ["status:done"], "2026-09-21T23:30:00Z"), "Done"),
            # fully in step
            board_item(
                "c",
                issue(3, "CLOSED", ["status:done"], "2026-09-22T10:00:00Z"),
                "Done",
                "2026-09-22",
            ),
        ]
        gh = FakeGitHub(items)
        run(gh, lambda s: s.reconcile())
        self.assertEqual(gh.rest_calls, swap(1, "status:in-progress", "status:done"))
        self.assertEqual(
            gh.board_writes,
            [
                ("a", "f-status", {"singleSelectOptionId": "o-done"}),
                ("a", "f-target", {"date": "2026-09-20"}),
                ("b", "f-target", {"date": "2026-09-21"}),
            ],
        )

    def test_dry_run_writes_nothing(self):
        items = [board_item("a", issue(1, "CLOSED", [], "2026-09-20T10:00:00Z"), "Todo")]
        gh = FakeGitHub(items)
        s = run(gh, lambda s: s.reconcile(), dry_run=True)
        self.assertEqual((gh.rest_calls, gh.board_writes), ([], []))
        self.assertEqual(len(s.log), 3)


class MainTest(unittest.TestCase):
    def test_usage(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(bs.main([]), 2)


if __name__ == "__main__":
    unittest.main()
