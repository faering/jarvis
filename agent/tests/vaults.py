"""Writing notes into a test vault (#349)."""

from pathlib import Path


def put(root: Path, path: str, body: str, **fields: str) -> None:
    file = root / path
    file.parent.mkdir(parents=True, exist_ok=True)
    meta = {"voice": "mattias", "created": "2026-12-13", "sensitivity": "private"} | fields
    front = "\n".join(f"{k}: {v}" for k, v in meta.items())
    file.write_text(f"---\n{front}\n---\n{body}\n", encoding="utf-8")
