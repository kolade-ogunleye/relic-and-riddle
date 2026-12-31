"""The content ledger (REL-LEDGER, 2026-12-05): what every booked or published post said and showed, and the one gate
that refuses a post repeating it.

Platforms demote duplicates and reward originality (decisions/POSTING-STRATEGY-2026-12-05.md 3.5): no identical
cross-posts, each post kind its own verified fact. The ledger (table content_ledger, created by db._init_db as an
additive migration) holds one row per item a post carried:

- "fact": a fact statement it states, keyed by topic plus a hash of the normalized statement (never the fact id: ids
  change when a sheet is rebuilt; FB-TEXT-POSTS-SPEC-2026-12-05.md section 3);
- "caption": the hash of its normalized caption, with the normalized text kept for the near-duplicate check;
- "photo": the content hash (sha256) and perceptual hashes (photo_pool.signature: pHash + dHash) of a photograph it
  shows as its hero, cover or card.

A post is (post_key, platform): post_key is "<run_id>:<kind>" for a run's own posts, or a caller's key for a post
that is not a run's (a Facebook text post, a photo card). Kinds: "reel" (the video on any platform: Facebook,
Instagram, YouTube Shorts, a TikTok cross-post), "carousel" (the Reel's companion), "fb_text", "fb_photo", and "story"
in the rows of the Story pictures posted until 2026-12-24 (src/story_retired.py), which still count as said and shown.

The gate (check) is consulted wherever a post is planned or booked, and refuses with the reason:
- a fact already stated on the same platform within CONTENT_FACT_REUSE_DAYS (0 = ever), by a post of a kind in
  FACT_GATED_KINDS (text and photo posts). Reels own their facts: a Reel and its companions state the run's facts
  and are not refused for them, but they are recorded, so a text post never repeats what a Reel said;
- a caption identical or near-identical (CAPTION_NEAR_DUPLICATE) to another post's, on any platform. A post's own
  rows (the same post_key: one request's platforms, its booking re-checked, a retry) are never a repeat of it;
- a hero, cover or card photo another post showed within PHOTO_REUSE_DAYS, on any platform and of any kind. A Reel and
  its own carousel are one family (FAMILY_KINDS): they are built on the same photographs by design.

Only live rows count: published ones, and booked ones whose booking is still open or has posted (a cancelled,
failed or expired booking frees what it held) and whose run was not superseded (SUPERSEDED_RUNS: a version sent
back for a new one, rejected, failed). Dry runs record nothing.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from collections.abc import Callable, Iterable
from typing import Any

log = logging.getLogger(__name__)

FAMILY_KINDS = ("reel", "story", "carousel")       # one run's Reel and its companions
FACT_GATED_KINDS = ("fb_text", "fb_photo")         # each states a fact no other post on the page stated
KINDS = FAMILY_KINDS + FACT_GATED_KINDS
ITEMS = ("fact", "caption", "photo")
# A booking in one of these statuses holds nothing: it will never post (db.scheduled_posts statuses).
RELEASED_BOOKINGS = ("cancelled", "failed", "expired", "simulated")
# A booked (never published) post of a run in one of these statuses holds nothing: the run was sent back for a new
# version (Make a new version, Regenerate), rejected, failed, cancelled, timed out or made a post candidate again
# (simulated: a cancelled booking, or a dry run), so its new version, a later run
# of the same topic, is never refused by what the superseded version would have said or shown.
SUPERSEDED_RUNS = ("regenerate", "rejected", "failed", "cancelled", "timeout", "simulated")
# Fewer words than this after normalization: too short to call a repeat (a one-line caption, an emoji)
CAPTION_MIN_WORDS = 6
SHINGLE = 3                                        # word n-grams of the near-duplicate measure


def _cfg(name: str, default: Any) -> Any:
    from . import config
    return getattr(config, name, default)


# ------------------------------------------------------------------ normalizing and hashing
_PUNCT = re.compile(r"[^\w\s]", re.UNICODE)
_SPACE = re.compile(r"\s+")


def normalize_statement(text: str) -> str:
    """A fact statement as compared: NFKC, case-folded, punctuation and spacing removed. Digits and the decimal
    point inside a number are kept ("94.5" stays one token), so a changed figure is a different statement."""
    t = unicodedata.normalize("NFKC", text or "").casefold()
    t = re.sub(r"(?<=\d),(?=\d{3}\b)", "", t)     # 1,200 == 1200
    t = re.sub(r"(?<=\d)\.(?=\d)", "_", t)       # keep a decimal point through the punctuation strip
    t = _PUNCT.sub(" ", t).replace("_", ".")
    return _SPACE.sub(" ", t).strip()


def fact_hash(statement: str) -> str:
    return hashlib.sha256(normalize_statement(statement).encode("utf-8")).hexdigest()


_HASHTAG = re.compile(r"(?<!\w)#\w+", re.UNICODE)
_URL = re.compile(r"https?://\S+|\b(?:www\.)?[a-z0-9-]+\.(?:com|org|net|gov|edu)(?:/\S*)?", re.IGNORECASE)


def caption_body(text: str) -> str:
    """The words someone wrote: the pipeline's credit lines (credits.is_attribution_line), the AI disclosure line,
    hashtags and links removed. Those are the same on every post and say nothing about whether its copy repeats."""
    from .credits import is_attribution_line
    from .publisher import ILLUSTRATION_DISCLOSURE
    lines = [ln for ln in (text or "").splitlines()
             if ln.strip() and not is_attribution_line(ln.strip()) and ln.strip() != ILLUSTRATION_DISCLOSURE]
    body = "\n".join(lines)
    return _URL.sub(" ", _HASHTAG.sub(" ", body))


def normalize_caption(text: str) -> str:
    """A caption as compared: its body (caption_body), NFKC, case-folded, punctuation, emoji and spacing removed."""
    t = unicodedata.normalize("NFKC", caption_body(text)).casefold()
    t = "".join(ch if (ch.isalnum() or ch.isspace()) else " " for ch in t)
    return _SPACE.sub(" ", t).strip()


def caption_hash(text: str) -> str:
    return hashlib.sha256(normalize_caption(text).encode("utf-8")).hexdigest()


def _shingles(norm: str) -> set[tuple[str, ...]]:
    words = norm.split()
    if len(words) < SHINGLE:
        return {tuple(words)} if words else set()
    return {tuple(words[i:i + SHINGLE]) for i in range(len(words) - SHINGLE + 1)}


def caption_similarity(a: str, b: str) -> float:
    """0..1: how much of the shorter of two normalized captions the other repeats, as word 3-gram containment
    (|A n B| / min(|A|, |B|)). Containment, not Jaccard: a caption that repeats another whole and adds a line is
    still a repeat. Measured on the development runs (docs/reviews/rel-ledger-2026-12-05)."""
    sa, sb = _shingles(a), _shingles(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / min(len(sa), len(sb))


_IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff")


def root_photo(path: Path | str) -> Path:
    """The photograph a prepared copy was made from: its lineage sidecars (lineage.record_derived: an upscale, a colour
    balance, a text crop) followed back to the first file without one, while each source is still on disk. A prepared
    copy is cropped or retouched, so its hashes drift from the original's; the original is what another run's
    planner sees (assets/<topic>/...), so the ledger compares originals."""
    from .lineage import sidecar
    current, seen = Path(path), set()
    while current not in seen:
        seen.add(current)
        try:
            data = json.loads(sidecar(current).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            break
        images = [Path(s["path"]) for s in data.get("sources") or []
                  if isinstance(s, dict) and str(s.get("path", "")).lower().endswith(_IMAGE_SUFFIXES)]
        if not images or not images[0].is_file():
            break
        current = images[0]
    return current


def photo_signature(path: Path | str) -> dict[str, Any] | None:
    """sha256 + pHash + dHash (photo_pool.signature) of the original of the photograph at `path` (root_photo), or
    None when it cannot be read."""
    from .photo_pool import signature
    try:
        return signature(root_photo(path))
    except (OSError, ValueError):
        return None


# ------------------------------------------------------------------ the plan of a post
@dataclass
class PostPlan:
    """What one post will say and show. `captions` overrides `caption` per platform."""
    topic_id: str
    kind: str
    platforms: list[str]
    run_id: str = ""
    facts: list[str] = field(default_factory=list)       # statements as on the fact sheet
    caption: str = ""
    captions: dict[str, str] = field(default_factory=dict)
    photos: list[str] = field(default_factory=list)      # hero / cover / card photographs (paths)
    post_key: str = ""
    fact_days: int | None = None                         # its facts may be told again after (None: the setting)

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise ValueError(f"unknown post kind {self.kind!r} (one of {', '.join(KINDS)})")
        if not self.post_key:
            if not self.run_id:
                raise ValueError("a post that is not a run's needs its own post_key")
            self.post_key = f"{self.run_id}:{self.kind}"
        self.platforms = list(dict.fromkeys(self.platforms))

    def caption_for(self, platform: str) -> str:
        return self.captions.get(platform, self.caption) or ""


@dataclass
class Verdict:
    ok: bool
    reasons: list[str] = field(default_factory=list)
    conflicts: list[dict[str, Any]] = field(default_factory=list)

    def __str__(self) -> str:
        return "; ".join(self.reasons)


# ------------------------------------------------------------------ reading the ledger
def _now() -> datetime:
    return datetime.now(UTC)


def _since(days: float | int | None, now: datetime) -> str | None:
    return None if not days or days <= 0 else (now - timedelta(days=float(days))).isoformat()


def _live_rows(db: Any, item: str, *, since: str | None = None, topic_id: str | None = None,
               item_hash: str | None = None) -> list[dict[str, Any]]:
    """The ledger's live rows of `item`: published, or booked with the booking still holding (open or posted)."""
    released = ",".join("?" * len(RELEASED_BOOKINGS))
    gone = ",".join("?" * len(SUPERSEDED_RUNS))
    from .booked_version import HOLD
    q = (f"SELECT l.*, CASE WHEN l.state='booked' AND json_valid(h.value) "
         f"THEN json_extract(h.value, '$.child') END AS replacement "
         f"FROM content_ledger l LEFT JOIN scheduled_posts s ON s.id = l.booking_id "
         f"LEFT JOIN runs r ON r.run_id = l.run_id "
         f"LEFT JOIN settings h ON h.key = ? || l.run_id AND l.kind IN ('reel', 'carousel') "
         f"WHERE l.item = ? AND (l.state = 'published' OR (l.state = 'booked' "
         # a booked Facebook text post or photo card holds while its own booking does, whatever became of its run
         # (QF-151 C2, P1)
         f"AND (r.status IS NULL OR r.status NOT IN ({gone}) OR h.key IS NOT NULL "
         f"OR l.kind IN ('fb_text', 'fb_photo')) "
         f"AND (l.booking_id IS NULL OR (s.id IS NOT NULL AND s.status NOT IN ({released}) "
         f"AND (l.run_id IS NULL OR l.run_id = s.run_id)))))")
    args: list[Any] = [HOLD, item, *SUPERSEDED_RUNS, *RELEASED_BOOKINGS]
    if since:
        q += " AND l.posted_at >= ?"
        args.append(since)
    if topic_id is not None:
        q += " AND l.topic_id = ?"
        args.append(topic_id)
    if item_hash is not None:
        q += " AND l.item_hash = ?"
        args.append(item_hash)
    with db._conn() as conn:
        rows = conn.execute(q + " ORDER BY l.posted_at, l.id", args).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        try:   # an unreadable row is skipped, never a refusal of every post (review F2)
            d["detail"] = json.loads(d.get("detail") or "{}")
            if not isinstance(d["detail"], dict):
                raise ValueError("not an object")
        except (TypeError, ValueError) as e:
            log.warning("Content ledger: row %s skipped, its detail cannot be read (%s).", d.get("id"), e)
            continue
        out.append(d)
    return out


def _itself(row: dict[str, Any], plan: PostPlan) -> bool:
    """The row is this post's own: its booking re-checked at its slot, a retry, or another of its platforms. One
    request may carry one caption to several platforms (the Reel's Facebook and Instagram text, reel_fields); a
    separate request (a TikTok cross-post of the Reel) passes its own post_key, so it is held to its own caption."""
    return row["post_key"] == plan.post_key or bool(
        plan.run_id and row.get("replacement") == plan.run_id and row["kind"] == plan.kind)


def _family(row: dict[str, Any], plan: PostPlan) -> bool:
    return (bool(plan.run_id) and plan.run_id in (row.get("run_id"), row.get("replacement"))
            and row["kind"] in FAMILY_KINDS and plan.kind in FAMILY_KINDS)


_KIND_WORDS = {"reel": "Reel", "story": "Story", "carousel": "carousel", "fb_text": "Facebook text post",
               "fb_photo": "Facebook photo card"}
PLATFORM_NAMES = {"facebook": "Facebook", "instagram": "Instagram", "youtube-short": "YouTube Short",
                  "youtube": "YouTube", "tiktok": "TikTok"}


def platform_name(platform: str) -> str:
    return PLATFORM_NAMES.get(platform, platform)


def _day(iso: str) -> str:
    try:
        return datetime.fromisoformat(iso).strftime("%d %b %Y").lstrip("0")
    except (TypeError, ValueError):
        return (iso or "")[:10]


def _describe(row: dict[str, Any], label: Callable[[str], str] | None) -> str:
    """The other post in the operator's words, with one date: the run's label carries its own, else the post's."""
    who = _KIND_WORDS.get(row["kind"], row["kind"])
    run = row.get("run_id") or ""
    state = "posted" if row["state"] == "published" else "booked"
    where = platform_name(row["platform"])
    if label and run:
        return f"the {who} of {label(run)} ({state} on {where})"
    return f"the {who} of {run or row['post_key']} ({state} on {where}, {_day(row.get('posted_at') or '')})"


def _photo_index(rows: list[dict[str, Any]]) -> list[tuple[dict[str, Any], str, int | None, int | None, bool]]:
    """Each photo row's hashes read once per check: (row, sha256, pHash bits, dHash bits, flat)."""
    out = []
    for r in rows:
        d = r["detail"]
        try:
            ph, dh = int(d.get("phash"), 16), int(d.get("dhash"), 16)
        except (TypeError, ValueError):
            ph = dh = None
        out.append((r, str(d.get("source_sha256") or r.get("item_hash") or ""), ph, dh, bool(d.get("hash_flat"))))
    return out


def _photo_hit(sig: dict[str, Any], index) -> dict[str, Any] | None:
    """The first indexed row showing the same photograph as `sig` (photo_pool.duplicate_of's rule)."""
    from .photo_pool import DUPLICATE_DISTANCE
    sha = sig.get("source_sha256")
    try:
        ph, dh = int(sig["phash"], 16), int(sig["dhash"], 16)
    except (KeyError, TypeError, ValueError):
        ph = dh = None
    flat = bool(sig.get("hash_flat"))
    for row, other_sha, oph, odh, oflat in index:
        if sha and sha == other_sha:
            return row
        if ph is None or oph is None or (flat and oflat):
            continue    # two flat frames are the same photo only by their bytes
        if (ph ^ oph).bit_count() + (dh ^ odh).bit_count() <= DUPLICATE_DISTANCE:
            return row
    return None


def check(db: Any, plan: PostPlan, now: datetime | None = None,
          label: Callable[[str], str] | None = None) -> Verdict:
    """The gate: whether `plan` may be booked or posted, and every reason it may not (see the module doc)."""
    now = now or _now()
    reasons: list[str] = []
    conflicts: list[dict[str, Any]] = []

    if plan.kind in FACT_GATED_KINDS and plan.facts:
        days = plan.fact_days if plan.fact_days is not None else _cfg("CONTENT_FACT_REUSE_DAYS", 0)
        since = _since(days, now)
        for statement in dict.fromkeys(plan.facts):
            h = fact_hash(statement)
            hit = [r for r in _live_rows(db, "fact", since=since, topic_id=plan.topic_id, item_hash=h)
                   if r["platform"] in plan.platforms and not _itself(r, plan)]
            if hit:
                conflicts.append({"item": "fact", "hash": h, "statement": statement, "with": hit[0]})
                reasons.append(f'the fact "{_clip(statement)}" was already stated by {_describe(hit[0], label)}; '
                               "each text or photo post states a fact no other post on the page stated")

    threshold = float(_cfg("CAPTION_NEAR_DUPLICATE", 0.6))
    since = _since(_cfg("CONTENT_CAPTION_REUSE_DAYS", 0), now)
    # A run's Reel and carousel are one family (review F1): its carousel caption may paraphrase its Reel's
    # (the dev damascus pair scored 0.67); whether it should is the caption writer's question, not a repeat post's
    # A separate request of the same kind (a TikTok cross-post of the Reel) is held to its own caption.
    captions = [r for r in _live_rows(db, "caption", since=since)
                if not _itself(r, plan) and not (_family(r, plan) and r["kind"] != plan.kind)]
    said: set[str] = set()
    for platform in plan.platforms:
        text = plan.caption_for(platform)
        norm = normalize_caption(text)
        if len(norm.split()) < CAPTION_MIN_WORDS or norm in said:
            continue
        said.add(norm)
        mine_hash, mine = hashlib.sha256(norm.encode("utf-8")).hexdigest(), _shingles(norm)   # once, not per row
        best, score = None, 0.0
        for r in captions:
            if r["item_hash"] == mine_hash:
                best, score = r, 1.0
                break
            theirs = _shingles(r["detail"].get("text") or "")
            s = len(mine & theirs) / min(len(mine), len(theirs)) if mine and theirs else 0.0
            if s > score:
                best, score = r, s
        if best is not None and score >= threshold:
            how = "repeats word for word" if score >= 1.0 else f"nearly repeats ({score:.0%} of its wording)"
            conflicts.append({"item": "caption", "platform": platform, "similarity": round(score, 3), "with": best})
            what = _KIND_WORDS.get(plan.kind, plan.kind)
            reasons.append(f"the {platform_name(platform)} caption of this {what} {how} the caption of "
                           f"{_describe(best, label)}. Make a new version writes a new caption")

    if plan.photos:
        since = _since(_cfg("PHOTO_REUSE_DAYS", 90), now)
        days = float(_cfg("PHOTO_REUSE_DAYS", 90))
        shown = _photo_index([r for r in _live_rows(db, "photo", since=since)
                              if not _itself(r, plan) and not _family(r, plan)])
        for path in dict.fromkeys(str(p) for p in plan.photos):
            sig = photo_signature(path)
            if sig is None:
                continue
            hit = _photo_hit(sig, shown)
            if hit:
                conflicts.append({"item": "photo", "path": path, "with": hit})
                try:
                    free = _day((datetime.fromisoformat(hit["posted_at"]) + timedelta(days=days)).isoformat())
                except (TypeError, ValueError):
                    free = ""
                then = (f"; it can be shown again from {free}" if free else "") + (
                    ", or once that booking is cancelled" if hit["state"] == "booked" else "")
                reasons.append(f"its photo {root_photo(path).name} was shown by {_describe(hit, label)}, and a "
                               f"cover or card photo is shown once in {days:g} days{then}")
    return Verdict(ok=not reasons, reasons=reasons, conflicts=conflicts)


def _clip(text: str, n: int = 90) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[:n - 1].rstrip() + "…"


# ------------------------------------------------------------------ writing the ledger
def record(db: Any, plan: PostPlan, state: str = "booked", booking_id: int | None = None,
           at: datetime | str | None = None, source: str = "live", platforms: Iterable[str] | None = None) -> int:
    """Records what `plan` says and shows, one row per platform and item. `state`: "booked" (with its booking's
    id: the row holds while the booking does) or "published" (always holds). Recording a published post over its
    booked rows promotes them; recording again is idempotent. Returns the rows written or promoted."""
    rows = prepare_entries(plan, state, booking_id, at, source, platforms)
    with db._conn() as conn:
        return write_entries(conn, rows)


def prepare_entries(plan: PostPlan, state: str, booking_id: int | None, at: datetime | str | None = None,
                    source: str = "live", platforms: Iterable[str] | None = None) -> list[tuple]:
    """Read and fingerprint the media before taking the database write lock."""
    if state not in ("booked", "published"):
        raise ValueError(f"unknown ledger state {state!r}")
    posted_at = at.isoformat() if isinstance(at, datetime) else (at or _now().isoformat())
    now = _now().isoformat()
    targets = [p for p in (platforms or plan.platforms)]
    items: list[tuple[str, str, str, dict[str, Any]]] = []   # (platform, item, hash, detail)
    sigs = [(str(p), photo_signature(p)) for p in dict.fromkeys(str(p) for p in plan.photos)]
    for platform in targets:
        for statement in dict.fromkeys(plan.facts):
            items.append((platform, "fact", fact_hash(statement), {"statement": statement[:400]}))
        text = plan.caption_for(platform)
        if normalize_caption(text):
            items.append((platform, "caption", caption_hash(text), {"text": normalize_caption(text)}))
        for path, sig in sigs:
            if sig:
                items.append((platform, "photo", sig["source_sha256"], dict(sig, file=root_photo(path).name)))
    return [(plan.post_key, plan.run_id or None, plan.topic_id, plan.kind, platform, item, h,
             json.dumps(detail, ensure_ascii=False), state, booking_id, posted_at, now, source)
            for platform, item, h, detail in items]


def write_entries(conn: Any, rows: list[tuple]) -> int:
    """Record items in the same transaction as the booking they describe."""
    written = 0
    for row in rows:
        cur = conn.execute(
            """INSERT INTO content_ledger (post_key, run_id, topic_id, kind, platform, item, item_hash, detail,
                   state, booking_id, posted_at, recorded_at, source)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(post_key, platform, item, item_hash) DO UPDATE SET
                   state = excluded.state, posted_at = excluded.posted_at,
                   booking_id = COALESCE(excluded.booking_id, content_ledger.booking_id),
                   recorded_at = excluded.recorded_at
               WHERE excluded.state = 'published' AND content_ledger.state != 'published'
                  OR excluded.state = 'booked' AND content_ledger.state = 'booked'
                     AND excluded.booking_id IS NOT content_ledger.booking_id""",
            row)
        written += cur.rowcount
    return written


# ------------------------------------------------------------------ for the planners
def unused_facts(db: Any, topic_id: str, platform: str, sheet: dict[str, Any] | None = None,
                 include_disputed: bool = False, now: datetime | None = None) -> list[dict[str, Any]]:
    """The topic's verified facts (its fact sheet's, in sheet order) that no live post on `platform` stated within
    CONTENT_FACT_REUSE_DAYS: what a text post or photo card may state next. Each comes with its "hash". A disputed
    fact is left out unless `include_disputed` (it is then stated only with its hedge)."""
    if sheet is None:
        from . import fact_sheet
        sheet = fact_sheet.used_sheet(topic_id) or {}   # its on-subject facts (L2)
    since = _since(_cfg("CONTENT_FACT_REUSE_DAYS", 0), now or _now())
    used = {r["item_hash"] for r in _live_rows(db, "fact", since=since, topic_id=topic_id) if r["platform"] == platform}
    out = []
    for fact in sheet.get("facts") or []:
        statement = str(fact.get("statement") or "").strip()
        if not statement or (fact.get("disputed") and not include_disputed):
            continue
        h = fact_hash(statement)
        if h not in used:
            out.append(dict(fact, hash=h))
    return out


def photo_in_use(db: Any, path: Path | str, run_id: str = "", kind: str = "reel",
                 now: datetime | None = None) -> str | None:
    """Why the photograph at `path` may not lead a new `kind` post of `run_id` (shown as a hero, cover or card by
    another post within PHOTO_REUSE_DAYS), or None. The planners skip such a photo and take the next candidate."""
    sig = photo_signature(path)
    if sig is None:
        return None
    probe = PostPlan(topic_id="", kind=kind, platforms=[], run_id=run_id or "planning", photos=[])
    since = _since(_cfg("PHOTO_REUSE_DAYS", 90), now or _now())
    hit = _photo_hit(sig, _photo_index([r for r in _live_rows(db, "photo", since=since) if not _family(r, probe)]))
    return f"{root_photo(path).name} was shown by {_describe(hit, None)}" if hit else None


# ------------------------------------------------------------------ a run's own posts, from its records
REEL_SURFACES = ("[title]", "[narration]", "[caption]", "[comment]", "[graphic]", "[on-screen")
SURFACE_KIND = {"[story]": "story", "[slide]": "carousel", "[carousel caption]": "carousel"}


def _surface_kind(where: str) -> str:
    where = (where or "").strip().lower()
    for prefix, kind in SURFACE_KIND.items():
        if where.startswith(prefix):
            return kind
    return "reel"


def run_facts(payload: dict[str, Any], sheet: dict[str, Any] | None,
              created_at: str | None = None) -> dict[str, list[str]]:
    """{kind: [statement, ...]}: the fact statements each of a run's posts states, from its final fact audit
    (payload["final_fact_audits"]: each claim's surface and fact ids; the Reel's sentence_trace when there is none),
    looked up on the topic's fact sheet. A sheet rebuilt after the run (its built_at later than `created_at`) may have
    renumbered its ids: nothing is read from it then (an empty result, never a wrong statement)."""
    if not sheet or not isinstance(sheet.get("facts"), list):
        return {}
    built = str(sheet.get("built_at") or "")
    if created_at and built and built > created_at:
        return {}
    by_id = {f.get("id"): str(f.get("statement") or "") for f in sheet["facts"] if isinstance(f, dict)}
    out: dict[str, list[str]] = {}
    audits = payload.get("final_fact_audits")
    if isinstance(audits, list) and audits:
        pairs = [(_surface_kind(a.get("where", "")), a.get("fact_ids") or []) for a in audits if isinstance(a, dict)]
    else:
        pairs = [("reel", t.get("fact_ids") or []) for t in payload.get("sentence_trace") or [] if isinstance(t, dict)]
    for kind, ids in pairs:
        for fid in ids:
            if by_id.get(fid):
                out.setdefault(kind, [])
                if by_id[fid] not in out[kind]:
                    out[kind].append(by_id[fid])
    return out


def hero_photo(run_dir: Path) -> str | None:
    """The photograph the run's cover was drawn on (still_layout.json's "hero" record), when it is still on disk."""
    try:
        rec = json.loads((Path(run_dir) / "still_layout.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    cover = rec.get("thumbnail_cover.jpg") if isinstance(rec, dict) else None
    found = ((cover.get("recipe") or {}).get("hero") or cover.get("hero")) if isinstance(cover, dict) else None
    return str(found) if found and Path(str(found)).is_file() else None


def carousel_photos(run_dir: Path) -> list[str]:
    """The photographs the run's carousel slides show, as drawn (QF-151 P1 round 2): each slide's own record
    (still_layout.json beside it: its photo, and a comparison slide's second one) in the installed copies (carousel/,
    carousel_fb/: what posts), else in the staged drawing (carousel_draw/: drawn for the preview or the slot), when
    still on disk; a diagram slide's poster is our own graphic, not a photograph. Not carousel_plan.json's "stills":
    those are the photos the deck MAY be drawn from (carousel_lazy.plan), the topic's pool, and counting them
    excluded nearly every photo of a topic from every other post. [] while no slide is drawn."""
    from .carousel_lazy import COPIES, SLIDES, STAGE
    from .multi_format import slide_photos, slide_record
    for base in (Path(run_dir), Path(run_dir) / STAGE):
        found: list[str] = []
        for copy in COPIES:
            for slide in sorted((base / copy).glob(SLIDES)):
                if slide_record(slide).get("archetype") == "diagram":
                    continue
                for photo in slide_photos(slide):
                    if photo.is_file() and str(photo) not in found:
                        found.append(str(photo))
        if found:
            return found
    return []


def run_plans(run: dict[str, Any], platforms: list[str], sheet: dict[str, Any] | None = None,
              kinds: Iterable[str] = ("reel", "carousel")) -> dict[str, PostPlan]:
    """The plans of a run's Reel and its carousel ({kind: PostPlan}) from its records: the facts each states
    (run_facts), its caption (from the script), its photographs (the cover's hero for the Reel, the carousel's card
    photos). Kind "story": a past Story post's rows (backfill), with its Reel's hero and no caption."""
    payload = run.get("script_payload") or {}
    topic_id = run.get("topic_id") or payload.get("topic_id") or ""
    if sheet is None and topic_id:
        try:
            from . import fact_sheet
            sheet = fact_sheet.used_sheet(topic_id)   # its on-subject facts (L2)
        except Exception:   # noqa: BLE001 - an unreadable sheet: the plans carry no facts, never a guess
            sheet = None
    facts = run_facts(payload, sheet, run.get("created_at"))
    run_dir = Path(run["master_video_path"]).parent if run.get("master_video_path") else None
    hero = hero_photo(run_dir) if run_dir else None
    plans: dict[str, PostPlan] = {}
    for kind in kinds:
        caption = {"reel": payload.get("caption") or "",
                   "carousel": payload.get("carousel_caption") or ""}.get(kind, "")
        photos = ([hero] if hero and kind in ("reel", "story") else []) + (
            carousel_photos(run_dir) if run_dir and kind == "carousel" else [])
        plans[kind] = PostPlan(topic_id=topic_id, kind=kind, platforms=list(platforms), run_id=run["run_id"],
                               facts=facts.get(kind, []), caption=caption, photos=photos)
    return plans


# ------------------------------------------------------------------ backfill
BACKFILL_KEY = "content_ledger_backfilled"
BACKFILL_RETRY_KEY = "content_ledger_backfill_retry"   # [[run_id, kind], ...] whose backfill raised
_CHANNEL_KIND = {"upload-post:story": "story", "upload-post:carousel": "carousel"}


def _receipt_kind(channel: str) -> str | None:
    if channel in _CHANNEL_KIND:
        return _CHANNEL_KIND[channel]
    if ":" in channel or channel in ("dry-run", "coordinator"):
        return None          # a companion record (captions, cover, thumbnail) or no post at all
    return "reel"            # upload-post, instagram-graph, facebook-reels, youtube-shorts, reel-retry, manual


def _receipt_platforms(channel: str, payload: dict[str, Any]) -> list[str]:
    found = payload.get("platforms")
    if isinstance(found, list) and found:
        return [str(p) for p in found]
    if "youtube" in channel:
        return ["youtube-short"]
    if "instagram" in channel:
        return ["instagram"]
    if "facebook" in channel:
        return ["facebook"]
    return ["facebook", "instagram"]


def backfill(db: Any, force: bool = False) -> int:
    """Once per database: the ledger rows of every post published before the ledger existed, from the publication
    receipts (status "published") and each run's records. Additive (INSERT, never a change to a receipt). A post whose
    run raised an error is recorded in BACKFILL_RETRY_KEY and tried again at the next start (review F4b) until it
    goes in; a run whose records are gone is not an error (nothing to record). Returns the rows written."""
    retry = set()
    if db.get_setting(BACKFILL_KEY) and not force:
        try:
            retry = {tuple(x) for x in json.loads(db.get_setting(BACKFILL_RETRY_KEY) or "[]")}
        except (TypeError, ValueError):
            retry = set()
        if not retry:
            return 0
    with db._conn() as conn:
        rows = conn.execute("SELECT run_id, channel, response_payload_json, created_at FROM publications "
                            "WHERE status = 'published' ORDER BY id").fetchall()
    per: dict[tuple[str, str], tuple[set[str], str]] = {}
    for r in rows:
        kind = _receipt_kind(r["channel"])
        if kind is None:
            continue
        try:
            payload = json.loads(r["response_payload_json"] or "{}")
        except ValueError:
            payload = {}
        key = (r["run_id"], kind)
        platforms, first = per.get(key, (set(), r["created_at"]))
        platforms.update(_receipt_platforms(r["channel"], payload if isinstance(payload, dict) else {}))
        per[key] = (platforms, min(first, r["created_at"]))
    written, failed = 0, []
    for (run_id, kind), (platforms, at) in per.items():
        if retry and (run_id, kind) not in retry:
            continue
        run = db.get_run(run_id)
        if not run:
            continue
        try:
            plan = run_plans(run, sorted(platforms), kinds=(kind,))[kind]
            written += record(db, plan, "published", at=at, source="backfill")
        except Exception:   # noqa: BLE001 - one run's records never stop the others, nor startup
            log.exception("Content ledger backfill skipped %s (%s); it is tried again at the next start.", run_id, kind)
            failed.append([run_id, kind])
    db.set_setting(BACKFILL_RETRY_KEY, json.dumps(failed))
    db.set_setting(BACKFILL_KEY, _now().isoformat())
    return written


# ------------------------------------------------------------------ the posting paths' calls
def run_plan(db: Any, run_id: str, kind: str, platforms: list[str], caption: str | None = None) -> PostPlan | None:
    """One post of a run, from its records (run_plans), its caption replaced by `caption` when the request carries
    its own text (the envelope's caption, as sent). None when the run is unknown."""
    run = db.get_run(run_id)
    if not run:
        return None
    if kind == "carousel":   # rc102: with the words of a correction in use, a later Facebook gallery's too
        from . import slide_fix
        run = {**run, "script_payload": slide_fix.source(db, run)[1]}
    plan = run_plans(run, platforms, kinds=(kind,))[kind]
    if caption is not None:
        plan.caption = caption
    return plan


def record_published(db: Any, run_id: str, kind: str, platforms: list[str], caption: str | None = None) -> int:
    """Records a run's post as published on `platforms`, after its upload succeeded. Never raises: a post that went
    out is never reported as failed because its record could not be written (the error is logged)."""
    try:
        plan = run_plan(db, run_id, kind, platforms, caption)
        return record(db, plan, "published") if plan and platforms else 0
    except Exception:   # noqa: BLE001
        log.exception("Content ledger: the %s of %s posted but could not be recorded.", kind, run_id)
        return 0


def record_booked(db: Any, plan: PostPlan, booking_id: int | None) -> int:
    """Records a booked post (it holds while its booking does). Never raises (logged), as record_published."""
    try:
        return record(db, plan, "booked", booking_id=booking_id)
    except Exception:   # noqa: BLE001
        log.exception("Content ledger: the booked %s of %s could not be recorded.", plan.kind, plan.run_id)
        return 0
