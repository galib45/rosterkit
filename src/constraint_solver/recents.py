"""Recent-project list helpers (storage lives in QSettings, see gui.py)."""

from __future__ import annotations

from pathlib import Path


def _key(p: str) -> str:
    return str(Path(p).expanduser().resolve())


def push(items: list[str], path: str, limit: int = 10) -> list[str]:
    k = _key(path)
    return ([path] + [p for p in items if _key(p) != k])[:limit]


def prune(items: list[str]) -> list[str]:
    return [p for p in items if Path(p).is_file()]
