"""The real-state guard: no code a test runs may open the checkout's own database or its .env, or write its logs,
its host state, its music audio or its output folder.

The suite also runs inside an install window, in the production tree (deployment/windows/
Update-ContentReleaseTree.ps1). PipelineDatabase() opens data/pipeline.db when it is given no path, and code the
tests reach does exactly that (the voice, music, illustration and paid-fallback ledgers, the bot, the
orchestrator): until this guard, a test run migrated the tree's real database, synced the topic bank into it and
left made-up usage rows in it. tests/conftest.py now sends every default-path database to a per-test folder
(`real_state_untouched`); this module is the proof that nothing reaches the real one all the same:

- in the test process, an audit hook (sys.addaudithook) refuses any sqlite3.connect to, or any open, rename,
  replace, delete, re-timing or hard link of, the real database and its side files; any open of a .env file, to
  read it too (a test's settings are the code's defaults: tests/conftest.py names the checkout's .env in
  config.ENV_FILE_SWITCH, so the application does not read it either); and any write under logs/,
  data/host/, data/music/ and output/; and records it. The test that did it fails with the path and the code
  that reached it (also when that code swallowed the refusal, as the usage recorders and the run clean-up do);
- across processes (a script a test starts is outside the hook), the session compares the database, data/host/,
  data/music/, output/ and .env at its end with its start and fails the run when one changed; a change under
  logs/ is reported and does not fail the run (a log line of another process using the same checkout cannot be
  told from a test's).

What is prevented, and what is only detected. Prevented: a file call Python itself makes in the test process
(the events the hook watches). Not prevented: what a native library does with a path it was given (cv2.imwrite,
sqlite's own files beside a database it was allowed to open), and anything a child process does (FFmpeg, a
script). A child process can remove files as well as write them: `python -m src.retention --apply` started by a
test frees a real run's scene clips. Such a change is detected, by the session's comparison, at the end of the
run: the run fails and names what changed, after it happened.

A refusal is an OSError and not a PermissionError (RealStateRefused): it must fail its test at once, and code
that tries again on "access denied" would try a refusal again (tempfile on Windows, two thousand million times).

data/music/ (round 11): the audio a host has downloaded and approved. The application's name for the folder is
on a per-test folder during a test (tests/conftest.py); the refusal holds between tests and for a name held by
value (scripts/fetch_music.py). The library, rotation and Content ID records there are tracked files, which
tests/tracked_writes.py refuses first.

output/ (round 10): the run folders a host keeps. A test's run clean-up was aimed at the checkout's real output
folder (ops.AssetLifecycleManager's default is bound when src.ops is imported, before any fixture) and freed the
scene clips of a real run in an install window; made-up card records were appended to real ledgers there. Under
output/ a write is also a folder made or removed (TREE_EVENTS): the clean-up removes whole folders
(shutil.rmtree), and a new run folder is a change as well. Nothing under output/ is refused to a reader.
tests/conftest.py sends the application's own names for the folder to a scratch folder (send_output_folder_to),
so the code under test does not reach for it in the first place; the refusal is what holds when some code does.
  A development checkout whose own bot is running changes its database while the tests run: BESIDE_A_BOT, set
  to that checkout's path, turns the session's comparison (and nothing else) into a report.

Paths are compared resolved (a junction, an 8.3 short name or an extended-length prefix names the same file).
A guarded folder that is itself a link out of the root (output/ as a junction to another volume) is guarded
where it resolves to: its contents are known by the guarded name whichever way they are reached (Guard._links).
A folder's resolution is kept (_Folders) and forgotten when a link is made in this process, a folder is moved
onto a name resolved before, or a link is removed, so a folder that was plain and is a junction later (or was a
link and is plain later) is resolved again; a link made by a child process is outside that, as the child's
writes are.
Not recognised: a path given by a UNC loopback name of the same disk (the share localhost/C$, written with
backslashes). It resolves to itself, so a removal through it is neither refused nor recorded; nothing is built
for it.
An open that only reads is normalised only when its name could be the database's or a .env file's: the hook
runs for every file a test opens.

tests/tracked_writes.py guards the paths the release owns (everything git does not ignore); this guards the
host's own state, which git ignores.
"""
from __future__ import annotations

import hashlib
import os
import stat
import sys
import threading
import traceback
from pathlib import Path
from urllib.parse import unquote

from tests.tracked_writes import WATCHED, Unplaced, is_write

ROOT = Path(__file__).resolve().parent.parent
_HERE = os.path.normcase(str(ROOT))
DATABASE = "data/pipeline.db"
OUTPUT = "output"
WRITE_DIRS = ("logs", "data/host", "data/music", OUTPUT)
# Of WRITE_DIRS, the folders the session compares and fails on (logs/ is reported; output/ has its folders too).
SESSION_DIRS = ("data/host", "data/music")
ENV_KEPT = ".env.example"   # the tracked template (tests/tracked_writes.py guards it)
# Not in tests/tracked_writes.WATCHED: a re-timed file fails the session's comparison, and a hard link is a second
# name for the same file that no path comparison sees.
ALSO_WATCHED = frozenset({"os.utime", "os.link"})
# A folder made or removed, and a link made: what a clean-up does to a run folder (shutil.rmtree announces the whole
# removal before its first delete), and what a new run folder is.
TREE_EVENTS = frozenset({"shutil.rmtree", "os.rmdir", "os.mkdir", "os.symlink", "_winapi.CreateJunction"})
# A link made, and a path moved: after either, a name resolved before can resolve elsewhere (_Folders).
LINK_EVENTS = frozenset({"os.symlink", "_winapi.CreateJunction"})
MOVE_EVENTS = frozenset({"os.rename", "os.replace", "shutil.move"})
# A name removed: when it was a link, what is made there next (a plain folder) resolves to itself again. Only a
# link's removal counts (_a_link_goes): every other removal would forget all that is kept, and removing a folder's
# files has just resolved the folder. shutil.rmtree is not among them: it refuses a link at its top and removes
# the links inside through these two.
GONE_EVENTS = frozenset({"os.rmdir", "os.remove"})
# Set to this checkout's absolute path, the session's comparison reports a change and does not fail the run: for a
# development checkout whose own bot is running. Any other value does nothing. The per-test refusals stay on.
BESIDE_A_BOT = "RELIC_TESTS_BESIDE_A_RUNNING_BOT"


# Windows' extended-length prefixes
_EXTENDED = (chr(92) * 2 + "?" + chr(92) + "UNC" + chr(92), chr(92) * 2 + "?" + chr(92))


def _plain(path: str) -> str:
    """The path without an extended-length prefix, which names the same file."""
    if path.startswith(_EXTENDED[0]):
        return chr(92) * 2 + path[len(_EXTENDED[0]):]
    return path[len(_EXTENDED[1]):] if path.startswith(_EXTENDED[1]) else path


def _real(path: str) -> str:
    try:
        return os.path.normcase(_plain(os.path.realpath(_plain(path))))
    except (OSError, ValueError):
        return os.path.normcase(path)


class _Folders:
    """A folder's resolved name, kept per folder as it was named (a test's many files in one folder cost one
    resolution; resolving is the hook's whole cost). `above` holds every kept folder and each folder above one,
    so a path moved onto such a name is known at once: what is kept is forgotten then, and when a link is made."""

    def __init__(self, most: int = 8192):
        self.most = most
        self.kept: dict[str, str] = {}
        self.above: set[str] = set()

    def real(self, folder: str) -> str:
        found = self.kept.get(folder)
        if found is None:
            found = _real(folder)
            if len(self.kept) >= self.most:
                self.forget()
            self.kept[folder] = found
            above = os.path.normcase(folder)
            while above not in self.above:
                self.above.add(above)
                above = os.path.dirname(above)
        return found

    def seen(self, path) -> bool:
        """Whether `path` names a folder resolved before, or a folder above one."""
        try:
            return os.path.normcase(os.path.abspath(_plain(os.fsdecode(path)))) in self.above
        except (OSError, TypeError, ValueError):
            return False

    def forget(self) -> None:
        self.kept.clear()
        self.above.clear()


_folders = _Folders()


def _a_link_goes(args: tuple) -> bool:
    """Whether the name an os.rmdir or os.remove is about to remove is itself a link (a symbolic link, a junction):
    asked of the name before the act. By its path, only when the name was resolved before (a link nothing was
    reached through leaves nothing kept); relative to an open directory (shutil.rmtree outside Windows unlinks a
    link inside a tree that way), of that directory. A name that cannot be asked is not a link: never an error
    out of the hook."""
    if not args:
        return False
    relative_to = args[1] if len(args) > 1 and isinstance(args[1], int) and args[1] >= 0 else None
    if relative_to is None and not _folders.seen(args[0]):
        return False
    try:
        found = os.lstat(args[0]) if relative_to is None else os.lstat(args[0], dir_fd=relative_to)
    except (OSError, TypeError, ValueError, NotImplementedError):
        return False
    return stat.S_ISLNK(found.st_mode) or bool(
        getattr(found, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _real_folder(folder: str) -> str:
    return _folders.real(folder)


def _norm(path) -> str | None:
    """The path as the guard compares it: absolute, its folder resolved (links, junctions, short names; kept per
    folder, so a test's many files in one folder cost one resolution), this platform's case rule. None for what
    names no path (the act fails on it itself). Raises Unplaced for a path that cannot be made absolute (a relative
    name where the working folder has been removed): the hook refuses the act then."""
    if isinstance(path, int) or path is None:
        return None
    try:
        text = _plain(os.fsdecode(path))
    except (TypeError, ValueError):
        return None
    try:
        folder, name = os.path.split(os.path.abspath(text))
    except (OSError, ValueError) as error:
        raise Unplaced(text) from error
    return os.path.join(_real_folder(folder), os.path.normcase(name)) if name else _real_folder(folder)


def _in_this_checkout(filename: str) -> bool:
    """Whether a stack frame's file is this checkout's. A relative name ("<string>", "<frozen runpy>") is asked of
    the working folder, which a test may have removed (os.getcwd fails then, outside Windows): by its raw name
    then, and resolved when it is not under the resolved checkout as named. Saying where a refusal came from never
    raises in the refusal's place."""
    try:
        filename = os.path.abspath(filename)
    except (OSError, TypeError, ValueError):
        pass
    if os.path.normcase(filename).startswith(_HERE):
        return True
    try:   # a checkout imported through a junction or link (r3's Windows CI) names its frames by that path
        return os.path.normcase(os.path.realpath(filename)).startswith(_HERE)
    except (OSError, TypeError, ValueError):
        return False


def _could_be_guarded(path) -> bool:
    """Whether a path that is only read could name the database or a .env file, by its last part alone."""
    if isinstance(path, int) or path is None:
        return False
    try:
        name = os.path.basename(os.fsdecode(path)).lower()
    except (TypeError, ValueError):
        return False
    return "pipeline.db" in name or name.startswith(".env")


def beside_a_running_bot(root: Path = ROOT) -> bool:
    """True when the environment names `root` in BESIDE_A_BOT."""
    named = (os.environ.get(BESIDE_A_BOT) or "").strip()
    return bool(named) and _real(os.path.abspath(named)) == _real(os.path.abspath(str(root)))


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


class RealStateRefused(OSError):
    """Raised inside the open or the write itself, so the real file is never touched.

    An OSError and not a PermissionError: a refusal fails its test at once. On Windows tempfile.mkstemp and
    mkdtemp take the next name on a PermissionError, up to tempfile.TMP_MAX (two thousand million) times, so a
    refused temporary file under a guarded folder hung its test, and an install gate has no timeout. Code that
    passes over any OSError (the usage recorders, the run clean-up) still does; its test fails on what the guard
    recorded."""


class Guard:
    """The audit hook's state for the application roots given (the checkout, and config.BASE_DIR when a launcher
    variable points it elsewhere). Refusals are kept in `found` until a test's teardown takes them."""

    def __init__(self, roots):
        self.roots = sorted({_real(os.path.abspath(os.fsdecode(root))) for root in roots})
        self.found: list[str] = []
        self._lock = threading.Lock()
        self._inside = threading.local()
        self._linked: tuple | None = None

    def _links(self) -> list[tuple[str, str]]:
        """The guarded folders that are links out of their place (output/ as a junction to another volume, data/
        as one): where each resolves to, with the guarded name its contents are known by; the longest first.
        Looked up for the roots as they are now, and again after a link is made or a folder moved (the hook)."""
        if self._linked is None or self._linked[0] != self.roots:
            found: dict[str, str] = {}
            places = set()
            for root in self.roots:
                for name in (*WRITE_DIRS, os.path.dirname(DATABASE)):
                    place = os.path.normcase(os.path.join(root, *name.split("/")))
                    places.add(place)
                    target = _real(place)
                    if target != place:
                        found.setdefault(target, _case(name))
            self._linked = (list(self.roots), sorted(found.items(), key=lambda item: -len(item[0])), places)
        return self._linked[1]

    def _inner(self, path: str) -> str | None:
        for target, name in self._links():
            if path == target:
                return name
            if path.startswith(target + os.sep):
                return name + "/" + path[len(target) + 1:].replace(os.sep, "/")
        for root in self.roots:
            if path.startswith(root + os.sep):
                inner = path[len(root) + 1:]
                if os.sep not in inner:
                    return inner
                # Inside the root: the last part resolved too (a link or a short name of the file itself)
                whole = _real(path)
                return (whole[len(root) + 1:] if whole.startswith(root + os.sep) else inner).replace(os.sep, "/")
        return None

    def is_database(self, path: str | None) -> bool:
        """The real database, or a side file of it (-wal, -shm, -journal, .bak)."""
        inner = self._inner(path) if path else None
        return bool(inner) and inner.startswith(_case(DATABASE))

    def is_env_file(self, path: str | None) -> bool:
        """A .env file of the root, or a copy kept beside it (.env.<anything>); not the tracked template."""
        inner = self._inner(path) if path else None
        return bool(inner) and "/" not in inner and (inner == ".env" or inner.startswith(".env.")) \
            and inner != _case(ENV_KEPT)

    def is_host_state(self, path: str | None) -> bool:
        """A path under logs/, data/host/, data/music/ or output/, or a .env file (not the tracked template)."""
        inner = self._inner(path) if path else None
        if not inner:
            return False
        if any(inner == d or inner.startswith(d + "/") for d in (_case(d) for d in WRITE_DIRS)):
            return True
        return self.is_env_file(path)

    def _hits(self, event: str, args: tuple) -> list[str]:
        if event == "sqlite3.connect":
            # the real database; and any database under a guarded folder (sqlite makes and writes its files itself,
            # past the "open" event, so the connection is the one place such a write can be refused)
            path = database_file(args[0]) if args else None
            return [path] if self.is_database(path) or self.is_host_state(path) else []
        if event in ALSO_WATCHED:
            if any(isinstance(fd, int) and fd >= 0 for fd in (args[3:4] if event == "os.utime" else args[2:4])):
                return []   # relative to an open directory (the event gives -1 or AT_FDCWD when there is none)
            named = args[:1] if event == "os.utime" else args[:2]
            return [p for p in (_norm(a) for a in named) if self.is_database(p) or self.is_host_state(p)]
        if event in TREE_EVENTS:
            # shutil.rmtree(path, dir_fd), os.rmdir(path, dir_fd), os.mkdir(path, mode, dir_fd),
            # os.symlink(target, link, dir_fd), _winapi.CreateJunction(target, link): the path made or removed,
            # unless it is relative to an open directory
            at = 2 if event in ("os.mkdir", *LINK_EVENTS) else 1
            if any(isinstance(fd, int) and fd >= 0 for fd in args[at:at + 1]):
                return []
            path = _norm(args[1] if event in LINK_EVENTS else args[0]) if len(args) >= at else None
            if not (self.is_database(path) or self.is_host_state(path)):
                return []
            # mkdir(exist_ok=True) asks for a folder that is there (src.config does, each time it is executed):
            # nothing changes, and the call fails or is passed over by its caller as it always was
            return [] if event == "os.mkdir" and os.path.isdir(path) else [path]
        written = is_write(event, args)
        if event == "open" and not written:   # read only: the database and a .env file are not read either
            if not args or not _could_be_guarded(args[0]):
                return []
            path = _norm(args[0])
            return [path] if self.is_database(path) or self.is_env_file(path) else []
        return [p for p in (_norm(a) for a in written) if self.is_database(p) or self.is_host_state(p)]

    def hook(self, event: str, args: tuple) -> None:
        if (event != "sqlite3.connect" and event not in WATCHED and event not in ALSO_WATCHED
                and event not in TREE_EVENTS) or getattr(self._inside, "busy", False):
            return
        self._inside.busy = True
        unplaced = None
        try:
            try:
                hit = self._hits(event, args)
            except Unplaced as error:
                # Judged events only come here (a write, a removal, a folder or link made, a database opened, a
                # read of a name that could be the database or a .env file): the act is stopped, as a hit is
                hit, unplaced = [], str(error)
            finally:
                # The event comes before the act: forgotten here, the names are resolved again after it
                if event in LINK_EVENTS or (event in MOVE_EVENTS and len(args) > 1 and self._moved_onto(args[1])) \
                        or (event in GONE_EVENTS and _a_link_goes(args)):
                    _folders.forget()
                    self._linked = None
            if not hit and unplaced is None:
                return
            stack = [f"{Path(f.filename).name}:{f.lineno} {f.name}" for f in traceback.extract_stack()[:-2]
                     if not f.filename.endswith("real_state.py") and _in_this_checkout(f.filename)]
            rel = [self._inner(p) or p for p in hit]
            said = ", ".join(rel) if unplaced is None else f"{unplaced!r}, a path that could not be placed"
            with self._lock:
                self.found.append(f"{event} {said} <- {' <- '.join(reversed(stack[-6:]))}")
        finally:
            self._inside.busy = False
        if unplaced is not None:
            raise RealStateRefused(
                f"tests may not touch {unplaced!r} ({event}): its path could not be placed (a relative name, and "
                "the working folder cannot be asked: has it been removed?), so nothing shows it is not this "
                "checkout's real state (tests/real_state.py)")
        raise RealStateRefused(f"tests may not touch {', '.join(rel)}: it is this checkout's real state, not a "
                               "test's (tests/real_state.py)")

    def _moved_onto(self, path) -> bool:
        """Whether a move's destination is a name resolved before (or a folder above one), or a guarded folder's
        own place: a link moved there changes what those names resolve to."""
        if _folders.seen(path):
            return True
        try:
            return os.path.normcase(os.path.abspath(_plain(os.fsdecode(path)))) in (self._linked or ((), (), ()))[2]
        except (OSError, TypeError, ValueError):
            return False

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
    """A file's size and modification time; with `content`, its size and SHA-256 and not its time (a file touched
    with the same bytes has not changed: the time would fail a 7-hour run for nothing)."""
    try:
        stat = path.stat()
    except OSError:
        return "absent"
    if not content:
        return f"{stat.st_size} bytes, modified {stat.st_mtime_ns}"
    try:
        return f"{stat.st_size} bytes, sha256 {_sha256(path)}"
    except OSError as e:
        return f"{stat.st_size} bytes, unreadable ({type(e).__name__})"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _tree(folder: Path, folders: bool = False) -> dict[str, str]:
    """Every file under `folder` by its path from the folder's parent (size and modification time); with `folders`,
    every folder under it too (by name alone: a folder's time changes with every file made in it, which the files
    already say)."""
    found = {}
    for directory, inner, files in os.walk(folder):
        for name in files:
            path = Path(directory) / name
            found[path.relative_to(folder.parent).as_posix()] = _file(path, content=False)
        if folders:
            for name in inner:
                found[(Path(directory) / name).relative_to(folder.parent).as_posix() + "/"] = "folder"
    return found


def session_state(root: Path = ROOT) -> dict[str, dict[str, str]]:
    """What the session compares: {"fails": the database and its write-ahead log (size and SHA-256 of each; a
    missing log and an empty one are the same: a reader leaves it empty), every file under data/host/,
    data/music/ and output/ and .env (size and modification time; .env is never read), and every folder under
    output/; "reported": every file under logs/}. A missing file is "absent"."""
    root = Path(root)
    guard = _guard
    if guard is not None:
        with guard.unwatched():
            return _session_state(root)
    return _session_state(root)


def _session_state(root: Path) -> dict[str, dict[str, str]]:
    database = root / DATABASE
    wal = _file(database.with_name(database.name + "-wal"), content=True)
    fails = {DATABASE: _file(database, content=True),
             DATABASE + "-wal": "0 bytes" if wal == "absent" or wal.startswith("0 bytes") else wal,
             ".env": _file(root / ".env", content=False)}
    for folder in SESSION_DIRS:   # each is data/<name>: _tree names a file from its folder's parent
        fails.update({"data/" + name: state for name, state in _tree(root.joinpath(*folder.split("/"))).items()})
    fails.update(_tree(root / OUTPUT, folders=True))
    return {"fails": fails, "reported": _tree(root / "logs")}


def changed_since(before: dict[str, str] | None, after: dict[str, str] | None) -> list[str]:
    """The names whose state differs, each with what it was and what it is."""
    if before is None or after is None:
        return []
    return [f"{name}: {before.get(name, 'absent')} -> {after.get(name, 'absent')}"
            for name in sorted(set(before) | set(after)) if before.get(name, "absent") != after.get(name, "absent")]


def send_output_folder_to(scratch: Path, real: Path) -> list[str]:
    """Every name the loaded application holds for the folder `real` now names `scratch`: the OUTPUT_DIR of each
    loaded module that has one (src.config's, and the copies main and src.ops took when they were imported), and
    the default ops.AssetLifecycleManager was defined with, which a coordinator's run clean-up uses. Returns what
    was re-pointed. tests/conftest.py calls it before every test: a test that executes src.config again
    (importlib.reload) puts the real folder back for the rest of its worker's session, which is how made-up card
    records reached real ledgers. tests/test_real_output_guard.py pins that these are all the names bound when
    the application is imported."""
    scratch, real, moved = Path(scratch), Path(real), []
    for name, module in list(sys.modules.items()):
        try:
            names = object.__getattribute__(module, "__dict__")   # never a lazy module's own attribute lookup
        except (AttributeError, TypeError):
            continue
        if isinstance(names, dict) and isinstance(names.get("OUTPUT_DIR"), Path) and names["OUTPUT_DIR"] == real:
            names["OUTPUT_DIR"] = scratch
            moved.append(f"{name}.OUTPUT_DIR")
    manager = getattr(sys.modules.get("src.ops"), "AssetLifecycleManager", None)
    defaults = getattr(getattr(manager, "__init__", None), "__defaults__", None)
    if defaults and isinstance(defaults[0], Path) and defaults[0] == real:
        manager.__init__.__defaults__ = (scratch,) + defaults[1:]
        moved.append("src.ops.AssetLifecycleManager's default")
    return moved
