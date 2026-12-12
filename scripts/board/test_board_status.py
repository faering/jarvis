"""Tests for board_status.py with a fake GitHub (stdlib only, no network).

Run: python3 -m unittest discover -s scripts/board
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import board_status as bs  # noqa: E402

REPO = "faering/jarvis"
OPTIONS = {"Todo": "o-todo", "In Progress": "o-prog", "Done": "o-done"}


class FakeGitHub:
    """Records writes; answers GraphQL reads from canned data."""

    def __init__(self, project_token="p", options=None, items=None, closing=None, pr_items=None):
        self.repo_token = "r"
        self.project_token = project_token
        self.options = options or OPTIONS
        self.items = items or []
        self.closing = closing or []
        self.pr_items = pr_items or []
        self.rest_calls = []
        self.board_writes = []

    def rest(self, method, path, body=None):
        self.rest_calls.append((method, path, body))

    def graphql(self, query, variables=None, project=False):
        variables = variables or {}
        if "fields(first:50)" in query:
            assert project
            status = {"id": "f-status", "name": "Status"}
            status["options"] = [{"id": v, "name": k} for k, v in self.options.items()]
            fields = [status, {"id": "f-target", "name": "Target date"}, {}]
            return {"user": {"projectV2": {"id": "P", "fields": {"nodes": fields}}}}
        if "addProjectV2ItemById" in query:
            assert project
            return {"addProjectV2ItemById": {"item": {"id": "item-" + variables["c"]}}}
        if "updateProjectV2ItemFieldValue" in query:
            assert project
            self.board_writes.append((variables["i"], variables["f"], variables["v"]))
            return {}
        if "closingIssuesReferences" in query:
            assert not project
            nodes = self.closing
            return {"repository": {"pullRequest": {"closingIssuesReferences": {"nodes": nodes}}}}
        if "projectItems" in query:
            nodes = [{"id": i, "project": {"id": "P"}} for i in self.pr_items]
            return {"node": {"projectItems": {"nodes": nodes}}}
        if "items(first:100" in query:
            page = {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": self.items}
            return {"user": {"projectV2": {"items": page}}}
        raise AssertionError(query)


def syncer(gh, dry_run=False):
    return bs.Syncer(gh, bs.Board(gh, "faering", 3), REPO, dry_run=dry_run)


def issue_event(action, state="open", labels=(), label=None, closed_at=None):
    issue = {
        "number": 7,
        "node_id": "I7",
        "state": state,
        "closed_at": closed_at,
        "labels": [{"name": n} for n in labels],
    }
    event = {"action": action, "issue": issue}
    if label:
        event["label"] = {"name": label}
    return event


def labels_url(name=""):
    base = f"/repos/{REPO}/issues/7/labels"
    return f"{base}/{name.replace(':', '%3A')}" if name else base


class RulesTest(unittest.TestCase):
    def test_closed_is_done(self):
        self.assertEqual(bs.desired_status(True, ["status:in-progress"]), "done")

    def test_open_follows_label(self):
        self.assertEqual(bs.desired_status(False, ["type:task", "status:ready"]), "ready")

    def test_open_done_or_unlabeled_is_backlog(self):
        self.assertEqual(bs.desired_status(False, ["status:done"]), "backlog")
        self.assertEqual(bs.desired_status(False, ["type:bug"]), "backlog")

    def test_several_labels_most_advanced_wins(self):
        self.assertEqual(bs.desired_status(False, ["status:backlog", "status:review"]), "review")

    def test_label_changes(self):
        labels = ["type:task", "status:backlog", "status:ready"]
        self.assertEqual(bs.label_changes(labels, "ready"), (["status:backlog"], None))
        self.assertEqual(bs.label_changes(["type:task"], "done"), ([], "status:done"))

    def test_review_column_falls_back(self):
        self.assertEqual(bs.board_option("review", OPTIONS), "In Progress")
        with_review = dict(OPTIONS, **{"In Review": "o-rev"})
        self.assertEqual(bs.board_option("review", with_review), "In Review")
        self.assertEqual(bs.board_option("ready", OPTIONS), "Todo")


class IssueEventTest(unittest.TestCase):
    def test_closed(self):
        gh = FakeGitHub()
        event = issue_event(
            "closed",
            "closed",
            ["type:task", "status:in-progress"],
            closed_at="2026-12-01T23:10:00Z",
        )
        syncer(gh).handle_event("issues", event)
        self.assertEqual(
            gh.rest_calls,
            [
                ("DELETE", labels_url("status:in-progress"), None),
                ("POST", labels_url(), {"labels": ["status:done"]}),
            ],
        )
        self.assertEqual(
            gh.board_writes,
            [
                ("item-I7", "f-status", {"singleSelectOptionId": "o-done"}),
                ("item-I7", "f-target", {"date": "2026-12-01"}),
            ],
        )

    def test_reopened(self):
        gh = FakeGitHub()
        syncer(gh).handle_event("issues", issue_event("reopened", labels=["status:done"]))
        self.assertEqual(
            gh.rest_calls,
            [
                ("DELETE", labels_url("status:done"), None),
                ("POST", labels_url(), {"labels": ["status:backlog"]}),
            ],
        )
        self.assertEqual(
            gh.board_writes, [("item-I7", "f-status", {"singleSelectOptionId": "o-todo"})]
        )

    def test_labeled_by_hand_replaces_old_label(self):
        gh = FakeGitHub()
        event = issue_event(
            "labeled", labels=["status:backlog", "status:in-progress"], label="status:in-progress"
        )
        syncer(gh).handle_event("issues", event)
        self.assertEqual(gh.rest_calls, [("DELETE", labels_url("status:backlog"), None)])
        self.assertEqual(
            gh.board_writes, [("item-I7", "f-status", {"singleSelectOptionId": "o-prog"})]
        )

    def test_other_label_ignored(self):
        gh = FakeGitHub()
        syncer(gh).handle_event(
            "issues", issue_event("labeled", labels=["prio:P1"], label="prio:P1")
        )
        self.assertEqual((gh.rest_calls, gh.board_writes), ([], []))

    def test_no_project_token_still_fixes_labels(self):
        gh = FakeGitHub(project_token=None)
        syncer(gh).handle_event("issues", issue_event("closed", "closed", ["status:review"]))
        self.assertEqual(len(gh.rest_calls), 2)
        self.assertEqual(gh.board_writes, [])

    def test_dry_run_writes_nothing(self):
        gh = FakeGitHub()
        s = syncer(gh, dry_run=True)
        s.handle_event(
            "issues",
            issue_event("closed", "closed", ["status:review"], closed_at="2026-12-01T00:00:00Z"),
        )
        self.assertEqual((gh.rest_calls, gh.board_writes), ([], []))
        self.assertTrue(s.log)


def linked(number, labels):
    return {
        "id": f"I{number}",
        "number": number,
        "state": "OPEN",
        "repository": {"nameWithOwner": REPO},
        "labels": {"nodes": [{"name": n} for n in labels]},
    }


def pr_event(action, draft=False, merged=False):
    return {
        "action": action,
        "pull_request": {"number": 9, "node_id": "PR9", "draft": draft, "merged": merged},
    }


class PullRequestEventTest(unittest.TestCase):
    def test_opened_moves_linked_issue_to_review(self):
        gh = FakeGitHub(closing=[linked(7, ["status:in-progress"])])
        syncer(gh).handle_event("pull_request_target", pr_event("opened"))
        self.assertEqual(
            gh.rest_calls,
            [
                ("DELETE", labels_url("status:in-progress"), None),
                ("POST", labels_url(), {"labels": ["status:review"]}),
            ],
        )
        self.assertEqual(
            gh.board_writes, [("item-I7", "f-status", {"singleSelectOptionId": "o-prog"})]
        )

    def test_draft_means_in_progress(self):
        gh = FakeGitHub(closing=[linked(7, ["status:ready"])])
        syncer(gh).handle_event("pull_request_target", pr_event("opened", draft=True))
        self.assertIn(("POST", labels_url(), {"labels": ["status:in-progress"]}), gh.rest_calls)

    def test_never_moves_back(self):
        gh = FakeGitHub(closing=[linked(7, ["status:review"])])
        syncer(gh).handle_event("pull_request_target", pr_event("converted_to_draft", draft=True))
        self.assertEqual(gh.rest_calls, [])

    def test_closed_unmerged_back_to_in_progress(self):
        gh = FakeGitHub(closing=[linked(7, ["status:review"])], pr_items=["item-PR9"])
        syncer(gh).handle_event("pull_request_target", pr_event("closed"))
        self.assertIn(("POST", labels_url(), {"labels": ["status:in-progress"]}), gh.rest_calls)
        self.assertIn(("item-PR9", "f-status", {"singleSelectOptionId": "o-done"}), gh.board_writes)

    def test_merged_only_closes_pr_card(self):
        gh = FakeGitHub(closing=[linked(7, ["status:review"])], pr_items=["item-PR9"])
        syncer(gh).handle_event("pull_request_target", pr_event("closed", merged=True))
        self.assertEqual(gh.rest_calls, [])
        self.assertEqual(
            gh.board_writes, [("item-PR9", "f-status", {"singleSelectOptionId": "o-done"})]
        )

    def test_other_repo_issues_ignored(self):
        other = linked(7, ["status:ready"])
        other["repository"]["nameWithOwner"] = "someone/else"
        gh = FakeGitHub(closing=[other])
        syncer(gh).handle_event("pull_request_target", pr_event("opened"))
        self.assertEqual(gh.rest_calls, [])


def board_item(item_id, content, status=None, target=None):
    values = [{}]
    if status:
        values.append({"name": status, "field": {"name": "Status"}})
    if target:
        values.append({"date": target, "field": {"name": "Target date"}})
    return {"id": item_id, "content": content, "fieldValues": {"nodes": values}}


def issue_content(number, state, labels, closed_at=None, repo=REPO):
    return {
        "__typename": "Issue",
        "id": f"I{number}",
        "number": number,
        "state": state,
        "closedAt": closed_at,
        "repository": {"nameWithOwner": repo},
        "labels": {"nodes": [{"name": n} for n in labels]},
    }


class ReconcileTest(unittest.TestCase):
    def test_fixes_only_drift(self):
        items = [
            # closed, still In Progress (the 2026-09-28 drift)
            board_item(
                "a",
                issue_content(7, "CLOSED", ["status:in-progress"], "2026-09-20T10:00:00Z"),
                "In Progress",
            ),
            # in step: no writes
            board_item("b", issue_content(8, "OPEN", ["status:ready"]), "Todo"),
            board_item(
                "c",
                issue_content(9, "CLOSED", ["status:done"], "2026-09-21T10:00:00Z"),
                "Done",
                "2026-09-21",
            ),
            # label moved by hand, board lagging
            board_item("d", issue_content(10, "OPEN", ["status:in-progress"]), "Todo"),
            # closed PR card
            board_item(
                "e",
                {
                    "__typename": "PullRequest",
                    "id": "PR1",
                    "number": 1,
                    "state": "MERGED",
                    "repository": {"nameWithOwner": REPO},
                },
                "In Progress",
            ),
            # other repos and drafts are left alone
            board_item(
                "f", issue_content(11, "CLOSED", [], "2026-09-21T10:00:00Z", repo="x/y"), "Todo"
            ),
            board_item("g", {"__typename": "DraftIssue"}, "Todo"),
        ]
        gh = FakeGitHub(items=items)
        syncer(gh).reconcile()
        self.assertEqual(
            gh.rest_calls,
            [
                ("DELETE", labels_url("status:in-progress"), None),
                ("POST", labels_url(), {"labels": ["status:done"]}),
            ],
        )
        self.assertEqual(
            gh.board_writes,
            [
                ("a", "f-status", {"singleSelectOptionId": "o-done"}),
                ("a", "f-target", {"date": "2026-09-20"}),
                ("d", "f-status", {"singleSelectOptionId": "o-prog"}),
                ("e", "f-status", {"singleSelectOptionId": "o-done"}),
            ],
        )

    def test_dry_run(self):
        items = [board_item("a", issue_content(7, "CLOSED", [], "2026-09-20T10:00:00Z"), "Todo")]
        gh = FakeGitHub(items=items)
        s = syncer(gh, dry_run=True)
        s.reconcile()
        self.assertEqual((gh.rest_calls, gh.board_writes), ([], []))
        self.assertEqual(len(s.log), 3)


class MainTest(unittest.TestCase):
    def test_usage(self):
        self.assertEqual(bs.main([]), 2)


if __name__ == "__main__":
    unittest.main()
