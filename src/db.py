"""
src/db.py
=========
SQLite persistence layer (WAL mode) and the single source of truth for topics, runs,
approvals and publications. Every write is one short transaction, so the daily daemon
and CLI review commands can safely run at the same time.

Topic statuses: queued -> in_production -> published | failed | rejected
Run statuses:   producing -> pending_approval -> approved -> published | simulated
                                              +-> rejected | regenerate | timeout
                (any stage) -> failed;  publish outcome unknown -> publish_unknown
"""

import json
import logging
import os
import re
import sqlite3
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import AbstractContextManager, ExitStack, contextmanager, nullcontext
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
import time
from typing import Any, ClassVar, Dict, List, Optional

from .config import DATA_DIR, TOPICS_DIR
from .operator_jobs import Refusal
from .token_mask import meta_tokens

DB_PATH = DATA_DIR / "pipeline.db"
# A topic stuck "in_production" longer than this is assumed to be from a crashed run.
STALE_PRODUCTION_HOURS = 6
REVIEW_WINDOW_MOST = 2 * 86400.0   # no review is open longer than this (Telegram deletes its messages for 48 h)
TIMEOUT_HOLD_DAYS = 7  # a review that closed undecided stands under Older reviews, and holds its topic, this long
# A run a provider outage stopped -> what was unavailable (notifications.note_outage, L-3); "" once that run starts
# again or ends otherwise (RC-LLMFAIL M2)
RUN_OUTAGE_PREFIX = "run-outage:"
# A topic whose run a provider outage stopped after its work was worth keeping -> that run (RC-LLMFAIL M3): the topic
# is not picked again (by the schedule, a Render or Try again on a fresh start) while that run is still failed with
# its outage, so the topic is never made twice; 🔁 Try again (Re-render) on its item is the way back.
OUTAGE_HOLD_PREFIX = "outage-hold:"
# Why production will not pick a queued topic now (PipelineDatabase.topic_holds): its review timed out, its review is
# undecided, a provider outage stopped its run, or an editorial hold or sensitive spacing (topic_policy.topic_problem)
HOLD_TIMEOUT, HOLD_REVIEW, HOLD_OUTAGE, HOLD_EDITORIAL = "timeout", "review", "outage", "editorial"
HOLD_POSTING = "posting"
HOLD_WORDS = {HOLD_POSTING: "Held for Posting. Check the booking or upload before making another version.",
              HOLD_TIMEOUT: "Held: its review closed undecided · it stands under Older reviews",
              HOLD_REVIEW: "Held: its review waits for your decision (Reviews)",
              HOLD_OUTAGE: "Waits for 🔁 Try again on its stopped run (Notifications)"}
# A review decision the worker is about to act on (its decision time), and the decisions a card's Undo may reopen
# while the worker has not claimed them (undo_review_decision; main.undone_before_acting)
REVIEW_CLAIM_PREFIX = "review-claim:"
UNDOABLE = ("approved", "rejected")
UNDONE_BY = "undone"   # decided_by of a review an Undo reopened: the worker's wait goes on (it never acts on it)
# QF-70: a review whose window passed undecided. It stays pending (never "timeout", never a failed topic) until a
# decision or a new delivery of its card; the setting holds when it went stale.
AGENT_SESSION = "agent_session"   # rc92: until when an agent works in the operator's chat (epoch seconds; "" none)
REVIEW_STALE_PREFIX = "review-stale:"
REVIEW_RESET_PREFIX = "awaiting-new-cut:"

log = logging.getLogger(__name__)


# A topic an earlier run set aside, never published: Queue lists it under "Set aside" (with RESTORABLE_STATUSES)
# and the empty-queue reason counts it (QF-194 round 2: a booked topic was counted as "set aside")
SET_ASIDE_STATUSES = ("rejected", "failed", "cancelled", "fact_starved")
RESTORABLE_STATUSES = SET_ASIDE_STATUSES + ("published", "archived")   # Queue's "Set aside"


class QueueEmpty(Refusal):
    """Every topic is published, rejected or in production; nothing new to make. Its message is always a sentence for
    the operator (why nothing is ready and what to do), so the job and command layer shows it (a Refusal: fix round
    1, A9); still a RuntimeError."""


def short_title(title: str) -> str:
    """A topic's title as a notice heading names it: no leading article, framing phrase, subtitle or bracket ("The
    Richat Structure: The Eye of the Sahara" -> "Richat Structure", "The Mystery of Roman Self-Healing Concrete" ->
    "Roman Self-Healing Concrete"), so it begins with the thing itself."""
    name = re.split(r":| \(", str(title or ""))[0].strip()
    name = re.sub(r"^(the|a|an) ", "", name, flags=re.IGNORECASE)
    return re.sub(r"^(mystery|secret|story|legend|riddle|enigma) of (the )?", "", name, flags=re.IGNORECASE) or name


def name_within(name: str, room: int, place: str = "") -> str:
    """A short title in `room` characters, still naming the thing: whole when it fits, else its place when the title
    holds it ("Singing Colossi of Memnon": "Colossi of Memnon"), else what stands after "of" ("Underground City of
    Derinkuyu": "Derinkuyu") or before it when a year does ("Piri Reis Map of 1513"), else without a first word of
    measure or colour ("4th-Century Lycurgus Cup", "Unsolved Voynich Manuscript"). Only when none fits is it cut, at a
    word."""
    name = " ".join(str(name or "").split())
    head, of, tail = name.partition(" of ")
    tail = re.sub(r"^(the|a|an) ", "", tail, flags=re.IGNORECASE)
    first, _, rest = name.partition(" ")
    options = [name, place if place and place.casefold() in name.casefold() else "",
               (head if re.fullmatch(r"[\d,]+( (BC|AD|BCE|CE))?", tail) else tail) if of else "",
               rest if first[:1].isdigit() or first.casefold() in ("ancient", "unsolved", "lost", "mysterious") else ""]
    from .topic_names import units
    fitting = next((o for o in options if o and units(o) <= room), None)
    if fitting:
        return fitting
    shortest = min((o for o in options if o), key=units, default="")
    kept = shortest
    while kept and units(kept) > max(1, room - 1):   # as Telegram counts it: a sign may be two units
        kept = kept[:-1]
    whole = kept.rsplit(" ", 1)[0] if " " in kept and shortest[len(kept):len(kept) + 1] != " " else kept
    return (whole if len(kept) - len(whole) < 6 else kept).rstrip(" ,;:&-") + "…"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def calculate_vps(topic: Dict[str, Any]) -> float:
    """Calculates Virality Potential Score (VPS 0-100) based on algorithmic engagement drivers:
    - Concrete high-stakes numbers / scale in hook (+15)
    - Contrarian cognitive gap or paradox words (+15)
    - High-retention tactile & monumental keywords (+10)
    - Rich verified factual depth (+10)
    """
    score = 50.0  # baseline
    hook = topic.get("hook", "").lower()
    title = topic.get("title", "").lower()

    # 1. Concrete numbers or scale in hook
    if re.search(r"\b\d+[\d,]*(?:\.\d+)?\b", hook):
        score += 15.0

    # 2. Contrarian tension or cognitive gap words
    tension_words = ["not", "never", "actually", "impossible", "mystery", "secret", "without", "before", "vanished", "baffled", "defies", "instead"]
    if any(w in hook for w in tension_words):
        score += 15.0

    # 3. High-retention tactile & monumental keywords
    retention_words = ["underground", "monolith", "carved", "concrete", "stone", "pyramid", "megalith", "tomb", "shaft", "vault", "chamber", "ocean"]
    if any(w in hook or w in title for w in retention_words):
        score += 10.0

    # 4. Rich verified key facts
    facts_count = len(topic.get("key_facts", []))
    if facts_count >= 5:
        score += 10.0
    elif facts_count >= 3:
        score += 5.0

    return min(100.0, score)


# The reviews waiting for a decision (D-03's one count), shared by the lists and count_reviews_waiting: a pending
# approval that is not stale (one parameter, REVIEW_STALE_PREFIX; a stale one is timed out) ...
_PENDING_REVIEWS = ("FROM approvals a LEFT JOIN runs r ON a.run_id = r.run_id WHERE a.decision = 'pending' "
                    "AND NOT EXISTS (SELECT 1 FROM settings s WHERE s.key = 'replacement-awaiting-panel:' || a.run_id) "
                    "AND NOT EXISTS (SELECT 1 FROM settings s WHERE s.key = 'awaiting-new-cut:' || a.run_id) "
                    "AND NOT EXISTS (SELECT 1 FROM settings s WHERE s.key = ? || a.run_id)")
# ... and one that closed undecided (Older reviews): a stale one (QF-70), or one recorded "timeout" before that, within
# TIMEOUT_HOLD_DAYS (parameters: _timed_out_params()).
_TIMED_OUT_REVIEWS = (
    "SELECT r.run_id, r.topic_id, s.value AS updated_at FROM runs r JOIN approvals a ON a.run_id = r.run_id "
    "JOIN settings s ON s.key = ? || r.run_id WHERE r.status = 'pending_approval' AND a.decision = 'pending' "
    "AND s.value >= ? UNION ALL "
    "SELECT run_id, topic_id, updated_at FROM runs WHERE status = 'timeout' AND updated_at >= ?")


def _timed_out_params() -> tuple[str, str, str]:
    since = (datetime.now(timezone.utc) - timedelta(days=TIMEOUT_HOLD_DAYS)).isoformat()
    return REVIEW_STALE_PREFIX, since, since


def add_column(conn: sqlite3.Connection, table: str, column: str, decl: str) -> None:
    """An additive column, once: another thread or process that adds it at the same moment is not an error."""
    if column in {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}:
        return
    try:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")
    except sqlite3.OperationalError as e:
        if "duplicate column" not in str(e).lower():
            raise


# The rows of llm_usage that CLAUDE_MONTHLY_BUDGET_USD is for: every other provider that costs money has its own cap
CLAUDE_CAP_ROWS = ("COALESCE(task, '') NOT LIKE 'openai-fallback:%' AND COALESCE(task, '') NOT LIKE 'paid-fallback:%' "
                   "AND model NOT LIKE 'gemini%'")


class PipelineDatabase:
    def __init__(self, db_path: Path = DB_PATH, topic_bank_file: Optional[Path] = None):
        self.db_path = db_path
        self.topic_bank_file = topic_bank_file or (TOPICS_DIR / "topic_bank.json")
        self._init_db()

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        try:
            with conn:  # commits on success, rolls back on exception
                yield conn
        finally:
            conn.close()

    def _init_db(self):
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as conn:
            try:
                conn.execute("ALTER TABLE topics ADD COLUMN priority INTEGER DEFAULT 0")
            except Exception:
                pass
            conn.executescript("""
            CREATE TABLE IF NOT EXISTS topics (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                sub_theme TEXT,
                hook TEXT,
                location_json TEXT,
                key_facts_json TEXT,
                hashtags_json TEXT,
                meta_categories_json TEXT,
                status TEXT DEFAULT 'queued',
                priority INTEGER DEFAULT 0,
                times_published INTEGER DEFAULT 0,
                last_run_id TEXT,
                updated_at TEXT
            );
            CREATE TABLE IF NOT EXISTS runs (
                run_id TEXT PRIMARY KEY,
                topic_id TEXT NOT NULL,
                status TEXT NOT NULL,
                script_payload_json TEXT,
                master_video_path TEXT,
                thumbnail_cover_path TEXT,
                thumbnail_grid_path TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (topic_id) REFERENCES topics(id)
            );
            CREATE TABLE IF NOT EXISTS approvals (
                run_id TEXT PRIMARY KEY,
                topic_id TEXT NOT NULL,
                telegram_message_id INTEGER,
                decision TEXT DEFAULT 'pending',
                decision_timestamp TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY (run_id) REFERENCES runs(run_id)
            );
            CREATE TABLE IF NOT EXISTS publications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                topic_id TEXT NOT NULL,
                run_id TEXT NOT NULL,
                channel TEXT NOT NULL,
                status TEXT NOT NULL,
                response_payload_json TEXT,
                created_at TEXT NOT NULL
            );
            """)
            # Additive migrations for databases created by earlier versions.
            self._add_column(conn, "runs", "error", "TEXT")
            self._add_column(conn, "topics", "added_json", "TEXT")  # who added the topic, how and when
            # QF-73: the topic's sources, sensitivity, region_group and hold (topic_policy.EDITORIAL_KEYS)
            self._add_column(conn, "topics", "editorial_json", "TEXT")
            self._add_column(conn, "runs", "parent_run_id", "TEXT")
            self._add_column(conn, "runs", "content_format", "TEXT DEFAULT 'reel'")
            self._add_column(conn, "approvals", "decided_by", "TEXT")
            self._add_column(conn, "approvals", "expires_at", "REAL")
            self._add_column(conn, "approvals", "revision", "INTEGER DEFAULT 0")
            conn.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT, updated_at TEXT)")
            conn.execute("""
            CREATE TABLE IF NOT EXISTS llm_usage (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                model TEXT NOT NULL,
                input_tokens INTEGER, output_tokens INTEGER, web_searches INTEGER,
                cost_usd REAL NOT NULL,
                created_at TEXT NOT NULL
            )""")
            self._add_column(conn, "llm_usage", "task", "TEXT")
            self._add_column(conn, "llm_usage", "run_id", "TEXT")
            self._add_column(conn, "llm_usage", "stage", "TEXT")
            conn.execute("""
            CREATE TABLE IF NOT EXISTS media_usage (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                provider TEXT NOT NULL,
                item TEXT,
                cost_usd REAL NOT NULL,
                created_at TEXT NOT NULL
            )""")
            self._add_column(conn, "media_usage", "run_id", "TEXT")
            self._add_column(conn, "media_usage", "stage", "TEXT")
            self._add_column(conn, "media_usage", "units", "INTEGER")
            # Whose bill a cost is on, "production/gemini-paid" (src/cost_ledger.py); older rows stay as they are
            self._add_column(conn, "llm_usage", "account", "TEXT")
            self._add_column(conn, "media_usage", "account", "TEXT")
            from .cost_ledger import mark_start
            mark_start(conn)
            # Reel, carousel and other posts waiting for their slot (due_at in UTC; NULL = next carousel slot).
            conn.execute("""
            CREATE TABLE IF NOT EXISTS scheduled_posts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                kind TEXT NOT NULL,
                due_at TEXT,
                status TEXT NOT NULL DEFAULT 'pending',
                files_json TEXT,
                detail_json TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )""")
            conn.execute("""
            CREATE TABLE IF NOT EXISTS alerts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                message_id INTEGER,
                text TEXT NOT NULL,
                kind TEXT DEFAULT 'persistent',
                expires_at TEXT,
                purged INTEGER DEFAULT 0,
                created_at TEXT NOT NULL
            )""")
            conn.execute("""
            CREATE TABLE IF NOT EXISTS queue_undo (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                description TEXT NOT NULL,
                transitions TEXT NOT NULL,
                created_at TEXT NOT NULL,
                used_at TEXT
            )""")
            conn.execute("""
            CREATE TABLE IF NOT EXISTS issues (
                id TEXT PRIMARY KEY,
                run_id TEXT,
                critique TEXT NOT NULL,
                user_id TEXT,
                evidence_path TEXT,
                status TEXT DEFAULT 'open',
                diagnosis TEXT,
                created_at TEXT NOT NULL
            )""")
            conn.execute("""
            CREATE TABLE IF NOT EXISTS audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                username TEXT,
                action TEXT NOT NULL,
                payload TEXT,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL
            )""")
            conn.execute("""
            CREATE TABLE IF NOT EXISTS telegram_media_cache (
                cache_key TEXT PRIMARY KEY,
                file_id TEXT NOT NULL,
                file_type TEXT DEFAULT 'photo',
                updated_at TEXT NOT NULL
            )""")
            conn.execute("""
            CREATE TABLE IF NOT EXISTS telegram_cards (
                card_id TEXT PRIMARY KEY,
                topic_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                revision INTEGER NOT NULL DEFAULT 1,
                card_kind TEXT NOT NULL,
                payload TEXT NOT NULL,
                expires_at TEXT,
                updated_at TEXT NOT NULL,
                created_at TEXT NOT NULL
            )""")
            # The library music each run's bed was made from (QF-84). A selection is not a use: published uses are
            # counted from these rows joined to the run's confirmed Reel receipts (music_published_uses).
            conn.execute("""
            CREATE TABLE IF NOT EXISTS music_selections (
                run_id TEXT NOT NULL,
                file TEXT NOT NULL,
                sha256 TEXT,
                mood TEXT,
                position INTEGER NOT NULL DEFAULT 0,
                recorded_at TEXT NOT NULL,
                PRIMARY KEY (run_id, file)
            )""")
            # REL-LEDGER: what each booked or published post said and showed (src/content_ledger.py). Additive.
            conn.execute("""
            CREATE TABLE IF NOT EXISTS content_ledger (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                post_key TEXT NOT NULL,
                run_id TEXT,
                topic_id TEXT NOT NULL,
                kind TEXT NOT NULL,
                platform TEXT NOT NULL,
                item TEXT NOT NULL,
                item_hash TEXT NOT NULL,
                detail TEXT,
                state TEXT NOT NULL,
                booking_id INTEGER,
                posted_at TEXT NOT NULL,
                recorded_at TEXT NOT NULL,
                source TEXT NOT NULL DEFAULT 'live',
                UNIQUE (post_key, platform, item, item_hash)
            )""")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_content_ledger_item ON content_ledger(item, item_hash)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_content_ledger_topic ON content_ledger(topic_id, item)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_telegram_cards_topic ON telegram_cards(topic_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_telegram_cards_expires ON telegram_cards(expires_at)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_llm_usage_run ON llm_usage(run_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_media_usage_run ON media_usage(run_id)")
        self._seed_topics_from_json()

    @staticmethod
    def _add_column(conn: sqlite3.Connection, table: str, column: str, decl: str):
        add_column(conn, table, column, decl)

    def _seed_topics_from_json(
        self, *, before_sync: Callable[[sqlite3.Connection], AbstractContextManager[dict[str, Any]]] | None = None,
    ):
        """
        Syncs the topic bank into the database: new topics are added, and edits to existing
        topics' content (title, hook, facts, hashtags...) are applied. Production state
        (status, publish count, last run) is never touched.
        """
        from . import host_state
        from .topic_store import read_bank
        if not host_state.exists(self.topic_bank_file):
            if before_sync:
                raise FileNotFoundError(self.topic_bank_file)
            return
        from .topic_policy import editorial
        with self._conn() as conn, ExitStack() as pending:
            # Reserve the writer before checking a file change and reading its bank. No decision can see a
            # transient record and no concurrent startup can reseed an older copy after this change commits.
            conn.execute("BEGIN IMMEDIATE")
            bank = pending.enter_context(before_sync(conn)) if before_sync else read_bank(self.topic_bank_file)
            topics = bank.get("topics", [])   # with this host's own topics (QF-111)
            now = _now()
            existing = {r["id"] for r in conn.execute("SELECT id FROM topics")}
            changed = 0
            for t in topics:
                cur = conn.execute("""
                INSERT INTO topics (
                    id, title, sub_theme, hook, location_json, key_facts_json,
                    hashtags_json, meta_categories_json, added_json, editorial_json, status, times_published,
                    updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', 0, ?)
                ON CONFLICT(id) DO UPDATE SET
                    title = excluded.title, sub_theme = excluded.sub_theme, hook = excluded.hook,
                    location_json = excluded.location_json, key_facts_json = excluded.key_facts_json,
                    hashtags_json = excluded.hashtags_json, meta_categories_json = excluded.meta_categories_json,
                    added_json = excluded.added_json, editorial_json = excluded.editorial_json
                WHERE topics.title IS NOT excluded.title OR topics.hook IS NOT excluded.hook
                   OR topics.added_json IS NOT excluded.added_json
                   OR topics.editorial_json IS NOT excluded.editorial_json
                   OR topics.sub_theme IS NOT excluded.sub_theme OR topics.location_json IS NOT excluded.location_json
                   OR topics.key_facts_json IS NOT excluded.key_facts_json OR topics.hashtags_json IS NOT excluded.hashtags_json
                   OR topics.meta_categories_json IS NOT excluded.meta_categories_json
                """, (
                    t["id"], t.get("title", ""), t.get("sub_theme", ""), t.get("hook", ""),
                    json.dumps(t.get("location", {})), json.dumps(t.get("key_facts", [])),
                    json.dumps(t.get("hashtags", [])), json.dumps(t.get("meta_categories", [])),
                    json.dumps(t["added"]) if t.get("added") else None,
                    json.dumps(editorial(t)),
                    now,
                ))
                changed += cur.rowcount
            # A failed read, statement or commit must restore the file before _conn releases the writer.
            conn.commit()
        added = len({t["id"] for t in topics} - existing)
        if changed:
            log.info("Topic bank sync: %d new, %d updated (%s).", added, changed - added, self.topic_bank_file.name)

    # ------------------------------------------------------------------ topics
    @staticmethod
    def _topic_from_row(row: sqlite3.Row) -> Dict[str, Any]:
        return {
            **json.loads(row["editorial_json"] or "{}"),   # every topics row has it (_init_db adds the column)
            "id": row["id"],
            "title": row["title"],
            "sub_theme": row["sub_theme"],
            "hook": row["hook"],
            "location": json.loads(row["location_json"] or "{}"),
            "key_facts": json.loads(row["key_facts_json"] or "[]"),
            "hashtags": json.loads(row["hashtags_json"] or "[]"),
            "meta_categories": json.loads(row["meta_categories_json"] or "[]"),
            "added": json.loads(row["added_json"] or "{}") if "added_json" in row.keys() else {},
            "status": row["status"],
            "priority": row["priority"] if "priority" in row.keys() else 0,
            "times_published": row["times_published"],
            "last_run_id": row["last_run_id"],
            "updated_at": row["updated_at"],
        }

    def _topic_holds(self, conn: sqlite3.Connection, rows: Sequence[Any], now: datetime | None = None,
                     reasons: dict[str, str] | None = None) -> dict[str, str]:
        """{topic id: hold kind} for the candidate `rows` (full topics rows) production will not pick now (ranked_topics
        leaves them out; topic_holds says why to the screens). One reading for both, so Queue never labels a held topic
        "Ready to render" beside "No topic has its photos ready" (r5, 2026-12-19). `now`: the moment a sensitive
        topic's spacing is judged from (topic_policy.selection_problem); `reasons`, given a dict, gets each editorial
        hold's reason by topic id."""
        ids = {r["id"] for r in rows}
        holds: dict[str, str] = {}
        # A render whose review timed out waits for Resend or Reject; its topic is not made again meanwhile
        # (a later run produced it a second time while the first render still waited: 2026-10-23 audit).
        for r in conn.execute("SELECT topic_id FROM runs WHERE status = 'timeout' AND updated_at >= ?",
                              ((datetime.now(UTC) - timedelta(days=TIMEOUT_HOLD_DAYS)).isoformat(),)):
            holds[r[0]] = HOLD_TIMEOUT
        # QF-70: a render whose review is still undecided, open or stale, holds its topic for as long as it
        # waits (a stale review is never failed, and its topic is queued again): a 12-hour review left its topic
        # "in_production" past STALE_PRODUCTION_HOURS, when it could be picked and made a second time.
        # One that closed undecided holds it while it stands under Older reviews (rc93).
        for r in conn.execute("SELECT r.topic_id, s.value FROM runs r JOIN approvals a ON a.run_id = r.run_id "
                              "LEFT JOIN settings s ON s.key = ? || r.run_id "
                              "WHERE r.status = 'pending_approval' AND a.decision = 'pending' "
                              "AND (s.value IS NULL OR s.value >= ?)", _timed_out_params()[:2]):
            if r[0] in ids:
                holds.setdefault(r[0], HOLD_TIMEOUT if r[1] else HOLD_REVIEW)
        # A booking held for a replacement survives the Older reviews expiry.
        from . import booked_version, version_review
        for r in conn.execute("SELECT r.topic_id FROM settings s JOIN runs r ON s.key=? || r.run_id "
                              "WHERE s.value<>''", (booked_version.HOLD,)):
            if r[0] in ids:
                holds[r[0]] = HOLD_REVIEW
        # A decision on a fresh or restored panel can precede the worker settling the
        # queued run. Keep it reserved through settlement and any new version request.
        for r in conn.execute(
                "SELECT r.topic_id FROM runs r LEFT JOIN settings x ON x.key=? || r.run_id "
                "JOIN approvals a ON a.run_id=r.run_id AND a.topic_id=r.topic_id "
                "WHERE (r.status IN ('pending_approval','approved') AND a.decision IN "
                "('approved','rejected','regenerate') AND (x.value LIKE 'restored:%' OR "
                "r.rowid=(SELECT MAX(rowid) FROM runs WHERE topic_id=r.topic_id))) OR "
                "(r.status='regenerate' AND a.decision='regenerate' AND x.value='starting')",
                (version_review.PREFIX,)):
            if r[0] in ids:
                holds.setdefault(r[0], HOLD_REVIEW)
        # A dead worker's topic is selectable again after six hours. A live booking or a receipt
        # on that attempt must outlast the stale-worker timer, including after a restart.
        for r in conn.execute(
                "SELECT t.id, r.run_id FROM topics t JOIN runs r ON r.topic_id=t.id "
                "WHERE t.status IN ('queued','in_production') "
                "AND (r.run_id=t.last_run_id OR r.rowid=(SELECT MAX(rowid) FROM runs WHERE topic_id=t.id)) "
                "AND (t.status='in_production' OR r.status IN "
                "('timed_out','failed','waiting_research','cancelled','regenerate',"
                "'publishing','publish_unknown','scheduled','rejected'))"):
            if r[0] in ids and version_review.queue_posting(conn, r[1]):
                holds[r[0]] = HOLD_POSTING
        # RC-LLMFAIL M3: a topic whose run a provider outage stopped late waits for Try again (Re-render) on it
        for r in conn.execute(
                "SELECT substr(h.key, ?) FROM settings h JOIN runs r ON r.run_id = h.value "
                "JOIN settings o ON o.key = ? || r.run_id "
                "WHERE h.key LIKE ? AND r.status = 'failed' AND COALESCE(o.value, '') != ''",
                (len(OUTAGE_HOLD_PREFIX) + 1, RUN_OUTAGE_PREFIX, OUTAGE_HOLD_PREFIX + "%")):
            if r[0] in ids:
                holds.setdefault(r[0], HOLD_OUTAGE)
        # QF-73: a topic on an editorial hold, or a sensitive one whose audience day is not clear, waits; the day
        # is the one a run picked now would post on, its first booking slot (topic_policy.selection_problem, r4 fixes C)
        from .topic_policy import selection_problem
        for r in rows:
            if r["id"] in holds:
                continue
            why = selection_problem(conn, self._topic_from_row(r), now)
            if why:
                holds[r["id"]] = HOLD_EDITORIAL
                if reasons is not None:
                    reasons[r["id"]] = why
        return holds

    def topic_holds(self, lasting: bool = False) -> dict[str, str]:
        """{topic id: why production will not pick it now} for the queued (or stale in-production) topics that
        ranked_topics leaves out, in words a screen shows after "⏸ " (Queue, the Dashboard, Pictures). Empty when none
        is held. `lasting`: without those that only keep their distance to another sensitive topic: one booked Reel
        holds every other sensitive topic for its day, and the stock has them all the same (cadence.ready_topics)."""
        stale_before = (datetime.now(UTC) - timedelta(hours=STALE_PRODUCTION_HOURS)).isoformat()
        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM topics WHERE status = 'queued' "
                                "OR (status = 'in_production' AND updated_at < ?)", (stale_before,)).fetchall()
            reasons: dict[str, str] = {}
            holds = self._topic_holds(conn, rows, reasons=reasons)
            spaced = {r["id"] for r in rows if holds.get(r["id"]) == HOLD_EDITORIAL
                      and not self._topic_from_row(r).get("hold")}
            words = {}
            for topic_id, kind in holds.items():
                if topic_id not in {r["id"] for r in rows}:
                    continue
                if lasting and topic_id in spaced:
                    continue
                if kind == HOLD_EDITORIAL:
                    problem = reasons.get(topic_id) or "On hold"
                    words[topic_id] = problem if problem.startswith("On hold") else (
                        "Held: " + problem[:1].lower() + problem[1:])
                else:
                    words[topic_id] = HOLD_WORDS[kind]
        return words

    def ranked_topics(self, now: datetime | None = None,
                      held_out: list[Any] | None = None) -> List[Dict[str, Any]]:
        """
        Topics in the order production would pick them using a 4-pillar round-robin scheduler:
        1. Identifies eligible candidate topics (queued, and stale in-production; a failed one waits for you).
        2. Scores each candidate's Virality Potential Score (VPS).
        3. Identifies the primary sub_theme of the most recently produced/published topic.
        4. Interleaves diverse themes: prioritizes candidates from a DIFFERENT sub_theme
           to avoid viewer fatigue from consecutive similar topics.
        5. Within eligible candidates, ranks by:
           - An operator's Bump (priority), then a planned day or a verified anniversary close ahead
             (src/anniversaries.py); a topic still kept for its planned day comes last
           - Status ('queued' over stale 'in_production')
           - Another region than the Reels before and after the slot it would take (topic_policy.regions_beside; rc92:
             thirteen topics of one country joined at once)
           - Virality Potential Score (highest VPS first)
           - Times published (least published first)
           - Insertion order (rowid ASC)
        `now` (default the clock): the moment the spacing of a sensitive topic is judged from (selection_problem).
        `held_out`: given a list, each queued topic an editorial hold or the sensitive spacing keeps out is added to it
        as (topic, reason), as asset_pipeline.first_ready's `skipped` is.
        """
        stale_before = (datetime.now(timezone.utc) - timedelta(hours=STALE_PRODUCTION_HOURS)).isoformat()
        with self._conn() as conn:
            # A failed topic waits for you (Back to the queue, /requeue): it was picked again on its own while the
            # queue listed it under "Set aside", and the failure card said it was set aside (2026-10-25).
            rows = conn.execute("""
            SELECT * FROM topics
            WHERE status = 'queued'
               OR (status = 'in_production' AND updated_at < ?)
            ORDER BY CASE status WHEN 'queued' THEN 0 ELSE 1 END, times_published ASC, rowid ASC
            """, (stale_before,)).fetchall()

            last_topic = conn.execute("""
            SELECT sub_theme FROM topics
            WHERE status = 'published' OR times_published > 0
            ORDER BY updated_at DESC
            LIMIT 1
            """).fetchone()
            from .topic_policy import regions_beside
            beside = regions_beside(conn, now)
            # Dry runs that reached a simulated publish. Nothing went out, so the topic returns to the queue
            # unpublished, and it came first again: validation remade the same topic run after run
            # (dev, 2026-10-23). A rehearsed topic now waits behind those not yet made.
            rehearsed = dict(conn.execute(
                "SELECT topic_id, COUNT(*) FROM runs WHERE status = 'simulated' GROUP BY topic_id").fetchall())
            reasons: dict[str, str] = {}
            holds = self._topic_holds(conn, rows, now, reasons)
            if held_out is not None:   # r4 fixes C: the caller names these when nothing else could be made
                held_out.extend((self._topic_from_row(r), reasons[r["id"]]) for r in rows if r["id"] in reasons)
            # QF-194: topics a failed or cancelled run set aside wait for you; "no unpublished topics left" was said
            # with three of them and zero publications
            marks = ",".join("?" * len(SET_ASIDE_STATUSES))   # exactly what Queue's "Set aside" lists
            set_aside = conn.execute(f"SELECT COUNT(*) FROM topics WHERE status IN ({marks}) "
                                     "AND COALESCE(times_published, 0) = 0", SET_ASIDE_STATUSES).fetchone()[0]
        rows = [r for r in rows if r["id"] not in holds]
        kinds = set(holds.values())

        if not rows:
            if kinds & {HOLD_EDITORIAL}:
                raise QueueEmpty("Every topic left is on an editorial hold or waits for a clear day between sensitive "
                                 "topics (reconcile any unconfirmed publication).")
            if HOLD_POSTING in kinds:
                raise QueueEmpty("No topic can start. Check Posting for an existing booking or upload.")
            if kinds == {HOLD_OUTAGE}:
                raise QueueEmpty("Every topic left waits for 🔁 Try again on a run a provider outage stopped "
                                 "(its item in Notifications).")
            if kinds:  # not empty: what is left waits for a decision on a timed-out (stale) review
                raise QueueEmpty("Every topic left has a video under Older reviews (Reviews): open it again, or wait "
                                 "until its week is over.")
            if set_aside:
                raise QueueEmpty(f"Nothing is queued; {set_aside} set aside by an earlier run (failed, cancelled, "
                                 "rejected or short of sources) can be restored from Queue.")
            raise QueueEmpty("Nothing is queued. Tap Ideas to add topics.")

        candidates: list[dict[str, Any]] = [self._topic_from_row(r) for r in rows]
        # The anniversary calendar: a topic whose own verified anniversary is 7-14 days ahead comes first (sooner
        # first), so its Reel is reviewed and booked for the day; only an operator's Bump goes before it.
        from . import variety
        from .anniversaries import selection_rank, today as audience_day
        day = audience_day()
        anniversary = {t["id"]: selection_rank(t, day) for t in candidates}
        last_theme = (last_topic["sub_theme"] or "").lower().strip() if last_topic else ""

        # Score and rank candidates
        try:   # rc98: a topic whose run has just stopped goes last until its next try
            from . import autopilot, recovery
            rest = recovery.resting(self, now) if autopilot.active(self) else recovery.just_crashed(self, now) - {
                t["id"] for t in candidates if (t.get("priority") or 0) > 0}
        except Exception as e:  # noqa: BLE001 - the queue is ranked as before
            log.warning("The topics that wait for another try could not be read: %s", e)
            rest = set()
        try:   # rc98: unlike the finished videos that wait or are booked
            from . import stock
            regions, themes, enough = stock.worst(self)
        except Exception as e:  # noqa: BLE001 - as above
            log.warning("The finished videos ahead could not be read: %s", e)
            regions, themes, enough = set(), set(), False

        def candidate_sort_key(t: Dict[str, Any]) -> tuple:
            # Theme diversity: 0 if different theme from last run, 1 if same theme
            cur_theme = (t.get("sub_theme") or "").lower().strip()
            theme_clash = 1 if (last_theme and cur_theme == last_theme and len(candidates) > 1) else 0
            region_clash = int(str(t.get("region_group") or "").casefold() in beside)
            status_prio = 0 if t.get("status") == "queued" else 1
            vps = calculate_vps(t)
            times_pub = t.get("times_published", 0)
            priority = t.get("priority", 0)
            # An operator's Bump (priority) still comes first; then a flagged anniversary; then topics not yet
            # rehearsed in a dry run.
            alike = (str(t.get("region_group") or "").casefold() in regions) + (cur_theme in themes)
            return (t["id"] in rest, -priority, bool(enough and t.get("sensitivity")), anniversary[t["id"]], alike,
                    rehearsed.get(t["id"], 0), theme_clash,
                    region_clash, status_prio, -vps, times_pub)

        try:   # rc104: what the episodes before were about, for the queue's mix (src/variety.py)
            with self._conn() as conn:
                before = variety.made_before(conn)
        except Exception as e:  # noqa: BLE001 - as above
            log.warning("What was made last could not be read: %s", e)
            before = ()
        for t in candidates:
            t[variety.BEFORE] = before
            if t["id"] in rest:   # rc103: the queue's order put one you had moved to the front first again
                t["resting"] = True
        return sorted(candidates, key=candidate_sort_key)

    # r4 fixes C: a topic whose photo pool can still reach a post (main.warn_shipped_changes): queued or in production,
    # or with a run still being made, reviewed or waiting for its slot
    IN_PLAY_TOPIC = ("queued", "in_production", "approved")
    IN_PLAY_RUN = ("producing", "pending_approval", "approved", "scheduled", "timeout")

    def topic_in_play(self, topic_id: str) -> bool:
        with self._conn() as conn:
            marks, run_marks = ",".join("?" * len(self.IN_PLAY_TOPIC)), ",".join("?" * len(self.IN_PLAY_RUN))
            return conn.execute(
                f"SELECT 1 FROM topics WHERE id = ? AND status IN ({marks}) UNION ALL "
                f"SELECT 1 FROM runs WHERE topic_id = ? AND status IN ({run_marks}) LIMIT 1",
                (topic_id, *self.IN_PLAY_TOPIC, topic_id, *self.IN_PLAY_RUN)).fetchone() is not None

    def topic_untouched(self, topic_id: str, *, conn: sqlite3.Connection | None = None) -> str:
        """Why a file may not change this topic's record now (src/topic_updates.py), in plain words; "" when it may:
        nothing of it was posted, is approved or booked, or is being made now. An open review and a failed run do not
        stop it: the review can then not be approved (topic_updates.other_record), and the run, tried again, writes its
        script anew (its script record holds the topic)."""
        going = {"producing": "a video of it is being made", "approved": "a video of it is approved",
                 "scheduled": "a video of it is booked"}
        with (self._conn() if conn is None else nullcontext(conn)) as conn:
            row = conn.execute("SELECT status, times_published, last_run_id FROM topics WHERE id = ?",
                               (topic_id,)).fetchone()
            runs = dict(conn.execute("SELECT run_id, status FROM runs WHERE topic_id = ?", (topic_id,)))
            # The decision is effective before the waiting worker updates the run.
            approved = conn.execute("SELECT 1 FROM approvals WHERE topic_id = ? AND decision = 'approved' LIMIT 1",
                                    (topic_id,)).fetchone()
            posted = conn.execute("SELECT 1 FROM publications WHERE topic_id = ? "
                                  "AND status IN ('published', 'unknown') LIMIT 1", (topic_id,)).fetchone()
            protected = (*self._OPEN_KEPT, self.POSTING_BOOKING, "published", "unknown")
            marks = ",".join("?" * len(protected))
            booked = conn.execute("SELECT 1 FROM scheduled_posts s JOIN runs r ON r.run_id = s.run_id "
                                  f"WHERE r.topic_id = ? AND s.status IN ({marks}) LIMIT 1",
                                  (topic_id, *protected)).fetchone()
            unanswered = self.unanswered_upload(topic_id, conn=conn)
        if row is None:
            return "it is not in the queue"
        statuses = {row["status"], *runs.values()}
        if posted or row["times_published"] or "published" in statuses:
            return "it was posted already"
        if row["status"] in self.UPLOAD_HELD_STATUSES or unanswered:
            return "it is not known whether a post of it went out"
        if booked:
            return "a post of it is booked"
        if approved:
            return going["approved"]
        if row["status"] == "in_production" and row["last_run_id"] not in runs:
            return going["producing"]
        return next((said for status, said in going.items() if status in statuses), "")

    def reviews_of(self, topic_id: str) -> list[str]:
        """The runs of a topic whose review can still be decided or opened again."""
        with self._conn() as conn:
            return [r["run_id"] for r in conn.execute(
                "SELECT run_id FROM runs WHERE topic_id = ? AND status IN ('pending_approval', 'timeout')",
                (topic_id,))]

    def get_next_topic(self) -> Dict[str, Any]:
        return self.ranked_topics()[0]

    def get_topic_by_id(self, topic_id: str) -> Optional[Dict[str, Any]]:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM topics WHERE id = ?", (topic_id,)).fetchone()
        return self._topic_from_row(row) if row else None

    def list_all_topics(self) -> List[Dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM topics ORDER BY rowid ASC").fetchall()
        return [self._topic_from_row(r) for r in rows]

    def record_topic_status(self, topic_id: str, status: str, run_id: Optional[str] = None):
        with self._conn() as conn:
            if run_id:
                from . import booked_version
                conn.execute("BEGIN IMMEDIATE")
                if booked_version.discarded(conn, run_id):
                    return
            cur = conn.execute("""
            UPDATE topics
            SET status = ?,
                last_run_id = COALESCE(?, last_run_id),
                times_published = CASE WHEN ? = 'published' THEN times_published + 1 ELSE times_published END,
                updated_at = ?
            WHERE id = ?
            """, (status, run_id, status, _now(), topic_id))
            if cur.rowcount == 0:
                raise KeyError(f"Unknown topic '{topic_id}'")
        self._end_version_waits(topic_id)

    def _end_version_waits(self, topic_id: str) -> None:
        """A changed topic is no longer the one a waiting new version was asked for (rc89)."""
        from .notifications import end_version_waits
        end_version_waits(self, topic_id)
    def outage_hold(self, topic_id: str) -> str | None:
        """The run a provider outage stopped late that holds this topic (RC-LLMFAIL M3: its work is kept, so the topic
        is made again only by 🔁 Try again on that run), or None: the hold ends once that run is resumed or ends
        otherwise (its outage record cleared), or the topic is dropped."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT r.run_id FROM settings h JOIN runs r ON r.run_id = h.value "
                "JOIN settings o ON o.key = ? || r.run_id "
                "WHERE h.key = ? AND r.status = 'failed' AND COALESCE(o.value, '') != ''",
                (RUN_OUTAGE_PREFIX, OUTAGE_HOLD_PREFIX + topic_id)).fetchone()
        return row["run_id"] if row else None

    def newer_run(self, run_id: str) -> str | None:
        """The newest run of the same topic started after `run_id`, or None (RC-LLMFAIL M3: an older run of a topic
        made again since is never resumed, so the topic is never made twice). A run that waited for Wikimedia made
        nothing, so it does not count (rc89)."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT n.run_id FROM runs o JOIN runs n ON n.topic_id = o.topic_id AND n.rowid > o.rowid "
                "AND n.status <> 'waiting_research' WHERE o.run_id = ? ORDER BY n.rowid DESC LIMIT 1",
                (run_id,)).fetchone()
        return row["run_id"] if row else None

    def made_again(self, run_id: str, posting: bool = False, video: bool = False) -> str | None:
        """Another run of the same topic that this one must not go out beside, or None: one made after it that is being
        made, waits, is booked or went out (one that ended with nothing does not count), one that is booked now, or one
        that went out since this one was made. A remake of an episode posted before it was made is no such case.
        One that closed undecided and can no longer be opened (TIMEOUT_HOLD_DAYS) does not count either.
        `posting`: a booking at its slot, which only one booked later or posted since may stop: a newer version that
        still waits for you is refused by its own approval, never the other way round.
        `video`: only one that is made; while the later one is being made it may still end without a video, also once
        its file is written (main.run_cycle saves it minutes before the run is over)."""
        out = "'scheduled', 'publishing', 'published', 'publish_unknown'"
        alive = out if posting else out + ", 'producing', 'pending_approval', 'approved', 'simulated'"
        older = "'publishing', 'publish_unknown'" + ("" if posting else ", 'scheduled'")
        gone = ("(n.status = 'pending_approval' AND EXISTS (SELECT 1 FROM settings s WHERE "
                "(s.key = ? || n.run_id AND s.value < ?) OR s.key = 'replacement-awaiting-panel:' || n.run_id))")
        film = "AND n.status <> 'producing' " if video else ""
        from . import version_review
        with self._conn() as conn:
            conn.execute("BEGIN")
            row = conn.execute(
                "SELECT n.run_id FROM runs o JOIN runs n ON n.topic_id = o.topic_id AND n.run_id <> o.run_id "
                f"WHERE o.run_id = ? {film}AND ((n.rowid > o.rowid AND n.status IN ({alive}) AND NOT {gone}) "
                f"OR n.status IN ({older}) OR "
                "(SELECT MIN(p.created_at) FROM publications p WHERE p.run_id = n.run_id "
                "AND COALESCE(p.channel,'') NOT IN ('upload-post:fb_text','upload-post:fb_photo') "
                "AND p.status IN ('published', 'unknown')) > o.created_at) ORDER BY n.rowid DESC LIMIT 1",
                (run_id, *_timed_out_params()[:2])).fetchone()
            if row:
                return row["run_id"]
            return version_review.other_commitment(conn, run_id, at_slot=posting)

    def bump_topic(self, topic_id: str) -> bool:
        """Promotes a topic to highest priority in the queue."""
        with self._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT COALESCE(MAX(priority), 0) FROM topics").fetchone()
            max_p = row[0] if row else 0
            t_row = conn.execute("SELECT status FROM topics WHERE id = ?", (topic_id,)).fetchone()
            conn.execute("UPDATE settings SET value = '' WHERE key = ?", ("retry:" + topic_id,))   # yours is first
            if t_row and t_row[0] in ("archived", "rejected", "failed"):
                # never a topic whose not-posted run waits for Retry Reel or Back to queue (QF-166 ruling)
                cur = conn.execute("UPDATE topics SET priority = ?, status = 'queued', updated_at = ? "
                                   f"WHERE id = ? AND status IN ('archived', 'rejected', 'failed') "
                                   f"AND NOT {self._choice_holds()}",
                                   (max_p + 1, _now(), topic_id))
                if cur.rowcount:
                    from . import version_review
                    version_review.requested_again(conn, topic_id, _now())
            else:
                cur = conn.execute("UPDATE topics SET priority = ?, updated_at = ? WHERE id = ? AND status = 'queued'",
                                   (max_p + 1, _now(), topic_id))
        self._end_version_waits(topic_id)
        return cur.rowcount > 0

    def drop_topic(self, topic_id: str) -> bool:
        """Removes a queued topic from the active queue by marking it 'archived' (undoable: archive_topics)."""
        dropped = bool(self.archive_topics([topic_id], f"Drop of {topic_id}"))
        self._end_version_waits(topic_id)
        return dropped

    def archive_topics(self, topic_ids: list[str], description: str) -> list[str]:
        """Archives each queued topic (drop_topic) and records the exact transition for /queue undo, in one
        transaction (QF-193): the undo survives a restart. Returns the topics archived, in the order given."""
        now, done, transitions = _now(), [], []
        with self._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            for topic_id in topic_ids:
                row = conn.execute("SELECT priority, times_published FROM topics WHERE id = ? AND status = 'queued'",
                                   (topic_id,)).fetchone()
                if row is None or not conn.execute(
                        "UPDATE topics SET status = 'archived', priority = 0, updated_at = ? "
                        "WHERE id = ? AND status = 'queued'",
                        (now, topic_id)).rowcount:
                    continue
                done.append(topic_id)
                transitions.append({"id": topic_id, "priority": row["priority"] or 0,
                                    "times_published": row["times_published"] or 0, "at": now})
            if transitions:
                conn.execute("INSERT INTO queue_undo (description, transitions, created_at) VALUES (?, ?, ?)",
                             (description, json.dumps(transitions), now))
                # a dropped topic's outage hold ends (RC-LLMFAIL M3): restored later, it is made afresh
                conn.executemany("DELETE FROM settings WHERE key = ?",
                                 [(OUTAGE_HOLD_PREFIX + t["id"],) for t in transitions])
        return done

    def undo_queue_archive(self) -> dict[str, Any] | None:
        """Undoes the newest archive not yet undone, once (QF-193): each topic goes back to the queue with its
        priority only if it is still in the state that archive left it (same status, change time and publish count).
        A topic requeued, published or changed since keeps its state. Returns {"description", "restored",
        "changed"} or None when there is nothing to undo."""
        now = _now()
        with self._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")   # one Undo at a time, across processes: each archive is undone once
            row = conn.execute("SELECT * FROM queue_undo WHERE used_at IS NULL ORDER BY id DESC LIMIT 1").fetchone()
            if row is None or not conn.execute("UPDATE queue_undo SET used_at = ? WHERE id = ? AND used_at IS NULL",
                                               (now, row["id"])).rowcount:
                return None
            restored, changed = [], []
            for t in json.loads(row["transitions"]):
                back = conn.execute(
                    "UPDATE topics SET status = 'queued', priority = ?, updated_at = ? "
                    "WHERE id = ? AND status = 'archived' AND updated_at = ? AND times_published = ?",
                    (t["priority"], now, t["id"], t["at"], t["times_published"])).rowcount
                (restored if back else changed).append(t["id"])
        return {"description": row["description"], "restored": restored, "changed": changed}

    def clear_bump(self, topic_id: str) -> None:
        """A queued topic's Bump is spent: back to the normal priority (0, as every topic is added and requeued)."""
        with self._conn() as conn:
            conn.execute("UPDATE topics SET priority = 0 WHERE id = ? AND status = 'queued'", (topic_id,))

    def requeue_topic(self, topic_id: str, stale: bool = False) -> bool:
        """Returns a topic to the queue (an explicit operator decision; published topics included) without
        touching its publish count. Refused while the topic is being made or already queued; `stale` lets a
        topic still marked in production come back when the caller found its last run over (control.stale_topics)."""
        blocked = "('queued')" if stale else "('queued', 'in_production')"
        held = ",".join("?" * len(self.UPLOAD_HELD_STATUSES))
        with self._conn() as conn:
            # QF-187: never while an upload of it is under way or of unknown outcome: It posted / It didn't post
            # settles that (settle_upload_answer), and Back to the queue made a possibly live topic eligible again
            cur = conn.execute(f"""UPDATE topics SET priority = 0, status = 'queued', updated_at = ?
                WHERE id = ? AND status NOT IN {blocked} AND status NOT IN ({held})
                AND NOT EXISTS (SELECT 1 FROM runs WHERE runs.topic_id = topics.id AND runs.status IN ({held}))
                AND NOT {self._choice_holds()}""",
                               (_now(), topic_id, *self.UPLOAD_HELD_STATUSES, *self.UPLOAD_HELD_STATUSES))
            if cur.rowcount and not stale:
                from . import version_review
                version_review.requested_again(conn, topic_id, _now())
        self._end_version_waits(topic_id)
        return cur.rowcount == 1

    UPLOAD_HELD_STATUSES = ("publishing", "publish_unknown")   # a topic whose upload is under way or unanswered

    def unanswered_upload(self, topic_id: str, *, conn: sqlite3.Connection | None = None) -> str | None:
        """The run of this topic whose upload is under way, of unknown outcome, or waiting for Retry Reel / Back to
        queue after "It didn't post" (it holds the topic), or None."""
        held = ",".join("?" * len(self.UPLOAD_HELD_STATUSES))
        marks = ",".join("?" * len(self.CHOICE_HOLDS))
        with (self._conn() if conn is None else nullcontext(conn)) as conn:
            row = conn.execute(f"SELECT run_id FROM runs WHERE topic_id = ? AND (status IN ({held}) OR run_id IN "
                               f"(SELECT substr(key, {len(self.NOT_POSTED_PREFIX) + 1}) FROM settings WHERE key LIKE "
                               f"'not_posted:%' AND value IN ({marks}))) ORDER BY rowid DESC LIMIT 1",
                               (topic_id, *self.UPLOAD_HELD_STATUSES, *self.CHOICE_HOLDS)).fetchone()
        return row["run_id"] if row else None

    def repair_simulated_publications(self) -> List[str]:
        """
        Earlier versions counted dry-run/simulated publishes as real ones. Requeues every
        topic marked published that has no live publication on record.
        """
        with self._conn() as conn:
            rows = conn.execute("""
            SELECT t.id FROM topics t
            WHERE t.status = 'published' AND NOT EXISTS (
                SELECT 1 FROM publications p WHERE p.topic_id = t.id AND p.status = 'published'
            )
            """).fetchall()
            ids = [r["id"] for r in rows]
            for tid in ids:
                conn.execute(
                    "UPDATE topics SET status = 'queued', times_published = 0, updated_at = ? WHERE id = ?",
                    (_now(), tid),
                )
        if ids:
            self._mirror_history_to_json()
        return ids

    # -------------------------------------------------------------------- runs
    def create_run(
        self,
        run_id: str,
        topic_id: str,
        parent_run_id: Optional[str] = None,
        content_format: str = "reel",
        *,
        settings: dict[str, str] | None = None,
        check_queue: bool = False,
        rejected_revision: int | None = None,
        rejected_after: str = "",
    ):
        """The run and the context required to resume it become visible together."""
        now = _now()
        with self._conn() as conn:
            if check_queue:
                # Selection can precede slow picture checks. The last read and the insert must agree.
                conn.execute("BEGIN IMMEDIATE")
                stale = (datetime.now(UTC) - timedelta(hours=STALE_PRODUCTION_HOURS)).isoformat()
                picked = conn.execute("SELECT * FROM topics WHERE id=? AND (status='queued' OR "
                                      "(status='in_production' AND updated_at < ?))", (topic_id, stale)).fetchone()
                if picked is None or topic_id in self._topic_holds(conn, [picked]):
                    raise ValueError("That topic is no longer ready. Check Queue, Reviews and Posting.")
            conn.execute(
                "INSERT INTO runs (run_id, topic_id, status, parent_run_id, content_format, created_at, updated_at) VALUES (?, ?, 'producing', ?, ?, ?, ?)",
                (run_id, topic_id, parent_run_id, content_format, now, now),
            )
            if settings:
                conn.executemany("INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
                                 [(key, meta_tokens(value), now) for key, value in settings.items()])
                from . import booked_version, version_review
                if source := settings.get(version_review.VERSION + run_id):
                    if booked_version.started(conn, source, run_id, now):
                        if rejected_revision is not None or rejected_after:
                            raise ValueError(booked_version.CHANGED)
                        conn.execute("INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
                                     (version_review.UNDELIVERED + run_id, source, now))
                    else:
                        version_review.started(conn, source, run_id, now, rejected_revision=rejected_revision,
                                               rejected_after=rejected_after)

    def earlier_version(self, run_id: str, source: str) -> bool:
        """A saved version link must point backwards within the same topic, as for newer_run."""
        with self._conn() as conn:
            return conn.execute(
                "SELECT 1 FROM runs r JOIN runs s ON r.topic_id = s.topic_id AND s.rowid < r.rowid "
                "WHERE r.run_id = ? AND s.run_id = ?", (run_id, source)).fetchone() is not None

    def update_run(self, run_id: str, status: str, error: Optional[str] = None, **fields: Any):
        allowed = {
            "script_payload", "master_video_path", "thumbnail_cover_path", "thumbnail_grid_path",
            "parent_run_id", "content_format",
        }
        unknown = set(fields) - allowed
        if unknown:
            raise ValueError(f"Unknown run fields: {unknown}")
        sets = ["status = ?", "updated_at = ?", "error = ?"]
        values: List[Any] = [status, _now(), error]
        for k, v in fields.items():
            col = "script_payload_json" if k == "script_payload" else k
            sets.append(f"{col} = ?")
            values.append(json.dumps(v) if k == "script_payload" else (str(v) if v is not None else None))
        values.append(run_id)
        with self._conn() as conn:
            cur = conn.execute(f"UPDATE runs SET {', '.join(sets)} WHERE run_id = ?", values)
            if cur.rowcount == 0:
                raise KeyError(f"Unknown run '{run_id}'")
            from . import booked_version, version_review
            if status == "producing" and booked_version.discarded(conn, run_id):
                raise booked_version.DiscardedCut(booked_version.DISCARDED)
            if status == "regenerate":
                version_review.remember(conn, run_id, _now())
            elif status in version_review.STOPPED:
                version_review.stopped(conn, run_id, _now())
            elif status == "rejected":
                booked_version.stopped(conn, run_id, _now())

    def claim_publication(self, run_id: str, booking: int | None = None,
                          settings: dict[str, str] | None = None, due: str | None = None,
                          when: Callable[[sqlite3.Connection], bool] | None = None) -> bool:
        """Only one caller may initiate an upload for a finished run. A run a human rejected (or
        sent back for regeneration) can never be claimed, whatever code path asks.
        `booking`: the scheduled post this upload makes; the claim holds only while it is still open, in the same
        transaction (QF-69): a cancel and a claim are serialized, so either the cancel wins (nothing is uploaded) or
        the claim does (the run is publishing and the cancel is refused).
        `due`: the booking's time as its slot read it; one moved since is not claimed (rc93).
        `settings`: written with the claim, in the same transaction (short_upload.claim_mark: whose Short this Reel's
        is, known before its upload begins)."""
        with self._conn() as conn:
            # QF-73: the spacing check and the claim are one transaction, so two sensitive runs cannot both pass it.
            conn.execute("BEGIN IMMEDIATE")
            if when is not None and not when(conn):
                return False
            from . import booked_version, version_review
            if (booked_version.blocked(conn, run_id) or not booked_version.approved(conn, self, run_id)
                    or version_review.refuses_claim(conn, run_id, at_slot=booking is not None)):
                return False
            if booking is not None:
                marks = ",".join("?" * len(self._OPEN_KEPT))
                if conn.execute(f"SELECT 1 FROM scheduled_posts WHERE id = ? AND run_id = ? AND status IN ({marks}) "
                                "AND due_at = COALESCE(?, due_at)",
                                (int(booking), run_id, *self._OPEN_KEPT, due)).fetchone() is None:
                    return False
            from .topic_policy import topic_problem
            run = conn.execute("SELECT topic_id FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            if run and topic_problem(conn, run["topic_id"], run_id=run_id, spacing_only=True):
                return False
            result = conn.execute(
                "UPDATE runs SET status = 'publishing', updated_at = ? WHERE run_id = ? "
                "AND status IN ('approved', 'pending_approval', 'scheduled', 'failed', "
                "'simulated', 'timeout')", (_now(), run_id))
            if result.rowcount == 1:
                conn.executemany("INSERT OR REPLACE INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
                                 [(key, value, _now()) for key, value in (settings or {}).items()])
            return result.rowcount == 1

    UPLOAD_ANSWER_CHANNEL = "manual-confirmation"   # the receipt of your It posted / It didn't post answer
    NOT_POSTED = "not_posted"                         # that receipt's status when you said it did not post

    def settle_upload_answer(self, run_id: str, posted: bool) -> dict[str, Any]:
        """Your answer to an upload of unknown outcome (It posted / It didn't post), settled in one transaction and
        only while the run is still publish_unknown: the run, its topic, the answer's receipt, the Reel's booking
        and the reason on its cancelled carousel. Posted: published everywhere (the topic counts it
        once). Not posted: the run failed, its booking cancelled, and a choice left open (NOT_POSTED_PREFIX:
        Retry Reel re-sends the approved video, Back to queue requeues the topic; choose_not_posted), the topic held
        out of the queue until then (lander ruling on QF-166).
        Returns {"settled": True, "answer": ...} for the answer that took
        effect, or {"settled": False, "answer": <the answer on record, or None>, "status": <the run's status>}
        when the run was no longer waiting for one: the second of two answers, in either order, changes nothing
        (QF-166: yes and no tapped together left a published receipt, a failed run and a queued topic; one yes
        left the booking unknown)."""
        now = _now()
        with self._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            run = conn.execute("SELECT topic_id, status FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            if run is None or run["status"] != "publish_unknown":
                return {"settled": False, "answer": self._upload_answer(conn, run_id),
                        "status": run["status"] if run else None}
            answer = "published" if posted else self.NOT_POSTED
            conn.execute("UPDATE runs SET status = ?, error = ?, updated_at = ? WHERE run_id = ? "
                         "AND status = 'publish_unknown'",
                         ("published" if posted else "failed", None if posted else "Confirmed by a human: not posted",
                          now, run_id))
            if posted:
                conn.execute("UPDATE topics SET status = 'published', last_run_id = ?, "
                             "times_published = times_published + 1, updated_at = ? WHERE id = ?",
                             (run_id, now, run["topic_id"]))
            else:   # held out of the queue until you choose (bump_topic and requeue_topic refuse it meanwhile)
                conn.execute("UPDATE topics SET status = 'failed', last_run_id = ?, updated_at = ? WHERE id = ?",
                             (run_id, now, run["topic_id"]))
                conn.execute("INSERT OR REPLACE INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
                             (self.NOT_POSTED_PREFIX + run_id, self.CHOICE_OPEN, now))
            conn.execute("INSERT INTO publications (topic_id, run_id, channel, status, response_payload_json, "
                         "created_at) VALUES (?, ?, ?, ?, ?, ?)",
                         (run["topic_id"], run_id, self.UPLOAD_ANSWER_CHANNEL, answer,
                          json.dumps({"confirmed_by": "human", "posted": bool(posted)}), now))
            for row in conn.execute("SELECT id, kind, status, detail_json FROM scheduled_posts WHERE run_id = ?",
                                    (run_id,)).fetchall():
                detail = json.loads(row["detail_json"] or "{}")
                if row["kind"] == "reel" and row["status"] in ("unknown", "pending", "blocked"):
                    status = "published" if posted else "cancelled"
                    detail = {**detail, "confirmed": "you said it posted" if posted else "you said it did not post",
                              "confirmed_at": now}
                    if not posted:
                        detail["reason"] = ("You said it did not post. Nothing is retried or requeued until you "
                                            "choose Retry Reel or Back to queue.")
                elif (row["kind"] != "reel" and row["status"] == "cancelled" and posted
                      and detail.get("reason") == "the Reel did not post"):
                    status = "cancelled"   # cancelled while its Reel's outcome was unknown: it did post after all
                    detail = {**detail, "reason": "cancelled while the Reel's upload was unconfirmed; it did post"}
                else:
                    continue
                conn.execute("UPDATE scheduled_posts SET status = ?, detail_json = ?, updated_at = ? WHERE id = ?",
                             (status, json.dumps(detail, default=str), now, row["id"]))
            return {"settled": True, "answer": answer}

    NOT_POSTED_PREFIX = "not_posted:"   # setting per run: the open choice after "It didn't post"
    CHOICE_OPEN, CHOICE_RETRYING, CHOICE_POSTED, CHOICE_REQUEUED = "open", "retrying", "posted", "requeued"
    CHOICE_HOLDS = (CHOICE_OPEN, CHOICE_RETRYING)   # the topic stays out of the queue while the choice is one of these

    def not_posted_choice(self, run_id: str) -> str | None:
        """The run's choice after "It didn't post": open, retrying, posted, requeued; None when there is none."""
        with self._conn() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key = ?",
                               (self.NOT_POSTED_PREFIX + run_id,)).fetchone()
        return row["value"] if row else None

    RETRY_CLAIM_PREFIX = "retry_claim:"   # setting per run: which retry holds the choice ({"n", "platforms"})
    RETRY_SUPERSEDED = "superseded"       # answer_retry: the answer was for another retry than the one holding it

    def choose_not_posted(self, run_id: str, to: str, expect: tuple = (CHOICE_OPEN,),
                          retry: dict[str, Any] | None = None) -> str | None:
        """Moves the choice to `to` only while it is one of `expect`, in one transaction; returns None when it moved,
        else the state on record (a second or replayed tap: what was already chosen). Back to queue (requeued) closes
        the run as not posted and requeues its topic in the same transaction; a retry claims it (retrying) so Back to
        queue is refused meanwhile, and settles it posted, or open again after a definite failure. A claim records
        which retry it is (`retry`: {"n", "platforms"}; n defaults to the Reel retries on record + 1), so an answer
        to an earlier retry never settles it (review R2-2)."""
        now = _now()
        key = self.NOT_POSTED_PREFIX + run_id
        with self._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
            if row is None or row["value"] not in expect:
                return row["value"] if row else "none"
            self._move_choice(conn, run_id, to, expect, now, retry)
            return None

    def retry_claim(self, run_id: str) -> dict[str, Any] | None:
        """The retry holding the not-posted choice: {"n": its retry number, "platforms": what it sends}; None when
        the choice is not held by a retry."""
        with self._conn() as conn:
            return self._retry_claim(conn, run_id)

    def _retry_claim(self, conn: sqlite3.Connection, run_id: str) -> dict[str, Any] | None:
        state = conn.execute("SELECT value FROM settings WHERE key = ?", (self.NOT_POSTED_PREFIX + run_id,)).fetchone()
        if state is None or state["value"] != self.CHOICE_RETRYING:
            return None
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (self.RETRY_CLAIM_PREFIX + run_id,)).fetchone()
        try:
            claim = json.loads(row["value"]) if row else {}
        except ValueError:
            claim = {}
        return {"n": int(claim.get("n") or 0), "platforms": list(claim.get("platforms") or [])}

    def open_retry(self, run_id: str) -> dict[str, Any] | None:
        """A Reel retry of unknown outcome that no not-posted choice holds (rc100): {"id": its receipt, "n",
        "platforms"}; None when the run's last retry has an answer, or the choice holds it (retry_claim)."""
        with self._conn() as conn:
            return self._open_retry(conn, run_id)

    def _open_retry(self, conn: sqlite3.Connection, run_id: str) -> dict[str, Any] | None:
        if self._retry_claim(conn, run_id) is not None:
            return None
        row = conn.execute("SELECT id, status, response_payload_json FROM publications WHERE run_id = ? AND channel = "
                           "'reel-retry' ORDER BY id DESC LIMIT 1", (run_id,)).fetchone()
        if row is None or row["status"] != "unknown":
            return None
        try:
            said = json.loads(row["response_payload_json"] or "{}")
        except ValueError:
            said = {}
        number = str(said.get("retry") or "").partition("-")[0].removeprefix("retry")
        return {"id": int(row["id"]), "n": int(number) if number.isdigit() else 0,
                "platforms": [str(p) for p in said.get("platforms") or []]}

    def _answer_open_retry(self, conn: sqlite3.Connection, run_id: str, n: int | None, posted: bool,
                           now: str) -> str | None:
        """answer_retry for a retry no choice holds, inside its transaction: the receipt says your answer, and a retry
        that posted settles the run, its topic and its Reel's booking as one answered by the platform does."""
        waiting = self._open_retry(conn, run_id)
        if waiting is None:
            row = conn.execute("SELECT value FROM settings WHERE key = ?",
                               (self.NOT_POSTED_PREFIX + run_id,)).fetchone()
            return row["value"] if row else "none"
        if n is None or waiting["n"] != n:
            return self.RETRY_SUPERSEDED
        self._answer_receipt(conn, run_id, waiting["id"], posted)
        if posted:
            self._settle_posted(conn, run_id, now)
            for row in conn.execute("SELECT id, detail_json FROM scheduled_posts WHERE run_id = ? AND kind = 'reel' "
                                    "AND status IN ('failed', 'unknown')", (run_id,)).fetchall():
                detail = {**json.loads(row["detail_json"] or "{}"), "posted_at": now, "retried": "you said it posted"}
                conn.execute("UPDATE scheduled_posts SET status = 'published', detail_json = ?, updated_at = ? "
                             "WHERE id = ?", (json.dumps(detail, default=str), now, row["id"]))
        return None

    @staticmethod
    def _answer_receipt(conn: sqlite3.Connection, run_id: str, receipt: int, posted: bool) -> None:
        """Your answer on a retry's own receipt. Not posted: it says up to which receipt (not_posted_to), so the unknown
        ones its publishers wrote after it are answered too, and no later upload's."""
        row = conn.execute("SELECT response_payload_json, (SELECT MAX(id) FROM publications WHERE run_id = ?) AS last "
                           "FROM publications WHERE id = ?", (run_id, receipt)).fetchone()
        try:
            said = json.loads(row["response_payload_json"] or "{}")
        except ValueError:
            said = {}
        conn.execute("UPDATE publications SET status = ?, response_payload_json = ? WHERE id = ?",
                     ("published" if posted else "failed",
                      json.dumps(said if posted else {**said, "not_posted_to": row["last"]}), receipt))

    def _settle_posted(self, conn: sqlite3.Connection, run_id: str, now: str) -> None:
        """The run and its topic, posted: counted once, whatever settles it."""
        run = conn.execute("SELECT topic_id, status FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        if run and run["status"] != "published":
            conn.execute("UPDATE runs SET status = 'published', error = NULL, updated_at = ? WHERE run_id = ?",
                         (now, run_id))
            conn.execute("UPDATE topics SET status = 'published', last_run_id = ?, "
                         "times_published = times_published + 1, updated_at = ? WHERE id = ?",
                         (run_id, now, run["topic_id"]))

    def answer_retry(self, run_id: str, n: int | None, posted: bool) -> str | None:
        """Your It posted / It didn't post for retry `n` of unknown outcome (rpok / rpno), in one transaction: only
        while that retry still holds the choice. Returns None when it settled (posted: run, topic and booking
        published; not posted: the choice open again), the state on record when the choice is no longer held by a
        retry, or RETRY_SUPERSEDED when another retry holds it (an older retry's answer: nothing changes)."""
        now = _now()
        with self._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            claim = self._retry_claim(conn, run_id)
            if claim is None:
                return self._answer_open_retry(conn, run_id, n, posted, now)
            if n is None or claim["n"] != n:
                return self.RETRY_SUPERSEDED
            # The retry's receipt says your answer, so it counts ("retry 2 of 2") and its platforms read true: written
            # here when its process died before writing one (review R2-3), else its unknown receipt settled
            status = "published" if posted else "failed"
            mine = None
            for row in conn.execute("SELECT id, status, response_payload_json FROM publications WHERE run_id = ? "
                                    "AND channel = 'reel-retry' ORDER BY id", (run_id,)).fetchall():
                try:
                    tag = str(json.loads(row["response_payload_json"] or "{}").get("retry") or "")
                except ValueError:
                    continue
                if tag.partition("-")[0] == f"retry{n}":
                    mine = row
            if mine is None:
                run = conn.execute("SELECT topic_id FROM runs WHERE run_id = ?", (run_id,)).fetchone()
                claimed = conn.execute("SELECT updated_at FROM settings WHERE key = ?",   # when it was sent
                                       (self.RETRY_CLAIM_PREFIX + run_id,)).fetchone()
                conn.execute("INSERT INTO publications (topic_id, run_id, channel, status, response_payload_json, "
                             "created_at) VALUES (?, ?, 'reel-retry', ?, ?, ?)",
                             (run["topic_id"] if run else "", run_id, status,
                              json.dumps({"retry": f"retry{n}-{'-'.join(claim['platforms'])}",
                                          "platforms": claim["platforms"],
                                          "answered": "by you after the process ended",
                                          "attempted_at": claimed["updated_at"] if claimed else None}), now))
            elif mine["status"] == "unknown":
                self._answer_receipt(conn, run_id, mine["id"], posted)
            self._move_choice(conn, run_id, self.CHOICE_POSTED if posted else self.CHOICE_OPEN,
                              (self.CHOICE_RETRYING,), now)
            return None

    def _move_choice(self, conn: sqlite3.Connection, run_id: str, to: str, expect: tuple, now: str,
                     retry: dict[str, Any] | None = None) -> None:
        """choose_not_posted's move and everything it settles, inside the caller's transaction."""
        conn.execute("UPDATE settings SET value = ?, updated_at = ? WHERE key = ?",
                     (to, now, self.NOT_POSTED_PREFIX + run_id))
        if to == self.CHOICE_RETRYING:
            n = (retry or {}).get("n") or 1 + conn.execute(
                "SELECT COUNT(*) FROM publications WHERE run_id = ? AND channel = 'reel-retry'",
                (run_id,)).fetchone()[0]
            conn.execute("INSERT OR REPLACE INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
                         (self.RETRY_CLAIM_PREFIX + run_id,
                          json.dumps({"n": int(n), "platforms": list((retry or {}).get("platforms") or [])}), now))
        if to == self.CHOICE_POSTED:   # its retry posted (or you said it did): one result everywhere (F3)
            self._settle_posted(conn, run_id, now)
            for row in conn.execute("SELECT id, detail_json FROM scheduled_posts WHERE run_id = ? "
                                    "AND kind = 'reel' AND status = 'cancelled'", (run_id,)).fetchall():
                detail = json.loads(row["detail_json"] or "{}")
                if detail.get("confirmed") == "you said it did not post":   # the booking your answer cancelled
                    detail = {k: v for k, v in detail.items() if k != "reason"}
                    detail.update(posted_at=now, retried="posted by Retry Reel after you said it did not post")
                    conn.execute("UPDATE scheduled_posts SET status = 'published', detail_json = ?, updated_at = ? "
                                 "WHERE id = ?", (json.dumps(detail, default=str), now, row["id"]))
        if to == self.CHOICE_OPEN and self.CHOICE_RETRYING in expect:
            # a retry you said did not post: its unknown receipt is settled, so the next retry (if one is left)
            # is not refused as "outcome unknown"; the retry still counts
            conn.execute("UPDATE publications SET status = 'failed' WHERE run_id = ? AND channel = 'reel-retry' "
                         "AND status = 'unknown'", (run_id,))
        if to == self.CHOICE_REQUEUED:
            from . import version_review
            version_review.record_return(conn, run_id, now)
            run = conn.execute("SELECT topic_id FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            conn.execute("UPDATE runs SET error = ?, updated_at = ? WHERE run_id = ?",
                         ("Not posted (you said so); back to the queue", now, run_id))
            if run:
                conn.execute("UPDATE topics SET status = 'queued', priority = 0, updated_at = ? WHERE id = ?",
                             (now, run["topic_id"]))

    def retry_unanswered(self, run_id: str, lock_free: bool | None = None) -> bool:
        """True while a Retry Reel waits for your answer, one that holds the not-posted choice or an ordinary one of
        unknown outcome (open_retry), and is no longer under way: the run's upload lock
        (the OS publication_lock that main.retry_reel holds from its claim to its receipt, as publish_run holds it for
        its upload) is free, so the retry ended with an unknown outcome or its process died mid-upload. Then the
        retry's own It posted / It didn't post settles it (review F1). While the lock is held the retry is under way,
        however long it takes (lander ruling R2-4: the process's own lock, never a timer). `lock_free` is the
        caller's own reading when it already holds the lock for the answer."""
        if self.not_posted_choice(run_id) != self.CHOICE_RETRYING and self.open_retry(run_id) is None:
            return False
        if lock_free is None:
            from .publication_lock import exclusive
            with exclusive(self.db_path, run_id) as free:
                lock_free = free
        return bool(lock_free)

    def _choice_holds(self) -> str:
        """SQL: a run of topics.id whose not-posted choice still holds its topic out of the queue."""
        marks = ",".join(f"'{v}'" for v in self.CHOICE_HOLDS)
        return ("EXISTS (SELECT 1 FROM runs r JOIN settings s ON s.key = 'not_posted:' || r.run_id "
                f"WHERE r.topic_id = topics.id AND s.value IN ({marks}))")

    def answer_carousel_receipts(self, run_id: str, out: list[str]) -> None:
        """rc102: your answers on the receipts of a carousel's uploads that never came back: each says posted when one
        of its platforms (`out`: those that have it) does, else failed, so that no reader takes it for live."""
        with self._conn() as conn:
            for row in conn.execute("SELECT id, response_payload_json FROM publications WHERE run_id = ? AND channel = "
                                    "'upload-post:carousel' AND status = 'unknown'", (run_id,)).fetchall():
                try:
                    said = json.loads(row["response_payload_json"] or "{}")
                except ValueError:
                    said = {}
                live = [p for p in said.get("platforms") or out if p in out]
                conn.execute("UPDATE publications SET status = ?, response_payload_json = ? WHERE id = ?",
                             ("published" if live else "failed",
                              json.dumps({**said, "platforms": live or said.get("platforms"), "answered": "by you"}),
                              row["id"]))

    def upload_answer(self, run_id: str) -> str | None:
        """The answer on record for the run's upload of unknown outcome: "published", NOT_POSTED or None."""
        with self._conn() as conn:
            return self._upload_answer(conn, run_id)

    def _upload_answer(self, conn: sqlite3.Connection, run_id: str) -> str | None:
        row = conn.execute("SELECT status FROM publications WHERE run_id = ? AND channel = ? ORDER BY id DESC LIMIT 1",
                           (run_id, self.UPLOAD_ANSWER_CHANNEL)).fetchone()
        return row["status"] if row else None

    def topic_problem(self, topic_id: str, at: Any = None, *, run_id: str = "", spacing_only: bool = False,
                      daily: bool = False) -> str:
        """Why the topic cannot be made or published at `at` (now by default): its editorial hold, or a sensitive
        topic's spacing (src/topic_policy.topic_problem; `daily`: spacing_problem's); "" when it can."""
        from .topic_policy import topic_problem
        with self._conn() as conn:
            return topic_problem(conn, topic_id, at, run_id=run_id, spacing_only=spacing_only, daily=daily)

    def selection_problem(self, topic: dict[str, Any], now: datetime | None = None) -> str:
        """Why a run of `topic` started now could not post: its hold, or a sensitive topic's spacing judged on the day
        its run would post (src/topic_policy.selection_problem, as ranked_topics judges it); "" when it can."""
        from .topic_policy import selection_problem
        with self._conn() as conn:
            return selection_problem(conn, topic, now)

    @staticmethod
    def _check_topic_booking(conn: sqlite3.Connection, run_id: str, kind: str, due_at: str | None,
                             status: str) -> None:
        """A Reel booked or moved onto a day the topic's spacing does not allow is refused (QF-73)."""
        if kind != "reel" or status not in ("pending", "waiting"):
            return
        from .topic_policy import topic_problem
        row = conn.execute("SELECT topic_id FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        problem = topic_problem(conn, row["topic_id"], due_at, run_id=run_id, spacing_only=True) if row else ""
        if problem:
            raise ValueError(problem)

    def recover_interrupted_publication(self, run_id: str) -> bool:
        """Hold the OS upload lock, then quarantine a claim left by a dead worker.

        This never retries an upload. Account reconciliation remains mandatory.
        Stop all older workers that predate publication locks before using this API.
        """
        from .publication_lock import publication_lock
        with publication_lock(self.db_path, run_id):
            with self._conn() as conn:
                row = conn.execute("SELECT topic_id FROM runs WHERE run_id = ? AND status = 'publishing'", (run_id,)).fetchone()
                if not row:
                    return False
                conn.execute("UPDATE runs SET status = 'publish_unknown', updated_at = ?, error = ? WHERE run_id = ? AND status = 'publishing'",
                             (_now(), "Interrupted upload: verify platform accounts before reconciliation", run_id))
                conn.execute("UPDATE topics SET status = 'publish_unknown' WHERE id = ?", (row["topic_id"],))
                return True

    def run_key(self, run_id: str) -> str:
        """Short, stable key for a run (its row number), for Telegram buttons (64-byte limit)."""
        with self._conn() as conn:
            row = conn.execute("SELECT rowid FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        return str(row["rowid"]) if row else run_id

    def resolve_run(self, ref: str) -> str:
        """Accepts a run key (row number) or a full run ID; returns the run ID."""
        if ref.isascii() and ref.isdigit() and len(ref) <= 18:   # a key, never a number SQLite cannot hold (QF-220)
            with self._conn() as conn:
                row = conn.execute("SELECT run_id FROM runs WHERE rowid = ?", (int(ref),)).fetchone()
            if row:
                return row["run_id"]
        return ref

    def run_label(self, run_id: str) -> str:
        """Human-readable name for a run: "Title" (topic) · date."""
        run = self.get_run(run_id)
        if not run:
            from .history_dates import label as date_label   # rc100: a text post of a date in history has no run
            return date_label(run_id) or run_id
        topic = self.get_topic_by_id(run["topic_id"]) or {}
        title = run["script_payload"].get("title") or topic.get("title") or run["topic_id"]
        place = (topic.get("location") or {}).get("name") or topic.get("title", "")
        when = ""
        try:
            from .local_time import local, strftime
            # the operator's DEFAULT_TIMEZONE, with its label ("19 Dec 12:01 ABT"), as every other time on the screens
            when = strftime(local(run["created_at"]), "%d %b %H:%M %Z")
        except (TypeError, ValueError):
            pass
        label = f'"{title}"'
        if place and place.lower() not in title.lower():
            label += f" ({place})"
        return label + (f" · {when}" if when else "")

    def run_names(self, run_id: str) -> tuple[str, str] | None:
        """A run's (short title, place) for a notice heading (rc-notehead), or None for a run not on record. The
        heading says the short title ("Nazca Lines", "Piri Reis Map of 1513"; the place alone was imprecise for an
        object: lander ruling 2026-12-08) and the place only when the title would be cut."""
        run = self.get_run(run_id)
        if not run:
            return None
        topic = self.get_topic_by_id(run["topic_id"]) or {}
        return short_title(topic.get("title") or ""), str((topic.get("location") or {}).get("name") or "")

    def run_name(self, run_id: str) -> str:
        """A run's short name: its short title, else its place, else its topic (run_names)."""
        names = self.run_names(run_id)
        if not names:   # rc103: a text post of a date in history has no run ("today-1992-11-16" stood on three pages)
            from .history_dates import label as date_label
            return date_label(run_id) or run_id
        return names[0] or names[1] or self.get_run(run_id)["topic_id"]

    def run_name_within(self, run_id: str, room: int) -> str:
        """A run's short name where it must fit (a button, the lock screen): name_within."""
        names = self.run_names(run_id)
        if names:
            return name_within(names[0] or names[1] or self.run_name(run_id), room, names[1])
        label = self.run_label(run_id)
        # a date in history: "16 Nov 1992" alone
        return label if len(label) <= room else label.partition(": ")[2][:room] or label[:room]

    def get_run(self, run_id: str) -> Optional[Dict[str, Any]]:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        if not row:
            return None
        run = dict(row)
        run["script_payload"] = json.loads(run.pop("script_payload_json") or "{}")
        return run

    # --------------------------------------------------------------- approvals
    def record_approval(self, run_id: str, topic_id: str, message_id: Optional[int] = None,
                        *, only_pending: bool = False, window_seconds: float | None = None) -> int | None:
        """A review delivered now. `window_seconds`: how long its card is open (the bot's approval_window, the
        window the card itself states; with one slot a day up to 27.5 hours): its expires_at is that window's end.
        Without it, a 24 h
        placeholder that the review's wait narrows; the Needs-you item read that placeholder as the closing time
        until the wait began (D-01: "closes first, at 05:35", a day after the resend, for a review closing 17:35)."""
        try:
            window = float(window_seconds) if window_seconds is not None else 86400.0
        except (TypeError, ValueError):
            window = 86400.0
        window = window if 0 < window <= REVIEW_WINDOW_MOST else 86400.0
        with self._conn() as conn:
            row = conn.execute("""
            INSERT INTO approvals (run_id, topic_id, telegram_message_id, decision, created_at)
            VALUES (?, ?, ?, 'pending', ?)
            ON CONFLICT(run_id) DO UPDATE SET telegram_message_id = excluded.telegram_message_id, revision = revision + 1, expires_at = NULL,
                created_at = excluded.created_at,  -- delivered now: the stale sweep counts from the newest card (2026-10-25)
                decided_by = CASE WHEN decided_by = ? THEN NULL ELSE decided_by END
                -- a new card ends what an Undo gave back: its wait narrows the 24 h placeholder again (UI-02 review 3)
            WHERE NOT ? OR decision='pending'
            RETURNING revision
            """, (run_id, topic_id, message_id, _now(), UNDONE_BY, only_pending)).fetchone()
            if row is None:
                return None
            from . import version_review
            if message_id is not None:   # an already delivered card, not the start of a capture
                version_review.delivered(conn, run_id, _now())
            else:
                version_review.recording(conn, run_id, row[0], _now())
            conn.execute("UPDATE approvals SET expires_at=? WHERE run_id=?", (time.time() + window, run_id))
            conn.execute("DELETE FROM settings WHERE key = ?", (REVIEW_STALE_PREFIX + run_id,))   # delivered again
            conn.execute("DELETE FROM settings WHERE key=?", (REVIEW_RESET_PREFIX + run_id,))
            return row[0]

    def bind_review_message(self, run_id: str, revision: int, message_id: int | None, *, conn) -> bool:
        """Activate a delivered message in the transaction that stores its binding and controls."""
        return conn.execute("UPDATE approvals SET telegram_message_id=? WHERE run_id=? AND revision=? "
                            "AND decision='pending'", (message_id, run_id, revision)).rowcount == 1

    def mark_review_stale(self, run_id: str, revision: int | None = None) -> bool:
        """QF-70: the review's window passed with no decision. It stays pending and its render is kept; its topic goes
        back to the queue ("queued", held there by get_next_topic while the review waits), never "failed": a missed
        window had failed the topic for TIMEOUT_HOLD_DAYS and then let it be made again. One transaction with the check
        that the review is still undecided (a decision tapped at the last moment wins). True when it was marked now.
        `revision`: only that delivery of the review goes stale; a card delivered since (a Resend) is left open (QF-191:
        an old wait expired a resent card with 23 hours left)."""
        with self._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            # 'timeout': one the sweep recorded before QF-70 on a run still awaiting review, which is pending again
            row = conn.execute("SELECT r.topic_id FROM runs r JOIN approvals a ON a.run_id = r.run_id WHERE r.run_id = ? "
                               "AND r.status = 'pending_approval' AND a.decision IN ('pending', 'timeout') "
                               "AND (? IS NULL OR a.revision = ?)", (run_id, revision, revision)).fetchone()
            if row is None or conn.execute("SELECT 1 FROM settings WHERE key = ?",
                                           (REVIEW_STALE_PREFIX + run_id,)).fetchone():
                return False
            conn.execute("UPDATE approvals SET decision = 'pending', decision_timestamp = NULL, decided_by = NULL "
                         "WHERE run_id = ? AND decision = 'timeout'", (run_id,))
            conn.execute("INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
                         (REVIEW_STALE_PREFIX + run_id, _now(), _now()))
            # Only while the topic is still this run's and still in production: a topic archived, rejected or moved
            # on to another run meanwhile is left as it is
            conn.execute("UPDATE topics SET status = 'queued', updated_at = ? WHERE id = ? AND status = 'in_production' "
                         "AND (last_run_id = ? OR last_run_id IS NULL)", (_now(), row["topic_id"], run_id))
            return True

    def review_stale(self, run_id: str) -> bool:
        """True while the run's undecided review has gone stale (mark_review_stale) and was not delivered again."""
        with self._conn() as conn:
            return conn.execute("SELECT 1 FROM settings WHERE key = ?", (REVIEW_STALE_PREFIX + run_id,)).fetchone() is not None

    def cancelled_booking(self, run_id: str) -> bool:
        """rc103: whether this finished run that posts nothing was booked for real and its Reel's booking was cancelled
        (cancel_reel_bookings makes it "simulated" again): approved and not booked, never called a test."""
        if self.get_setting("run_mode:" + run_id) == "dry_run":
            return False
        with self._conn() as conn:
            return conn.execute("SELECT 1 FROM scheduled_posts JOIN runs USING (run_id) WHERE run_id = ? AND "
                                "kind = 'reel' AND scheduled_posts.status = 'cancelled' AND runs.status = 'simulated'",
                                (run_id,)).fetchone() is not None

    def update_approval_decision(self, run_id: str, decision: str, decided_by: Optional[str] = None, *,
                                 revision: int | None = None) -> bool:
        """Records a decision only while the approval is still pending. Returns True if applied."""
        with self._conn() as conn:
            if decision == "approved":
                # As on the review panel, recheck under the write lock. A file can be applied after the CLI gate.
                from .topic_updates import other_record
                conn.execute("BEGIN IMMEDIATE")
                if other_record(self, run_id):
                    return False
            cur = conn.execute("""
            UPDATE approvals SET decision = ?, decision_timestamp = ?, decided_by = ?
            WHERE run_id = ? AND decision = 'pending'
              AND NOT EXISTS (SELECT 1 FROM settings WHERE key=?)
              AND (? IS NULL OR revision=?)
            """, (decision, _now(), decided_by, run_id, REVIEW_RESET_PREFIX + run_id, revision, revision))
            # Explicit CLI decisions can precede a panel. The normal review sweep must see every one.
            if cur.rowcount and (decision == "approved" or (
                    decided_by == "cli" and decision in ("rejected", "regenerate"))):
                from . import version_review
                version_review.delivered(conn, run_id, _now())
            return cur.rowcount == 1

    def decide_telegram_review(self, run_id, message_id, decision, actor, *, revision=None, until=None, conn=None):
        """Only the current delivered card may decide an unexpired review."""
        with (self._conn() if conn is None else nullcontext(conn)) as conn:
            now = time.time()
            if until is not None and now >= until:
                return False
            cur = conn.execute("""UPDATE approvals SET decision=?, decision_timestamp=?, decided_by=?
                WHERE run_id=? AND decision='pending' AND telegram_message_id=? AND expires_at>?
                AND (? IS NULL OR revision=?)
                AND EXISTS (SELECT 1 FROM runs WHERE runs.run_id=approvals.run_id
                            AND status IN ('pending_approval', 'producing'))""",
                (decision, _now(), actor, run_id, message_id, now, revision, revision))
            if cur.rowcount == 1 and decision == "approved":
                # r5 review F3: the posting copy approved is bound to this approval, in its own transaction: the
                # record's digest as it is now, so a record rewritten afterwards (whatever its own digest) is refused
                # (telegram_state.copy_problem, APPROVED_COPY_DIGEST)
                try:
                    conn.execute("""INSERT OR REPLACE INTO telegram_transport
                        SELECT 'review-copy-approved', ? || ':' || ?,
                               json_object('copy_digest', json_extract(value, '$.copy_digest')), ?
                        FROM telegram_transport WHERE namespace='review-copy' AND key=?
                        AND json_extract(value, '$.copy_digest') IS NOT NULL""",
                                 (str(run_id), str(message_id), now, str(run_id)))
                except sqlite3.OperationalError:   # no card records in this database (a command-line one)
                    pass
            return cur.rowcount == 1

    def undo_review_decision(self, run_id, decision, message_id, within_seconds, window_seconds=None, *,
                             revision=None, conn=None):
        """Reopens a review decided on its card (decision back to pending), only while nothing has been done with
        that decision: it is still `decision`, taken on this card (`message_id`) at most `within_seconds` ago,
        the run still waits on its review, the worker has not claimed it (REVIEW_CLAIM_PREFIX holds another time),
        and nothing is booked or posted for the run. One statement: a claim and an undo never both win.
        The review gets back the time it had left when it was decided, and at least `within_seconds` from now
        (expires_at): an Undo after its window had closed gave back an Approve that refused (review 2 of UI-02).
        What it gets back is at most the review window, `window_seconds` (default a day): a
        decision taken before any wait narrowed the delivery's 24 h placeholder gave back about 24 h, and the
        review wait (with the production lock) followed it (review 3 of UI-02).
        Returns True when it was reopened."""
        if decision not in UNDOABLE:
            return False
        cutoff = (datetime.now(UTC) - timedelta(seconds=within_seconds)).isoformat()
        with (self._conn() if conn is None else nullcontext(conn)) as conn:
            row = conn.execute("SELECT expires_at, decision_timestamp FROM approvals WHERE run_id=?", (run_id,)).fetchone()
            left = 0.0
            try:
                left = float(row["expires_at"]) - datetime.fromisoformat(str(row["decision_timestamp"])).timestamp()
            except (TypeError, ValueError, KeyError, IndexError):
                pass
            cap = max(float(86400 if window_seconds is None else window_seconds), 0.0)
            now = time.time()
            kept = min(float((row["expires_at"] if row else None) or 0), now + cap)
            expires = max(kept, now + max(min(left, cap), within_seconds))
            cur = conn.execute("""UPDATE approvals SET decision='pending', decision_timestamp=NULL, decided_by=?,
                expires_at=?, revision=revision+1
                WHERE run_id=? AND decision=? AND telegram_message_id=? AND decision_timestamp>=?
                AND (? IS NULL OR revision=?)
                AND EXISTS (SELECT 1 FROM runs WHERE runs.run_id=approvals.run_id AND status='pending_approval')
                AND NOT EXISTS (SELECT 1 FROM settings WHERE key=? AND value=approvals.decision_timestamp)
                AND NOT EXISTS (SELECT 1 FROM scheduled_posts WHERE scheduled_posts.run_id=approvals.run_id
                                AND COALESCE(kind,'') NOT IN ('fb_text', 'fb_photo')
                                AND status IN ('pending', 'gallery', 'waiting', 'blocked', 'posting', 'published',
                                               'unknown'))
                AND NOT EXISTS (SELECT 1 FROM publications WHERE publications.run_id=approvals.run_id
                                AND COALESCE(channel,'') NOT IN ('upload-post:fb_text', 'upload-post:fb_photo')
                                AND status IN ('published', 'unknown'))""",
                (UNDONE_BY, expires, run_id, decision, message_id, cutoff, revision, revision,
                 REVIEW_CLAIM_PREFIX + run_id))
            if cur.rowcount == 1:
                # an undone approval binds nothing any more (r5 re-review N2): a later approval binds its own, and
                # one from the command line or auto-approve never meets this one's
                try:
                    conn.execute("DELETE FROM telegram_transport WHERE namespace='review-copy-approved' AND key=?",
                                 (f"{run_id}:{message_id}",))
                except sqlite3.OperationalError:   # no card records in this database
                    pass
            return cur.rowcount == 1

    def commit_review_copy(self, run_id, revision, payload):
        """CAS the reviewed payload and invalidate its buttons in the same transaction."""
        with self._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            cur = conn.execute("""UPDATE approvals SET telegram_message_id=NULL, revision=revision+1
                WHERE run_id=? AND revision=? AND decision='pending'
                AND EXISTS (SELECT 1 FROM runs WHERE runs.run_id=approvals.run_id AND status='pending_approval')""", (run_id, revision))
            if cur.rowcount != 1:
                return False
            conn.execute("UPDATE runs SET script_payload_json=?, updated_at=? WHERE run_id=? AND status='pending_approval'",
                         (json.dumps(payload), _now(), run_id))
            return True

    # ---------------------------------------------------------------- settings
    def get_setting(self, key: str, default: Optional[str] = None) -> Optional[str]:
        with self._conn() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default

    def set_setting(self, key: str, value: str, *, connection: sqlite3.Connection | None = None):
        value = meta_tokens(value) if isinstance(value, str) else value     # no Meta token is ever stored
        with (self._conn() if connection is None else nullcontext(connection)) as conn:
            conn.execute("""
            INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
            """, (key, value, _now()))
            if value and key.startswith("post-failed-run:"):
                from . import version_review
                version_review.later_failure(conn, key.removeprefix("post-failed-run:"))

    def commit_batch_step(self, expected: dict[str, str | None], changes: dict[str, str],
                          waiting: tuple[str, int] | None, enqueue: tuple[str, dict] | None) -> bool:
        """Claim this episode once. Its decision, counter and queue append become visible together."""
        if waiting is not None:
            from . import notifications, review_state
            notifications.ensure(self)
        with self._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")

            def setting(key):
                row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
                return row["value"] if row else None

            if any(setting(k) != v for k, v in expected.items()):
                return False
            if waiting is not None:
                # A pending revision is stored before the bot finishes sending it. A clean-chat
                # review can legitimately have no message ID. Test the actual delivery signals.
                run_id = waiting[0]
                began = float(setting(review_state.RECORDING + run_id) or 0)
                if 0 <= time.time() - began < review_state.RECORDS_WITHIN:
                    return False
                if conn.execute("SELECT 1 FROM notifications WHERE state='open' AND dedupe_key IN (?, ?) LIMIT 1",
                                (f"undelivered:{run_id}", f"review-lost:{run_id}")).fetchone():
                    return False
                # A closed card, decision or newer revision supersedes this advance.
                row = conn.execute(f"SELECT a.revision {_PENDING_REVIEWS} AND a.run_id=? "
                                   "AND r.status='pending_approval' AND a.revision=? "
                                   "AND (a.expires_at IS NULL OR a.expires_at>?)",
                                   (REVIEW_STALE_PREFIX, *waiting, time.time())).fetchone()
                if row is None:
                    return False
            if enqueue is not None:
                from .control import MANUAL_QUEUE_KEY, _append_request
                name, item = enqueue
                if name != MANUAL_QUEUE_KEY:
                    raise ValueError("Unexpected batch queue.")
                _append_request(conn, item)
            for key, value in changes.items():
                conn.execute("INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?) "
                             "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                             (key, meta_tokens(value), _now()))
        return True

    def request_run_cancel(self, run_id):
        """Accept only while producing; never cancel an upload or infer its outcome."""
        with self._conn() as conn:
            result = conn.execute("""INSERT INTO settings (key,value,updated_at)
                SELECT ?, 'requested', ? FROM runs WHERE run_id=? AND status='producing'
                ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at""",
                ("cancel_run:" + run_id, _now(), run_id))
            return result.rowcount > 0

    # -------------------------------------------------------- active progress
    def set_active_progress(self, run_id: str, topic_title: str, step: int, total_steps: int,
                            details: str = "", message_id: Optional[int] = None,
                            start_time: Optional[float] = None) -> None:
        """Stores the active running render state so Telegram /clear and /status can track it."""
        current = self.get_active_progress() or {}
        if current.get("run_id") != run_id:
            current = {}
        st = start_time if start_time is not None else current.get("start_time", time.time())
        mid = message_id if message_id is not None else current.get("message_id")
        # When each step was first reported (step 1 starts with the run), and since when the detail line
        # has said what it says: the card shows how long a step has been running instead of a stale note.
        steps = dict(current.get("step_started") or {"1": st})
        steps.setdefault(str(step), time.time())
        same_detail = current.get("step") == step and current.get("details") == details
        payload = {
            "run_id": run_id,
            "topic_title": topic_title,
            "step": step,
            "total_steps": total_steps,
            "details": details,
            "message_id": mid,
            "start_time": st,
            "step_started": steps,
            "details_since": current.get("details_since", time.time()) if same_detail else time.time(),
            "updated_at": _now(),
        }
        from .process_state import identity
        payload["owner_pid"] = current.get("owner_pid", os.getpid())
        payload["owner_identity"] = current.get("owner_identity", identity(os.getpid()))
        self.set_setting("active_progress", json.dumps(payload))

    def get_active_progress(self) -> Optional[Dict[str, Any]]:
        """Returns the active running render state, or None if idle. A record whose run is no longer
        being made (it finished, failed or was approved) is stale: it is cleared and None returned."""
        val = self.get_setting("active_progress")
        if not val:
            return None
        try:
            run_id = json.loads(val).get("run_id")
        except (ValueError, AttributeError):
            run_id = None
        run = self.get_run(run_id) if run_id else None
        # Stale when its run finished or no longer exists (a record for a missing run never cleared, so the
        # dashboard kept offering Progress instead of making the next topic). Runs are created first.
        if run is None or run.get("status") != "producing":
            self.clear_active_progress(run_id)
            return None
        try:
            progress = json.loads(val)
            from .process_state import identity
            owner = progress.get("owner_identity")
            observed = identity(progress["owner_pid"]) if progress.get("owner_pid") else "unknown"
            if owner and owner != "unknown" and observed != "unknown" and observed != owner:
                progress["worker_state"] = "interrupted"
            else:
                progress["worker_state"] = "running" if owner and owner != "unknown" and observed == owner else "unverified"
            return progress
        except Exception:
            return None

    # Retention per table, as published in docs/privacy.md (keep the two in step). audience_*: per-post platform
    # metrics kept two years (the channel's own medians), the media ids they were read by as long, and each
    # source's outcome (API messages, redacted) 90 days.
    RETENTION_DAYS = {"audit_log": 90, "alerts": 90, "telegram_media_cache": 30, "findings": 365,
                      "audience_metrics": 730, "audience_media_ids": 730, "audience_sources": 90}
    RETENTION_COLUMN: ClassVar[dict[str, str]] = {"telegram_media_cache": "updated_at", "audience_metrics": "fetched_at",
                                                   "audience_media_ids": "found_at", "audience_sources": "collected_at"}

    def prune_history(self) -> Dict[str, int]:
        """Deletes old rows from the tables that only grow (activity log, alerts, Telegram media cache,
        improvement findings, audience metrics). Runs, approvals, issues, spend and publications are the
        audit trail and are never pruned. Returns rows deleted per table."""
        from datetime import timedelta
        deleted = {}
        with self._conn() as conn:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            for table, days in self.RETENTION_DAYS.items():
                if table not in tables:
                    continue
                column = self.RETENTION_COLUMN.get(table, "created_at")
                cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
                deleted[table] = conn.execute(f"DELETE FROM {table} WHERE {column} < ?", (cutoff,)).rowcount
        return deleted

    PROGRESS_HISTORY_KEY = "progress_step_history"

    def _progress_history_key(self, content_format: str) -> str:
        """Each format learns its own step lengths: a 16:9 documentary's steps are not a Reel's (rc84 item 3). The
        Reel keeps the original key."""
        fmt = (content_format or "reel").strip().lower().replace("-", "_")
        return self.PROGRESS_HISTORY_KEY if fmt == "reel" else f"{self.PROGRESS_HISTORY_KEY}:{fmt}"

    def record_progress_history(self, run_id: str, keep: int = 8, content_format: str | None = None) -> None:
        """At a run's successful end: how long each progress step took, for the next runs' estimates, kept per
        format (the run's own unless `content_format` names it). Read from the raw record, whatever the run's status:
        a run is set pending_approval before its progress ends, and get_active_progress drops a record whose run is
        no longer being made, so the history was never written (rc84 item 3: "usually about a minute" for ever)."""
        try:
            active = json.loads(self.get_setting("active_progress") or "{}")
        except (ValueError, TypeError):
            return
        if not isinstance(active, dict) or active.get("run_id") != run_id or not active.get("step_started"):
            return
        total = int(active.get("total_steps") or 0)
        starts = {int(k): float(v) for k, v in active["step_started"].items()}
        reached = len(starts)
        if total < 1 or reached > total or sorted(starts) != list(range(1, reached + 1)):
            return  # a step was skipped in the middle: durations would be wrong
        # The steps reported run in order; a format that ends before the last step (the 16:9 documentary reports
        # four of five) spent no time on the ones it never reached.
        ends = [starts[n + 1] for n in range(1, reached)] + [time.time()]
        durations = ([round(max(0.0, ends[n - 1] - starts[n]), 1) for n in range(1, reached + 1)]
                     + [0.0] * (total - reached))
        if content_format is None:
            content_format = (self.get_run(run_id) or {}).get("content_format") or "reel"
        key = self._progress_history_key(content_format)
        try:
            history = json.loads(self.get_setting(key) or "[]")
        except ValueError:
            history = []
        history = [h for h in history if isinstance(h, list) and len(h) == total][-(keep - 1):] + [durations]
        self.set_setting(key, json.dumps(history))

    def typical_step_seconds(self, total: int, content_format: str = "reel") -> Optional[List[float]]:
        """The median length of each progress step over recent successful runs of this format (None without
        history)."""
        try:
            history = [h for h in json.loads(self.get_setting(self._progress_history_key(content_format)) or "[]")
                       if isinstance(h, list) and len(h) == total]
        except ValueError:
            return None
        if not history:
            return None
        import statistics
        return [float(statistics.median(h[n] for h in history)) for n in range(total)]

    def active_progress_step(self) -> tuple | None:
        """(run_id, step, total_steps) of the active progress record while its run is being made, else None: the
        state the home dashboard's "Making … step N of M" line shows (control.making_line). One statement that
        reads no script and clears nothing, for the renderer's few-second check (D-18); get_active_progress
        stays the record's reader."""
        try:
            with self._conn() as conn:
                row = conn.execute(
                    "SELECT json_extract(s.value, '$.run_id') AS run_id, json_extract(s.value, '$.step') AS step,"
                    " json_extract(s.value, '$.total_steps') AS total FROM settings s"
                    " JOIN runs r ON r.run_id = json_extract(s.value, '$.run_id')"
                    " WHERE s.key = 'active_progress' AND r.status = 'producing'").fetchone()
        except sqlite3.Error:   # a malformed record: no run is shown as being made
            return None
        if row is None:
            return None
        return (row["run_id"], int(row["step"] or 1), int(row["total"] or 5))

    def clear_active_progress(self, run_id=None) -> None:
        """Clears active render state when a job completes, fails, or is cancelled."""
        with self._conn() as conn:
            conn.execute("DELETE FROM settings WHERE key = 'active_progress' AND (? IS NULL OR json_extract(value, '$.run_id')=?)", (run_id,run_id))

    # ------------------------------------------------------------- llm usage
    def record_llm_usage(
        self,
        model: str,
        input_tokens: int,
        output_tokens: int,
        web_searches: int,
        cost_usd: float,
        task: str | None = None,
        run_id: str | None = None,
        stage: str | None = None,
        account: str | None = None,
    ):
        self.record_llm_usages([(model, input_tokens, output_tokens, web_searches, cost_usd)], task=task,
                               run_id=run_id, stage=stage, account=account)

    def record_llm_usages(self, rows: list[tuple[str, int, int, int, float]], *, task: str | None = None,
                          run_id: str | None = None, stage: str | None = None, account: str | None = None,
                          ends: str = "") -> None:
        """The rows of one call, (model, input tokens, output tokens, web searches, cost) each, all of them or none.
        `ends`: the setting that held their cost (cost_ledger.hold), which goes in the same moment."""
        from . import cost_ledger
        from .llm import current_task as current_llm_task
        from .run_cost import current_run_id, resolve_write_stage

        resolved_run_id = (run_id if run_id is not None else current_run_id()) or None
        resolved_stage = resolve_write_stage(
            kind="llm",
            name=task,
            explicit_stage=stage,
            task_hint=current_llm_task(),
        )
        with self._conn() as conn:
            conn.executemany(
                """
                INSERT INTO llm_usage (
                    model, input_tokens, output_tokens, web_searches, cost_usd, created_at, task, run_id, stage,
                    account
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [(*row, _now(), task, resolved_run_id, resolved_stage, account or cost_ledger.account(row[0]))
                 for row in rows])
            if ends:
                conn.execute("DELETE FROM settings WHERE key = ?", (ends,))

    def llm_spend(self, month: str) -> float:
        """Total estimated Claude spend (USD) for a month given as 'YYYY-MM' (UTC)."""
        with self._conn() as conn:
            row = conn.execute("SELECT COALESCE(SUM(cost_usd), 0) AS s FROM llm_usage WHERE substr(created_at, 1, 7) = ?",
                               (month,)).fetchone()
        return float(row["s"])

    def claude_cap_spend(self, month: str) -> float:
        """llm_spend without the rows of OpenAI (task "openai-fallback:<class>", rc-openai) and of billed Gemini (task
        "paid-fallback:<class>"): what counts against CLAUDE_MONTHLY_BUDGET_USD (llm.model_chain, through main.py's
        llm.configure_usage). Each of the others has a cap of its own; llm_spend stays the whole ledger (run_cost)."""
        with self._conn() as conn:
            row = conn.execute("SELECT COALESCE(SUM(cost_usd), 0) AS s FROM llm_usage "
                               f"WHERE substr(created_at, 1, 7) = ? AND {CLAUDE_CAP_ROWS}", (month,)).fetchone()
        return float(row["s"])

    def record_media_usage(
        self,
        provider: str,
        item: str,
        cost_usd: float,
        run_id: str | None = None,
        stage: str | None = None,
        units: int | None = None,
    ):
        from .cost_ledger import account
        from .run_cost import current_run_id, resolve_write_stage

        resolved_run_id = (run_id if run_id is not None else current_run_id()) or None
        resolved_stage = resolve_write_stage(kind="media", name=provider, explicit_stage=stage)
        norm_units = int(units) if units is not None else None
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO media_usage (provider, item, cost_usd, created_at, run_id, stage, units, account) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (provider, item, cost_usd, _now(), resolved_run_id, resolved_stage, norm_units,
                 account(provider)),
            )

    def media_spend(
        self,
        month: str,
        provider: str | None = None,
        *,
        exclude_providers: Iterable[str] = (),
        exclude_stages: Iterable[str] = (),
    ) -> float:
        """The month's media spend, all providers or one, optionally excluding given providers or stages."""
        clauses = ["substr(created_at, 1, 7) = ?"]
        args: list[Any] = [month]
        if provider is not None:
            clauses.append("provider = ?")
            args.append(provider)
        excl_provs = [p for p in exclude_providers if p]
        if excl_provs:
            marks = ",".join("?" * len(excl_provs))
            clauses.append(f"provider NOT IN ({marks})")
            args.extend(excl_provs)
        excl_stages = [s for s in exclude_stages if s]
        if excl_stages:
            marks = ",".join("?" * len(excl_stages))
            clauses.append(f"(stage IS NULL OR stage NOT IN ({marks}))")
            args.extend(excl_stages)
        sql = f"SELECT COALESCE(SUM(cost_usd), 0) AS s FROM media_usage WHERE {' AND '.join(clauses)}"
        with self._conn() as conn:
            row = conn.execute(sql, tuple(args)).fetchone()
        return float(row["s"])

    def spend_since(self, since: str, run_id: str | None = None) -> float:
        """AI and media spend (USD) recorded at or after the UTC ISO time `since` outside any run, and in `run_id` when
        given: an operator job's spend so far (operator_jobs.Jobs.stakes). Another run's spend is never a job's."""
        where = "created_at >= ? AND cost_usd > 0 AND (run_id IS NULL OR run_id = ?)"
        with self._conn() as conn:
            row = conn.execute(
                f"SELECT COALESCE((SELECT SUM(cost_usd) FROM llm_usage WHERE {where}), 0)"
                f" + COALESCE((SELECT SUM(cost_usd) FROM media_usage WHERE {where}), 0) AS s",
                (since, run_id, since, run_id)).fetchone()
        return float(row["s"])

    def llm_spend_by_task(self, month: str) -> List[Dict[str, Any]]:
        """[{"task", "calls", "cost"}] for the month, most expensive first."""
        with self._conn() as conn:
            rows = conn.execute("""
            SELECT COALESCE(task, 'other') AS task, COUNT(*) AS calls, SUM(cost_usd) AS cost FROM llm_usage
            WHERE substr(created_at, 1, 7) = ? GROUP BY COALESCE(task, 'other') ORDER BY cost DESC""", (month,)).fetchall()
        return [dict(r) for r in rows]

    def review_gone(self, run_id: str) -> str:
        """Why a review that closed undecided cannot be opened again, as a sentence, or ""."""
        if newer := self.made_again(run_id):
            return f"Its topic was made again since: {self.run_label(newer)}."
        if run_id not in {r["run_id"] for r in self.timed_out_reviews()}:
            return f"It closed more than {TIMEOUT_HOLD_DAYS} days ago. Its topic can be made anew."
        return ""

    def older_reviews(self) -> list[dict[str, Any]]:
        """Older reviews: those of timed_out_reviews that can be opened again, their topic not made again since."""
        return [r for r in self.timed_out_reviews() if not self.made_again(r["run_id"])]

    def timed_out_reviews(self) -> List[Dict[str, Any]]:
        """Closed undecided within TIMEOUT_HOLD_DAYS, the last closed first: what holds a topic."""
        with self._conn() as conn:
            rows = conn.execute(_TIMED_OUT_REVIEWS + " ORDER BY updated_at DESC", _timed_out_params()).fetchall()
        return [dict(r) for r in rows]

    def waiting_reviews(self) -> list[tuple]:
        """(run, when it closes) of every review waiting, the newest first by when it first came: an approval's row
        stays the same when its review is made again (review_order numbers them)."""
        with self._conn() as conn:
            rows = conn.execute(f"SELECT a.run_id, a.expires_at {_PENDING_REVIEWS} ORDER BY a.rowid DESC",
                                (REVIEW_STALE_PREFIX,)).fetchall()
        return [(r["run_id"], r["expires_at"]) for r in rows]

    def count_reviews_waiting(self) -> int:
        """How many reviews wait for a decision (waiting_reviews, counted without reading one): the renderer's D-13
        check asks it every few seconds while home is shown. One that closed undecided is not among them: Older
        reviews."""
        with self._conn() as conn:
            row = conn.execute(f"SELECT COUNT(*) {_PENDING_REVIEWS}", (REVIEW_STALE_PREFIX,)).fetchone()
        return int(row[0] or 0)

    def list_recent_runs(self, limit: int = 5) -> List[Dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                # rowid breaks ties: two runs created in the same millisecond sorted in an undefined order (a
                # flaky dashboard test on Windows' clock, 2026-10-24).
                "SELECT run_id, topic_id, status, error, parent_run_id, content_format, created_at, updated_at, master_video_path FROM runs ORDER BY created_at DESC, rowid DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def newest_run(self, topic_id: str) -> dict[str, Any] | None:
        """The topic's newest run (run_id, status), however many runs of other topics came after it."""
        with self._conn() as conn:
            row = conn.execute("SELECT run_id, status FROM runs WHERE topic_id = ? "
                               "ORDER BY created_at DESC, rowid DESC LIMIT 1", (topic_id,)).fetchone()
        return dict(row) if row else None

    def reopen_approval(self, run_id: str) -> bool:
        """Puts a timed-out approval back to pending so the run can be reviewed again."""
        with self._conn() as conn:
            cur = conn.execute("""
            UPDATE approvals SET decision = 'pending', decision_timestamp = NULL, decided_by = NULL, created_at = ?
            WHERE run_id = ? AND decision = 'timeout'
            """, (_now(), run_id))
            return cur.rowcount == 1

    def reset_approval(self, run_id: str) -> None:
        """A run made again needs a new decision: the earlier one was for the version it replaces
        (2026-10-24: a re-render read the earlier Approve 8 ms after its new card was sent)."""
        with self._conn() as conn:
            self._reset_approval(conn, run_id)

    def _reset_approval(self, conn: sqlite3.Connection, run_id: str) -> None:
        reset = conn.execute("UPDATE approvals SET decision='pending', decision_timestamp=NULL, decided_by=NULL, "
                             "revision=revision+1, telegram_message_id=NULL, expires_at=NULL WHERE run_id=?",
                             (run_id,))
        if reset.rowcount:
            conn.execute("DELETE FROM settings WHERE key IN (?,?)",
                         (REVIEW_STALE_PREFIX + run_id, REVIEW_CLAIM_PREFIX + run_id))
            conn.execute("INSERT OR REPLACE INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
                         (REVIEW_RESET_PREFIX + run_id, "waiting", _now()))

    def begin_resume(self, run_id: str) -> str:
        """Recheck under the write lock before clearing a decision. Return a reason if the worker lost the race."""
        from . import version_review
        with self._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if problem := version_review.resume_problem(conn, run_id):
                return problem
            claimed = conn.execute(
                "UPDATE runs SET status='producing', updated_at=?, error=NULL WHERE run_id=? "
                "AND status IN ('failed','timed_out','producing') AND NOT EXISTS ("
                "SELECT 1 FROM runs n WHERE n.topic_id=runs.topic_id AND n.rowid>runs.rowid "
                "AND n.status<>'waiting_research')", (_now(), run_id))
            if not claimed.rowcount:
                return "This run changed before it could resume. Open the current video."
            self._reset_approval(conn, run_id)
            return ""

    def get_approval(self, run_id: str) -> Optional[Dict[str, Any]]:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM approvals WHERE run_id = ?", (run_id,)).fetchone()
        return dict(row) if row else None

    def list_pending_approvals(self) -> List[Dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute("SELECT a.run_id, a.topic_id, a.created_at, a.telegram_message_id, a.revision, "
                                f"a.expires_at, r.script_payload_json {_PENDING_REVIEWS} ORDER BY a.rowid DESC",
                                (REVIEW_STALE_PREFIX,)).fetchall()
        return [
            {
                "run_id": r["run_id"],
                "topic_id": r["topic_id"],
                "created_at": r["created_at"],
                "telegram_message_id": r["telegram_message_id"],
                "revision": r["revision"],   # the delivery the sweep may mark stale, and only it (QF-191)
                "expires_at": r["expires_at"],
                "script_payload": json.loads(r["script_payload_json"] or "{}"),
            }
            for r in rows
        ]

    # ------------------------------------------------------------ publications
    def record_publication(self, topic_id: str, run_id: str, channel: str, status: str,
                           response_payload: dict[str, Any]) -> int:
        """Writes a receipt; returns its id."""
        with self._conn() as conn:
            return int(conn.execute("""
            INSERT INTO publications (topic_id, run_id, channel, status, response_payload_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """, (topic_id, run_id, channel, status, meta_tokens(json.dumps(response_payload, default=str)),
                  _now())).lastrowid or 0)

    def settle_receipt(self, receipt: int, status: str, response_payload: dict[str, Any]) -> None:
        """The answer to an upload whose receipt was written before it was sent; the receipt keeps its date."""
        with self._conn() as conn:
            conn.execute("UPDATE publications SET status = ?, response_payload_json = ? WHERE id = ?",
                         (status, meta_tokens(json.dumps(response_payload, default=str)), receipt))
            if status == "failed":
                retry = conn.execute("SELECT run_id FROM publications WHERE id=? AND channel='reel-retry'",
                                     (receipt,)).fetchone()
                if retry:
                    from . import version_review
                    version_review.later_failure(conn, retry["run_id"])

    def record_upkeep(self, topic_id: str, run_id: str, channel: str, status: str, response_payload: dict[str, Any]):
        """The receipt of work on a post that is already out: its cover, its captions, its thumbnail. `channel` is one
        of topic_policy.UPKEEP_CHANNELS, which every reader of "when was this posted" leaves out (rc100). `status` may
        be "pending": YouTube has not taken the cover yet (short_cover.outcome)."""
        from .topic_policy import UPKEEP_CHANNELS
        if channel not in UPKEEP_CHANNELS:
            raise ValueError(f"{channel} is not in topic_policy.UPKEEP_CHANNELS")
        self.record_publication(topic_id, run_id, channel, status, response_payload)

    # A video's own receipts: every channel but the companions ("upload-post:carousel", "facebook:cover", ...), the dry
    # run and the coordinator's placeholder. One run counts once whatever the number of platforms or retries. A
    # published documentary (its upload goes through upload-post too) counts each of its movements once: the
    # track was heard in a published video, which is what a published use means.
    REEL_RECEIPT_EXCLUDED = ("dry-run", "coordinator")

    def record_music_selection(self, run_id: str, tracks: list[dict[str, Any]]) -> None:
        """The library tracks (each {"file", "sha256", "mood"}) this run's bed was made from, replacing what an
        earlier bed of the same run recorded (one transaction). An empty list clears it (drone, generated score)."""
        now = _now()
        with self._conn() as conn:
            conn.execute("DELETE FROM music_selections WHERE run_id = ?", (run_id,))
            for position, track in enumerate(tracks):
                conn.execute("INSERT OR IGNORE INTO music_selections (run_id, file, sha256, mood, position, recorded_at)"
                             " VALUES (?, ?, ?, ?, ?, ?)",
                             (run_id, track["file"], track.get("sha256"), track.get("mood"), position, now))

    MUSIC_BACKFILL_KEY = "music_selections_backfilled"

    def backfill_music_selections(self, output_dir: Path) -> int:
        """Once per database (QF-84): the selection of every run made before music_selections existed, read from
        its folder's music_selection.json (library tracks only), so a Reel published before this release, or one
        waiting for review at the release, counts its track once its receipts say so. A run that already has rows,
        or no readable selection, is left alone; nothing is ever counted from the old `uses`. Returns the runs filled."""
        from .credits import sha256_file
        if self.get_setting(self.MUSIC_BACKFILL_KEY):
            return 0
        with self._conn() as conn:
            runs = [r["run_id"] for r in conn.execute(
                "SELECT run_id FROM runs WHERE run_id NOT IN (SELECT run_id FROM music_selections)")]
        filled = 0
        for run_id in runs:
            try:
                music = json.loads((Path(output_dir) / run_id / "music_selection.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(music, dict) or music.get("source") != "library":
                continue
            tracks = [t for t in music.get("tracks") or [] if isinstance(t, dict) and t.get("file")] or (
                [{"file": music["file"], "mood": music.get("mood"), "path": music.get("path")}] if music.get("file") else [])
            rows = [{"file": t["file"], "mood": t.get("mood"),
                     "sha256": (sha256_file(Path(t["path"])) or None) if t.get("path") else None} for t in tracks]
            if rows:
                self.record_music_selection(run_id, rows)
                filled += 1
        self.set_setting(self.MUSIC_BACKFILL_KEY, _now())
        return filled

    def music_published_uses(self) -> dict[str, int]:
        """Published uses per library file: the runs whose bed used it and whose video (a Reel, or a documentary:
        each of its movements) has a confirmed publication (status 'published' on a video channel, a retry or a
        human's posted confirmation). Picks, renders, dry runs,
        simulated, failed, unknown, scheduled, rejected and regenerated runs count nothing; a retry or a second
        platform of the same Reel does not count twice. Derived at read time, so there is no counter to drift."""
        excluded = self.REEL_RECEIPT_EXCLUDED
        with self._conn() as conn:
            rows = conn.execute(f"""
            SELECT m.file AS file, COUNT(DISTINCT m.run_id) AS n FROM music_selections m
            WHERE EXISTS (SELECT 1 FROM publications p WHERE p.run_id = m.run_id AND p.status = 'published'
                          AND p.channel NOT LIKE '%:%' AND p.channel NOT IN ({','.join('?' * len(excluded))}))
            GROUP BY m.file""", excluded).fetchall()
        return {r["file"]: int(r["n"]) for r in rows}

    def list_publications(self, run_id: str) -> List[Dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM publications WHERE run_id = ? ORDER BY id", (run_id,)).fetchall()
        return [dict(r) for r in rows]

    # --------------------------------------------------------- scheduled posts
    def add_scheduled_post(self, run_id: str, kind: str, due_at: Optional[str], files: List[str],
                           status: str = "pending", detail: dict[str, Any] | None = None) -> int:
        now = _now()
        with self._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            from . import booked_version
            if kind in booked_version.KINDS and booked_version.blocked(conn, run_id):
                raise ValueError(booked_version.PAUSED)
            self._check_topic_booking(conn, run_id, kind, due_at, status)
            cur = conn.execute("""
            INSERT INTO scheduled_posts (run_id, kind, due_at, status, files_json, detail_json, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)""", (run_id, kind, due_at, self._as_kept(kind, status), json.dumps(files),
                                                 json.dumps(detail) if detail else None, now, now))
            if kind == "reel" and status == "failed":
                from . import version_review
                version_review.later_failure(conn, run_id)
            return cur.lastrowid

    def update_scheduled_post(self, post_id: int, status: str, due_at: Optional[str] = None,
                              detail: Optional[Dict[str, Any]] = None, files: list[str] | None = None,
                              expect: str | None = None, expect_due: str | None = None,
                              settings: dict[str, str] | None = None,
                              when: Callable[[sqlite3.Connection], bool] | None = None,
                              owner: str | None = None) -> bool | None:
        """`files`: the post's image files, when they are drawn after booking (a carousel at its slot, QF-81).
        `expect`: the status the caller read; the write applies only while the booking still has it, in the same
        statement (QF-69: a pass that read a booking, then wrote "pending" over it after the operator cancelled it,
        brought the cancelled Reel back to be posted). With `expect`, returns whether it applied (None without it, as
        before). `settings`: written with it, or not at all (a correction of its slides: src/slide_fix.py). `when`:
        asked inside the transaction; the write applies only when it says so."""
        with self._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT run_id, kind, due_at, status, detail_json FROM scheduled_posts "
                               "WHERE id = ?", (post_id,)).fetchone()
            if row is None or (expect is not None and self._as_read(row["status"]) != expect):
                return False if expect is not None else None
            from . import booked_version
            if (booked_version.mismatched(conn, post_id, row["run_id"], owner)
                    or (row["kind"] in booked_version.KINDS and booked_version.held(conn, row["run_id"]))):
                return False
            expired = row["kind"] in booked_version.KINDS and booked_version.missed(row)
            if expired and not booked_version.rebooking(row, status, due_at):
                return False
            if expect_due is not None and (row["due_at"] or "") != expect_due:   # QF-197: moved since it was read
                return False
            if when is not None and not when(conn):
                return False
            if due_at and due_at != row["due_at"]:   # a move; a status change on its own day is never refused
                self._check_topic_booking(conn, row["run_id"], row["kind"], due_at, status)
            if status == "posting" and row["kind"] in booked_version.KINDS:
                run = row["run_id"]
                if booked_version.blocked(conn, run) or not booked_version.approved(conn, self, run):
                    return False
            if row["kind"] == "reel" and row["status"] == "blocked" and status == "pending":
                if not booked_version.approved(conn, self, row["run_id"]):
                    return False
                if expired and not booked_version.rebooking(row, status, due_at):
                    return False
            cur = conn.execute("""
            UPDATE scheduled_posts SET status = ?, due_at = COALESCE(?, due_at),
                   detail_json = COALESCE(?, detail_json), files_json = COALESCE(?, files_json),
                   updated_at = ? WHERE id = ? AND status = ?""",
                         (self._as_kept(row["kind"], status), due_at,
                          json.dumps(detail, default=str) if detail is not None else None,
                          json.dumps(files) if files is not None else None, _now(), post_id, row["status"]))
            if cur.rowcount == 1 and row["kind"] == "reel" and status == "failed":
                from . import version_review
                version_review.later_failure(conn, row["run_id"])
            if expired and cur.rowcount == 1 and status == "pending" and due_at:
                booked_version.rebook_followers(conn, self, row["run_id"], due_at, _now())
            if settings and cur.rowcount == 1:
                conn.executemany("INSERT OR REPLACE INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
                                 [(key, value, _now()) for key, value in settings.items()])
            return cur.rowcount == 1 if expect is not None else None

    # A booked Facebook gallery (src/fb_gallery.py) is kept under a status of its own and read and written as
    # "pending". A release without galleries never posts one, and after a rollback its release gate counts every due
    # "pending" booking as busy, so one such row would have refused every later install.
    GALLERY_KIND, GALLERY_BOOKED = "fb_gallery", "gallery"

    @classmethod
    def _as_kept(cls, kind: str, status: str) -> str:
        return cls.GALLERY_BOOKED if kind == cls.GALLERY_KIND and status == "pending" else status

    @classmethod
    def _as_read(cls, status: str) -> str:
        return "pending" if status == cls.GALLERY_BOOKED else status

    OPEN_BOOKING_STATUSES = ("pending", "waiting", "blocked")   # a booking nothing has posted yet, as it is read
    _OPEN_KEPT = (*OPEN_BOOKING_STATUSES, GALLERY_BOOKED)       # the same, as the table keeps them
    POSTING_RUN_STATUSES = ("publishing", "published", "publish_unknown")   # an upload has begun, or has ended

    def cancel_reel_bookings(self, run_id: str, reason: str = "cancelled by the operator",
                             follower_reason: str | None = None, *,
                             replacement: dict[str, Any] | None = None) -> int | None:
        """Cancels a Reel's open bookings (its carousel and TikTok cross-post with it) in one transaction,
        only while nothing of it has begun to post: the run is not publishing, published or of unknown outcome, and
        no publication of it is recorded as published or unknown (QF-69). A run waiting in its slot ("scheduled") is
        a post candidate again ("simulated"). For a replacement, verify the accepted cancellation and send the
        episode back for regeneration atomically. Return None if the plan changed or posting began, else the count.
        `follower_reason`: the reason written on its carousel and TikTok (default `reason`),
        so a follower cancelled with its Reel is told apart from one cancelled alone (cand14 review S1: Cancel Reel
        wrote "cancelled by the operator" on the TikTok too, and Post for real never booked the approved TikTok).
        A cancel that read the booking and then wrote "cancelled" over it marked a Reel that was being posted as
        cancelled and "a post candidate again"."""
        open_marks = ",".join("?" * len(self._OPEN_KEPT))
        posting_marks = ",".join("?" * len(self.POSTING_RUN_STATUSES))
        with self._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            from . import booked_version
            if booked_version.held(conn, run_id):
                return None
            if replacement is not None and replacement != booked_version.remedy(self, run_id, conn=conn):
                return None
            run = conn.execute("SELECT status FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            if run is not None and run["status"] in self.POSTING_RUN_STATUSES:
                return None
            # a Short found public before its Reel ("early": short_upload) does not make the Reel posted, nor does work
            # on that Short: its cover, set while the Reel still waits
            from .topic_policy import UPKEEP_CHANNELS
            independent = (*UPKEEP_CHANNELS, "upload-post:fb_text", "upload-post:fb_photo")
            if conn.execute("SELECT 1 FROM publications WHERE run_id = ? AND status IN ('published', 'unknown') "
                            f"AND COALESCE(channel, '') NOT IN ({','.join('?' * len(independent))}) "
                            "AND NOT (COALESCE(channel, '') = 'youtube-shorts' AND "
                            "COALESCE(response_payload_json, '') LIKE "
                            "'%\"early\": true%')", (run_id, *independent)).fetchone():
                return None
            if conn.execute("SELECT 1 FROM scheduled_posts WHERE run_id = ? AND kind = 'reel' AND status IN "
                            "('published', 'unknown')", (run_id,)).fetchone():
                return None
            # a Facebook text post booked from the run's facts (QF-151) is a post of its own: it stands. A carousel held
            # for a correction of its slides (src/slide_fix.py) goes too: it was booked with the Reel
            cur = conn.execute(f"""UPDATE scheduled_posts SET status = 'cancelled',
                detail_json = CASE WHEN kind = 'reel' THEN ? ELSE ? END, updated_at = ?
                WHERE run_id = ? AND kind IN ('reel', 'carousel', 'tiktok') AND (status IN ({open_marks}) OR
                (kind = 'carousel' AND status = 'failed' AND detail_json LIKE '%"correcting": {{%'))""",
                               (json.dumps({"reason": reason}), json.dumps({"reason": follower_reason or reason}),
                                _now(), run_id, *self._OPEN_KEPT))
            if replacement is not None:
                booked_version.send_back(conn, run_id, replacement)
            elif run is not None and run["status"] == "scheduled":
                conn.execute(f"UPDATE runs SET status = 'simulated', updated_at = ? WHERE run_id = ? "
                             f"AND status NOT IN ({posting_marks})", (_now(), run_id, *self.POSTING_RUN_STATUSES))
            return cur.rowcount

    POSTING_BOOKING = "posting"   # a carousel or card booking whose upload has begun (QF-69b): never cancelled

    def cancel_photo_booking(self, post_id: int, reason: str = "cancelled by the operator",
                             *, owner: str | None = None) -> bool | None:
        """Cancels one booking other than a Reel's in one statement, only while it is still open (QF-69b). True when
        it cancelled; None when it refused because its upload has begun ("posting") or ended (published or of
        unknown outcome); False when it was already settled otherwise (cancelled, failed, expired, gone). The poster
        claims the booking ("posting") by compare-and-set just before it uploads, so the two are serialized by the
        database: a cancel before the claim wins and nothing is uploaded; a cancel after it is refused. QF-69b: the
        cancel wrote "cancelled" unconditionally, so a booking cancelled during the pass or while its frames were
        being uploaded still posted, was recorded "published", and the operator had been told "cancelled"."""
        open_marks = ",".join("?" * len(self._OPEN_KEPT))
        with self._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT status, run_id, kind FROM scheduled_posts WHERE id = ?",
                               (int(post_id),)).fetchone()
            from . import booked_version
            if row is None or booked_version.mismatched(conn, post_id, row["run_id"], owner):
                return False
            if row["status"] in (self.POSTING_BOOKING, "published", "unknown"):
                return None
            if row["kind"] in booked_version.KINDS and booked_version.held(conn, row["run_id"]):
                return None
            cur = conn.execute(f"""UPDATE scheduled_posts SET status = 'cancelled', detail_json = ?, updated_at = ?
                WHERE id = ? AND status IN ({open_marks})""",
                               (json.dumps({"reason": reason}), _now(), int(post_id), *self._OPEN_KEPT))
            return cur.rowcount == 1

    def booking_open(self, post_id: int, due: str | None = None, owner: str | None = None) -> bool:
        """True while the booking has not been cancelled, posted or settled (QF-69: the poster checks it under the
        run's upload lock, so a booking cancelled after the pass read it is never posted), nor moved from `due`."""
        marks = ",".join("?" * len(self._OPEN_KEPT))
        with self._conn() as conn:
            from . import booked_version
            row = conn.execute(f"SELECT run_id, kind, status, detail_json FROM scheduled_posts "
                               f"WHERE id = ? AND status IN ({marks}) "
                               "AND (? IS NULL OR due_at = ?)",
                               (int(post_id), *self._OPEN_KEPT, due, due)).fetchone()
            return bool(row and (not owner or owner == row["run_id"])
                        and (row["kind"] not in booked_version.KINDS or
                             not (booked_version.held(conn, row["run_id"]) or booked_version.missed(row))))

    def list_scheduled_posts(self, statuses: tuple = ("pending", "waiting"), run_id: Optional[str] = None) -> List[Dict[str, Any]]:
        args: List[Any] = [*statuses, *([self.GALLERY_BOOKED] if "pending" in statuses else [])]
        q = f"SELECT * FROM scheduled_posts WHERE status IN ({','.join('?' * len(args))})"
        if run_id:
            q += " AND run_id = ?"
            args.append(run_id)
        with self._conn() as conn:
            rows = conn.execute(q + " ORDER BY COALESCE(due_at, '9999'), id", args).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["status"] = self._as_read(d["status"])
            d["files"] = json.loads(d.pop("files_json") or "[]")
            d["detail"] = json.loads(d.pop("detail_json") or "{}")
            out.append(d)
        return out

    def _mirror_history_to_json(self):
        """Human-readable, read-only mirror at data/topics/history.json (written atomically)."""
        history = [
            {k: t[k] for k in ("id", "title", "status", "times_published", "last_run_id", "updated_at")}
            for t in self.list_all_topics()
        ]
        target = self.topic_bank_file.parent / "history.json"
        tmp = target.with_suffix(".json.tmp")
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"history": history}, f, indent=2)
            os.replace(tmp, target)
        except OSError as e:
            log.warning("Could not write history mirror: %s", e)

    # ------------------------------------------------------------ alerts & issues
    def record_alert(self, text: str, message_id: Optional[int] = None, kind: str = "persistent", expires_at: Optional[str] = None) -> int:
        now = _now()
        with self._conn() as conn:
            cur = conn.execute("""
            INSERT INTO alerts (message_id, text, kind, expires_at, purged, created_at)
            VALUES (?, ?, ?, ?, 0, ?)
            """, (message_id, text, kind, expires_at, now))
            return cur.lastrowid

    def get_expired_alerts(self, now: Optional[str] = None) -> List[Dict[str, Any]]:
        now = now or _now()
        with self._conn() as conn:
            rows = conn.execute("""
            SELECT * FROM alerts WHERE purged = 0 AND expires_at IS NOT NULL AND expires_at <= ? AND message_id IS NOT NULL
            """, (now,)).fetchall()
            return [dict(r) for r in rows]

    def mark_alert_purged(self, alert_id: int):
        with self._conn() as conn:
            conn.execute("UPDATE alerts SET purged = 1 WHERE id = ?", (alert_id,))

    def list_recent_alerts(self, limit: int = 10) -> List[Dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute("""
            SELECT * FROM alerts ORDER BY id DESC LIMIT ?
            """, (limit,)).fetchall()
            return [dict(r) for r in rows]

    def list_known_message_ids(self) -> List[int]:
        """Returns all known Telegram message IDs recorded by the bot across alerts and approvals."""
        with self._conn() as conn:
            mids = set()
            try:
                for r in conn.execute("SELECT message_id FROM alerts WHERE message_id IS NOT NULL").fetchall():
                    mids.add(r[0])
            except Exception:
                pass
            try:
                for r in conn.execute("SELECT telegram_message_id FROM approvals WHERE telegram_message_id IS NOT NULL").fetchall():
                    mids.add(r[0])
            except Exception:
                pass
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "telegram_transport" in tables:
                for row in conn.execute("SELECT value FROM telegram_transport WHERE namespace='outbound'"):
                    mids.add(int(json.loads(row[0])))
            return sorted(mids, reverse=True)

    def record_issue(self, issue_id: str, critique: str, run_id: Optional[str] = None, user_id: Optional[str] = None, evidence_path: Optional[str] = None) -> Dict[str, Any]:
        now = _now()
        with self._conn() as conn:
            conn.execute("""
            INSERT INTO issues (id, run_id, critique, user_id, evidence_path, status, created_at)
            VALUES (?, ?, ?, ?, ?, 'open', ?)
            """, (issue_id, run_id, critique, str(user_id) if user_id else None, str(evidence_path) if evidence_path else None, now))
        return {"id": issue_id, "run_id": run_id, "critique": critique, "created_at": now}

    def resolve_issue(self, issue_id: str, diagnosis: str) -> bool:
        """Closes an open issue with what was found and done; an already closed one is left as it is."""
        with self._conn() as conn:
            return conn.execute("UPDATE issues SET status='fixed', diagnosis=? WHERE id=? AND status='open'",
                                (diagnosis, issue_id)).rowcount == 1

    def reopen_issue(self, issue_id: str, diagnosis: str) -> bool:
        """Takes back a close that was recorded with these words; one closed otherwise is left as it is."""
        with self._conn() as conn:
            return conn.execute("UPDATE issues SET status='open', diagnosis=NULL WHERE id=? AND status='fixed' "
                                "AND diagnosis=?", (issue_id, diagnosis)).rowcount == 1

    def count_issues(self, status: str) -> int:
        with self._conn() as conn:
            return conn.execute("SELECT COUNT(*) FROM issues WHERE status=?", (status,)).fetchone()[0]

    def list_open_issues(self) -> List[Dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM issues WHERE status = 'open' ORDER BY created_at DESC").fetchall()
            return [dict(r) for r in rows]

    # ------------------------------------------------------------ audit log & telegram media cache
    def agent_until(self) -> float | None:
        """When an agent's marked session ends (control.agent_session), or None while there is none."""
        try:
            until = float(self.get_setting(AGENT_SESSION) or 0)
        except (TypeError, ValueError):
            return None
        return until if until > time.time() else None

    def record_audit_event(self, user_id: str, username: Optional[str] = None, action: str = "command",
                           payload: Optional[str] = None, status: str = "allowed",
                           chat_id: Optional[str] = None, event_type: Optional[str] = None, **kwargs: Any) -> int:
        act = event_type or action
        now = _now()
        username = "agent" if self.agent_until() else username   # rc92: its taps are counted apart from the operator's
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO audit_log (user_id, username, action, payload, status, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (str(user_id), username or "", act, payload or "", status, now)
            )
            return cur.lastrowid

    def list_audit_logs(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]

    def get_cached_telegram_media(self, cache_key: str) -> Optional[str]:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT file_id FROM telegram_media_cache WHERE cache_key = ?", (cache_key,)
            ).fetchone()
            return row["file_id"] if row else None

    def set_cached_telegram_media(self, cache_key: str, file_id: str, file_type: str = "photo") -> None:
        now = _now()
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO telegram_media_cache (cache_key, file_id, file_type, updated_at) "
                "VALUES (?, ?, ?, ?) ON CONFLICT(cache_key) DO UPDATE SET "
                "file_id = excluded.file_id, file_type = excluded.file_type, updated_at = excluded.updated_at",
                (cache_key, file_id, file_type, now)
            )

    # ------------------------------------------------------------ Telegram v2 Card Store & CAS
    def put_telegram_card(self, card_id: str, topic_id: int, message_id: int, card_kind: str,
                          payload: Dict[str, Any], expires_at: Optional[str] = None,
                          revision: int = 1, *, conn=None) -> Dict[str, Any]:
        """Stores or replaces a live card representation in SQLite."""
        now = _now()
        payload_json = json.dumps(payload, ensure_ascii=False)
        with (self._conn() if conn is None else nullcontext(conn)) as conn:
            row = conn.execute("""
                INSERT INTO telegram_cards (card_id, topic_id, message_id, revision, card_kind, payload, expires_at, updated_at, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(card_id) DO UPDATE SET
                    topic_id = excluded.topic_id,
                    message_id = excluded.message_id,
                    revision = excluded.revision,
                    card_kind = excluded.card_kind,
                    payload = excluded.payload,
                    expires_at = excluded.expires_at,
                    updated_at = excluded.updated_at
                RETURNING *
            """, (card_id, int(topic_id), int(message_id), int(revision), card_kind, payload_json, expires_at, now, now)).fetchone()
        return {**dict(row), "payload": json.loads(row["payload"])}

    def get_telegram_card(self, card_id: str) -> Optional[Dict[str, Any]]:
        """Fetches a card record with deserialized payload."""
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM telegram_cards WHERE card_id = ?", (card_id,)).fetchone()
            if not row:
                return None
            data = dict(row)
            try:
                data["payload"] = json.loads(data["payload"])
            except Exception:
                pass
            return data

    def list_telegram_cards(self, topic_id: Optional[int] = None, card_kind: Optional[str] = None) -> List[Dict[str, Any]]:
        """Lists cards, optionally filtered by topic or card kind."""
        query = "SELECT * FROM telegram_cards WHERE 1=1"
        params = []
        if topic_id is not None:
            query += " AND topic_id = ?"
            params.append(int(topic_id))
        if card_kind is not None:
            query += " AND card_kind = ?"
            params.append(card_kind)
        query += " ORDER BY updated_at DESC"
        with self._conn() as conn:
            rows = conn.execute(query, tuple(params)).fetchall()
            results = []
            for r in rows:
                d = dict(r)
                try:
                    d["payload"] = json.loads(d["payload"])
                except Exception:
                    pass
                results.append(d)
            return results

    def delete_telegram_card(self, card_id: str) -> bool:
        """Deletes a card record from the store."""
        with self._conn() as conn:
            cur = conn.execute("DELETE FROM telegram_cards WHERE card_id = ?", (card_id,))
            return cur.rowcount > 0

    def sweep_expired_telegram_cards(self, max_age_hours: float = 40.0) -> List[Dict[str, Any]]:
        """Remove expired cards. A review pair ages from its latest delivery or decision."""
        from datetime import timedelta
        now_dt = datetime.now(timezone.utc)
        now_str = now_dt.isoformat()
        cutoff_str = (now_dt - timedelta(hours=max_age_hours)).isoformat()
        with self._conn() as conn:
            # The clean chat's layout rows (kind "layout", UI-01) are never swept: their panels are re-posted
            # in order before 48 h instead, and a swept row would leave its message in the chat.
            rows = conn.execute("""
                DELETE FROM telegram_cards
                WHERE card_kind <> 'layout'
                  AND ((expires_at IS NOT NULL AND expires_at <= ?)
                   OR julianday(CASE WHEN card_kind = 'review_pair' THEN updated_at ELSE created_at END, 'auto')
                      <= julianday(?))
                RETURNING *
            """, (now_str, cutoff_str)).fetchall()
            expired = []
            for r in rows:
                d = dict(r)
                try:
                    d["payload"] = json.loads(d["payload"])
                except Exception:
                    pass
                expired.append(d)
            return expired
