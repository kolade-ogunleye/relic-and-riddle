"""
src/retention.py
================
What may be freed from disk, and the supported clean-up command (QF-110, with QF-100's prepared-image caches).

A run's intermediate files (its scene clips in parallax/ and motion/, QA frames, stage cache, audit frames and loose
scratch) are freed only for a run that is never posted any more: published, rejected, archived, sent back to
Regenerate, timed out (its review, or its making), failed or cancelled, or no longer known to the pipeline (a folder
without a run record cannot be reviewed, booked or posted). What making it again reuses stays while it can still be
made again (REMAKE_REUSES), and a run that can still be approved or posted keeps its scene clips (POSTABLE_KEEPS). A
run with a live booking (pending, waiting, blocked, or one whose outcome is unknown), an
open review, a Re-render or new version queued, or any other status (being made, a dry run, scheduled, approved) is
never touched by any clean-up. Masters, narration, music bed, captions, covers,
carousel slides, an earlier release's Story pictures, provenance and every rights record are never freed, for any
run: they are what the release gate checks and what a dispute needs.

A run's age is from when its status last changed (runs.updated_at); a folder with no run record goes by its own
modification time. A run folder, or an intermediate, that is a link or junction is never cleaned through.

Production lost the scene clips of 49 of 51 runs, a booked one among them, to the pre-run purge, which removed them
from every run folder older than 7 days whatever its state, without saying which (2026-11-09).

Prepared-image caches (CACHE_DIRS) are freed only by the command, never during a run: an entry no run folder's
provenance or lineage names, unchanged for CACHE_RETENTION_DAYS.

Every removal is logged by run and written to <output>/retention_log.jsonl.

    python -m src.retention            # lists what would be freed (nothing is removed)
    python -m src.retention --apply    # frees it; add --caches for the prepared-image caches too
"""

import json
import logging
import os
import shutil
import stat
import time
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

# Ended (production 2026-12-18: only the first three were freed, and 33 runs ended unposted kept 2.8 GB of
# intermediates on a drive with 7 GB free). A timed-out review can still be sent again and approved: it keeps its
# scene clips (POSTABLE_KEEPS).
FREEABLE_STATUSES = ("published", "rejected", "archived", "regenerate", "timeout", "failed", "timed_out", "cancelled",
                     "waiting_research")
# What making a run again reuses from its folder, kept until a later run of its topic has ended (after that a Make
# again of the older run is still allowed and buys its clips again: an accepted cost): a failed run's
# Re-render resumes in place from its checkpoints and clips (once its script passed the fact check:
# resume_points.worth_resuming); a rejected one's Make again is a regeneration that carries its paid motion clips over
# (main.PipelineCoordinator._previous_motion_dirs; voice, bed and script are kept files).
REMAKE_REUSES = {"failed": ("motion", "parallax", "stage_cache"), "timed_out": ("motion", "parallax", "stage_cache"),
                 "rejected": ("motion",), "regenerate": ("motion",)}
# a later run still being made has not replaced this one yet, and one that waited for Wikimedia made nothing (rc89)
BEING_MADE = ("producing", "pending", "started", "waiting_research")
# The scene clips (and their .lineage.json records, kept beside them) the AI label traces through the master's
# .composition.json (ai_label.assess_video): a missing clip is "unknown", which turns the AI label on. Kept for a run
# that can still be approved or posted: a timed-out review (Resend reopens it; `review approve` accepts it) and a Reel
# a retry can still send (posting_view.reel_failed_platforms), and a Reel whose YouTube Short "Post Short now" can still
# send (main.PipelineCoordinator.post_youtube_short: an approved master, no Short posted or of unknown outcome,
# YOUTUBE_SHORTS on; build_envelope traces the clips). Every other status that can post is never freed.
POSTABLE_KEEPS = ("motion", "parallax")
RESENDABLE_STATUSES = ("timeout",)
REEL_RETRIES = 2   # main.PipelineCoordinator._retry_reel_locked: no third retry
LIVE_BOOKINGS = ("pending", "waiting", "blocked", "unknown", "posting")   # posting: QF-69b
# An explicit allowlist (QF-110 review 1): these folders, and loose files whose name ENDS in ".tmp". Nothing is
# matched by a name pattern: the old pre-run purge's "*temp*" matched every file of a topic named "...temple..."
# (kailasa_temple_monolith: its master, composition record and captions were deleted).
SCRATCH_SUFFIX = ".tmp"
SCRATCH_DIRS = ("motion", "parallax", "qa_frames", "stage_cache", "audit")
# Never freed, whatever their name (checked last, so a future allowlist entry cannot reach them).
KEPT_SUFFIXES = (".mp4", ".composition.json", ".srt", ".vtt", ".ass", ".json", ".jsonl", ".mp3", ".wav", ".jpg",
                 ".png")
# privacy: the face-blurred copies releases until rc90 made. Nothing writes there now; a copy that a kept run, a booked
# carousel or a paid clip still uses stays, the rest is freed like any other entry.
CACHE_DIRS = ("upscaled", "privacy", "text_crop", "colour_balance")
LOG_NAME = "retention_log.jsonl"


def protected_runs(db) -> set[str]:
    """The runs no clean-up may touch, from the pipeline's records: every run whose status is not finished, every run
    with a live booking and every run with an open review. None (no database): nothing is known to be pending."""
    if db is None:
        return set()
    with db._conn() as conn:
        protected = {r[0] for r in conn.execute("SELECT run_id, status FROM runs").fetchall()
                     if r[1] not in FREEABLE_STATUSES}
        protected |= {r[0] for r in conn.execute("SELECT run_id FROM approvals WHERE decision = 'pending'").fetchall()}
    protected |= {p["run_id"] for p in db.list_scheduled_posts(LIVE_BOOKINGS)}
    from .control import queued_run_ids
    protected |= set(queued_run_ids(db))   # its Re-render or new version waits for the run slot
    return protected


def still_postable(db) -> set[str]:
    """The ended runs that can still be approved or posted (POSTABLE_KEEPS)."""
    if db is None:
        return set()
    with db._conn() as conn:
        found = {r[0] for r in conn.execute(
            f"SELECT run_id FROM runs WHERE status IN ({','.join('?' * len(RESENDABLE_STATUSES))})",
            RESENDABLE_STATUSES).fetchall()}
        sent = [r[0] for r in conn.execute("SELECT DISTINCT run_id FROM publications").fetchall()]
        from . import config
        if config.YOUTUBE_SHORTS:
            found |= {r[0] for r in conn.execute(
                "SELECT r.run_id FROM runs r JOIN approvals a ON a.run_id = r.run_id WHERE a.decision = 'approved' "
                "AND COALESCE(r.master_video_path, '') != '' AND NOT EXISTS (SELECT 1 FROM publications p WHERE "
                "p.run_id = r.run_id AND p.channel = 'youtube-shorts' AND p.status IN ('published', 'unknown'))"
            ).fetchall()}
    from .posting_view import reel_failed_platforms, reel_unsure
    for run_id in sent:
        try:
            platforms, retries = reel_failed_platforms(db, run_id)
            platforms = platforms + reel_unsure(db, run_id)   # "It didn't post" gives those back to Retry
        except Exception:  # noqa: BLE001 - unsure: its clips are kept
            platforms, retries = ["?"], 0
        if platforms and retries < REEL_RETRIES:
            found.add(run_id)
    return found


def ended_at(db) -> dict[str, float]:
    """{run_id: when its status last changed (epoch seconds)}, from runs.updated_at."""
    if db is None:
        return {}
    out = {}
    with db._conn() as conn:
        for run_id, at in conn.execute("SELECT run_id, updated_at FROM runs").fetchall():
            try:
                when = datetime.fromisoformat(str(at))
            except (TypeError, ValueError):
                continue
            out[run_id] = (when if when.tzinfo else when.replace(tzinfo=UTC)).timestamp()
    return out


def _linked(path: Path) -> bool:
    """A symlink, a junction or any other reparse point: cleaning through it deletes its target's files."""
    try:
        attributes = getattr(path.lstat(), "st_file_attributes", 0)
    except OSError:
        return True
    return path.is_symlink() or bool(attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def remake_reuses(db, output_dir: Path) -> dict[str, tuple]:
    """{run_id: the intermediates making it again reuses} for every run that can still be made again: no later run of
    its topic has ended (resume refuses once the topic was made again; a regeneration in progress still reads it)."""
    if db is None:
        return {}
    from .resume_points import worth_resuming
    with db._conn() as conn:
        rows = [dict(r) for r in conn.execute("SELECT rowid, run_id, topic_id, status, master_video_path FROM runs "
                                              "ORDER BY rowid").fetchall()]
    last_ended: dict = {}
    for r in rows:
        if r["status"] not in BEING_MADE:
            last_ended[r["topic_id"]] = r["rowid"]
    out = {}
    for r in rows:
        keep = REMAKE_REUSES.get(r["status"])
        if not keep or last_ended.get(r["topic_id"]) != r["rowid"]:
            continue
        run_dir = Path(output_dir) / r["run_id"]
        if r["status"] not in ("rejected", "regenerate") and _linked(run_dir):
            continue    # worth_resuming follows the folder, so never through a link (see _is_dir): kept whole
        if (r["master_video_path"] if r["status"] in ("rejected", "regenerate")
                else worth_resuming(run_dir, r)):
            out[r["run_id"]] = keep
    return out


def _scratch(run_dir: Path) -> Iterable[Path]:
    """The run folder's intermediates, by explicit name: the SCRATCH_DIRS folders, and root files ending ".tmp"."""
    for f in sorted(run_dir.iterdir()):
        if _linked(f):
            continue
        if f.is_file() and f.name.endswith(SCRATCH_SUFFIX) and not f.name[:-len(SCRATCH_SUFFIX)].endswith(KEPT_SUFFIXES):
            yield f
    for name in SCRATCH_DIRS:
        d = run_dir / name
        if not _linked(d) and _is_dir(d):   # the link check first: it reads the entry itself, never through it
            yield d


def _is_dir(path: Path) -> bool:
    """Path.is_dir() that follows nothing it cannot: Windows' Redirection Guard refuses to traverse a junction the
    process does not trust (WinError 448), and Path.is_dir() raises that instead of answering. Unreadable = not a
    folder to clean."""
    try:
        return path.is_dir()
    except OSError:
        return False


def _files(folder: Path) -> Iterable[Path]:
    """Every regular file under `folder`, never through a link or junction. Path.rglob() is not enough: before
    Python 3.12 it walks into a junction (it is no symlink there), and on Windows with Redirection Guard that walk
    raises WinError 448 (see _is_dir)."""
    try:
        entries = sorted(folder.iterdir())
    except OSError:
        return
    for p in entries:
        if _linked(p):
            continue
        if _is_dir(p):
            yield from _files(p)
        else:
            try:
                if p.is_file():
                    yield p
            except OSError:
                continue


def _size(path: Path) -> tuple:
    if path.is_file():
        return 1, path.stat().st_size
    files = list(_files(path))
    return len(files), sum(f.stat().st_size for f in files)


def _log(output_dir: Path, entry: dict[str, Any]) -> None:
    try:
        with (Path(output_dir) / LOG_NAME).open("a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError as e:
        log.warning("Retention log not written: %s", e)


def free_run_intermediates(output_dir: Path, db=None, retention_days: float = 7, apply: bool = True) -> dict[str, Any]:
    """Frees the intermediate files of ended runs older than `retention_days` (ended_at; a folder with no run record
    by its modification time); a protected run (protected_runs) is skipped whatever its age, one that can still be
    made again keeps what that reuses (remake_reuses) and one that can still be posted its scene clips
    (still_postable). A run folder that is a link or junction, or lies outside `output_dir`, is skipped. Returns
    counts and, per run, what was (or would be) removed."""
    output_dir = Path(output_dir)
    protected = protected_runs(db)
    reused = remake_reuses(db, output_dir)
    postable = still_postable(db)
    ended = ended_at(db)
    root = output_dir.resolve() if output_dir.is_dir() else output_dir
    cutoff = time.time() - retention_days * 86400
    runs, files, size, kept = [], 0, 0, 0
    for run_dir in sorted(output_dir.iterdir()) if output_dir.is_dir() else []:
        if not run_dir.name.startswith("run_"):
            continue
        linked = _linked(run_dir)   # before any check that follows the entry (see _is_dir)
        if not (linked or _is_dir(run_dir)):
            continue
        if run_dir.name in protected:
            kept += 1
            continue
        if linked or run_dir.resolve().parent != root:
            log.warning("Not cleaned: %s is a link or junction, or lies outside %s.", run_dir.name, output_dir)
            kept += 1
            continue
        if ended.get(run_dir.name, run_dir.stat().st_mtime) >= cutoff:
            continue
        keep = set(reused.get(run_dir.name, ())) | (set(POSTABLE_KEEPS) if run_dir.name in postable else set())
        removed, run_files, run_bytes = [], 0, 0
        for target in [t for t in _scratch(run_dir) if t.name not in keep]:
            try:
                n, b = _size(target)
                folder = target.is_dir()
                if apply:
                    shutil.rmtree(target) if folder else target.unlink()
                removed.append(target.name + ("/" if folder else ""))
                run_files, run_bytes = run_files + n, run_bytes + b
            except OSError as e:
                log.warning("Could not free %s: %s", target, e)
        if removed:
            runs.append({"run": run_dir.name, "removed": removed, "files": run_files, "bytes": run_bytes})
            files, size = files + run_files, size + run_bytes
            if apply:
                log.info("Freed %s of %s: %s (%d files, %.1f MB).", "intermediates", run_dir.name, ", ".join(removed),
                         run_files, run_bytes / 2 ** 20)
                _log(output_dir, {"at": datetime.now(UTC).isoformat(timespec="seconds"), "kind": "run",
                                  "run": run_dir.name, "removed": removed, "files": run_files, "bytes": run_bytes})
    mb = size / (1024 * 1024)
    log.info("%s %d intermediate files (%.2f MB) of %d finished run(s); %d pending run(s) left untouched.",
             "Purged" if apply else "Would free", files, mb, len(runs), kept)
    return {"purged_count": files, "mb_reclaimed": round(mb, 2), "runs": runs, "protected": kept, "applied": apply}


def _paths_in(value, found: set[str]) -> None:
    if isinstance(value, dict):
        for k, v in value.items():
            if k in ("path", "file") and isinstance(v, str):
                found.add(v)
            _paths_in(v, found)
    elif isinstance(value, list):
        for v in value:
            _paths_in(v, found)


def referenced_files(output_dir: Path) -> set[str] | None:
    """Every file a run folder's provenance, carousel plan or motion clips' lineage names (resolved, case-folded), the
    lineage records' own sources included: a cache entry named here belongs to a kept run and is never freed (a carousel
    plan's photos are drawn at its slot, days after the run: QF-81). None when a run folder is a link or junction:
    what it references cannot be read without following it (see _is_dir), so no cache entry can be called unused."""
    found: set[str] = set()
    ledgers = []
    try:
        entries = sorted(Path(output_dir).iterdir()) if _is_dir(Path(output_dir)) else []
    except OSError:
        return None
    for run_dir in entries:
        if not run_dir.name.startswith("run_"):
            continue
        if _linked(run_dir):
            return None
        ledgers += [run_dir / "provenance.json", run_dir / "carousel_plan.json"]
        # a run stopped before its provenance: without the still a paid clip was made from, the clip is bought again
        clips = run_dir / "motion"
        ledgers += [f for f in (_files(clips) if not _linked(clips) else []) if f.name.endswith(".lineage.json")]
    for ledger in ledgers:
        try:
            _paths_in(json.loads(ledger.read_text(encoding="utf-8")), found)
        except (OSError, ValueError):
            continue
    read: set[str] = set()
    while True:   # a source's own sources too, back to the first photo, each with its own lineage record
        found |= {p + ".lineage.json" for p in found if not p.endswith(".json")}
        new = {p for p in found if p.endswith(".json")} - read
        if not new:
            break
        read |= new
        for record in new:
            try:
                _paths_in(json.loads(Path(record).read_text(encoding="utf-8")), found)
            except (OSError, ValueError):
                continue
    out = set()
    for p in found:
        try:
            out.add(str(Path(p).resolve()).casefold())
        except (OSError, ValueError):
            continue
    return out


def free_caches(cache_dir: Path, output_dir: Path, days: float, apply: bool = True) -> dict[str, Any]:
    """Frees prepared-image cache entries (CACHE_DIRS) that no run folder references and that have not changed for
    `days`. Returns counts per folder."""
    referenced = referenced_files(output_dir)
    out: dict[str, Any] = {"applied": apply, "folders": {}}
    if referenced is None:
        log.warning("Cache not cleaned: a run folder in %s is a link or junction, so what it uses cannot be read.",
                    output_dir)
        return out
    cutoff = time.time() - days * 86400
    for name in CACHE_DIRS:
        folder = Path(cache_dir) / name
        n = size = kept = 0
        if os.path.lexists(folder) and _linked(folder):   # a missing folder is no link
            log.warning("Cache folder not cleaned: %s is a link or junction.", folder)
        for f in _files(folder) if not _linked(folder) and _is_dir(folder) else []:
            try:
                if str(f.resolve()).casefold() in referenced or f.stat().st_mtime >= cutoff:
                    kept += 1
                    continue
                b = f.stat().st_size
            except OSError as e:
                log.warning("Could not check %s: %s", f, e)
                kept += 1
                continue
            try:
                if apply:
                    f.unlink()
                n, size = n + 1, size + b
            except OSError as e:
                log.warning("Could not free %s: %s", f, e)
        out["folders"][name] = {"freed": n, "bytes": size, "kept": kept}
        if apply and n:
            log.info("Freed %d prepared-image cache entries from %s (%.1f MB).", n, name, size / 2 ** 20)
            _log(output_dir, {"at": datetime.now(UTC).isoformat(timespec="seconds"), "kind": "cache",
                              "folder": name, "files": n, "bytes": size})
    return out


def main(argv: list | None = None) -> int:
    import argparse

    from . import config
    from .db import PipelineDatabase
    parser = argparse.ArgumentParser(description="Free intermediate files of finished runs (never a pending one)")
    parser.add_argument("--apply", action="store_true", help="remove the files (default: only list them)")
    parser.add_argument("--days", type=float, default=7, help="only runs whose folder is older than this (days)")
    parser.add_argument("--caches", action="store_true", help="also prepared-image cache entries no run references")
    args = parser.parse_args(argv)
    db = PipelineDatabase()
    result = free_run_intermediates(config.OUTPUT_DIR, db, args.days, apply=args.apply)
    for run in result["runs"]:
        print(f"{run['run']}: {', '.join(run['removed'])} ({run['files']} files, {run['bytes'] / 2 ** 20:.1f} MB)")
    print(f"{'Freed' if args.apply else 'Would free'} {result['purged_count']} files ({result['mb_reclaimed']} MB) "
          f"of {len(result['runs'])} finished run(s); {result['protected']} pending run(s) untouched.")
    if args.caches:
        caches = free_caches(config.BASE_DIR / "cache", config.OUTPUT_DIR, config.CACHE_RETENTION_DAYS, apply=args.apply)
        for name, c in caches["folders"].items():
            print(f"cache/{name}: {'freed' if args.apply else 'would free'} {c['freed']} ({c['bytes'] / 2 ** 20:.1f} MB), "
                  f"kept {c['kept']}")
    if not args.apply:
        print("Nothing was removed. Run again with --apply to free these files.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
