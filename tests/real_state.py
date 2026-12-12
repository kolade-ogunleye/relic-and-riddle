"""The real-state guard: no code a test runs may open the checkout's own database, or write its logs, its host
state or its .env.

The suite also runs inside an install window, in the production tree (deployment/windows/
Update-ContentReleaseTree.ps1). PipelineDatabase() opens data/pipeline.db when it is given no path, and code the
tests reach does exactly that (the voice, music, illustration and paid-fallback ledgers, the bot, the
orchestrator): until this guard, a test run migrated the tree's real database, synced the topic bank into it and
left made-up usage rows in it. tests/conftest.py now sends every default-path database to a per-test folder
(`real_state_untouched`); this module is the proof that nothing reaches the real one all the same:

- in the test process, an audit hook (sys.addaudithook) refuses any sqlite3.connect to, or any open, rename,
  replace or delete of, the real database and its side files, and any write under logs/ and data/host/ or of a
  .env file, and records it; the test that did it fails with the path and the code that reached it (also when
  that code swallowed the refusal, as the usage recorders do);
- across processes (a script a test starts is outside the hook), the session compares the database, data/host/
  and .env at its end with its start and fails the run when one changed; a change under logs/ is reported and
  does not fail the run (a log line of another process using the same checkout cannot be told from a test's).

tests/tracked_writes.py guards the paths the release owns (everything git does not ignore); this guards the
host's own state, which git ignores.
"""
from __future__ import annotations

import hashlib
import os
import sys
import threading
import traceback
from pathlib import Path
from urllib.parse import unquote

from tests.tracked_writes import WATCHED, is_write

ROOT = Path(__file__).resolve().parent.parent
DATABASE = "data/pipeline.db"
WRITE_DIRS = ("logs", "data/host")
ENV_KEPT = ".env.example"   # the tracked template (tests/tracked_writes.py guards it)


def _norm(path) -> str | None:
    if isinstance(path, int) or path is None:
        return None
    try:
        return os.path.normcase(os.path.abspath(os.fsdecode(path)))
    except (TypeError, ValueError):
        return None


def _case(inner: str) -> str:
    """A path inside a root as _inner gives it: this platform's case rule, forward slashes."""
    return os.path.normcase(inner).replace(os.sep, "/")


def database_file(name) -> str | None:
    """The file a sqlite3.connect argument names, normalised; None for an in-memory or temporary database. A
    "file:" name is read as a URI (as sqlite3 does with uri=True): its path without the query."""
    try:
        text = os.fsdecode(name)
    except (TypeError, ValueError):
        return None
    if text.startswith("file:"):
        text = unquote(text[5:].split("?", 1)[0].split("#", 1)[0])
        if text.startswith("//"):   # file://host/path or file:///path
            text = "/" + text[2:].split("/", 1)[-1] if "/" in text[2:] else ""
        if len(text) > 2 and text[0] == "/" and text[2] == ":":   # /C:/path
            text = text[1:]
    if not text or text == ":memory:":
        return None
    return _norm(text)


class RealStateRefused(PermissionError):
    """Raised inside the open or the write itself, so the real file is never touched."""


class Guard:
    """The audit hook's state for the application roots given (the checkout, and config.BASE_DIR when a launcher
    variable points it elsewhere). Refusals are kept in `found` until a test's teardown takes them."""

    def __init__(self, roots):
        self.roots = sorted({r for r in (_norm(root) for root in roots) if r})
        self.found: list[str] = []
        self._lock = threading.Lock()
        self._inside = threading.local()

    def _inner(self, path: str) -> str | None:
        for root in self.roots:
            if path.startswith(root + os.sep):
                return path[len(root) + 1:].replace(os.sep, "/")
        return None

    def is_database(self, path: str | None) -> bool:
        """The real database, or a side file of it (-wal, -shm, -journal, .bak)."""
        inner = self._inner(path) if path else None
        return bool(inner) and inner.startswith(_case(DATABASE))

    def is_host_state(self, path: str | None) -> bool:
        """A path under logs/ or data/host/, or a .env file (not the tracked template)."""
        inner = self._inner(path) if path else None
        if not inner:
            return False
        if any(inner == d or inner.startswith(d + "/") for d in (_case(d) for d in WRITE_DIRS)):
            return True
        return "/" not in inner and (inner == ".env" or inner.startswith(".env.")) and inner != _case(ENV_KEPT)

    def _hits(self, event: str, args: tuple) -> list[str]:
        if event == "sqlite3.connect":
            path = database_file(args[0]) if args else None
            return [path] if self.is_database(path) else []
        if event == "open":   # the database: any open, also to read; the rest: writes
            path = _norm(args[0]) if args else None
            if self.is_database(path):
                return [path]
        return [p for p in (_norm(a) for a in is_write(event, args)) if self.is_database(p) or self.is_host_state(p)]

    def hook(self, event: str, args: tuple) -> None:
        if (event != "sqlite3.connect" and event not in WATCHED) or getattr(self._inside, "busy", False):
            return
        self._inside.busy = True
        try:
            hit = self._hits(event, args)
            if not hit:
                return
            stack = [f"{Path(f.filename).name}:{f.lineno} {f.name}" for f in traceback.extract_stack()[:-2]
                     if not f.filename.endswith("real_state.py") and (_norm(f.filename) or "").startswith(_norm(ROOT))]
            rel = [self._inner(p) or p for p in hit]
            with self._lock:
                self.found.append(f"{event} {', '.join(rel)} <- {' <- '.join(reversed(stack[-6:]))}")
        finally:
            self._inside.busy = False
        raise RealStateRefused(f"tests may not touch {', '.join(rel)}: it is this checkout's real state, not a "
                               "test's (tests/real_state.py)")

    def take(self) -> list[str]:
        with self._lock:
            found, self.found = self.found, []
        return found

    def unwatched(self):
        """A context in which this thread's own reads are not refused (the session's before-and-after state)."""
        return _Unwatched(self._inside)


class _Unwatched:
    def __init__(self, inside):
        self.inside = inside

    def __enter__(self):
        self.was = getattr(self.inside, "busy", False)
        self.inside.busy = True

    def __exit__(self, *exc):
        self.inside.busy = self.was


_guard: Guard | None = None


def install(roots=(ROOT,)) -> Guard:
    """Installs the hook once per process (an audit hook cannot be removed)."""
    global _guard
    if _guard is None:
        _guard = Guard(roots)
        sys.addaudithook(_guard.hook)
    return _guard


def _file(path: Path, content: bool) -> str:
    try:
        stat = path.stat()
    except OSError:
        return "absent"
    digest = ""
    if content:
        try:
            digest = " sha256 " + hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError as e:
            digest = f" unreadable ({type(e).__name__})"
    return f"{stat.st_size} bytes, modified {stat.st_mtime_ns}{digest}"


def _tree(folder: Path) -> dict[str, str]:
    found = {}
    for directory, _, files in os.walk(folder):
        for name in files:
            path = Path(directory) / name
            found[path.relative_to(folder.parent).as_posix()] = _file(path, content=False)
    return found


def session_state(root: Path = ROOT) -> dict[str, dict[str, str]]:
    """What the session compares: {"fails": the database (size, modification time and SHA-256), its write-ahead log
    (its size alone: a reader leaves it empty), every file under data/host/ and .env (size and modification time;
    .env is never read); "reported": every file under logs/}. A missing file is "absent"."""
    root = Path(root)
    guard = _guard
    if guard is not None:
        with guard.unwatched():
            return _session_state(root)
    return _session_state(root)


def _session_state(root: Path) -> dict[str, dict[str, str]]:
    database = root / DATABASE
    wal = database.with_name(database.name + "-wal")
    try:
        wal_size = wal.stat().st_size
    except OSError:
        wal_size = 0
    fails = {DATABASE: _file(database, content=True), DATABASE + "-wal": f"{wal_size} bytes",
             ".env": _file(root / ".env", content=False)}
    host = _tree(root / "data" / "host")
    fails.update({"data/" + name: state for name, state in host.items()})
    return {"fails": fails, "reported": _tree(root / "logs")}


def changed_since(before: dict[str, str] | None, after: dict[str, str] | None) -> list[str]:
    """The names whose state differs, each with what it was and what it is."""
    if before is None or after is None:
        return []
    return [f"{name}: {before.get(name, 'absent')} -> {after.get(name, 'absent')}"
            for name in sorted(set(before) | set(after)) if before.get(name, "absent") != after.get(name, "absent")]
