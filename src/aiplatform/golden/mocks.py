"""MOCK responders for golden-path use cases, so a new use case runs end to end with no key and no spend.

A use case may ship ``usecases/<name>/mock.py`` with ``respond(text: str) -> str``. The gateway's mock assistant
model calls it when a user message starts with that use case's task line (``TASK: <NAME>``). Mock output proves
the wiring and the checks, never the model's quality: that takes a live eval run (``scripts/usecase_eval.py
--live``), which needs the owner's approval.
"""

from __future__ import annotations

import importlib.util
from collections.abc import Callable
from functools import cache
from pathlib import Path

from aiplatform.golden.spec import NAME, USECASES

Responder = Callable[[str], str]
TASK_PREFIX = "TASK: "


def _load(folder: Path) -> Responder | None:
    path = folder / "mock.py"
    if not path.is_file():
        return None
    stat = path.stat()
    return _load_version(str(path), stat.st_mtime_ns, stat.st_size)


@cache
def _load_version(file: str, mtime_ns: int, size: int) -> Responder | None:
    """Loaded once per file version: an edited mock is picked up without a restart."""
    path = Path(file)
    spec = importlib.util.spec_from_file_location(f"usecase_mock_{path.parent.name.replace('-', '_')}", path)
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    respond = getattr(module, "respond", None)
    return respond if callable(respond) else None


# Folders searched for use cases, in order. The app adds AIP_USECASES_DIR when it is set (tests use a temp folder).
ROOTS: list[Path] = [USECASES]


def add_root(root: Path) -> None:
    if root not in ROOTS:
        ROOTS.insert(0, root)


def responder(text: str) -> Responder | None:
    """The mock responder named by the message's task line, or None."""
    first = text.split("\n", 1)[0]
    if not first.startswith(TASK_PREFIX):
        return None
    name = first[len(TASK_PREFIX) :].strip().lower()
    if not NAME.fullmatch(name):
        return None
    for root in ROOTS:
        folder = root / name
        if folder.is_dir():
            return _load(folder)
    return None
