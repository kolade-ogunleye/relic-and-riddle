"""Every way something can go wrong that the bot tells by itself: when and where the operator learns of it, on one tree.

    python fault_paths.py <root of the code> <result.json>     (each release in its own process)
    python fault_paths.py compare <before.json> <after.json>   (prints the table; fails when anything is heard later)

Each fault is told by the release's own sender with a stand-in for Telegram, a database of its own and a clock of its
own: at once, again 7 hours later, and again the next day at the same time, as a fault that lasts is told. A sender
that is a function inside the daemon is read from the source (its words, key and loudness) and told through the same
bot. For each telling: "rings", "card" (it stands on the pinned card), or "record" (only in What happened). The network
is closed."""
import ast
import json
import os
import pathlib
import re
import socket
import sys
import tempfile
import time

ORDER = {"rings": 0, "card": 1, "record": 2, "nothing": 3}
HOURS = (0, 7, 24)
# What the operator approved as quiet although it rang (FINAL.md section 5, MESSAGES.md), and what tells it instead
APPROVED_QUIET = {
    "another run was still going": "pinned card: the daily run starts when that one ends; too late for it rings",
    "a version changed files this computer keeps": "What happened; it is for the repairer",
    "updates were not installed": "pinned card (test bot only: production cannot install them)",
    "the facts of a topic were not found at night": "pinned card; its run looks again and rings if it stops",
    "a batch stopped after two equal failures": "pinned card; each failed episode has rung",
    "the topic you asked for has too few pictures": "answered on the page where you asked (step 3), and pinned card",
    "a tap that only opened a page was lost": "What happened; nothing was changed by it",
    "the bot was off, nothing was missed": "pinned card; what was missed has its own ring",
}


def compare(before: dict, after: dict) -> int:
    late = 0
    print("| Fault | Before (at once / +7 h / next day) | Now | Heard later? |\n|---|---|---|---|")
    for name, old in before.items():
        new = after.get(name) or ["missing"] * len(old)
        worse = any(ORDER.get(n, 9) > ORDER[o] for o, n in zip(old, new, strict=True))
        # one matter rings once: the same fault told again while it stands on the card is not heard later
        same = old[0] == "rings" == new[0] and all(n in ("rings", "card") for n in new)
        note = "no"
        if worse and not same:
            note = APPROVED_QUIET.get(name, "")
            late += not note
            note = f"by the approved rule: {note}" if note else "**YES**"
        elif worse:
            note = "no: rung once, stands on the card"
        print(f"| {name} | {' / '.join(old)} | {' / '.join(new)} | {note} |")
    print(f"\n{len(before)} fault paths; heard later without an approval: {late}.")
    return 1 if late or set(before) - set(after) else 0


if sys.argv[1] == "compare":
    sys.exit(compare(*(json.loads(pathlib.Path(p).read_text(encoding="utf-8")) for p in sys.argv[2:4])))

ROOT, OUT = pathlib.Path(sys.argv[1]).resolve(), pathlib.Path(sys.argv[2]).resolve()
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
os.chdir(ROOT)
os.environ["RELIC_IGNORE_ENV_FILE"] = str(ROOT / ".env")   # no settings file is read, as in the tests


def _closed(*a, **k):
    raise OSError("the network is closed in this harness")


socket.socket.connect = socket.create_connection = _closed

from datetime import UTC, datetime, timedelta  # noqa: E402
from types import SimpleNamespace  # noqa: E402

import main  # noqa: E402
from src import config, control, notice_conditions, provider_status  # noqa: E402
from src import notifications as notes  # noqa: E402
from src.db import PipelineDatabase  # noqa: E402
from src.telegram_bot import TelegramApprovalBot  # noqa: E402

config.TELEGRAM_CLEAN_CHAT = True
config.TIMEZONE = "America/Edmonton"
START = datetime(2026, 12, 24, 15, 0, tzinfo=UTC).timestamp()
REAL_TIME = time.time
SOURCE = {p: (ROOT / p).read_text(encoding="utf-8") for p in ("main.py", "src/telegram_bot.py")}


class World:
    """One database, one bot, one clock."""

    def __init__(self):
        self.dir = pathlib.Path(tempfile.mkdtemp(prefix="faults-"))
        bank = self.dir / "bank.json"
        bank.write_text(json.dumps({"topics": [{"id": f"t{i}", "title": f"Topic {i}", "hook": "h", "location": {
            "name": "X", "country": "Y"}} for i in range(1, 6)]}), encoding="utf-8")
        self.now = START
        time.time = lambda: self.now
        self.db = PipelineDatabase(self.dir / "f.db", topic_bank_file=bank)
        self.bot = TelegramApprovalBot(db=self.db, bot_token="", chat_id="", approver_ids=set())
        self.bot.layout.kick = lambda: None
        self.bot.layout.clock = lambda: self.now
        self.owner = SimpleNamespace(db=self.db, _alert=lambda text, **k: notes.say(self.bot.notify, text, **k))

    def run(self, run_id="r1", status="failed", topic="t1", error="It stopped: no answer", video=True, age=3600.0):
        self.db.create_run(run_id, topic, content_format="reel")
        self.db.update_run(run_id, status, error=error, **({"master_video_path": str(self.dir / "v.mp4")} if video else {}))
        with self.db._conn() as conn:
            at = datetime.fromtimestamp(self.now - age, UTC).isoformat()
            conn.execute("UPDATE runs SET created_at = ?, updated_at = ? WHERE run_id = ?", (at, at, run_id))
        return run_id


CALLS = [(node, ast.unparse(node)[:1500]) for text in SOURCE.values() for node in ast.walk(ast.parse(text))
         if isinstance(node, ast.Call) and node.args
         and ast.unparse(node.func).split(".")[-1] in ("notify", "say", "_notice")]


def read_call(marker: str):
    """The sender whose words hold `marker`, from the source: its first words, and its fixed key and loudness."""
    def fixed(value):
        if isinstance(value, ast.JoinedStr):
            return "".join(v.value if isinstance(v, ast.Constant) else "x" for v in value.values)
        if isinstance(value, ast.BinOp):
            return (fixed(value.left) or "") + (fixed(value.right) or "x")
        if isinstance(value, ast.IfExp):   # the second case: the one with no run of its own
            return fixed(value.orelse)
        if isinstance(value, (ast.Name, ast.Attribute)):   # a name of the module that holds the key
            try:
                return str(eval(ast.unparse(value), vars(main)))  # noqa: S307 - our own source, a plain name
            except (NameError, AttributeError):
                return None
        return value.value if isinstance(value, ast.Constant) else None
    node = next((n for n, said in CALLS if re.search(marker, said)), None)
    if node is None:
        raise LookupError(marker)
    kw = {k.arg: fixed(k.value) for k in node.keywords if k.arg in ("group", "section", "key")}
    if any(k.arg == "actions" for k in node.keywords):
        kw["actions"] = [{"text": "Open", "callback_data": "cstat:"}]
    words = next((fixed(a) for a in ast.walk(node) if isinstance(a, (ast.JoinedStr, ast.Constant))
                  and isinstance(fixed(a), str) and "<b>" in fixed(a)), "⚠️ <b>Said</b>")
    return words.split("</b>")[0] + "</b>\n\nThe same words.", {k: v for k, v in kw.items() if v}


def told_by_source(marker):
    words, kw = read_call(marker)

    def tell(w):
        notes.say(w.bot.notify, words, **kw)
    return tell


def sync(w):
    notice_conditions.sync(w.db, w.now)


def with_run(**k):
    def tell(w):
        if not w.db.get_run("r1"):
            w.run(**k)
        sync(w)
    return tell


def patched(module, name, value, tell):
    def run(w):
        old = getattr(module, name)
        setattr(module, name, value(w) if getattr(value, "of_world", False) else value)
        try:
            tell(w)
        finally:
            setattr(module, name, old)
    return run


def preflight(w):
    co = object.__new__(main.PipelineCoordinator)
    co.db, co.telegram_bot = w.db, w.bot
    co.health_checker = SimpleNamespace(voice_fallback=None, run_all=lambda **k: {
        "all_passed": False, "details": {"ffprobe": {"required": True, "passed": False, "msg": "not found"}}})
    for name in ("warn_missing_geo_files", "warn_missing_raqm", "warn_shipped_changes", "ping_healthcheck"):
        setattr(main, name, lambda *a, **k: [])
    try:
        co.run_cycle()
    except main.PreflightRefused:
        pass


def progress_card_ends(w):
    if not w.db.get_run("r1"):
        w.run()
    if w.now == START:
        w.bot._show_outcome = lambda *a: None
        w.bot._end_progress_panel(1, "r1", False, "no answer")
    sync(w)


def research(again):
    def tell(w):
        co = object.__new__(main.PipelineCoordinator)
        co.db, co.telegram_bot = w.db, w.bot
        co.topic_engine = SimpleNamespace(get_topic_by_id=w.db.get_topic_by_id)
        if again and not w.db.get_run("r1"):
            w.run(status="regenerate")
        co._waits_for_research(datetime.fromtimestamp(START, UTC) + timedelta(days=3),
                               w.db.get_topic_by_id("t1") if again else None, again="r1" if again else None)
    return tell


def off_over_the_daily_run(w):
    if w.now != START:
        return
    w.db.set_setting("daemon_schedule", json.dumps({"time": "09:20", "timezone": "America/Edmonton"}))
    w.now = START + 45 * 60   # 09:45 in Alberta: off since 09:00
    w.bot.layout.repost.back(START)
    w.now = START


def off_and_nothing_missed(w):
    if w.now != START:
        return
    w.db.set_setting("daemon_schedule", json.dumps({"time": "12:00", "timezone": "America/Edmonton"}))
    w.bot.layout.repost.back(START - 3600)


def taps(*names):
    def tell(w):
        import src.telegram_state as state
        state.interrupted = lambda *a: list(names) if w.now == START else []
        w.bot._say_interrupted_taps()
    return tell


def graph(w):
    from src import graph_watch
    day = datetime.fromtimestamp(START, UTC).date()
    graph_watch.findings = lambda today=None: [{"group": "g", "item": "Token (login)", "what": "expires",
                                                "when": day + timedelta(days=14), "days": 14, "stage": 14, "unknown": ""}]
    graph_watch.notify_due(w.db, w.bot)


def gemini(w):
    from src import provider_watch
    provider_watch.model_findings = lambda http: [{"setting": "GEMINI_API_KEY", "model": "m", "state": "missing", "code": "404"}]
    provider_watch.notify_models(w.db, w.bot)


def platform_name(w):
    from src import music
    config.unknown_monetised_platforms = lambda: ["insta"]
    music.monetised_setting_notice(w.bot)


def backups(w):
    from src import backup_health
    backup_health.health = lambda now_at=None: {"monitored": True, "line": "Last snapshot 40 h", "alerts": ["backup stale"]}
    backup_health.notify_stale(w.db, w.bot, now_at=datetime.fromtimestamp(w.now, UTC))


def disk(w):
    from src import asset_pipeline
    config.documentary_enabled = lambda: True
    asset_pipeline.documentary_space_short = lambda path=None: "3 GB free"
    asset_pipeline.documentary_space_notice(w.db, w.bot.notify)


def policy(w):
    change = SimpleNamespace(action_needed=True, area="Reels", date="2026-12-20", summary="s", impact="i", action="a",
                             source_url="https://example.org")
    if hasattr(main, "say_policy_watch"):
        main.say_policy_watch(w.db, w.bot, lambda: [change])
    else:
        from src import policy_watch
        w.bot.notify(policy_watch.digest_text([change]), group="info", key="policy:weekly")


def flaw(w):
    from src import maintenance
    maintenance.apply_allowed = lambda: False
    main.say_update_report(w.bot, maintenance.UpdatePlan(updates=[maintenance.Update("p", "1", "2", "security", ["CVE-1"])]))


def providers(w):
    provider_status.dashboard_lines = lambda: ["⛔ <b>ElevenLabs is unavailable</b> until 1 Jan: limit"]
    sync(w)


def empty_queue(w):
    with w.db._conn() as conn:
        conn.execute("UPDATE topics SET status = 'published'")
    sync(w)
    main.say_queue_empty(w.bot, {"detail": "every topic has been published"})
    sync(w)


def ready_topics(*counts):
    """So many topics are ready at each telling (the whole queue is six)."""
    def tell(w):
        n = counts[HOURS.index(round((w.now - START) / 3600))]
        control.ready_pools = lambda *a, **k: n
        if hasattr(control, "intakes"):
            control.intakes = lambda *a, **k: {f"t{i}": SimpleNamespace(ready=i <= n) for i in range(1, 7)}
        sync(w)
        quiet_conditions(w)
    return tell


def night_pictures(w):
    """rc92's gate: the nightly pass has no message of its own; the queue running empty says it."""
    try:
        told_by_source("key='photos-not-ready'")(w)
    except LookupError:
        ready_topics(2, 2, 2)(w)


def power_lost_after_the_start(w):
    if w.now != START:
        return
    w.db.set_setting("daemon_schedule", json.dumps({"time": "08:55", "timezone": "America/Edmonton"}))
    w.now = START + 20 * 60   # due 08:55 in Alberta; the power went at 09:00, with no run on record yet
    w.bot.layout.repost.back(START)
    w.now = START


def ended_before_its_record(daily):
    def tell(w):
        if hasattr(main, "say_run_not_begun"):
            main.say_run_not_begun(SimpleNamespace(db=w.db), w.bot, daily, "OSError: no space left", w.now)
    return tell


def another_run_until_too_late(w):
    if hasattr(main, "say_no_video"):
        main.say_no_video(w.db, w.bot, "Another run went on until it was too late.")
    else:
        told_by_source("[Aa]nother run was still")(w)


def whole_batch_stops(w):
    """A batch whose episodes all fail before they have a run, a new one each time: until it stops by itself."""
    main.reserve_batch(w.db, 9, lambda: "Started.", lambda: None)
    w.db.set_setting(main.BATCH_STARTED_KEY, datetime.now(UTC).isoformat())
    while main.batch_step(w.db, "failed", w.bot.notify, launched=True, error="RuntimeError: no answer"):
        notes.clear_pushes(w.db, [i["id"] for i in notes.open_items(w.db)])


def quiet_conditions(w):
    """The other conditions of a fresh database are not the fault being told."""
    provider_status.dashboard_lines = lambda: []
    control.ready_pools = lambda *a, **k: 5
    if hasattr(control, "intakes"):
        control.intakes = lambda *a, **k: {f"t{i}": SimpleNamespace(ready=True) for i in range(1, 9)}


FAULTS = {
    "a check stops every run (a tool, a key, the voice)": preflight,
    "no topic is ready when the run is due": empty_queue,
    "every topic waits for a timed-out review": lambda w: main.say_queue_empty(w.bot, {"detail": "timed-out review"}),
    "another run was still going": told_by_source("[Aa]nother run (was|is) still"),
    "another run went on until it was too late for today's video": another_run_until_too_late,
    "the daily run ended before it had a record": ended_before_its_record(True),
    "a run you asked for ended before it had a record": ended_before_its_record(False),
    "power lost just after the daily run's start": power_lost_after_the_start,
    "Wikipedia asked us to wait, no video": research(False),
    "a new version waits for Wikipedia": research(True),
    "the bot was off when the video was due": off_over_the_daily_run,
    "the bot was off, nothing was missed": off_and_nothing_missed,
    "a run failed": progress_card_ends,
    "a run failed after its video was made": patched(control, "_worth_resuming", lambda run: True, with_run()),
    "a new version did not start": with_run(status="regenerate"),
    "a run passed its time": lambda w: main.worker_deadline.notice_once(
        w.db, "r1", main.worker_deadline.deadline_notice("X", 90, "k"), w.bot.notify),
    "the process of a run crashed": lambda w: main.say_worker_crash(w.db, w.bot, 3, ["r1"]),
    "a run was cut off by a restart": lambda w: (w.db.get_run("r1") or w.run(), main.say_interrupted(w.db, w.bot, ["r1"])),
    "the checks stopped a video": told_by_source("key=f.gate:"),
    "a real run has no licensed voice": told_by_source("Held: "),
    "a re-render could not start": told_by_source(r"Re-render not started.*result\.get"),
    "a batch stopped after two equal failures": told_by_source("Batch (production )?stopped"),
    "a batch stopped, no episode of it had a record; a new batch each time": whole_batch_stops,
    "an episode of a batch failed before it began": told_by_source("Batch episode failed"),
    "the topic you asked for has too few pictures": told_by_source("key=f.not-ready:"),
    "few topics are ready": ready_topics(2, 2, 2),
    "two topics are ready, seven hours later none": ready_topics(2, 0, 0),
    "the next topics need pictures": night_pictures,
    "the facts of a topic were not found at night": told_by_source("key=f.fact-sheet:"),
    "a service is shut or at its limit": providers,
    "the voice licence is not checked": told_by_source("Voice licence"),
    "the voice is not the approved one": told_by_source("NARRATOR_KEY"),
    "the Facebook sign-in ends in 14 days": graph,
    "a writing model is retired": gemini,
    "a platform name in the settings is wrong": platform_name,
    "a backup is late": backups,
    "the disk is nearly full": disk,
    "a Meta rule asks you to act": policy,
    "a program part has a security flaw": flaw,
    "updates were not installed": told_by_source("Updates not applied: "),
    "the search for fixes stopped": told_by_source("(Improvement cycle failed|search for fixes stopped)"),
    "a version changed files this computer keeps": told_by_source("key='shipped-changed'"),
    "a tap that does something was lost": taps("cancelpost"),
    "a tap that only opened a page was lost": taps("cstat"),
    "posting met an error": lambda w: main.say_posting_error(w.db, w.bot, RuntimeError("no answer")),
    "a post is held": told_by_source("Still held at its slot"),
    "a post missed its time": told_by_source("Slot missed"),
    "a post failed": told_by_source("TikTok not posted</b>"),
    "a carousel is held": told_by_source("Carousel held"),
    "a Reel failed on a platform": told_by_source("Publish failed"),
    "nobody knows whether it was posted": told_by_source("Publish unconfirmed"),
    "a YouTube Short failed": told_by_source("YouTube Short failed"),
    "a voice without a licence was blocked": told_by_source("Blocked: unlicensed voice"),
    "TikTok was not booked": told_by_source("TikTok not booked"),
    "the check for repeats was skipped": told_by_source("Repeat check skipped"),
    "the credits page is not up": lambda w: notes.say(w.bot.notify, "⚠️ <b>Credits page not live</b>", section="needs",
                                                      group="needs", key="credits-page:r1"),
    "a review could not be sent": told_by_source("Review not sent"),
    "approved although it was blocked": told_by_source("Approved while its gate"),
    "no more new versions": lambda w: notes.say(w.bot.notify, "🔁 <b>Limit</b>", group="needs", section="needs",
                                                key="regen-limit:r1"),
}


def tell(name, sender) -> list[str]:
    w = World()
    if name != "a service is shut or at its limit":
        quiet_conditions(w)
    rang, real = [], notes.post

    def post(db, *a, **k):
        said = real(db, *a, **k)
        rang.append(said["push"])
        return said
    notes.post, heard = post, []
    try:
        for hours in HOURS:
            w.now = START + hours * 3600
            before = len(notes.recent(w.db, limit=500))
            rang.clear()
            sender(w)
            open_now = [i for i in notes.open_items(w.db) if i["dedupe_key"] != "cond:reviews"]
            stands = [i for i in open_now if i["section"] == "needs"] or open_now
            heard.append("rings" if any(rang) else "card" if stands else
                         "record" if len(notes.recent(w.db, limit=500)) > before or rang else "nothing")
            notes.clear_pushes(w.db, [i["id"] for i in open_now])
    finally:
        notes.post = real
    return heard


results = {name: tell(name, sender) for name, sender in FAULTS.items()}
time.time = REAL_TIME
OUT.write_text(json.dumps(results, indent=1, ensure_ascii=False), encoding="utf-8", newline="\n")
print(len(results), "fault paths written")
