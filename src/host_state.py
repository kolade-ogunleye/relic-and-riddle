"""
src/host_state.py
=================
This host's own copies of tracked files the runtime changes (QF-111).

Some tracked files are both a shipped starting point and live state: a photo pool's credits.json (the operator's
review), the music library (approvals, downloads), the fact sheets (rebuilt when old), the geocoding cache, the
topic bank (approved proposals). The runtime used to rewrite them in place, so production's checkout drifted from the
release it runs, and the release deployer refused every later release that also changed one of them ("Production
changed <file> differently from the release").

The runtime never writes a tracked file now. A file is addressed by its tracked location (its logical path, e.g.
assets/<topic>/credits.json); a write goes to the same relative path under data/host/ (gitignored), and a read takes
that copy when it exists, else the tracked file. The first write starts from whatever the tracked file holds on this
host, so a production checkout whose tracked copy was changed in place keeps every decision in it. Once data/host/
holds a file, the tracked copy may be restored to the release's; how the two are read together depends on the kind
(below).

Paths outside the checkout (a test's folder) are read and written in place.

A host copy must not silently hide what a later release ships for the same file (QF-111 review 1, B2). Per kind:
- merged, so the release's entries always arrive: the geocoding cache (this host keeps only its own lookups) and the
  topic bank with its photo searches (src/topic_store.py);
- chosen by content: a fact sheet is read from the usable one of the two, the newer when both are (src/fact_sheet.py);
- merged per entry: a photo pool's credits.json takes the attribution fields of a photo from the shipped record's
  entry for the same photo (the same source_url, never just the same file name: src/credits.py), so a credit-line
  correction arrives;
- whole copies (the rest of a pool's record, its storyboard, the music library): the shipped file's digest is
  recorded when this host's copy is made (<copy>.shipped.json), and shipped_changed() names every one whose shipped
  file changed since; the run start says so (main.warn_shipped_changes).
"""
from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import uuid4

from . import config


def _base() -> Path:
    return Path(config.BASE_DIR).resolve()


def host_dir() -> Path:
    return Path(config.HOST_STATE_DIR)


def _relative(path: Path) -> Path | None:
    """The path relative to the checkout, or None when it is outside it or already a host copy. Both sides are
    resolved (a Windows short name such as OMOKOL~1 in one and the long name in the other is the same folder)."""
    full = Path(path).resolve()
    try:
        rel = full.relative_to(_base())
    except ValueError:
        return None
    try:
        full.relative_to(host_dir().resolve())
        return None
    except ValueError:
        return rel


def host_copy(path) -> Path:
    """Where this host keeps its own copy of the file at `path` (the path itself outside the checkout)."""
    path = Path(path)
    rel = _relative(path)
    return path if rel is None else host_dir() / rel


def current(path) -> Path:
    """The file to read for `path`: this host's copy when it has one, else the file itself."""
    copy = host_copy(path)
    return copy if copy.exists() else Path(path)


def exists(path) -> bool:
    return current(path).exists()


def read_text(path, encoding: str = "utf-8") -> str:
    return current(path).read_text(encoding=encoding)


def read_json(path) -> Any:
    return json.loads(read_text(path))




def _replace(target: Path, write) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    staged = target.with_name(target.name + "." + uuid4().hex + ".tmp")
    try:
        with staged.open("wb") as stream:
            write(stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(staged, target)
    finally:
        staged.unlink(missing_ok=True)
    return target


SHIPPED_SUFFIX = ".shipped.json"
# Kinds whose shipped entries always reach the reader (merged or chosen by content): not reported as masked.
NOT_MASKED = ("data/geo_cache.json", "data/topics/", "data/fact_sheets/")


def _lf_sha256(path) -> str | None:
    import hashlib
    try:
        return hashlib.sha256(Path(path).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    except OSError:
        return None


def _marker(copy: Path) -> Path:
    return copy.with_name(copy.name + SHIPPED_SUFFIX)


def _record_shipped(path, copy: Path) -> None:
    """The shipped file's digest (line endings aside) as this host's copy is first made: what the copy started from.
    A photo pool's record (credits.json) also keeps the photos it shipped then (_kept_photos), so a later release
    that drops or rejects one of them is told apart from a photo this host fetched itself."""
    if copy == Path(path) or copy.exists() or _marker(copy).exists():
        return
    copy.parent.mkdir(parents=True, exist_ok=True)
    record: dict[str, Any] = {"sha256": _lf_sha256(path)}
    if Path(path).name == "credits.json":
        try:
            record["images"] = sorted(_kept_photos(json.loads(Path(path).read_text(encoding="utf-8"))))
        except (OSError, ValueError):
            pass
    _marker(copy).write_bytes(json.dumps(record).encode("utf-8"))


def write_bytes(path, data: bytes) -> Path:
    """Replaces this host's copy of `path` atomically. Returns the file written."""
    copy = host_copy(path)
    _record_shipped(path, copy)
    return _replace(copy, lambda stream: stream.write(data))


def write_text(path, text: str, encoding: str = "utf-8") -> Path:
    return write_bytes(path, text.encode(encoding))


def write_json(path, value: Any, indent: int | None = 2, ensure_ascii: bool = False, **kwargs: Any) -> Path:
    return write_text(path, json.dumps(value, indent=indent, ensure_ascii=ensure_ascii, **kwargs))


# Runtime files under data/host/ that no release ships (as backup_snapshot.SKIP_PARTS)
RUNTIME_PARTS = {"publication_locks"}


def _photo_identity(row: dict) -> str:
    """A photo as its records know it: its source page (source_url), else its download address, else its file."""
    return str(row.get("source_url") or row.get("download_url") or row.get("file") or "")


def _kept_photos(record: Any) -> set[str]:
    """The photos a pool record keeps for use (its "images" list)."""
    rows = record.get("images") if isinstance(record, dict) else None
    return {_photo_identity(r) for r in rows if isinstance(r, dict)} - {""} if isinstance(rows, list) else set()


def _listed_photos(record: Any) -> set[str]:
    """Every photo a pool record lists, kept or not (images, rejected_by_review, a diversity reserve ...)."""
    return {_photo_identity(row) for value in (record.values() if isinstance(record, dict) else [])
            if isinstance(value, list) for row in value if isinstance(row, dict)} - {""}


def _shipped_then(rel: str, sha: str | None, before: float | None = None) -> set[str] | None:
    """The photos the shipped pool record kept when this host's copy was made, from the history of the release this
    host runs (HEAD, never another branch): the version whose digest the copy's marker recorded; when that version is
    not in the history (a copy of an uncommitted local file), only the newest version committed at or before the
    marker was written (`before`, epoch seconds; else the newest), never the union of every version (review round 2,
    L-d: a photo one version kept for a few hours weeks earlier was said "withdrawn"). None when git cannot be read."""
    import hashlib
    import subprocess
    try:
        log_out = subprocess.run(["git", "log", "HEAD", "--format=@%ct", "--raw", "--no-abbrev", "-n", "500", "--",
                                  rel], cwd=_base(), capture_output=True, timeout=20, check=True).stdout.decode()
        blobs, newest, when = [], None, None
        for line in log_out.splitlines():
            if line.startswith("@"):
                when = float(line[1:] or 0)
            elif line.startswith(":") and len(line.split()) > 4 and set(line.split()[3]) != {"0"}:
                blob = line.split()[3]
                if blob not in blobs:
                    blobs.append(blob)
                if newest is None and (before is None or (when is not None and when <= before)):
                    newest = blob
        if not blobs:
            return None
        out = subprocess.run(["git", "cat-file", "--batch"], cwd=_base(), input="\n".join(blobs).encode() + b"\n",
                             capture_output=True, timeout=20, check=True).stdout
    except (OSError, subprocess.SubprocessError, IndexError, UnicodeDecodeError):
        return None
    fallback: set[str] | None = None
    at = 0
    while at < len(out):
        head_end = out.find(b"\n", at)
        head = out[at:head_end].split() if head_end >= 0 else []
        if len(head) < 3 or head[1] != b"blob":
            return None
        size = int(head[2])
        body = out[head_end + 1:head_end + 1 + size]
        at = head_end + 1 + size + 1
        try:
            kept = _kept_photos(json.loads(body.decode("utf-8")))
        except ValueError:
            continue
        if sha and hashlib.sha256(body.replace(b"\r\n", b"\n")).hexdigest() == sha:
            return kept
        if head[0].decode() == newest:
            fallback = kept
    return fallback


def _nothing_to_take(shipped: Path, copy: Path, rel: str, marker: dict[str, Any]) -> bool:
    """Whether a photo pool's shipped change differs from this host's copy in metadata only (review, diversity,
    attribution: the attribution of photos both keep arrives anyway, credits.with_shipped_attribution), so it is not
    said. It is said (False) when the release:
    - offers a photo this host's copy does not list at all;
    - rejects a photo this host keeps (it lists it, but not among its images: a rights takedown, say);
    - drops a photo this host keeps that it shipped when the copy was made (the marker's "images", else the git
      history: _shipped_then). Without either, a kept photo the release does not list may have been dropped: said
      (it cannot be told apart from one this host fetched).
    An unreadable record is said too."""
    try:
        shipped_record = json.loads(shipped.read_text(encoding="utf-8"))
        host_record = json.loads(copy.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(shipped_record, dict) or not isinstance(shipped_record.get("images", []), list):
        return False
    offered, listed = _kept_photos(shipped_record), _listed_photos(shipped_record)
    host_kept = _kept_photos(host_record)
    if offered - _listed_photos(host_record):
        return False                                   # a new photo for this host
    if (host_kept & listed) - offered:
        return False                                   # one this host keeps, the release no longer keeps
    unlisted = host_kept - listed
    if not unlisted:
        return True
    then = set(marker["images"]) if isinstance(marker.get("images"), list) else _shipped_then(
        rel, marker.get("sha256"), marker.get("_written"))
    return then is not None and not (unlisted & then)   # kept here, shipped then, gone now: dropped by the release


def shipped_changed() -> list[str]:
    """The files (checkout-relative, forward slashes) whose shipped version changed since this host made its own copy,
    so the release's change does not reach this host. A copy with no record (made by hand, or before the record
    existed) takes today's shipped file as its start: reported only when it changes from now on. Not reported: the
    runtime files under data/host/ no release ships (RUNTIME_PARTS: publication locks; one at the tracked path, left
    by an older build, made every lock read as changed), and a photo pool's credits.json whose shipped change is in
    metadata only (_nothing_to_take: a photo offered, rejected or dropped by the release is said)."""
    root = host_dir()
    if not root.is_dir():
        return []
    changed = []
    for copy in sorted(root.rglob("*")):
        name = copy.name
        if not copy.is_file() or name.endswith((SHIPPED_SUFFIX, ".tmp")):
            continue
        rel = copy.relative_to(root).as_posix()
        if any(rel == kind or rel.startswith(kind) for kind in NOT_MASKED):
            continue
        if RUNTIME_PARTS & set(Path(rel).parts):
            continue
        shipped = _base() / rel
        marker = _marker(copy)
        try:
            record = json.loads(marker.read_text(encoding="utf-8"))
            recorded = record.get("sha256")
            record = dict(record, _written=marker.stat().st_mtime)   # when the copy was made (L-d)
        except (OSError, ValueError, AttributeError, TypeError):
            marker.write_text(json.dumps({"sha256": _lf_sha256(shipped)}), encoding="utf-8")
            continue
        if _lf_sha256(shipped) != recorded:
            if name == "credits.json" and _nothing_to_take(shipped, copy, rel, record):
                continue
            changed.append(rel)
    return changed


SHIPPED_SAID = "shipped-changes-said"   # setting: the notice's item, what it named, and what you dismissed


def shipped_digests(names: list[str]) -> dict[str, str]:
    """{file: the digest of the release's version of it} (line endings aside; "" for one it no longer ships)."""
    return {rel: _lf_sha256(_base() / rel) or "" for rel in names}


def not_dismissed(db, names: list[str]) -> list[str]:
    """Of the files a notice would name, those you have not dismissed at the version the release ships now (rc89: a
    dismissed notice came back with every run, for the same two files). The record goes by file and shipped digest,
    so a new file, or a new version of a dismissed one, is said again; a file that leaves the set and returns
    unchanged is not. A dismissal you undid counts no more."""
    from . import notifications
    try:
        record = json.loads(db.get_setting(SHIPPED_SAID) or "{}")
    except ValueError:
        record = {}
    named, dismissed = dict(record.get("named") or {}), dict(record.get("dismissed") or {})
    item = notifications.get(db, record["item"]) if record.get("item") else None
    before = dict(dismissed)
    if item and item["state"] == notifications.DISMISSED:
        dismissed.update(named)
    elif item and item["state"] == notifications.OPEN:   # still open, or put back in the panel (Undo, Restore)
        dismissed = {rel: sha for rel, sha in dismissed.items() if named.get(rel) != sha}
    if dismissed != before:   # kept here: the item's own row leaves the database after notifications.RETAIN_DAYS
        db.set_setting(SHIPPED_SAID, json.dumps(dict(record, dismissed=dismissed)))
    now = shipped_digests(names)
    return [rel for rel in names if dismissed.get(rel) != now[rel]]


def record_said(db, names: list[str], item: int) -> None:
    """What the open notice (its item's id) names, at the versions the release ships now: what a Dismiss of it
    dismisses (not_dismissed)."""
    try:
        record = json.loads(db.get_setting(SHIPPED_SAID) or "{}")
    except ValueError:
        record = {}
    db.set_setting(SHIPPED_SAID, json.dumps({"item": item, "named": shipped_digests(names),
                                             "dismissed": record.get("dismissed") or {}}))


MUSIC_LIBRARY = "data/music/library.json"
_REVIEW_DATE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")


def _review_date(path: Path) -> str:
    """The date a photo pool's record was reviewed on (its review_note's "Vision review 2026-10-25"), or ""."""
    try:
        note = json.loads(path.read_text(encoding="utf-8")).get("review_note")
    except (OSError, ValueError, AttributeError):
        return ""
    found = _REVIEW_DATE.search(str(note or ""))
    return found.group(1) if found else ""


_CREDIT_TERMS = ("artist", "license", "license_url", "attribution_required")


def _credit_terms(path: Path) -> dict[str, tuple] | None:
    """A photo pool record's photos and the terms each is used on ({source_url or file: its credit terms}), or None
    when the record cannot be read."""
    try:
        images = json.loads(path.read_text(encoding="utf-8")).get("images") or []
    except (OSError, ValueError, AttributeError):
        return None
    return {str(im.get("source_url") or im.get("file")): tuple(im.get(k) for k in _CREDIT_TERMS)
            for im in images if isinstance(im, dict)}


def drops_or_recredits(host: Path, shipped: Path) -> bool:
    """Whether the shipped record drops a photo the host copy keeps, or credits one of them on other terms (artist,
    licence, its link, attribution): a compliance change a newer host review never hides (review F11). An unreadable
    record counts as one."""
    own, released = _credit_terms(host), _credit_terms(shipped)
    if own is None or released is None:
        return True
    return any(k not in released or released[k] != terms for k, terms in own.items())


def _tracks(path: Path, used: Callable[[dict], bool]) -> dict[str, Any]:
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(t.get("file")): {k: v for k, v in t.items() if k != "uses"}
            for t in rows if isinstance(t, dict) and t.get("file") and used(t)} if isinstance(rows, list) else {}


def worth_saying(changed: list[str], in_play: Callable[[str], bool], track_used: Callable[[dict], bool]) -> list[str]:
    """Of shipped_changed()'s files, those whose masked change could matter to this host (r4 fixes C, production
    2026-12-19: 16 of the 19 files named were pools of archived or published topics, and the rest were a pool whose
    host review is the newer one and a music library change that adds only tracks production never plays):
    - a photo pool's file (assets/<topic>/...) only while its topic is in play (`in_play`: queued, in production, or a
      run waiting for review or its slot), and its record (credits.json) only when this host's review is not the
      newer one (the review_note dates; an undated one is said) or the release drops a photo the host keeps or
      credits one on other terms (drops_or_recredits: a compliance change is always said);
    - the music library only when the shipped and the host's tracks differ among those this host's real runs can play
      (`track_used`, e.g. music.real_run_track: cleared for Content ID where a post is monetised); the play count
      ("uses") is this host's own and never counts;
    - any other file always."""
    root = host_dir()
    said = []
    for rel in changed:
        parts = rel.split("/")
        if parts[0] == "assets" and len(parts) > 2:
            if not in_play(parts[1]):
                continue
            if parts[-1] == "credits.json":
                own, shipped = _review_date(root / rel), _review_date(_base() / rel)
                if own and shipped and own > shipped and not drops_or_recredits(root / rel, _base() / rel):
                    continue
        elif rel == MUSIC_LIBRARY:
            if _tracks(root / rel, track_used) == _tracks(_base() / rel, track_used):
                continue
        said.append(rel)
    return said
