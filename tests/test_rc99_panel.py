"""rc99: the pinned card as the operator read it on 27 December 2026, 15:10: "7 need you", and under Also waiting
"⏳ carousel · closes Tue 11:00" (which carousel?), "California Island · failed" (it was being made again), "Singing
Colossi · held" (its second booking had gone out) and a review that nobody could approve, counted as theirs."""
from datetime import UTC, datetime

import pytest

from src import control, message_table, notice_conditions, notifications as n, stock, telegram_layout
from tests.test_r3_panel_phone_2026_12_19 import also_waiting, clean_chat as clean_chat, lines_of
from tests.test_ui01e_review_panel import a_review

T0 = datetime(2026, 12, 27, 21, 10, tzinfo=UTC).timestamp()
HOUR = 3600.0
TUESDAY = datetime(2026, 12, 29, 17, 0, tzinfo=UTC).timestamp()


def _line(subject, title, due=None, emoji="❌", place="", more=1):
    item = {"id": 1, "subject": subject, "title": title, "due_at": due, "emoji": emoji, "place": place}
    line = n.plain(n.entry_line(1, [item] * more, T0))
    assert n.tg_len(line) <= n.LIST_LINE
    return line


def _run(db, run_id, status, topic=0, made=0.0):
    topic_id = db.list_all_topics()[topic]["id"]
    db.create_run(run_id, topic_id)
    db.update_run(run_id, status, script_payload={"title": run_id.title(), "topic_id": topic_id})
    with db._conn() as conn:
        conn.execute("UPDATE runs SET created_at = ? WHERE run_id = ?",
                     (datetime.fromtimestamp(T0 + made, UTC).isoformat(), run_id))


def _needs(db):
    return {i["dedupe_key"] for i in n.panel_items(db, T0)["needs"]}


def _post(db, run_id, kind, status):
    with db._conn() as conn:
        stamp = datetime.fromtimestamp(T0, UTC).isoformat()
        columns = {r[1] for r in conn.execute("PRAGMA table_info(scheduled_posts)")}
        row = {k: v for k, v in {"run_id": run_id, "kind": kind, "status": status, "due_at": stamp, "created_at": stamp,
                                 "updated_at": stamp}.items() if k in columns}
        return conn.execute(f"INSERT INTO scheduled_posts ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                            tuple(row.values())).lastrowid


# ------------------------------------------------------------------ 1: a line names its topic
@pytest.mark.parametrize("subject, place", [("Whispering Gallery of Gol Gumbaz", "Gol Gumbaz"),
                                            ("Whispering Gallery of Gol Gumbaz", "")])
def test_the_operators_line_names_gol_gumbaz_and_when_it_closes(subject, place):
    line = _line(subject, "Carousel waiting", TUESDAY, "⏳", place)
    assert line == f"1. 🖼 Gol Gumbaz · by {n.due_text(TUESDAY, T0, short=True)}"


@pytest.mark.parametrize("due", [None, T0 + 2 * HOUR, TUESDAY])
@pytest.mark.parametrize("more", [1, 3])
def test_no_line_loses_its_topic(db, due, more):
    from src import ideas
    from src.db import short_title
    names = [short_title(i["title"]) for i in ideas.catalogue()] + ["Supercalifragilisticexpialidocious", "Ur"]
    for title in ("Carousel waiting: a clear day between sensitive topics", "Production failed", "Carousel held",
                  "The new version did not start", "Did it post?"):
        for name in names:
            said = _line(name, title, due, more=more).partition(" ❌ ")[2]
            first = said.split(" · ")[0].removesuffix(f" ({more})").rstrip("…")
            assert len(first) >= 2 and first.casefold() in name.casefold(), (name, said)


def test_the_kind_is_said_where_there_is_room():
    assert _line("California Island", "Production failed") == "1. ❌ California Island · failed"
    assert _line("Singing Colossi of Memnon", "Carousel held", place="Colossi of Memnon"
                 ) == "1. ❌ Colossi of Memnon · held"
    line = _line("Underground City of Derinkuyu", "Carousel waiting", T0 + HOUR, "🖼")
    assert line.startswith("1. 🖼 Derinkuyu · closes ")


def test_the_quiet_line_and_the_ring_keep_the_name_too():
    item = {"id": 1, "subject": "Whispering Gallery of Gol Gumbaz", "emoji": "🖼", "updated_at": 1.0,
            "title": "A finished video can no longer be posted"}
    assert "Gol Gumbaz" in n.plain(n._wait_line(item))
    for more in (0, 1):
        said = telegram_layout.alert_text([item], more)
        assert "Gol" in said and len(said) <= 40, said


# ------------------------------------------------------------------ 2: the hourglass is work in progress
def test_a_deadline_has_its_own_mark_also_when_it_was_stored_with_the_hourglass(db):
    n.post(db, n.NEEDS, "top", "Run failed", "x", emoji="❌", subject="Top", now=T0, due_at=T0 + 60)
    n.post(db, n.NEEDS, "post-failed:29", "Carousel waiting", "x", emoji="⏳", subject="Petra", now=T0, due_at=TUESDAY)
    n.post(db, n.NEEDS, "research-wait", "This topic waits for Wikimedia", "x", emoji="⏳", now=T0)
    text = n.render(db, now=T0)[0]
    assert "⏳" not in text and also_waiting(text)[0].startswith("1. 🖼 Petra · ")
    assert also_waiting(text)[1].startswith("2. 🗓 ")


def test_no_message_the_bot_starts_says_working_unless_it_works():
    """Every hourglass in the code stands for something under way: a new one is looked at here."""
    import re
    from pathlib import Path
    root = Path(n.__file__).parents[1]
    at_work = ("Fetching", "Finding", "Progress", "The progress card", "being", "Making", "Show the progress",
               "Working", "uploading", "running", "{name(making", "checked again", "Booking its time", "Drawing both",
               "checks run once more",
               "<b>{html.escape(title)}", "called(job)", "html.escape(str(e))", "COUNTING_POOLS",
               "<b>{html.escape(name(making")
    found = []
    for path in [*(root / "src").glob("*.py"), root / "main.py"]:
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            code = line.split("  # ")[0]
            if re.search(r"[\"']⏳ ", code) and not any(w in code for w in at_work):
                found.append(f"{path.name}:{number} {line.strip()[:80]}")
    assert not found, found


# ------------------------------------------------------------------ 3: a failure that was overtaken
@pytest.mark.parametrize("key, title", [("fail:", "Production failed"), ("cond:late:", "The new version did not start"),
                                        ("gate:", "Its checks stopped it"), ("fact-starved:", "Too few facts")])
def test_a_failure_leaves_while_its_topic_is_made_again_and_is_back_if_that_fails(db, key, title):
    own = "regenerate" if key == "cond:late:" else "failed"
    _run(db, "night", own)
    n.post(db, n.NEEDS, f"{key}night", title, "x", emoji="❌", subject="California Island", run="night", now=T0)
    assert _needs(db) == {f"{key}night"} and n.needs_count(db, T0) == 1
    _run(db, "again", "producing", made=HOUR)
    assert _needs(db) == set() and n.needs_count(db, T0) == 0 and not n.pending_pushes(db)
    assert [i["dedupe_key"] for i in n.panel_items(db, T0)["info"]] == [f"{key}night"]     # still to be read
    for status in ("pending_approval", "regenerate", "rejected", "scheduled", "published"):
        db.update_run("again", status)
        assert _needs(db) == set(), status                     # it got as far as your review
    for status in ("failed", "timed_out", "cancelled"):
        db.update_run("again", status)
        assert _needs(db) == {f"{key}night"}, status


def test_the_operators_california_reviewed_since_and_made_again_now(db):
    _run(db, "night", "failed")
    _run(db, "noon", "regenerate", made=13 * HOUR)
    _run(db, "now", "producing", made=15 * HOUR)
    n.post(db, n.NEEDS, "fail:night", "Production failed", "x", emoji="❌", subject="California Island", run="night",
           now=T0)
    assert _needs(db) == set()
    db.update_run("now", "failed")                             # that one has its own message; the night is past
    assert _needs(db) == set()


def test_another_topics_run_or_an_older_one_overtakes_nothing(db):
    _run(db, "before", "published", made=-HOUR)
    _run(db, "night", "failed")
    _run(db, "other", "producing", topic=1, made=HOUR)
    n.post(db, n.NEEDS, "fail:night", "Production failed", "x", run="night", now=T0)
    assert _needs(db) == {"fail:night"}


def test_a_review_that_waits_is_not_overtaken_by_a_run_that_only_began(db):
    _run(db, "waits", "pending_approval")
    _run(db, "again", "producing", made=HOUR)
    n.post(db, n.NEEDS, "fail:waits", "Review timed out", "x", run="waits", now=T0)
    assert _needs(db) == {"fail:waits"}


# ------------------------------------------------------------------ 4: a post that was booked again
@pytest.mark.parametrize("later", ["waiting", "pending", "posting", "published"])
@pytest.mark.parametrize("key", ["post-failed:", "post-held:", "missed:", "carousel-expired:", "rehearsal:"])
def test_a_held_post_closes_once_the_same_post_is_booked_again_or_out(db, key, later):
    _run(db, "colossi", "published")
    held = _post(db, "colossi", "carousel", "failed")
    n.post(db, n.NEEDS, f"{key}{held}", "Carousel held", "x", emoji="❌", subject="Colossi", run="colossi", now=T0)
    notice_conditions.resolve_events(db)
    _post(db, "colossi", "tiktok", later)                      # another kind says nothing of it
    notice_conditions.resolve_events(db)
    assert n.has_open(db, f"{key}{held}")
    second = _post(db, "colossi", "carousel", "failed")
    notice_conditions.resolve_events(db)
    assert n.has_open(db, f"{key}{held}")                      # booked again and failed again
    with db._conn() as conn:
        conn.execute("UPDATE scheduled_posts SET status = ? WHERE id = ?", (later, second))
    notice_conditions.resolve_events(db)
    assert not n.has_open(db, f"{key}{held}")


@pytest.mark.parametrize("own", ["unknown", "waiting", "published"])
def test_a_post_that_may_be_live_or_is_open_keeps_its_question(db, own):
    _run(db, "colossi", "published")
    post = _post(db, "colossi", "carousel", own)
    _post(db, "colossi", "carousel", "published")
    n.post(db, n.NEEDS, f"post-failed:{post}", "Not sure the carousel posted", "x", now=T0)
    notice_conditions.resolve_events(db)
    assert n.has_open(db, f"post-failed:{post}")


# ------------------------------------------------------------------ the rest of the class
@pytest.mark.parametrize("key", ["preflight", "worker-crash", "batch-failed", "research-wait"])
def test_what_was_said_of_a_failed_start_closes_once_a_run_began_after_it(db, key):
    _run(db, "before", "failed", made=-HOUR)
    n.post(db, n.NEEDS, key, "No run could start", "x", now=T0)
    notice_conditions.resolve_events(db)
    assert n.has_open(db, key)
    _run(db, "after", "producing", made=HOUR)
    notice_conditions.resolve_events(db)
    assert not n.has_open(db, key)


@pytest.mark.parametrize("key", ["undelivered:", "review-lost:"])
def test_a_review_that_could_not_be_sent_closes_once_it_waits_no_more(db, key):
    _run(db, "lost", "pending_approval")
    n.post(db, n.NEEDS, f"{key}lost", "Review not ready", "x", run="lost", now=T0)
    notice_conditions.resolve_events(db)
    assert n.has_open(db, f"{key}lost")
    db.update_run("lost", "rejected")
    notice_conditions.resolve_events(db)
    assert not n.has_open(db, f"{key}lost")


def test_a_tiktok_that_was_not_booked_closes_once_it_is(db):
    _run(db, "r", "scheduled")
    n.post(db, n.NEEDS, "tiktok-not-booked:r", "TikTok was not booked", "x", run="r", now=T0)
    _post(db, "r", "tiktok", "cancelled")
    notice_conditions.resolve_events(db)
    assert n.has_open(db, "tiktok-not-booked:r")
    _post(db, "r", "tiktok", "pending")
    notice_conditions.resolve_events(db)
    assert not n.has_open(db, "tiktok-not-booked:r")


def test_every_kind_that_needs_you_was_looked_at():
    """A new kind of message says here how it ends when a newer run, booking or post overtakes it."""
    overtaken = {"fail:", "cond:late:", "gate:", "fact-starved:", "regen-limit:", "rerender-refused",   # by a newer run
                 "post-failed:", "post-held:", "missed:", "rehearsal:", "carousel-expired:", "tiktok-not-booked:",
                 "preflight", "worker-crash", "batch-failed", "research-wait", "undelivered:", "review-lost:"}
    itself = {"cond:reviews", "cond:low-queue", "cond:empty-queue", "cond:disk", "cond:providers", "cond:unconfirmed:",
              "cond:notposted:", "cond:booking-unknown:", "cond:queued:", "cond:accounts",   # by their state
              "unlicensed:", "research-wait:", "no-video", "queue-empty", "run-skipped", "review-blocked:",
              "standstill", "autopilot-stopped", "documentary-space-short", "posting-error", "accounts",
              "voice-gate-off", "narrator-identity",
              "graph-dates", "gemini-models", "monetised-platforms", "ideas-low", "short:",
              "layout-repost", "credits-token", "service-state", "fbtext:", "fbphoto:", "fbtext-slot:", "fbphoto-slot:"}
    yours = {"unconfirmed:", "unsafe:", "taps-interrupted", "policy:action", "short-",   # only your answer settles it
             "posted:", "approved:", "carousel-feed-day:", "went-out:", "fb-dry:", "fb-finishing:", "credits-page:",
             "facts-again:", "ledger-error:", "earlier:"}                               # or it says what happened
    loud = {k.key for k in message_table.TABLE if k.where in (message_table.RINGS, message_table.AS_TODAY)}
    assert loud - overtaken - itself - yours == set()
    assert not overtaken & itself and not overtaken & yours


# ------------------------------------------------------------------ 5: a review nobody can approve
def test_a_blocked_review_is_no_decision_of_yours_and_is_not_hidden(db, tmp_path, monkeypatch):
    for run in ("one", "two"):
        root, payload = a_review(db, tmp_path / run, monkeypatch, run)
        db.record_approval(run, db.get_run(run)["topic_id"], window_seconds=6 * 3600)
    monkeypatch.setattr(notice_conditions, "_queue", lambda db_: [])   # only the reviews are counted here
    why = {}
    monkeypatch.setattr(stock, "counts", lambda db_, run, *a: (run not in why, why.get(run, "")))
    notice_conditions.sync(db)
    assert n.need_you(db) == (2, 2)
    why["one"] = "A check blocks this version: Video check"
    notice_conditions.sync(db)
    assert n.need_you(db) == (1, 1) and n.reviews_to_decide(db) == 1 and not n.reviews_moved(db)
    assert n.open_item(db, n.REVIEWS_KEY)["run_id"] == "two"
    item = n.open_item(db, "cond:reviews-blocked")
    assert item["section"] == n.INFO and item["title"] == "Cannot be approved: make a new version"
    assert item["run_id"] == "one" and "Video check" in item["body"] and not item["push_pending"]
    page = control.make_command_handler(db, lambda: None, lambda *a, **k: "")("creviews", "")[0]
    lines = [ln for ln in page.splitlines() if "cannot be approved: make a new version" in ln]
    assert len(lines) == 1 and db.count_reviews_waiting() == 2   # it is still among the reviews
    why["two"] = "Its topic was made again since: scheduled"
    notice_conditions.sync(db)
    assert n.need_you(db) == (0, 0) and not n.has_open(db, n.REVIEWS_KEY)
    assert "2 reviews cannot be approved" == n.open_item(db, "cond:reviews-blocked")["title"]
    why.clear()
    notice_conditions.sync(db)
    assert n.need_you(db) == (2, 2) and not n.has_open(db, "cond:reviews-blocked")


# ------------------------------------------------------------------ the operator's panel, whole
def test_the_operators_panel_of_27_december(db):
    """Settled from the table as production has it: nothing is written again by a sender."""
    for k, (run, status) in enumerate([("gol", "published"), ("california", "failed"), ("memnon", "published"),
                                       ("pyramid", "failed")]):
        _run(db, run, status, topic=k % 3)
    _run(db, "california2", "producing", topic=1, made=HOUR)
    _run(db, "pyramid2", "regenerate", topic=0, made=HOUR)
    held = _post(db, "memnon", "carousel", "failed")
    _post(db, "memnon", "carousel", "published")
    n.post(db, n.NEEDS, "cond:providers", "A service does not answer", "x", emoji="⛔", now=T0, due_at=T0 + 60)
    n.post(db, n.NEEDS, "post-failed:29", "Carousel waiting", "x", emoji="⏳", now=T0, due_at=TUESDAY,
           subject="Whispering Gallery of Gol Gumbaz")
    for key, title, subject, run in (("fail:california", "Production failed", "California Island", "california"),
                                     (f"post-failed:{held}", "Carousel held", "Singing Colossi of Memnon", "memnon"),
                                     ("fail:pyramid", "Production failed", "Great Pyramid", "pyramid")):
        n.post(db, n.NEEDS, key, title, "x", emoji="❌", subject=subject, run=run, now=T0)
    notice_conditions.resolve_events(db)
    text = n.render(db, now=T0)[0]
    assert "2 need you" in lines_of(text)[1]
    assert also_waiting(text) == [f"1. 🖼 Gol Gumbaz · by {n.due_text(TUESDAY, T0, short=True)}"]
