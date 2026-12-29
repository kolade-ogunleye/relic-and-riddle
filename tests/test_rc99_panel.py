"""rc99: the pinned card as the operator read it on 27 December 2026, 15:10: "7 need you", and under Also waiting
"⏳ carousel · closes Tue 11:00" (which carousel?), "California Island · failed" (it was being made again), "Singing
Colossi · held" (its second booking had gone out) and a review that nobody could approve, counted as theirs."""
import json
from datetime import UTC, datetime, timedelta

import pytest

from src import control, daily_message, message_table, notice_conditions, notifications as n, publishable, release
from src import review_card, review_evidence, review_state, standstill, telegram_layout, today, topic_names
from src.db import name_within
from tests.test_r3_panel_phone_2026_12_19 import also_waiting, clean_chat as clean_chat, lines_of
from tests.test_ui01e_review_panel import a_review, deliver, make_bot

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


KINDS = [("Production failed", "❌", "fail:x"), ("Carousel waiting", "🖼", "post-failed:9"),
         ("Cannot be approved: needs a new version", "🚫", "cond:review-not-approvable:x")]


@pytest.mark.parametrize("number", [3, 12])
@pytest.mark.parametrize("due", [None, T0 + 2 * HOUR, TUESDAY, T0 - 3 * HOUR])
@pytest.mark.parametrize("title, emoji, key", KINDS, ids=["failed", "carousel", "not approvable"])
def test_every_topics_line_says_which_topic_it_is(title, emoji, key, due, number):
    """The drawn line of every topic of the catalogue: its name, or a shorter one that holds its proper name and that no
    other topic shares ("Rome's dice", never "dice"; "King" and "first" named none). Where neither has room, the first
    letters that no other title begins with. A review that cannot be approved says so whatever its time."""
    from src import ideas
    from src.db import short_title
    names, said, cut = list(dict.fromkeys(short_title(i["title"]) for i in ideas.catalogue())), {}, 0
    for name in names:
        item = {"id": 1, "subject": name, "title": title, "due_at": due, "emoji": emoji, "place": "",
                "dedupe_key": key}
        line = n.plain(n.entry_line(number, [item], T0))
        assert n.tg_len(line) <= n.LIST_LINE
        first = line.removeprefix(f"{number}. ").removeprefix(f"{emoji} ").split(" · ")[0]
        assert said.setdefault(first.casefold(), name) == name, (line, said[first.casefold()])
        if first.endswith("…"):
            cut += 1
            assert first[:-1].casefold() in name.casefold(), (name, line)
        else:
            own, proper = {topic_names._bare(w) for w in first.split()}, topic_names._names(name.split())
            assert own <= {topic_names._bare(w) for w in name.split()}, (name, line)
            ends = [topic_names._bare(name.split()[max(p)]) for p in proper]
            assert not proper or own & set(ends), (name, line)                 # a proper name, or the end of one
            assert first == name or first.count('"') % 2 == 0 and not first.endswith("'"), (name, line)
        if key.startswith("cond:"):
            assert " · can't approve" in line or line.endswith(" · blocked"), line
        else:
            assert not due or "clos" in line or " · by " in line, line          # a deadline, never a bare time
    assert len(names) > 400 and cut <= 25, cut


def test_names_as_the_operator_reads_them():
    for title, room, name in (
            ("Rome's crooked dice", 11, "Rome's dice"), ("Underground City of Derinkuyu", 11, "Derinkuyu"),
            ("runes in Hagia Sophia", 15, "Hagia Sophia"), ("Marco Polo's missing wall", 17, "Marco Polo's wall"),
            ("Tutankhamun's cryptic shrine", 20, "Tutankhamun's shrine"), ("Tiara of Saitaphernes", 14, "Saitaphernes"),
            ("How old is Serpent Mound?", 15, "Serpent Mound"), ("Nazca Lines · TikTok", 12, "Nazca Lines")):
        assert topic_names.within(title, room) == name, title
    assert "TikTok" not in _line("Whispering Gallery of Gol Gumbaz · TikTok", "TikTok not booked", TUESDAY)


def test_a_name_no_part_of_which_tells_it_apart_gives_its_other_words_up_first():
    others = ("Roman Self-Healing Concrete",)
    item = {"subject": "Roman Dodecahedra", "titles": others}
    assert n.short_name(item, 12, whole=True) == n.short_name(item, 6, whole=True) == ""
    assert topic_names.end_of("Roman Dodecahedra", 12, others) == "Dodecahedra"          # only where nothing else fits
    assert _line("Supercalifragilisticexpialidocious", "Run failed", TUESDAY).startswith("1. ❌ Supercali")
    for room in range(3, 30):                                       # a sign of two units counts as two, as in Telegram
        assert n.tg_len(name_within("𒀭𒂗𒍪𒀭𒂗𒍪𒀭𒂗𒍪 𒀭𒂗𒍪𒀭𒂗𒍪𒀭𒂗𒍪", room)) <= room


def test_the_kind_is_said_where_there_is_room():
    assert _line("California Island", "Production failed") == "1. ❌ California Island · failed"
    assert _line("Singing Colossi of Memnon", "Carousel held", place="Colossi of Memnon"
                 ) == "1. ❌ Colossi of Memnon · held"
    line = _line("Underground City of Derinkuyu", "Carousel waiting", T0 + HOUR, "🖼")
    assert line.startswith("1. 🖼 Derinkuyu · closes ")


def test_the_quiet_line_and_the_ring_keep_the_name_too():
    item = {"id": 1, "subject": "Whispering Gallery of Gol Gumbaz", "emoji": "🖼", "updated_at": 1.0,
            "title": "Cannot be approved: needs a new version"}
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
    if key == "rehearsal:":   # rc103: it speaks of a post still to come, so it is over with this one already
        n.post(db, n.NEEDS, f"{key}{held}", "Would not post", "x", run="colossi", now=T0)
        notice_conditions.resolve_events(db)
        assert not n.has_open(db, f"{key}{held}")
        return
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


@pytest.mark.parametrize("same", [True, False])
def test_a_text_post_is_booked_again_only_in_its_own_slot(db, same):
    """A run has several text posts, each with other words: another day's says nothing of the one that failed."""
    _run(db, "r", "published")
    own, later = _post(db, "r", "fb_text", "failed"), _post(db, "r", "fb_text", "pending")
    with db._conn() as conn:
        for post, slot in ((own, "mon"), (later, "mon" if same else "fri")):
            conn.execute("UPDATE scheduled_posts SET detail_json = ? WHERE id = ?", (json.dumps({"slot": slot}), post))
    n.post(db, n.NEEDS, f"post-failed:{own}", "Text post not posted", "x", run="r", now=T0)
    notice_conditions.resolve_events(db)
    assert n.has_open(db, f"post-failed:{own}") != same


@pytest.mark.parametrize("other, own", [("deep_dive", "reel"), ("reel", "deep_dive")])
def test_a_documentary_and_a_reel_say_nothing_of_each_other(db, other, own):
    _run(db, "night", "failed")
    _run(db, "again", "producing", made=HOUR)
    with db._conn() as conn:
        conn.execute("UPDATE runs SET content_format = ? WHERE run_id = 'night'", (own,))
        conn.execute("UPDATE runs SET content_format = ? WHERE run_id = 'again'", (other,))
    n.post(db, n.NEEDS, "fail:night", "Production failed", "x", subject="California Island", run="night", now=T0)
    assert _needs(db) == {"fail:night"}
    with db._conn() as conn:
        conn.execute("UPDATE runs SET content_format = ?", (own,))
    assert _needs(db) == set()


# ------------------------------------------------------------------ the rest of the class
@pytest.mark.parametrize("key", ["preflight", "worker-crash", "batch-failed", "research-named:", "research-wait:"])
def test_what_another_run_does_says_nothing_of_a_start_that_failed(db, key):
    """Each has its own end: a pre-flight that passes, that run settled, the next batch, that topic's own start."""
    _run(db, "crashed", "failed", made=-HOUR)
    key += {"research-named:": db.list_all_topics()[2]["id"], "research-wait:": "crashed"}.get(key, "")
    n.post(db, n.NEEDS, key, "It did not start", "x", now=T0, run="crashed" if key == "worker-crash" else None)
    _run(db, "other", "producing", topic=1, made=HOUR)
    notice_conditions.resolve_events(db)
    assert n.has_open(db, key)


def test_a_crash_goes_when_its_own_run_is_settled(db):
    _run(db, "crashed", "failed")
    n.post(db, n.NEEDS, "worker-crash", "A run crashed", "x", now=T0, run="crashed")
    for status, there in (("failed", True), ("approved", True), ("published", False)):
        db.update_run("crashed", status)
        notice_conditions.resolve_events(db)
        assert n.has_open(db, "worker-crash") == there, status


@pytest.mark.parametrize("key", ["undelivered:", "review-lost:"])
def test_a_review_that_could_not_be_resumed_stays_until_its_run_is_settled(db, key):
    """The approval itself can be what failed: the run is then `approved` or `failed`, and this is all that says so."""
    for status, there in (("pending_approval", True), ("approved", True), ("failed", True), ("timed_out", True),
                          ("timeout", False), ("cancelled", False), ("publish_unknown", False), ("rejected", False),
                          ("regenerate", False), ("scheduled", False), ("publishing", False),
                          ("published", False)):
        run = f"lost-{status}"
        _run(db, run, status)
        n.post(db, n.NEEDS, f"{key}{run}", "Review not resumed", "x", run=run, now=T0)
        notice_conditions.resolve_events(db)
        assert n.has_open(db, f"{key}{run}") == there, status
    _run(db, "later", "producing", made=HOUR)                                 # a later run took a failed one's topic on
    notice_conditions.resolve_events(db)
    assert not n.has_open(db, f"{key}lost-failed") and n.has_open(db, f"{key}lost-approved")


@pytest.mark.parametrize("status", ["pending_approval", "approved", "scheduled"])
def test_a_second_check_that_said_no_stays_until_the_topic_is_made_again_or_the_run_given_up(db, status):
    for run in ("r", "given-up"):
        _run(db, run, status, topic=int(run == "given-up"))
        n.post(db, n.NEEDS, f"second-check:{run}", "Second fact check did not pass", "x", run=run, now=T0)
    notice_conditions.resolve_events(db)
    assert n.has_open(db, "second-check:r") and n.has_open(db, "second-check:given-up")
    db.update_run("given-up", "rejected")
    _run(db, "new", "pending_approval", made=HOUR)
    notice_conditions.resolve_events(db)
    assert not n.has_open(db, "second-check:r") and not n.has_open(db, "second-check:given-up")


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
                 "worker-crash", "undelivered:", "review-lost:", "second-check:",
                 "preflight", "batch-failed", "research-wait", "research-named:"}   # each by its own next start
    itself = {"cond:reviews", "cond:low-queue", "cond:empty-queue", "cond:disk", "cond:providers", "cond:unconfirmed:",
              "cond:notposted:", "cond:booking-unknown:", "cond:queued:", "cond:accounts",   # by their state
              "unlicensed:", "research-wait:", "no-video", "queue-empty", "run-skipped",
              "standstill", "autopilot-stopped", "documentary-space-short", "posting-error",
              "voice-gate-off", "narrator-identity",
              "graph-dates", "gemini-models", "monetised-platforms", "ideas-low", "short:",
              "layout-repost", "credits-token", "meta-token", "service-state", "fbtext:", "fbphoto:", "fbweek"}
    yours = {"slide-fix:",   # look at the corrected slides and use them, keep the old ones, or cancel: each closes it
             "unconfirmed:", "unsafe:", "taps-interrupted", "policy:action", "short-",   # only your answer settles it
             "posted:", "approved:", "carousel-feed-day:", "went-out:", "fb-dry:", "fb-finishing:",
             "sent-not-done:",
             "facts-again:", "earlier:"}                               # or it says what happened
    loud = {k.key for k in message_table.TABLE if k.where in (message_table.RINGS, message_table.AS_TODAY)}
    assert loud - overtaken - itself - yours == set()
    assert not overtaken & itself and not overtaken & yours


# ------------------------------------------------------------------ 5: where a review stands
@pytest.fixture
def waiting(db, tmp_path, monkeypatch, clean_chat):
    """Two real reviews, delivered, of two topics; `hold(run, *checks)` records one anew with these blocking checks."""
    bot, chat = make_bot(db, monkeypatch)
    monkeypatch.setattr(notice_conditions, "current", notice_conditions._reviews)   # make_bot leaves none
    topics, made = [t["id"] for t in db.list_all_topics()], {}
    for k, run in enumerate(("one", "two")):
        root, payload = a_review(db, tmp_path, monkeypatch, run, topic=topics[k])
        made[run] = (root, payload)
        deliver(bot, db, root, payload, run, open_=False)

    def hold(run, *checks):
        root, payload = made[run]
        report = json.loads(json.dumps(release._ui01e_reports[str(root)]))
        report["checks"] = [c for c in report["checks"] if c["name"] not in {x["name"] for x in checks}] + list(checks)
        report["status"] = "fail" if any(c["status"] == "fail" for c in checks) else "needs_review"
        release._ui01e_reports[str(root)] = report
        (root / "release_report.json").write_text(json.dumps(report), encoding="utf-8")
        assert bot.send_approval_request(root / "master.mp4", root / "thumbnail_cover.jpg", payload, run)
    return hold, made, bot


BLACK = {"name": "picture_black", "status": "fail", "detail": "Black from 3.2 s to 4.1 s"}
CAPTION = {"name": "caption_length", "status": "fail", "detail": "The caption has 2,310 characters, 2,200 fit"}
MAYBE = {"name": "picture_flash", "status": "needs_review", "hold": True, "held": [{"start": 4.0, "end": 4.4}],
         "detail": "Possible flash at 0:04-0:04"}
FACTS = {"name": "facts", "status": "fail", "detail": "made under earlier rules"}
CREDITS = {"name": "licence_credits", "status": "fail",
           "detail": "Photo credits do not fit the caption. Shorten the text so they fit (Edit, for a caption), or "
                     "Regenerate with fewer photos that need a credit."}
SOURCES = {"name": "provenance", "status": "fail", "detail": "its narration (voiceover.mp3) is missing"}
CASES = [((BLACK,), "new", "needs a new version"), ((CAPTION,), "edit", "shorten the caption"),
         ((MAYBE,), "flash", "look at a possible flash"), ((FACTS,), "new", "needs a new version"),
         ((SOURCES,), "new", "needs a new version"), ((CREDITS,), "text", "edit its text"),
         ((CAPTION, CREDITS), "text", "edit its text"),
         ((CAPTION, BLACK), "new", "needs a new version"), ("no report", "checks", "run its checks again"),
         ("no text", "open", "open it again")]


@pytest.mark.parametrize("found, way, words", CASES, ids=[f"{w}-{k}" for k, (_, w, _) in enumerate(CASES)])
def test_what_you_can_mend_stays_yours_with_its_real_way_out(db, waiting, found, way, words):
    """The words are the review card's own verdict; only what needs a new version leaves "need you"."""
    hold, made, _ = waiting
    notice_conditions.sync(db)
    assert n.need_you(db) == (2, 2)
    if found == "no report":
        (made["one"][0] / "release_report.json").unlink()
    elif found == "no text":
        from src.telegram_state import get, put
        put(db, publishable.REVIEW_COPY, "one", {**get(db, publishable.REVIEW_COPY, "one"), "copy_digest": "other"})
    else:
        hold("one", *found)
    state = review_state.state(db, "one")
    card = review_card.blocked(review_evidence.ReviewEvidence.load(db, "one"), db.run_key("one"))
    assert (state.way, state.words, card.way) == (way, words, way) and state.why in card.short
    notice_conditions.sync(db)
    yours = way != "new"
    assert n.need_you(db) == ((2, 2) if yours else (1, 1)) and not n.reviews_moved(db)
    page = control.make_command_handler(db, lambda: None, lambda *a, **k: "")("creviews", "")[0]
    assert f"cannot be approved{' yet' if yours else ''}: {words}" in page
    if yours:
        assert not n.has_open(db, "cond:review-not-approvable:one")
        body = n.open_item(db, n.REVIEWS_KEY)["body"]
        assert f"cannot be approved yet: {words}" in body and "new version" not in body
        assert "new version" not in card.fix["text"].casefold() or way == "flash"      # the card's button does it
    else:
        item = n.open_item(db, "cond:review-not-approvable:one")
        assert item["section"] == n.INFO and item["title"] == f"Cannot be approved: {words}" and item["due_at"]
        assert n.open_item(db, n.REVIEWS_KEY)["run_id"] == "two"


def test_the_drawn_lines_on_both_cards(db, waiting):
    """What the phone shows: the folded line of the pinned card, and the list under Can wait."""
    hold, _, _ = waiting
    hold("one", BLACK)
    notice_conditions.sync(db)
    name = n.short_name({"subject": db.run_name("one")}, 16, whole=True)
    item = n.open_item(db, "cond:review-not-approvable:one")
    line = n.plain(n.entry_line(1, [i for i in n.shown_items(db) if i["id"] == item["id"]]))
    assert line.startswith("1. 🚫 ") and name.split()[0] in line and n.tg_len(line) <= n.LIST_LINE
    undated = {**next(i for i in n.shown_items(db) if i["id"] == item["id"]), "due_at": None}
    assert n.plain(n.entry_line(1, [undated])).endswith(" · can't approve")
    listed = n.plain(n._info_page(db, n.panel_items(db, T0), {"page": 1}, T0)[0])
    assert "🕘 Can wait · 1" in listed and "1. 🚫 " in listed
    hold("two", BLACK)
    notice_conditions.sync(db)
    whole = n.plain(n.render(db)[0]).split("Can wait\n")[1].splitlines()       # the card, with nothing that needs you
    assert [ln.startswith("🚫 ") and ln.endswith("can't approve") for ln in whole[:2]] == [True, True], whole


def test_a_later_run_overtakes_it_only_once_it_has_a_video_and_each_rings_once(db, waiting):
    hold, _, _ = waiting
    notice_conditions.sync(db)
    n.clear_pushes(db, [i["id"] for i in n.pending_pushes(db)])
    topic = db.get_run("one")["topic_id"]
    db.create_run("later", topic)
    db.update_run("later", "producing")
    notice_conditions.sync(db)
    assert n.need_you(db) == (1, 1)                                            # nothing to decide while it is made
    assert n.open_item(db, "cond:review-not-approvable:one")["title"].endswith("is being made again now")
    assert n.pending_pushes(db) == []
    db.update_run("later", "pending_approval", master_video_path="later/m.mp4")
    notice_conditions.sync(db)
    assert n.need_you(db) == (1, 1)
    assert n.open_item(db, "cond:review-not-approvable:one")["title"].endswith("its topic was made again")
    db.update_run("later", "cancelled")
    notice_conditions.sync(db)
    assert n.need_you(db) == (2, 2) and n.pending_pushes(db) == []             # back, and it has rung before
    db.update_run("two", "rejected")
    db.update_approval_decision("two", "rejected")
    db.update_approval_decision("one", "timeout")
    notice_conditions.sync(db)
    db.reopen_approval("one")
    notice_conditions.sync(db)
    assert n.need_you(db) == (1, 1) and n.pending_pushes(db) == []             # also after its item had closed
    db.update_run("one", "producing")
    notice_conditions.sync(db)
    db.update_run("one", "pending_approval")
    notice_conditions.sync(db)
    assert len(n.pending_pushes(db)) == 1                                      # made anew: a new video to look at


def test_while_its_topic_is_made_again_the_card_itself_says_wait_and_not_reject(db, waiting):
    """The card, not only the count: it said "What fixes it: nothing. Reject this one" of a video that can still go out
    when the later run ends without one. Approve stays away meanwhile."""
    hold, _, bot = waiting
    db.create_run("later", db.get_run("one")["topic_id"])
    db.update_run("later", "producing")
    evidence = review_evidence.ReviewEvidence.load(db, "one")
    card = review_card.blocked(evidence, db.run_key("one"))
    whole = " ".join([card.head, *card.more, card.short])
    assert not card.ok and "is being made again now" in whole and "you can approve this one" in whole
    assert "eject" not in whole and card.fix["callback_data"] == "cprog:"
    assert evidence.hold == "Its topic is being made again now"                # what refuses the tap
    bot.review.open("one")
    drawn = json.dumps(_drawn(), ensure_ascii=False, default=str)
    assert "is being made again now" in drawn and "Reject this one" not in drawn
    db.update_run("later", "failed")
    assert review_card.blocked(review_evidence.ReviewEvidence.load(db, "one"), "1") is None
    # its file is saved minutes before the run is over: still being made
    db.update_run("later", "producing", master_video_path="later/m.mp4")
    assert "being made again" in review_card.blocked(review_evidence.ReviewEvidence.load(db, "one"), "1").head
    hold("one", BLACK)       # with a check of its own that blocks it, it is not said that it can be approved
    card = review_card.blocked(review_evidence.ReviewEvidence.load(db, "one"), "1")
    assert "you can approve" not in card.short and "needs a new version first" in card.short


def test_an_older_review_is_not_given_up_while_the_later_one_cannot_be_approved(db, waiting):
    hold, _, _ = waiting
    topic = db.get_run("one")["topic_id"]
    db.update_run("two", "pending_approval")
    with db._conn() as conn:
        conn.execute("UPDATE runs SET topic_id = ? WHERE run_id = 'two'", (topic,))

    def said():
        card = review_card.blocked(review_evidence.ReviewEvidence.load(db, "one"), "1")
        return " ".join([card.head, *card.more])
    assert "was made again since" in said() and "Reject this one, or leave it" in said()
    hold("two", BLACK)
    assert "Reject this one" not in said() and "cannot be approved now: needs a new version" in said()
    assert "If you reject it, you can approve this one." in said()
    notice_conditions.sync(db)
    body = n.open_item(db, "cond:review-not-approvable:one")["body"]
    assert "If you reject it, you can approve this one." in body and "Reject it, or leave it" not in body
    db.update_run("two", "rejected")
    assert review_card.blocked(review_evidence.ReviewEvidence.load(db, "one"), "1") is None


def _drawn():
    from src import telegram_bot
    return list(telegram_bot._post.__self__.messages.values())


def test_one_that_is_blocked_rings_once_for_its_run_with_why_and_is_not_counted(db, waiting):
    hold, _, _ = waiting
    hold("one", BLACK)
    notice_conditions.sync(db)
    rings = {i["dedupe_key"]: i["alert"] for i in n.pending_pushes(db)}
    said = rings["cond:review-not-approvable:one"]
    assert said.startswith("Can't approve · ") and said.partition(" · ")[2] in db.run_name("one")
    assert len(telegram_layout.alert_text([n.open_item(db, "cond:review-not-approvable:one")])) <= 40
    assert "lack" in n.open_item(db, "cond:review-not-approvable:one")["body"].split("\n")[0]       # and why
    assert n.need_you(db) == (1, 1)
    assert "one" not in str(rings.get(n.REVIEWS_KEY))
    n.clear_pushes(db, [i["id"] for i in n.pending_pushes(db)])
    hold("one", CAPTION)
    notice_conditions.sync(db)
    hold("one", BLACK)
    notice_conditions.sync(db)
    assert "cond:review-not-approvable:one" not in {i["dedupe_key"] for i in n.pending_pushes(db)}
    db.update_run("one", "producing")          # made anew: another video, so it rings again when that one is blocked
    notice_conditions.sync(db)
    db.update_run("one", "pending_approval")
    notice_conditions.sync(db)
    assert "cond:review-not-approvable:one" in {i["dedupe_key"] for i in n.pending_pushes(db)}


def test_on_the_upgrade_what_stood_on_the_card_has_rung_whatever_comes_first(db, waiting):
    """A blocked review is written before the reviews' own item: marking it as rung kept the others from being taken
    over, and each rang once more."""
    hold, _, _ = waiting
    db.update_approval_decision("one", "rejected")
    notice_conditions.sync(db)
    n.clear_pushes(db, [i["id"] for i in n.pending_pushes(db)])
    db.reopen_approval("one")
    with db._conn() as conn:
        conn.execute("DELETE FROM settings WHERE key = ?", (n.RUNG_KEY,))
        conn.execute("UPDATE approvals SET decision = 'pending' WHERE run_id = 'one'")
        conn.execute("UPDATE runs SET status = 'pending_approval' WHERE run_id = 'one'")
    hold("one", BLACK)
    notice_conditions.sync(db)
    assert n.REVIEWS_KEY not in {i["dedupe_key"] for i in n.pending_pushes(db)}


def test_nothing_counts_as_rung_that_was_not_written(db, waiting, monkeypatch):
    db.set_setting(n.RUNG_KEY, "[]")
    with monkeypatch.context() as m:
        m.setattr(n, "post", lambda *a, **k: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            notice_conditions.sync(db)
    assert n.not_rung(db, ["one", "two"]) == ["one", "two"]
    notice_conditions.sync(db)
    assert n.not_rung(db, ["one", "two"]) == [] and n.pending_pushes(db)


def test_a_reminder_never_rings_a_blocked_review_under_anothers_name(db, waiting):
    hold, _, bot = waiting
    hold("one", BLACK)
    notice_conditions.sync(db)
    n.clear_pushes(db, [i["id"] for i in n.pending_pushes(db)])
    bot.review.remind("one", T0 + HOUR)
    assert n.pending_pushes(db) == []
    bot.review.remind("two", T0 + HOUR)
    assert [i["alert"].startswith("⏰ Review closes") for i in n.pending_pushes(db)] == [True]


@pytest.mark.parametrize("found, words, ring", [(CAPTION, "shorten the caption", "shorten caption"),
                                                (MAYBE, "look at a possible flash", "possible flash")])
def test_what_stops_a_review_is_in_its_title_and_in_its_ring(db, waiting, found, words, ring):
    hold, _, _ = waiting
    db.update_approval_decision("two", "rejected")
    hold("one", found)
    notice_conditions.sync(db)
    item = n.open_item(db, n.REVIEWS_KEY)
    assert item["title"] == f"Review: {words}" and n.kind_word(item) == "review"
    said = telegram_layout.alert_text([item])
    assert f"Review: {ring} · " in said and len(said) <= 40                     # its words are short, its name stays
    assert said.rpartition(" · ")[2] in db.run_name("one")


def test_it_is_not_cleared_in_bulk_and_keeps_its_closing_time(db, waiting):
    hold, _, _ = waiting
    hold("one", BLACK)
    notice_conditions.sync(db)
    n.post(db, n.INFO, "job:1", "Fetching images done", "x")
    item = n.open_item(db, "cond:review-not-approvable:one")
    assert item["due_at"] == pytest.approx(float(db.get_approval("one")["expires_at"]))
    n.dismiss_all_info(db)
    assert not n.has_open(db, "job:1") and n.has_open(db, "cond:review-not-approvable:one")


def test_one_item_and_no_second_message(db, waiting):
    hold, _, _ = waiting
    n.post(db, n.NEEDS, "review-blocked:one", "A finished video can no longer be posted", "x", run="one")
    hold("one", BLACK)
    notice_conditions.sync(db)
    assert [i["dedupe_key"] for i in n.open_items(db) if i.get("run_id") == "one"] == ["cond:review-not-approvable:one"]


def test_every_screen_has_the_one_count(db, waiting):
    hold, _, _ = waiting
    later = datetime.now(UTC) + timedelta(days=2)

    def counts():
        notice_conditions.sync(db)
        return (n.need_you(db)[1], n.reviews_to_decide(db), len(standstill.waiting(db, later)),
                len(daily_message.waits(db)))
    assert counts() == (2, 2, 2, 2)
    hold("one", CAPTION)
    assert counts() == (2, 2, 2, 2) and "waits for you" in today.line(db)
    db.create_run("third", db.list_all_topics()[2]["id"])
    hold("one", BLACK)
    assert counts() == (1, 1, 1, 1) and "waits for you" in today.line(db)
    hold("two", BLACK)
    assert counts() == (0, 0, 0, 0)
    db.update_run("third", "failed")
    assert "waits for you" not in today.line(db) and "needs a new version" in today.line(db)
    ended = "\n".join(daily_message.made(db, datetime.now(UTC)))
    assert "waits for you" not in ended and "can't be approved: needs a new version" in ended
    db.update_run("third", "published")
    assert "needs a new version" not in today.line(db)                         # it hides no other video of the day


def test_a_reviews_files_are_read_once_for_each_version_of_them(db, waiting, monkeypatch):
    hold, _, _ = waiting
    read, load = [], review_evidence.ReviewEvidence.load.__func__
    monkeypatch.setattr(review_evidence.ReviewEvidence, "load",
                        classmethod(lambda cls, db_, run, *a: read.append(run) or load(cls, db_, run, *a)))
    review_state._seen.clear()
    review_evidence._MADE_BEFORE.clear()
    notice_conditions.sync(db)
    first = len(read)
    for _ in range(5):
        notice_conditions.sync(db)
        n.need_you(db)
        standstill.waiting(db, datetime.now(UTC))
    assert len(read) == first and set(read) == {"one", "two"}
    read.clear()
    hold("one", BLACK)
    assert not review_state.state(db, "one").yours and "one" in read           # recorded anew: read anew


# ------------------------------------------------------------------ a held carousel that went out after all
@pytest.mark.parametrize("later, says", [("published", "is posted already"), ("waiting", "is booked again already"),
                                         ("posting", "is being posted now"), ("unknown", "may be posted already"),
                                         ("cancelled", ""), ("receipt", "is posted already")])
def test_a_held_carousel_is_never_redrawn_beside_another_booking_of_it(db, monkeypatch, later, says):
    import main
    from src import posting_view as pv
    _run(db, "memnon", "published")
    held = _post(db, "memnon", "carousel", "failed")
    db.update_scheduled_post(held, "failed", detail={"held": True, "error": "a credit is missing"})
    if later == "receipt":
        db.record_publication("t", "memnon", "upload-post:carousel", "published", {"platforms": ["instagram"]})
    else:
        _post(db, "memnon", "carousel", later)
    n.post(db, n.NEEDS, f"post-failed:{held}", "Carousel held", "x", run="memnon", now=T0)
    what, why = pv._ask_consequence(db, "carredraw", str(held))[1:]
    assert (says in (why or "")) if says else (why is None and what)
    if says:
        coord = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
        coord.db = db
        said = coord.redraw_carousel(held)
        assert says in str(said) and "Not redrawn" in str(said)
        assert [p["status"] for p in db.list_scheduled_posts(("failed",)) if p["id"] == held] == ["failed"]


@pytest.mark.parametrize("where", ["possibly out", "booked before", "receipt"])
def test_a_held_carousel_closes_by_itself_wherever_else_it_is(db, where):
    _run(db, "memnon", "published")
    other = _post(db, "memnon", "carousel", "waiting" if where == "booked before" else "unknown") if (
        where != "receipt") else None
    held = _post(db, "memnon", "carousel", "failed")
    db.update_scheduled_post(held, "failed", detail={"held": True, "error": "a credit is missing"})
    if where == "possibly out":
        with db._conn() as conn:
            conn.execute("UPDATE scheduled_posts SET id = 900 WHERE id = ?", (other,))
    if where == "receipt":
        db.record_publication("t", "memnon", "upload-post:carousel", "published", {"platforms": ["instagram"]})
    n.post(db, n.NEEDS, f"post-failed:{held}", "Carousel held", "x", run="memnon", now=T0)
    notice_conditions.resolve_events(db)
    assert not n.has_open(db, f"post-failed:{held}")


def test_a_redraw_and_a_book_again_at_the_same_moment_leave_one_booking(db, monkeypatch, tmp_path):
    """Both take the carousel's own lock and look again under it."""
    import threading

    import main
    from src import carousel_lazy, post_schedule
    _run(db, "memnon", "published")
    folder = tmp_path / "memnon"
    folder.mkdir()
    db.update_run("memnon", "published", master_video_path=folder / "m.mp4")
    held = _post(db, "memnon", "carousel", "failed")
    db.update_scheduled_post(held, "failed", files=[], detail={"held": True, "error": "a credit is missing"})
    meet, slow = threading.Barrier(2, timeout=30), threading.Event()
    monkeypatch.setattr(carousel_lazy, "plan_problem", lambda d: None)
    monkeypatch.setattr(carousel_lazy, "discard", lambda d: slow.wait(1))     # it takes its time, under the lock
    monkeypatch.setattr(post_schedule, "first_carousel_slot", lambda *a, **k: datetime.now(UTC) + timedelta(days=1))

    def coordinator():
        c = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
        c.db, c._approval_broken, c._may_post = db, lambda run: None, lambda run: True
        c._book_followers = lambda run, d, at: ["x"] if db.add_scheduled_post(
            run, "carousel", None, [], status="waiting") else []
        return c
    said = {}

    def run(name, act):
        meet.wait()
        said[name] = str(act())
    threads = [threading.Thread(target=run, args=a) for a in (
        ("redraw", lambda: coordinator().redraw_carousel(held)),
        ("book", lambda: coordinator().rebook_followers("memnon")))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    live = [p for p in db.list_scheduled_posts(("waiting", "pending")) if p["kind"] == "carousel"]
    assert len(live) == 1, said


@pytest.mark.parametrize("change, there", [("queued", True), ("rejected", False), ("archived", False), ("gone", False)])
def test_a_topic_you_dropped_is_not_waited_for(db, change, there):
    topic = db.list_all_topics()[0]["id"]
    n.post(db, n.NEEDS, f"research-named:{topic}", "This topic waits for Wikimedia", "x", now=T0)
    with db._conn() as conn:
        if change == "gone":
            conn.execute("DELETE FROM topics WHERE id = ?", (topic,))
        else:
            conn.execute("UPDATE topics SET status = ?, updated_at = ? WHERE id = ?", (
                change, datetime.now(UTC).isoformat(), topic))
    notice_conditions.resolve_events(db)
    assert n.has_open(db, f"research-named:{topic}") == there


@pytest.mark.parametrize("title, left, queued, begun, hours, there", [
    ("Batch episode failed", 2, True, False, 1, True), ("Batch episode failed", 0, True, False, 1, True),
    ("Batch episode failed", 0, True, True, 1, True), ("Batch episode failed", 0, False, False, 1, True),
    ("Batch episode failed", 0, False, True, 1, False), ("Batch episode failed", 0, False, False, 30, False),
    ("Batch ended", 0, False, True, 1, True), ("Batch stopped", 0, False, True, 1, True)])
def test_the_batch_goes_on_until_its_last_episode_begins_or_it_ends(db, title, left, queued, begun, hours, there):
    """Its counter is 0 as soon as the last one is queued: that is no beginning yet (`begun` beside `queued`: another
    run, the day's own)."""
    import time
    now = time.time()
    n.post(db, n.NEEDS, "batch-failed", title, "x", now=now - 60)
    db.set_setting("produce_remaining", str(left))
    db.set_setting("produce_started_at", datetime.fromtimestamp(now - hours * HOUR, UTC).isoformat())
    db.set_setting("manual-runs-queued", json.dumps([{"batch": True}] if queued else []))
    if begun:
        db.create_run("begun", db.list_all_topics()[0]["id"])
        db.update_run("begun", "producing")
    notice_conditions.resolve_events(db)
    assert n.has_open(db, "batch-failed") == there


@pytest.mark.parametrize("key", ["worker-crash", "review-lost:done", "undelivered:done"])
@pytest.mark.parametrize("status", ["scheduled", "published", "timeout"])
def test_what_is_said_of_a_run_that_was_settled_already_stays_until_it_is_read(db, key, status):
    """A crash after the Reel was booked closed at the next look, before anybody could read it."""
    import time
    _run(db, "done", status)
    n.post(db, n.NEEDS, key, "A run crashed", "x", now=time.time() + 5, run="done")
    notice_conditions.resolve_events(db)
    assert n.has_open(db, key)
    with db._conn() as conn:       # the same run goes on: that says nothing of the item
        conn.execute("UPDATE runs SET status = 'published', updated_at = ? WHERE run_id = 'done'",
                     (datetime.fromtimestamp(time.time() + 60, UTC).isoformat(),))
    notice_conditions.resolve_events(db)
    assert n.has_open(db, key)


def test_a_topic_that_was_set_aside_already_keeps_its_notice(db):
    import time
    topic = db.list_all_topics()[0]["id"]
    with db._conn() as conn:
        conn.execute("UPDATE topics SET status = 'rejected' WHERE id = ?", (topic,))
    n.post(db, n.NEEDS, f"research-named:{topic}", "This topic waits for Wikimedia", "x", now=time.time() + 5)
    for _ in range(2):
        notice_conditions.resolve_events(db)
        assert n.has_open(db, f"research-named:{topic}")


# ------------------------------------------------------------------ one typeface
def test_a_heading_is_a_bold_line_and_only_what_is_copied_is_code():
    import re
    from pathlib import Path
    assert review_card.head("Posts") == {"type": "paragraph", "text": {"type": "bold", "text": "Posts"}}
    root = Path(n.__file__).parents[1]
    for path in [*(root / "src").glob("*.py"), root / "main.py"]:
        text = path.read_text(encoding="utf-8")
        assert '"type": "heading"' not in text, path.name
        # a run's id, a time, a stored record or a log line is read, never typed
        assert not re.search(r"<code>\{(?:html\.escape|e)\((?:run_id|run_dir\.name|run_name|r_name|run\['run_id'\]"
                             r"|raw_pl|line)|<code>\{ts\}", text), path.name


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
