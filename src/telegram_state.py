"""Durable Telegram transport references and at-most-once update admission.

Admission precedes side effects: a crash may interrupt a command, but cannot
silently replay a paid action. Operators inspect /jobs and explicitly retry.
"""
import contextlib
import hashlib
import io
import json
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path


def initialize(db):
    with db._conn() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS telegram_transport (
            namespace TEXT, key TEXT, value TEXT, touched REAL,
            PRIMARY KEY(namespace,key))""")


# Never purged: a post is checked against the card you approved, its files and the copy it showed, for as long as
# it can post (QF-114; TG G1 review: the copy and the delivered bytes are part of that proof).
KEPT = ("review-card", "review-files", "review-copy", "review-assets", "review-panel", "review-proxy", "review-kind",
        "review-copy-approved")


def put(db, namespace, key, value, *, files=None, conn=None):
    # QF-114: every card also binds the master's composition record and its provenance ledger as they are now, so a
    # post can be checked against the review you approved (the fingerprint binds the copy, video, cover and
    # carousel; these two records it does not). Recorded here, wherever a card is recorded.
    companion = {"review-card": "review-files", "review-media": "review-media-files"}.get(namespace)
    if companion and files is None and value:
        run_id = str(key).rsplit(":", 1)[0] if namespace == "review-card" else str(key)
        files = review_files(db, run_id)
    with (db._conn() if conn is None else contextlib.nullcontext(conn)) as conn:
        conn.execute("INSERT OR REPLACE INTO telegram_transport VALUES (?,?,?,?)",
                     (namespace, str(key), json.dumps(value), time.time()))
        if companion:
            conn.execute("INSERT OR REPLACE INTO telegram_transport VALUES (?,?,?,?)",
                         (companion, str(key), json.dumps(files), time.time()))
        # Review records are kept for good (QF-114): a post is checked against its card for as long as it can post.
        kept = ", ".join("?" * len(KEPT))
        conn.execute(f"DELETE FROM telegram_transport WHERE namespace NOT IN ('inbox', {kept}) AND touched<?",
                     (*KEPT, time.time()-90*86400))
        if namespace not in KEPT:
            conn.execute("DELETE FROM telegram_transport WHERE rowid IN (SELECT rowid FROM telegram_transport WHERE namespace=? ORDER BY touched DESC LIMIT -1 OFFSET 10000)", (namespace,))


def get(db, namespace, key, default=None, *, conn=None):
    with (db._conn() if conn is None else contextlib.nullcontext(conn)) as conn:
        row = conn.execute("SELECT value FROM telegram_transport WHERE namespace=? AND key=?",
                           (namespace, str(key))).fetchone()
    return json.loads(row[0]) if row else default


def take(db, namespace, key):
    """Read and remove one record in one step: of two concurrent takers exactly one gets the value (single-use
    confirmations, QF-168). None when there is nothing to take."""
    with db._conn() as conn:
        row = conn.execute("SELECT value FROM telegram_transport WHERE namespace=? AND key=?",
                           (namespace, str(key))).fetchone()
        if row is None:
            return None
        gone = conn.execute("DELETE FROM telegram_transport WHERE namespace=? AND key=? AND value=?",
                            (namespace, str(key), row[0])).rowcount
    try:
        return json.loads(row[0]) if gone == 1 else None
    except ValueError:
        return None


def drop(db, namespace, key) -> None:
    with db._conn() as conn:
        conn.execute("DELETE FROM telegram_transport WHERE namespace=? AND key=?", (namespace, str(key)))


def get_record(db, namespace, key, *, conn=None) -> dict | None:
    """A stored record decoded once at the storage boundary: the dict, or None when it is missing, unreadable or of
    another type (a damaged record is replaced by a fresh delivery, never read as one)."""
    try:
        value = get(db, namespace, key, conn=conn)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


# An admitted update stays "admitted" until its dispatch ends ("done", "failed") or it is refused ("refused": every
# dispatch slot was busy, and the tap was told so). One still "admitted" by a process that is no longer running was
# left unfinished by it (QF-178). Only when that cannot be told (the process's state is unreadable) does age decide:
# one still "admitted" this long after it was taken.
UNFINISHED_SECONDS = 600
_STARTED = []   # this process's creation identity (process_state.identity), read once


def _process_started() -> str:
    if not _STARTED:
        from .process_state import identity
        _STARTED.append(str(identity(os.getpid()) or ""))
    return _STARTED[0]


def admit(db, bot_id, update_id, label=""):
    """Records the update as taken, once: True for the first admission, False for a repeat. An error here admits
    nothing (the caller keeps its offset, so Telegram hands the update out again)."""
    record = json.dumps({"state": "admitted", "pid": os.getpid(), "started": _process_started(),
                         "label": str(label or "")[:32]})
    with db._conn() as conn:
        cur = conn.execute("INSERT OR IGNORE INTO telegram_transport VALUES ('inbox',?,?,?)",
                           (f"{bot_id}:{update_id}", record, time.time()))
        # Telegram retains updates for at most 24 hours; keep a generous window.
        conn.execute("DELETE FROM telegram_transport WHERE namespace='inbox' AND touched<?", (time.time()-7*86400,))
        return cur.rowcount == 1


def settle(db, bot_id, update_id, state):
    """The admitted update's outcome: "done", "failed" or "refused" (its touched time is kept: the 7-day window)."""
    key = f"{bot_id}:{update_id}"
    with db._conn() as conn:
        row = conn.execute("SELECT value FROM telegram_transport WHERE namespace='inbox' AND key=?", (key,)).fetchone()
        try:
            record = json.loads(row[0]) if row else None
        except ValueError:
            record = None
        if isinstance(record, dict):
            conn.execute("UPDATE telegram_transport SET value=? WHERE namespace='inbox' AND key=?",
                         (json.dumps({**record, "state": state}), key))


def interrupted(db, bot_id, answered=()) -> list[str]:
    """Updates an earlier process admitted and never settled: each is marked "interrupted" (never replayed) and its
    button's name returned, so the restart can say so once. Decided by whether the process that took it is still
    running (its pid and creation identity), so a restart seconds after a crash reports that crash's taps, never a
    later restart's (QF-178 review F1); a process still running (a standalone waiter) keeps its taps.
    `answered`: updates that have an item of their own; they are settled here and not returned."""
    from .process_state import identity
    found = []
    with db._conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute("SELECT key, value, touched FROM telegram_transport WHERE namespace='inbox' AND key LIKE ?",
                            (f"{bot_id}:%",)).fetchall()
        for key, value, touched in rows:
            try:
                record = json.loads(value)
            except ValueError:
                continue
            if not (isinstance(record, dict) and record.get("state") == "admitted") or record.get("pid") == os.getpid():
                continue
            now_running = identity(record.get("pid")) if isinstance(record.get("pid"), int) else None
            if now_running == "unknown":
                ended = touched < time.time() - UNFINISHED_SECONDS   # not readable: only age can tell
            elif now_running is None:
                ended = True
            else:   # running: the same process unless its creation identity differs (the pid was reused)
                ended = bool(record.get("started")) and record["started"] != now_running
            if ended:
                conn.execute("UPDATE telegram_transport SET value=? WHERE namespace='inbox' AND key=?",
                             (json.dumps({**record, "state": "interrupted"}), key))
                if key.partition(":")[2] not in answered:
                    found.append(str(record.get("label") or ""))
    return found


def encode(db, data):
    if len(data.encode("utf-8")) <= 64 and not data.startswith("ref:"):
        return data
    key = hashlib.sha256(data.encode()).hexdigest()[:40]
    put(db, "callback", key, data)
    return "ref:" + key


def decode(db, data):
    if data.startswith("ref:"):
        return get(db, "callback", data[4:], "expired:")
    return data


def prepare(db, payload):
    result = dict(payload)
    markup = result.get("reply_markup")
    if markup:
        # A copy all the way down: the caller's keyboard keeps its own callbacks, so packing it again sends the same
        # wire data (QF-232: a shallow copy rewrote the caller's long callback to its reference, then re-encoded that).
        markup = json.loads(markup if isinstance(markup, str) else json.dumps(markup))
        for row in markup.get("inline_keyboard", []):
            for button in row:
                if "callback_data" in button:
                    button["callback_data"] = encode(db, button["callback_data"])
        result["reply_markup"] = json.dumps(markup)
    return result


# The master's records and its caption file, beside it (the captions go up on Facebook from the episode's button).
REVIEW_FILES = {"composition record": ".composition.json", "provenance ledger": "provenance.json", "captions": ".srt"}


def review_files(db, run_id) -> dict:
    """{name: SHA-256 or None} of the run's master's composition record, its provenance ledger and its caption file
    (QF-114)."""
    run = db.get_run(run_id) or {}
    if not run.get("master_video_path"):
        return {}
    master = Path(run["master_video_path"])
    out = {}
    for name, suffix in REVIEW_FILES.items():
        path = master.with_suffix(suffix) if suffix.startswith(".") else master.parent / suffix
        try:
            out[name] = hashlib.sha256(path.read_bytes()).hexdigest()
        except FileNotFoundError:
            out[name] = None
    return out


def review_matches(db, run_id, fingerprint, files):
    """Only the artifact and sidecar hashes captured with the delivered media can authorize a decision."""
    try:
        return bool(fingerprint and isinstance(files, dict) and review_files(db, run_id) == files
                    and review_fingerprint(db, run_id) == fingerprint)
    except (OSError, ValueError):
        return False


def reviewed_in_telegram(db, run_id) -> bool:
    """True when a review of this run was delivered in Telegram (a card, its files or its pair were recorded)."""
    try:
        with db._conn() as conn:
            row = conn.execute(
                "SELECT 1 FROM telegram_transport WHERE (namespace IN ('review-card', 'review-files') AND key LIKE ?) "
                "OR (namespace IN ('review-assets', 'review-panel', 'review-messages') AND key=?) LIMIT 1",
                (f"{run_id}:%", str(run_id))).fetchone()
    except Exception:  # noqa: BLE001 - no transport table: this database never sent a card
        return False
    return row is not None


CARD_GONE = "the record of the review card you approved is gone, so what posts cannot be checked against it"
FILES_GONE = "the record of the files on the review card you approved is incomplete, so they cannot be checked"
COPY_GONE = "the posting copy the review card showed is no longer recorded, so the post cannot be checked against it"
COPY_ALTERED = "the posting copy recorded with the review card was altered after it was recorded"
# An approval recorded before the check that fails it existed (the posting copy's digest, the Facebook carousel in the
# fingerprint): its record is there, it only predates the proof (TG G1 F2). publishable.stamp_legacy_review_copies
# stamps the copy's digest where the record proves the copy is the one approved; the rest are held with this.
# The reason alone: what works depends on where it is shown (TG G1 round 3c), so each surface adds advice naming
# only a button on its own screen (held_advice)
LEGACY_APPROVAL = "it was approved before this check existed"
NAMES_ITS_ACTION = (LEGACY_APPROVAL,)   # reasons whose advice is the surface's own: no generic advice is added to them
# What each surface says after LEGACY_APPROVAL; each names only a button on that screen, or none
LIVE_REEL_ADVICE = ("Its Reel is already live, so this cannot be checked against the review you approved and is not "
                    "done here: do it on the platform, or leave it.")
NEW_VERSION_ADVICE = "Tap ♻️ Make a new version: it comes to you for review first."
NOT_APPROVED = "its review in Telegram is not approved"


def publication_problem(db, run_id, *, require_approval: bool = False) -> str | None:
    """Why this run may not post as the review you approved, or None: the one reader of the approval's proof for
    every publisher boundary (the Reel, its carousel, their retries, Post now, the booking, the Short and
    the Facebook finishing steps). Missing evidence is never permission: a run reviewed in Telegram needs its
    approval, the card it was approved on, that card's complete file record and the copy the card showed, all
    matching what is on disk now. Only an approval with an explicit origin and no card (the command line's
    `review publish`, the auto-approve flag, on a run never delivered for review) is not bound."""
    approval = db.get_approval(run_id) or {}
    decision = approval.get("decision")
    if decision != "approved":
        # A manual action (the Short, the Facebook finishing, a retry) needs the approval itself; the scheduled
        # paths are reached only from an approval, and a decision undone meanwhile is theirs to handle.
        if require_approval and (reviewed_in_telegram(db, run_id) or decision):
            return NOT_APPROVED + (f" ({decision})" if decision else "")
        return None
    origin = str(approval.get("decided_by") or "").partition(":")[0]
    if approval.get("telegram_message_id") is None:
        return CARD_GONE if origin == "telegram" else None
    return approved_card_problem(db, run_id, approval) or copy_problem(db, run_id, approval)


def approved_card_problem(db, run_id, approval) -> str | None:
    """Why the files on disk are not those on the card the run was approved on, or None (the copy aside)."""
    key = f"{run_id}:{approval.get('telegram_message_id')}"
    shown, files = get(db, "review-card", key), get(db, "review-files", key)
    if not shown:
        return CARD_GONE
    if not isinstance(files, dict) or set(files) != set(REVIEW_FILES):
        return FILES_GONE
    try:
        now = review_fingerprint(db, run_id)
        current = review_files(db, run_id)
        if now != shown and review_fingerprint(db, run_id, legacy=True) == shown:
            return LEGACY_APPROVAL   # bound before the Facebook carousel was: those slides were never proven
    except Exception as e:  # noqa: BLE001 - a reviewed file missing or unreadable: held, with the reason
        return f"a file of the review you approved can no longer be read ({e})"
    if now != shown:
        return "its video, cover, carousel or text changed after you approved the review"
    changed = [name for name, digest in files.items() if current.get(name) != digest]
    if changed:
        return f"its {' and '.join(changed)} changed after you approved the review"
    return None


APPROVED_COPY_DIGEST = "review-copy-approved"   # {run_id}:{card}: the record's digest when it was approved (r5 F3)


def copy_problem(db, run_id, approval=None) -> str | None:
    """Why the recorded posting copy is not provably the one the card showed, or None. Since r5 the record is the
    text an approved run posts, so an approval made since then binds its digest (db.decide_telegram_review): a record
    rewritten afterwards, even with a digest of its own that matches, or copied from another run, is refused. An
    approval made before r5 bound none: its record is checked against its own digest, as then (never locked out)."""
    from .checkpoints import fingerprint
    from .publishable import REVIEW_COPY
    copy = get(db, REVIEW_COPY, run_id)
    if not isinstance(copy, dict) or copy.get("error") or not isinstance(copy.get("copy"), dict):
        return COPY_GONE
    if "copy_digest" not in copy:
        return LEGACY_APPROVAL
    recorded = {k: v for k, v in copy.items() if k not in ("copy_digest", "release_digest")}
    if copy["copy_digest"] != fingerprint(recorded):
        return COPY_ALTERED
    mid = (approval or {}).get("telegram_message_id")
    bound = get(db, APPROVED_COPY_DIGEST, f"{run_id}:{mid}") if mid is not None else None
    if isinstance(bound, dict) and bound.get("copy_digest") != copy["copy_digest"]:
        return COPY_ALTERED
    return None


def card_matches(db, run_id, mid):
    key = f"{run_id}:{mid}"
    return review_matches(db, run_id, get(db, "review-card", key), get(db, "review-files", key))


@dataclass
class ReviewDelivery:
    fingerprint: str
    files: dict
    assets: dict

    @classmethod
    def capture(cls, db, run, video: Path, cover: Path):
        """Use the same cut and cover for the Telegram request and the proof checked before posting."""
        if not run or not run.get("master_video_path"):
            raise ValueError("This run has no review video.")
        master = Path(run["master_video_path"]).resolve()
        proxy = master.parent / "review_proxy.mp4"
        if video.resolve() not in (master, proxy):
            raise ValueError("The review video does not belong to this run.")
        if cover.resolve() != Path(run.get("thumbnail_cover_path") or master.parent / "thumbnail_cover.jpg").resolve():
            raise ValueError("The review cover does not belong to this run.")
        assets = {}
        run_id = run["run_id"]
        if (db.get_approval(run_id) or {}).get("decision") == "pending":   # rc102: an edit that a stop cut short
            from .carousel_lazy import words_as_kept
            words_as_kept(master.parent, run.get("script_payload") or {})
        fingerprint = review_fingerprint(db, run_id, assets=assets, run=run)
        if video.resolve() == proxy and master != proxy and not proxy_matches(master, proxy, assets):
            raise ValueError("The review video was not made from this master. Rebuild it and open the review again.")
        return cls(fingerprint, review_files(db, run_id), assets)


PROXY_RECORD = "review_proxy.provenance.json"   # beside the proxy: the master and proxy bytes it was made from


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024*1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def record_proxy(master: Path, proxy: Path) -> None:
    """Written by the proxy's producer once it is made: the pair of digests a review checks before sending it."""
    record = {"version": 1, "master": _sha256(master), "proxy": _sha256(proxy)}
    (Path(proxy).parent / PROXY_RECORD).write_text(json.dumps(record), encoding="utf-8", newline=chr(10))


def proxy_matches(master: Path, proxy: Path, assets: dict | None = None) -> bool:
    """True only when the proxy's recorded pair names these exact master and proxy bytes."""
    try:
        record = json.loads((Path(proxy).parent / PROXY_RECORD).read_text(encoding="utf-8"))
        hashes = assets or {}
        return (isinstance(record, dict) and record.get("version") == 1
                and record.get("master") == (hashes.get(Path(master).name) or _sha256(master))
                and record.get("proxy") == (hashes.get(Path(proxy).name) or _sha256(proxy)))
    except (OSError, ValueError):
        return False


TELEGRAM_VIDEO_LIMIT = 50 * 1024 * 1024   # a bot's upload limit: a larger master cannot be the review video


class ReviewVideoUnavailable(ValueError):
    """No review video can be delivered: the proxy could not be made and the master is over Telegram's limit."""


_PROXY_LOCKS: dict[str, threading.Lock] = {}
_PROXY_GUARD = threading.Lock()


def proven_review_proxy(run: dict) -> Path | None:
    """The review proxy when its recorded pair proves it was made from this master, else None (it must be made)."""
    master = Path(run["master_video_path"])
    proxy = master.parent / "review_proxy.mp4"
    return proxy if proxy.is_file() and proxy_matches(master, proxy) else None


def review_video(run: dict, on_encode=None) -> Path:
    """The video a review sends: the review proxy when its recorded pair proves it was made from this master, else
    the proxy made again from the master, else the master itself (never a proxy of another cut). Making it again
    (a review delivered before proxies were recorded) can take minutes: callers run this off the bot's polling and
    navigation threads, and `on_encode()` is called first so the operator is told it is being prepared. One encode
    per master at a time (a second resend waits for it). Raises ReviewVideoUnavailable when it cannot be made and the
    master is over Telegram's upload limit: said, with a retry, never a silent non-delivery (TG G1 F6)."""
    master = Path(run["master_video_path"])
    proxy = master.parent / "review_proxy.mp4"
    with _PROXY_GUARD:
        lock = _PROXY_LOCKS.setdefault(str(master.resolve()), threading.Lock())
    with lock:
        if proxy.is_file() and proxy_matches(master, proxy):
            return proxy
        if on_encode is not None:
            try:
                on_encode()
            except Exception:  # noqa: BLE001 - the notice is best effort; the video is still prepared
                pass
        try:
            from .video_composer import VideoComposer
            VideoComposer.make_review_proxy(master, proxy)
            if proxy_matches(master, proxy):
                return proxy
            reason = "the remade copy did not match its master"
        except Exception as e:  # noqa: BLE001 - no encoder here: the master is sent when Telegram takes it
            reason = str(e).strip().splitlines()[-1][:200] if str(e).strip() else type(e).__name__
        try:
            size = master.stat().st_size
        except OSError:
            size = 0
        if size > TELEGRAM_VIDEO_LIMIT:
            raise ReviewVideoUnavailable(
                f"its review video could not be prepared ({reason}), and the master ({size / 1048576:.0f} MB) is "
                f"over Telegram's {TELEGRAM_VIDEO_LIMIT // 1048576} MB upload limit, so nothing was sent. Open it "
                "again to try; if it fails again, render the run again.")
        return master


def reviewed_upload(path: Path, expected: str):
    """Give the HTTP request the exact bytes whose digest the review recorded, even if the path is replaced."""
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("The review files changed. Open this review again.")
    stream = io.BytesIO(data)
    stream.name = path.name
    return stream


def review_fingerprint(db, run_id, *, assets=None, run=None, legacy=False):
    """Bind review to the recorded public copy and actual deliverable bytes. `legacy`: as cards were bound before the
    Facebook carousel copy was (TG G1 S1-4), only to name an approval made before that check existed."""
    run = db.get_run(run_id) if run is None else run
    if not run or not run.get("master_video_path"):
        raise ValueError("This run has no review video")
    video = Path(run["master_video_path"])
    root = video.parent.resolve()
    digest = hashlib.sha256(json.dumps(run.get("script_payload") or {}, sort_keys=True).encode())
    if assets is not None:
        assets["copy"] = digest.hexdigest()
    paths = {video, Path(run.get("thumbnail_cover_path") or root / "thumbnail_cover.jpg")}
    if (root / "review_proxy.mp4").is_file():
        paths.add(root / "review_proxy.mp4")
    # The Story pictures of an episode an earlier release made (src/story_retired.py): its card was bound with them, so
    # they stay in its fingerprint, posted nowhere; a run folder made since has none
    paths.update((root / "stories").glob("story_*.jpg"))
    from .carousel_lazy import PLAN, planned
    # A planned carousel (QF-81) is drawn after review, at its slot: its slides were never on the card and are bound
    # by its own plan and audit, so installing them leaves the approved fingerprint (QF-110) as it was. The plan
    # itself (its photos and their SHA-256s, its posters and its copy's digest) is bound in their place (QF-81b): it
    # is written once while the run is made, before its card, so a plan changed after approval breaks the binding.
    if planned(root):
        paths.add(root / PLAN)
    else:
        # Both copies the publisher sends (publisher: Facebook takes carousel_fb/<the same name>), by relative path.
        paths.update((root / "carousel").glob("carousel_slide_*.jpg"))
        if not legacy:
            paths.update((root / "carousel_fb").glob("carousel_slide_*.jpg"))
    for path in sorted(paths):
        if not path.is_file() or not path.resolve().is_relative_to(root):
            raise ValueError("A review artifact is missing or outside the run folder")
        named = path.parent.name == "carousel_fb"
        digest.update((path.resolve().relative_to(root).as_posix() if named else path.name).encode())
        asset = hashlib.sha256() if assets is not None else None
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024*1024), b""):
                digest.update(chunk)
                if asset is not None:
                    asset.update(chunk)
        if asset is not None:
            assets[path.resolve().relative_to(root).as_posix()] = asset.hexdigest()
    return digest.hexdigest()
