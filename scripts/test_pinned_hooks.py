"""Tests for the pinned-actions, -hooks, -images (#324) and -pip (#329) pygrep hooks.

Reads each hook's regex straight from .pre-commit-config.yaml, so the test checks what
pre-commit runs. pygrep flags a line when the regex matches it (re.search per line).
Usage: python3 -m unittest scripts/test_pinned_hooks.py
"""

import re
import unittest
from pathlib import Path

CONFIG = Path(__file__).resolve().parent.parent / ".pre-commit-config.yaml"
SHA = "a" * 40
DIGEST = "b" * 64


def hook_regex(hook_id: str) -> re.Pattern[str]:
    """The `entry:` of a hook, a single-quoted YAML scalar ('' is a literal ')."""
    lines = CONFIG.read_text().splitlines()
    start = lines.index(f"      - id: {hook_id}")
    for line in lines[start + 1 :]:
        m = re.match(r"^\s+entry: '(.*)'$", line)
        if m:
            return re.compile(m.group(1).replace("''", "'"))
    raise AssertionError(f"no entry for {hook_id}")


class PinnedHooks(unittest.TestCase):
    def check(self, hook_id: str, flagged: list[str], allowed: list[str]) -> None:
        rx = hook_regex(hook_id)
        for line in flagged:
            with self.subTest(hook=hook_id, flagged=line):
                self.assertIsNotNone(rx.search(line))
        for line in allowed:
            with self.subTest(hook=hook_id, allowed=line):
                self.assertIsNone(rx.search(line))

    def test_actions(self) -> None:
        self.check(
            "pinned-actions",
            flagged=[
                "      - uses: actions/checkout@v4",
                "      - uses: actions/checkout@main",
                "        uses: actions/checkout@v4 # v4.1.0",
                f"      - uses: actions/checkout@{SHA}",
                # Extra text after the version stops Dependabot rewriting the comment.
                f"      - uses: actions/checkout@{SHA} # v4.1.0 (pinned: x)",
                f"      - uses: actions/checkout@{SHA[:7]} # v4.1.0",
                '      - uses: "actions/checkout@v4"',
                "    uses: org/repo/.github/workflows/x.yml@main",
                "      - uses: docker://alpine:3.20",
            ],
            allowed=[
                f"      - uses: actions/checkout@{SHA} # v4.1.0",
                f'      - uses: "actions/checkout@{SHA}" # v4.1.0',
                f"      - uses: dtolnay/rust-toolchain@{SHA} # 1.98.1",
                f"    uses: org/repo/.github/workflows/x.yml@{SHA} # v1.0.0",
                "      - uses: ./.github/actions/setup",
                f"      - uses: docker://alpine:3.20@sha256:{DIGEST}",
                "      # uses: actions/checkout@v4",
            ],
        )

    def test_hooks(self) -> None:
        self.check(
            "pinned-hooks",
            flagged=[
                "    rev: v6.0.0",
                f"    rev: {SHA}",
                f"    rev: {SHA} # v6.0.0",
            ],
            allowed=[f"    rev: {SHA} # frozen: v6.0.0"],
        )

    def test_images(self) -> None:
        self.check(
            "pinned-images",
            flagged=[
                "    image: ollama/ollama:0.34.3",
                '    image: "ollama/ollama:0.34.3"',
                "FROM python:3.14-slim",
                "FROM python:3.14-slim AS build",
                "FROM --platform=$BUILDPLATFORM python:3.14",
            ],
            allowed=[
                f"    image: ollama/ollama:0.34.3@sha256:{DIGEST}",
                f'    image: "ollama/ollama:0.34.3@sha256:{DIGEST}"',
                "    image: jarvis-agent:dev",
                "    image: ghcr.io/x/y:${TAG}",
                f"FROM python:3.14-slim@sha256:{DIGEST} AS build",
                f"FROM --platform=$BUILDPLATFORM python:3.14@sha256:{DIGEST}",
                "FROM build",
                "FROM scratch",
            ],
        )

    def test_pip(self) -> None:
        req = "-r ci/requirements.txt"
        self.check(
            "pinned-pip",
            flagged=[
                "      - run: pip install pre-commit",
                "      - run: pip3 install commitizen==4.0.0",
                "          python -m pip install -r ci/requirements.txt",
                "          uv pip install pre-commit",
                "      - run: pipx install pre-commit",
                "      - run: uv tool install commitizen",
                "      - run: npm i -g pnpm",
                "      - run: npm install --global pnpm@10",
            ],
            allowed=[
                f"      - run: pip install --require-hashes {req}",
                f"          python3 -m pip install --require-hashes --only-binary ':all:' {req}",
                "      - run: pnpm install --frozen-lockfile",
                "      - run: npm install",
                "      # pip install pre-commit",
                "          sudo apt-get install -y curl",
            ],
        )


if __name__ == "__main__":
    unittest.main()
