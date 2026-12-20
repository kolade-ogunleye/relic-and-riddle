"""The tracked-tree guard (QF-111): no code a test runs may write a path the release owns (anything in the checkout
that git does not ignore: a tracked file, or a new file beside them).

A host's runtime once rewrote tracked files in place (data/music/library.json on every pick, the photo pools'
credits.json on every review), so production's checkout drifted from the release it runs and the release deployer
refused every later release that touched one of them. Runtime state lives in gitignored places (src/host_state.py,
the database); this guard keeps it that way for every code path the suite reaches:

- in the test process, an audit hook (sys.addaudithook) refuses any open for writing, rename, replace, truncate or
  delete of such a path and records it; the test that did it fails with the file and the code that wrote it;
- across processes (a script a test starts), the session compares `git status` (tracked and untracked, not ignored)
  at its end with its start and fails the run when such a path changed.

The guard is off when the tests do not run in a git checkout (then there is no tracked tree to protect).

The release check (scripts/release_check.py) is the one run that tells this module anything, through two variables
only it sets, for the pytest it starts:

- TREE_VARIABLE names the tree under check. Every git call here on that tree (git_command) then trusts exactly it
  on the command line (-c safe.directory=<tree>), as the release deployer's own git calls on the repository do: the
  tree may belong to another account, which git otherwise refuses to read. No other run passes that argument.
- WITHOUT_GIT_VARIABLE is set only by the check in the install window, for an account that has no git (the
  pipeline account keeps none: least privilege). There the guard cannot be on, and the tests that need git skip
  under WITHOUT_GIT_REASON (without_git) instead of failing; the guard ran where the account has git, in the
  deployer's check beside production, on CI and in development. The variable alone skips nothing: while git is
  usable the guard is on and every test runs, as strict as ever.
"""
from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import threading
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TREE_VARIABLE = "RELIC_RELEASE_CHECK_TREE"                  # scripts/release_check.py's own names for them
WITHOUT_GIT_VARIABLE = "RELIC_RELEASE_CHECK_WITHOUT_GIT"
WITHOUT_GIT_REASON = ("the release check in the install window, as an account that has no git: the tracked-files "
                      "guard runs in the check beside production (" + WITHOUT_GIT_VARIABLE + ")")
# Bound once: a test may stub subprocess.run on the module it tests (it is the same module object).
_run = subprocess.run
# O_TEMPORARY (Windows): the file is deleted when its handle closes, also when it was opened only to read.
WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC | getattr(os, "O_TEMPORARY", 0)


class Unplaced(Exception):
    """A path that cannot be made absolute: a relative name where the working folder cannot be asked (outside
    Windows os.getcwd fails once that folder has been removed, while "../name" still opens from it). Nothing shows
    such a path to be outside the checkout, so a guard that would judge it refuses it (fails closed)."""


def _norm(path) -> str | None:
    """The path as the guard compares it; None for what names no path (the act fails on it itself). Raises Unplaced
    for a path that cannot be made absolute."""
    if isinstance(path, int):
        return None
    try:
        text = os.fsdecode(path)
    except (TypeError, ValueError):
        return None
    try:
        return os.path.normcase(os.path.abspath(text))
    except (OSError, ValueError) as error:
        raise Unplaced(text) from error


def _in_this_checkout(filename: str) -> bool:
    """Whether a stack frame's file is this checkout's: by its raw name where a relative one ("<string>") cannot be
    made absolute. Saying where a refusal came from never raises in the refusal's place."""
    try:
        filename = os.path.abspath(filename)
    except (OSError, TypeError, ValueError):
        pass
    return os.path.normcase(filename).startswith(os.path.normcase(str(ROOT)))


def _names(variable: str, root: Path) -> bool:
    """Whether the release check's `variable` names the tree at `root`."""
    value = os.environ.get(variable)
    if not value:
        return False
    try:
        return _norm(value) == _norm(root)
    except Unplaced:
        return False


def git_command(root: Path, *arguments: str) -> list[str]:
    """git on the checkout at `root`. Under the release check, for the tree it checks (TREE_VARIABLE), git is told
    to trust exactly that tree; in every other run the command is the plain one."""
    trust = ["-c", "safe.directory=" + Path(root).as_posix()] if _names(TREE_VARIABLE, root) else []
    return ["git", *trust, "-C", str(root), *arguments]


def without_git() -> str | None:
    """Why a test that needs git is skipped, or None: it runs. Skipped only in the pytest the release check starts
    in the install window for an account without git (WITHOUT_GIT_VARIABLE names this tree), and only while git
    really is unusable here (the guard could not be put on). With a usable git the variable changes nothing."""
    if not _names(WITHOUT_GIT_VARIABLE, ROOT) or install().active:
        return None
    return WITHOUT_GIT_REASON


def tracked_files(root: Path = ROOT) -> set[str] | None:
    """The tracked files of the checkout at `root`, normalised; None when it is not a git checkout."""
    try:
        out = _run(git_command(root, "ls-files", "-z"), capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    return {_norm(root / name) for name in os.fsdecode(out.stdout).split("\0") if name}


class TrackedWriteRefused(OSError):
    """Raised inside the write itself, so the tracked file is never changed.

    An OSError and not a PermissionError: code that tries again on "access denied" would try a refusal again too.
    On Windows tempfile.mkstemp and mkdtemp take the next name on a PermissionError, up to tempfile.TMP_MAX (two
    thousand million) times, so a refused temporary file in a release-owned folder did not fail its test: it hung
    it. Code that passes over any OSError (a ledger that must not break a run) still does; its test fails on what
    the guard recorded."""


def is_write(event: str, args: tuple) -> list:
    """The paths an audit event would change, or [] when it changes none."""
    if event == "open":
        path, mode, flags = (tuple(args) + (None, None, None))[:3]
        if isinstance(mode, str):
            return [path] if any(c in mode for c in "wax+") else []
        return [path] if isinstance(flags, int) and flags & WRITE_FLAGS else []
    if event in ("os.rename", "os.replace") and any(fd not in (None, -1) for fd in args[2:4]):
        return []   # relative to an open directory (shutil.rmtree, a TemporaryDirectory's clean-up): not the checkout
    if event in ("os.rename", "os.replace", "shutil.move"):   # the source goes away, the destination is replaced
        return list(args[:2])
    if event == "shutil.copyfile":   # the source is only read
        return list(args[1:2])
    if event == "os.remove" and len(args) > 1 and args[1] not in (None, -1):
        return []   # relative to an open directory, as above
    if event in ("os.remove", "os.truncate"):
        return [args[0]] if args else []
    return []


WATCHED = frozenset({"open", "os.rename", "os.replace", "shutil.copyfile", "shutil.move", "os.remove", "os.truncate"})


def ignored(path: str, root: Path = ROOT) -> bool:
    """Whether git ignores `path` (a file the release never ships, so a host may write it)."""
    try:
        # No timeout: with one, Popen.wait polls with time.sleep, which a test may have stubbed to fail (an edit
        # never waits in place: test_audit_gaps_2026_10_28). check-ignore answers at once.
        out = _run(git_command(root, "check-ignore", "-q", "--", path), capture_output=True)
    except (OSError, subprocess.SubprocessError):
        return False
    return out.returncode == 0


class Guard:
    """The audit hook's state. A path the release owns is a tracked file or any other path in the checkout git does
    not ignore (a new file there blocks a release that adds the same path: git refuses to overwrite it). Writes
    found are kept in `found` until a test's teardown takes them."""

    def __init__(self, tracked: set[str] | None, root: Path = ROOT):
        self.tracked = tracked or set()
        self.active = tracked is not None
        self.root = _norm(root)
        self.git_dir = _norm(root / ".git")
        self._ignored: dict[str, bool] = {}
        self.found: list[str] = []
        self._lock = threading.Lock()
        self._inside = threading.local()

    def owned(self, path: str) -> bool:
        if path in self.tracked:
            return True
        if not path.startswith(self.root + os.sep) or path == self.git_dir or path.startswith(self.git_dir + os.sep):
            return False
        if path not in self._ignored:
            self._ignored[path] = ignored(path)
        return not self._ignored[path]

    def hook(self, event: str, args: tuple) -> None:
        if event not in WATCHED or not self.active or getattr(self._inside, "busy", False):
            return
        self._inside.busy = True   # git check-ignore and formatting the stack are not watched
        unplaced = None
        try:
            hit = [p for p in (_norm(a) for a in is_write(event, args)) if p and self.owned(p)]
        except Unplaced as error:
            hit, unplaced = [], str(error)
        finally:
            self._inside.busy = False
        if not hit and unplaced is None:
            return
        self._inside.busy = True
        try:
            stack = [f"{Path(f.filename).name}:{f.lineno} {f.name}" for f in traceback.extract_stack()[:-2]
                     if not f.filename.endswith("tracked_writes.py") and _in_this_checkout(f.filename)]
            rel = [self._named(p) for p in hit]
            said = ", ".join(rel) if unplaced is None else f"{unplaced!r}, a path that could not be placed"
            with self._lock:
                self.found.append(f"{event} {said} <- {' <- '.join(reversed(stack[-6:]))}")
        finally:
            self._inside.busy = False
        if unplaced is not None:
            raise TrackedWriteRefused(
                f"tests may not write {unplaced!r} ({event}): its path could not be placed (a relative name, and "
                "the working folder cannot be asked: has it been removed?), so nothing shows the release does not "
                "own it (QF-111)")
        raise TrackedWriteRefused(f"tests may not write {', '.join(rel)}: the release owns it (QF-111)")

    def _named(self, path: str) -> str:
        """A refused path as it is said: from this guard's own root (not the module's: a guard may be given another
        checkout); whole where it cannot be related to that root, as a path on another drive cannot. Naming a
        refusal never raises in its place."""
        try:
            return os.path.relpath(path, self.root)
        except (OSError, TypeError, ValueError):
            return path

    def take(self) -> list[str]:
        with self._lock:
            found, self.found = self.found, []
        return found


_guard: Guard | None = None


def install() -> Guard:
    """Installs the hook once per process (an audit hook cannot be removed)."""
    global _guard
    if _guard is None:
        _guard = Guard(tracked_files())
        sys.addaudithook(_guard.hook)
    return _guard


def tree_state(root: Path = ROOT) -> dict[str, str] | None:
    """{path the release owns that differs from HEAD (a changed tracked file, or a new file git does not ignore): a
    hash of its bytes now (or "deleted")}; None outside a git checkout."""
    try:
        out = _run(git_command(root, "status", "--porcelain=v1", "-z", "--untracked-files=all"),
                   capture_output=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    state = {}
    entries = os.fsdecode(out.stdout).split("\0")
    i = 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if len(entry) < 4:
            continue
        if entry[0] in "RC":   # a rename's source follows it
            i += 1
        name = entry[3:]
        path = root / name
        try:
            state[name] = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            state[name] = "deleted"
    return state


def changed_since(before: dict[str, str] | None, after: dict[str, str] | None) -> list[str]:
    if before is None or after is None:
        return []
    return sorted(name for name in set(before) | set(after) if before.get(name) != after.get(name))
