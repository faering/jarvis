#!/usr/bin/env python3
"""Keep the `status:*` labels and the Project board's Status in step (#174).

One owner for the Status field. Rules (docs/board-status.md):
- A closed issue is done: label `status:done`, board Done, Target date = close date.
- An open issue follows its `status:*` label; `status:done` (or none) on an open issue is
  stale (it was reopened) and becomes `status:backlog`.
- A PR that closes issues moves them to `status:review` (a draft PR: `status:in-progress`);
  closed unmerged, they go back to `status:in-progress`. A merge closes them (rule 1).
- PR cards on the board go to Done when the PR closes.

Labels are written with the repo token, the board with the project token. Without a
project token the board is skipped with a warning (labels still sync). Stdlib only.

Usage:
  board_status.py event                 # in Actions: GITHUB_EVENT_NAME + GITHUB_EVENT_PATH
  board_status.py reconcile [--dry-run] # every board item (start-issue, daily schedule)

Env: REPO_TOKEN (else GH_TOKEN, GITHUB_TOKEN), PROJECT_TOKEN (else GITHUB_PAT),
GITHUB_REPOSITORY (faering/jarvis), PROJECT_OWNER (faering), PROJECT_NUMBER (3).
"""

from __future__ import annotations

import json
import os
import sys
import urllib.parse
import urllib.request
from typing import Any

STATUSES = ["backlog", "ready", "in-progress", "review", "done"]
PREFIX = "status:"
BOARD = {
    "backlog": "Todo",
    "ready": "Todo",
    "in-progress": "In Progress",
    "review": "In Review",  # falls back to In Progress while the board has no such column
    "done": "Done",
}
FALLBACK = {"In Review": "In Progress"}
STATUS_FIELD = "Status"
TARGET_FIELD = "Target date"


# ---- rules (pure) -----------------------------------------------------------


def status_labels(labels: list[str]) -> list[str]:
    return [label[len(PREFIX) :] for label in labels if label.startswith(PREFIX)]


def desired_status(closed: bool, labels: list[str]) -> str:
    """The `status:*` value an issue should carry. Several labels: the most advanced wins."""
    if closed:
        return "done"
    present = [s for s in status_labels(labels) if s in STATUSES]
    if not present:
        return "backlog"
    best = max(present, key=STATUSES.index)
    return "backlog" if best == "done" else best


def label_changes(labels: list[str], want: str) -> tuple[list[str], str | None]:
    """(labels to remove, label to add or None) so exactly `status:<want>` remains."""
    remove = [label for label in labels if label.startswith(PREFIX) and label != PREFIX + want]
    add = None if PREFIX + want in labels else PREFIX + want
    return remove, add


def board_option(status: str, options: dict[str, str]) -> str:
    """The board column for a status, falling back when the board lacks it."""
    name = BOARD[status]
    return name if name in options else FALLBACK.get(name, name)


def pr_target(draft: bool) -> str:
    return "in-progress" if draft else "review"


# ---- GitHub I/O ---------------------------------------------------------------


class GitHub:
    """Thin REST + GraphQL client. `project=True` uses the project token."""

    def __init__(self, repo_token: str, project_token: str | None) -> None:
        self.repo_token = repo_token
        self.project_token = project_token

    def _call(self, method: str, url: str, body: Any, token: str) -> Any:
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Authorization", f"Bearer {token}")
        req.add_header("Accept", "application/vnd.github+json")
        req.add_header("X-GitHub-Api-Version", "2022-11-28")
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read()
        return json.loads(raw) if raw else None

    def graphql(self, query: str, variables: dict | None = None, project: bool = False) -> dict:
        token = self.project_token if project else self.repo_token
        if not token:
            raise RuntimeError("no project token")
        out = self._call(
            "POST",
            "https://api.github.com/graphql",
            {"query": query, "variables": variables or {}},
            token,
        )
        if out.get("errors"):
            raise RuntimeError(f"GraphQL: {out['errors']}")
        return out["data"]

    def rest(self, method: str, path: str, body: Any = None) -> Any:
        return self._call(method, f"https://api.github.com{path}", body, self.repo_token)


class Board:
    """The user-owned Project (v2): Status options and the Target date field."""

    def __init__(self, gh: GitHub, owner: str, number: int) -> None:
        self.gh = gh
        self.owner = owner
        self.number = number
        self._meta: dict | None = None

    @property
    def meta(self) -> dict:
        if self._meta is None:
            q = """query($owner:String!,$number:Int!){user(login:$owner){projectV2(number:$number){
              id fields(first:50){nodes{... on ProjectV2FieldCommon{id name}
              ... on ProjectV2SingleSelectField{options{id name}}}}}}}"""
            p = self.gh.graphql(q, {"owner": self.owner, "number": self.number}, project=True)
            p = p["user"]["projectV2"]
            fields = {f["name"]: f for f in p["fields"]["nodes"] if f}
            self._meta = {
                "id": p["id"],
                "status": fields[STATUS_FIELD]["id"],
                "options": {o["name"]: o["id"] for o in fields[STATUS_FIELD]["options"]},
                "target": fields[TARGET_FIELD]["id"],
            }
        return self._meta

    def item_for(self, content_id: str) -> str:
        """The board item of an issue, adding it if needed (idempotent)."""
        q = """mutation($p:ID!,$c:ID!){addProjectV2ItemById(input:{projectId:$p,contentId:$c}){
          item{id}}}"""
        d = self.gh.graphql(q, {"p": self.meta["id"], "c": content_id}, project=True)
        return d["addProjectV2ItemById"]["item"]["id"]

    def pr_item(self, pr_id: str) -> str | None:
        """The board item of a PR, or None when the PR isn't on the board (never added)."""
        q = """query($id:ID!){node(id:$id){... on PullRequest{projectItems(first:20){
          nodes{id project{id}}}}}}"""
        d = self.gh.graphql(q, {"id": pr_id}, project=True)
        for node in ((d.get("node") or {}).get("projectItems") or {}).get("nodes", []):
            if node["project"]["id"] == self.meta["id"]:
                return node["id"]
        return None

    def set_column(self, item: str, column: str) -> None:
        self._set(item, self.meta["status"], {"singleSelectOptionId": self.meta["options"][column]})

    def set_target(self, item: str, date: str) -> None:
        self._set(item, self.meta["target"], {"date": date})

    def _set(self, item: str, field: str, value: dict) -> None:
        q = """mutation($p:ID!,$i:ID!,$f:ID!,$v:ProjectV2FieldValue!){
          updateProjectV2ItemFieldValue(input:{projectId:$p,itemId:$i,fieldId:$f,value:$v}){
          projectV2Item{id}}}"""
        self.gh.graphql(q, {"p": self.meta["id"], "i": item, "f": field, "v": value}, project=True)

    def items(self) -> list[dict]:
        """Every board item with its content and current Status / Target date."""
        q = """query($owner:String!,$number:Int!,$after:String){user(login:$owner){
          projectV2(number:$number){items(first:100,after:$after){
          pageInfo{hasNextPage endCursor}
          nodes{id content{__typename
            ... on Issue{id number state closedAt repository{nameWithOwner}
              labels(first:50){nodes{name}}}
            ... on PullRequest{id number state repository{nameWithOwner}}}
          fieldValues(first:30){nodes{
            ... on ProjectV2ItemFieldSingleSelectValue{name field{...F}}
            ... on ProjectV2ItemFieldDateValue{date field{...F}}}}}}}}}
          fragment F on ProjectV2FieldConfiguration{... on ProjectV2FieldCommon{name}}"""
        out, after = [], None
        while True:
            v = {"owner": self.owner, "number": self.number, "after": after}
            page = self.gh.graphql(q, v, project=True)["user"]["projectV2"]["items"]
            out += page["nodes"]
            if not page["pageInfo"]["hasNextPage"]:
                return out
            after = page["pageInfo"]["endCursor"]


# ---- actions ------------------------------------------------------------------


class Syncer:
    def __init__(self, gh: GitHub, board: Board, repo: str, dry_run: bool = False) -> None:
        self.gh = gh
        self.board = board
        self.repo = repo
        self.dry_run = dry_run
        self.board_ok = gh.project_token is not None
        self.log: list[str] = []
        if not self.board_ok:
            warn("PROJECT_TOKEN is not set: board skipped, labels only (docs/board-status.md)")

    def note(self, msg: str) -> None:
        self.log.append(msg)
        print(("(dry run) " if self.dry_run else "") + msg)

    def fix_labels(self, number: int, labels: list[str], want: str) -> None:
        remove, add = label_changes(labels, want)
        for label in remove:
            self.note(f"#{number}: remove label {label}")
            if not self.dry_run:
                name = urllib.parse.quote(label, safe="")
                self.gh.rest("DELETE", f"/repos/{self.repo}/issues/{number}/labels/{name}")
        if add:
            self.note(f"#{number}: add label {add}")
            if not self.dry_run:
                self.gh.rest(
                    "POST", f"/repos/{self.repo}/issues/{number}/labels", {"labels": [add]}
                )

    def sync_issue(
        self,
        number: int,
        node_id: str,
        labels: list[str],
        want: str,
        closed_at: str | None = None,
    ) -> None:
        """Event path: set `status:<want>`, then the board (and Target date once closed)."""
        self.fix_labels(number, labels, want)
        if not self.board_ok:
            return
        column = board_option(want, self.board.meta["options"])
        self.note(f"#{number}: board {column}")
        if self.dry_run:
            return
        item = self.board.item_for(node_id)
        self.board.set_column(item, column)
        if want == "done" and closed_at:
            self.note(f"#{number}: Target date {closed_at[:10]}")
            self.board.set_target(item, closed_at[:10])

    def pr_done(self, pr_number: int, pr_id: str) -> None:
        if not self.board_ok:
            return
        item = self.board.pr_item(pr_id)
        if item:
            self.note(f"PR #{pr_number}: board Done")
            if not self.dry_run:
                self.board.set_column(item, "Done")

    def handle_event(self, name: str, event: dict) -> None:
        if name == "issues":
            issue = event["issue"]
            labels = [label["name"] for label in issue.get("labels", [])]
            closed = issue["state"] == "closed"
            basis = labels
            if event["action"] == "labeled":
                added = event["label"]["name"]
                if not added.startswith(PREFIX):
                    return
                basis = [added]  # the label just set wins over any other status label
                if not closed and added == PREFIX + "done":
                    msg = "status:done on an open issue; closing it is what makes it done"
                    warn(f"#{issue['number']}: {msg}")
            elif event["action"] == "reopened":
                basis = [x for x in labels if x != PREFIX + "done"]
            want = desired_status(closed, basis)
            self.sync_issue(issue["number"], issue["node_id"], labels, want, issue.get("closed_at"))
        elif name in ("pull_request", "pull_request_target"):
            self.handle_pr(event)

    def handle_pr(self, event: dict) -> None:
        pr = event["pull_request"]
        action = event["action"]
        if action == "closed":
            self.pr_done(pr["number"], pr["node_id"])
            if pr.get("merged"):
                return  # GitHub closes the linked issues; the issues event takes it from there
        for issue in self.closing_issues(pr["number"]):
            labels = [n["name"] for n in issue["labels"]["nodes"]]
            current = desired_status(False, labels)
            if action == "closed":
                if current != "review":
                    continue
                want = "in-progress"
            else:
                want = pr_target(bool(pr.get("draft")))
                # Only move forward: a PR never pulls an issue back from review.
                if STATUSES.index(current) >= STATUSES.index(want):
                    want = current
            self.sync_issue(issue["number"], issue["id"], labels, want)

    def closing_issues(self, pr_number: int) -> list[dict]:
        owner, name = self.repo.split("/")
        q = """query($o:String!,$n:String!,$pr:Int!){repository(owner:$o,name:$n){
          pullRequest(number:$pr){closingIssuesReferences(first:50){nodes{
          id number state repository{nameWithOwner} labels(first:50){nodes{name}}}}}}}"""
        d = self.gh.graphql(q, {"o": owner, "n": name, "pr": pr_number})
        nodes = d["repository"]["pullRequest"]["closingIssuesReferences"]["nodes"]
        return [
            n
            for n in nodes
            if n["state"] == "OPEN" and n["repository"]["nameWithOwner"] == self.repo
        ]

    def reconcile(self) -> None:
        """Fix every board item whose label, Status or close date drifted."""
        options = self.board.meta["options"]
        for item in self.board.items():
            content = item.get("content") or {}
            if content.get("repository", {}).get("nameWithOwner") != self.repo:
                continue
            values = {}
            for v in item["fieldValues"]["nodes"]:
                if v and v.get("field"):
                    values[v["field"]["name"]] = v.get("name") or v.get("date")
            column = values.get(STATUS_FIELD)
            number = content["number"]
            if content["__typename"] == "PullRequest":
                if content["state"] != "OPEN" and column != "Done":
                    self.note(f"PR #{number}: board {column} -> Done")
                    if not self.dry_run:
                        self.board.set_column(item["id"], "Done")
                continue
            closed = content["state"] == "CLOSED"
            labels = [n["name"] for n in content["labels"]["nodes"]]
            want = desired_status(closed, labels)
            self.fix_labels(number, labels, want)
            want_column = board_option(want, options)
            if column != want_column:
                self.note(f"#{number}: board {column} -> {want_column}")
                if not self.dry_run:
                    self.board.set_column(item["id"], want_column)
            closed_on = (content.get("closedAt") or "")[:10]
            if closed and closed_on and values.get(TARGET_FIELD) != closed_on:
                self.note(f"#{number}: Target date {values.get(TARGET_FIELD)} -> {closed_on}")
                if not self.dry_run:
                    self.board.set_target(item["id"], closed_on)


def warn(msg: str) -> None:
    prefix = "::warning::" if os.environ.get("GITHUB_ACTIONS") else "warning: "
    print(prefix + msg, file=sys.stderr)


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in ("event", "reconcile"):
        print(__doc__, file=sys.stderr)
        return 2
    env = os.environ
    repo_token = env.get("REPO_TOKEN") or env.get("GH_TOKEN") or env.get("GITHUB_TOKEN")
    if not repo_token:
        print("error: no REPO_TOKEN / GH_TOKEN / GITHUB_TOKEN", file=sys.stderr)
        return 2
    project_token = env.get("PROJECT_TOKEN") or env.get("GITHUB_PAT") or None
    gh = GitHub(repo_token, project_token)
    board = Board(gh, env.get("PROJECT_OWNER", "faering"), int(env.get("PROJECT_NUMBER", "3")))
    repo = env.get("GITHUB_REPOSITORY", "faering/jarvis")
    syncer = Syncer(gh, board, repo, dry_run="--dry-run" in argv)
    if argv[0] == "event":
        with open(env["GITHUB_EVENT_PATH"], encoding="utf-8") as f:
            syncer.handle_event(env["GITHUB_EVENT_NAME"], json.load(f))
    else:
        if not syncer.board_ok:
            print("error: reconcile needs PROJECT_TOKEN or GITHUB_PAT", file=sys.stderr)
            return 2
        syncer.reconcile()
        if not syncer.log:
            print("board and labels in step")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
