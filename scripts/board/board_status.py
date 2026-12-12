#!/usr/bin/env python3
"""Make the `status:*` labels mirror the Project board's Status (#174).

The board's Status is the source of truth; labels follow it (docs/board-status.md):
- Todo -> `status:backlog` (an existing `status:ready` is kept)
- In Progress -> `status:in-progress`, or `status:review` while an open PR closes the issue
- Done -> `status:done`
- A closed issue is `status:done`; if the board doesn't say Done yet, it is moved to Done.
  Every closed issue gets Target date = its close date (roadmap rule 3).
A label set by hand that disagrees with the board is put back (and logged).

GitHub sends no repository event for changes on a user-owned board, so `reconcile` runs on
a schedule. The `event` mode handles what needs no board access: issue closed ->
`status:done`, reopened -> `status:backlog`. Stdlib only.

Usage:
  board_status.py event                 # in Actions: GITHUB_EVENT_NAME + GITHUB_EVENT_PATH
  board_status.py reconcile [--dry-run] # every board item (schedule, start-issue)

Env: REPO_TOKEN (else GH_TOKEN, GITHUB_TOKEN) for labels, PROJECT_TOKEN (else GITHUB_PAT)
for the board, GITHUB_REPOSITORY (faering/jarvis), PROJECT_OWNER (faering), PROJECT_NUMBER (3).
"""

from __future__ import annotations

import json
import os
import sys
import urllib.parse
import urllib.request
from typing import Any

PREFIX = "status:"
STATUS_FIELD = "Status"
TARGET_FIELD = "Target date"
DONE = "Done"


# ---- rules (pure) -----------------------------------------------------------


def desired_label(column: str | None, closed: bool, labels: list[str], open_pr: bool) -> str | None:
    """The `status:*` value the board implies, or None when the board has no Status."""
    if closed or column == DONE:
        return "done"
    if column == "Todo":
        return "ready" if PREFIX + "ready" in labels else "backlog"
    if column == "In Progress":
        return "review" if open_pr else "in-progress"
    return None


def label_changes(labels: list[str], want: str) -> tuple[list[str], str | None]:
    """(labels to remove, label to add or None) so exactly `status:<want>` remains."""
    remove = [label for label in labels if label.startswith(PREFIX) and label != PREFIX + want]
    add = None if PREFIX + want in labels else PREFIX + want
    return remove, add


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
    """The user-owned Project (v2): Status options, Target date, and its items."""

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
        """Every board item with its issue, the issue's open closing PRs, Status, Target date."""
        q = """query($owner:String!,$number:Int!,$after:String){user(login:$owner){
          projectV2(number:$number){items(first:100,after:$after){
          pageInfo{hasNextPage endCursor}
          nodes{id content{__typename
            ... on Issue{number state closedAt repository{nameWithOwner}
              labels(first:50){nodes{name}}
              closedByPullRequestsReferences(first:5,includeClosedPrs:false){nodes{state}}}}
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
        self.log: list[str] = []

    def note(self, msg: str) -> None:
        self.log.append(msg)
        print(("(dry run) " if self.dry_run else "") + msg)

    def fix_labels(self, number: int, labels: list[str], want: str, why: str = "") -> None:
        remove, add = label_changes(labels, want)
        if remove or add:
            old = ", ".join(remove) or "no status label"
            self.note(f"#{number}: label {old} -> status:{want}{why}")
        if self.dry_run:
            return
        for label in remove:
            name = urllib.parse.quote(label, safe="")
            self.gh.rest("DELETE", f"/repos/{self.repo}/issues/{number}/labels/{name}")
        if add:
            self.gh.rest("POST", f"/repos/{self.repo}/issues/{number}/labels", {"labels": [add]})

    def handle_event(self, name: str, event: dict) -> None:
        """Label-only fast path; the board itself is read on the schedule."""
        if name != "issues" or event["action"] not in ("closed", "reopened"):
            return
        issue = event["issue"]
        labels = [label["name"] for label in issue.get("labels", [])]
        want = "done" if event["action"] == "closed" else "backlog"
        self.fix_labels(issue["number"], labels, want, f" (issue {event['action']})")

    def reconcile(self) -> None:
        """Labels follow the board; closed issues get Done and their close date."""
        for item in self.board.items():
            content = item.get("content") or {}
            if content.get("__typename") != "Issue":
                continue
            if content["repository"]["nameWithOwner"] != self.repo:
                continue
            values = {}
            for v in item["fieldValues"]["nodes"]:
                if v and v.get("field"):
                    values[v["field"]["name"]] = v.get("name") or v.get("date")
            column = values.get(STATUS_FIELD)
            number = content["number"]
            closed = content["state"] == "CLOSED"
            labels = [n["name"] for n in content["labels"]["nodes"]]
            prs = content.get("closedByPullRequestsReferences") or {"nodes": []}
            open_pr = any(pr["state"] == "OPEN" for pr in prs["nodes"])
            want = desired_label(column, closed, labels, open_pr)
            if want:
                self.fix_labels(number, labels, want, f" (board: {column or '-'})")
            if not closed:
                continue
            if column != DONE:
                self.note(f"#{number}: closed, board {column or '-'} -> {DONE}")
                if not self.dry_run:
                    self.board.set_column(item["id"], DONE)
            closed_on = (content.get("closedAt") or "")[:10]
            if closed_on and values.get(TARGET_FIELD) != closed_on:
                self.note(f"#{number}: Target date {values.get(TARGET_FIELD)} -> {closed_on}")
                if not self.dry_run:
                    self.board.set_target(item["id"], closed_on)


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
        return 0
    if not project_token:
        print(
            "error: reconcile needs PROJECT_TOKEN (or GITHUB_PAT): the board is user-owned"
            " and GITHUB_TOKEN can't read it (docs/board-status.md)",
            file=sys.stderr,
        )
        return 2
    syncer.reconcile()
    if not syncer.log:
        print("labels match the board")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
