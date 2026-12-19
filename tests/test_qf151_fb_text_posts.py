"""QF-151 round 1: Facebook text posts, F1 "The Detail" and F2 "Myth vs evidence", end to end (src/fb_text_post.py).

Selection from the run's fact sheet (a spare fact for F1, a hedged one with spare evidence for F2, never one the content
ledger has on Facebook), copy from the writer held to the format, bait, truth and originality rules and the two fact
checks, the review card and its decisions through the bot's real dispatch (a one-use Approve & post bound to the text
and slot, replay-safe), the slots (one non-Reel Facebook feed post a day), and the publish path (the dry-run envelope,
the live upload_text request with its idempotency key, the receipt, the episode page and the ledger). The writer and
both checkers are stubbed; nothing reaches a network.
"""
import json
from pathlib import Path
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

import main
from src import config, content_ledger, control, fb_text_post as ft, free_llm, notifications, post_schedule
from src import script_engine, trace_check
from src.publisher import MetaPublisher, UploadPostPublisher
from tests.test_c14_fix import SEND_ONCE, Wire  # cand14 review S3: the counted vendor

slot_for_real = ft.slot_for

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)               # a Saturday
MONDAY = datetime(2026, 12, 7, 9, 0, tzinfo=post_schedule.tz())   # the F1 slot
FRIDAY = datetime(2026, 12, 11, 9, 0, tzinfo=post_schedule.tz())  # the F2 slot


def _wiki(page):
    return [{"url": f"https://en.wikipedia.org/wiki/{page}", "tier": 2, "quote": f"Quote about {page}."}]


SHEET = {
    "topic_id": "01_topic", "built_at": "2026-11-01T00:00:00+00:00", "rules_version": "x",
    # every evidence page has its source record, as on every real sheet (its title names the publisher)
    "sources": [{"title": f"Wikipedia: {page.replace('_', ' ')}", "url": f"https://en.wikipedia.org/wiki/{page}",
                 "tier": 2} for page in ("Lower_gallery", "Sieges", "Excavations", "Survey")],
    "facts": [
        {"id": "fact-1", "statement": "The lower gallery was cut 18 metres below the plaza.", "kind": "measurement",
         "disputed": False, "hedge": "", "evidence": _wiki("Lower_gallery")},
        {"id": "fact-2", "statement": "Workers lined the lower gallery with fired clay tiles in 1412.", "kind": "date",
         "disputed": False, "hedge": "", "evidence": _wiki("Lower_gallery")},
        {"id": "fact-3", "statement": "The tiles kept the gallery walls dry through seasonal floods.", "kind": "other",
         "disputed": False, "hedge": "", "evidence": _wiki("Lower_gallery")},
        {"id": "fact-4", "statement": "Local legend says about 300 people sheltered in the gallery during sieges.",
         "kind": "count", "disputed": True, "hedge": "by one estimate, about 300 people sheltered there",
         "evidence": _wiki("Sieges")},
        {"id": "fact-5", "statement": "Excavators found grain jars and sleeping niches where people sheltered during "
                                      "sieges.", "kind": "other", "disputed": False, "hedge": "",
         "evidence": _wiki("Excavations")},
        {"id": "fact-6", "statement": "Surveyors mapped 40 rooms where people could have sheltered, in 1998.",
         "kind": "count", "disputed": False, "hedge": "", "evidence": _wiki("Survey")},
    ],
}

F1_COPY = [  # (sentence, fact ids)
    [("In 1412, workers lined a buried gallery with fired clay tiles.", ["fact-2"])],
    [("The tiles were more than a finish: they kept the gallery walls dry through seasonal floods.", ["fact-3"]),
     ("Every flood season the water came, and the walls behind that fired clay skin stayed dry.", ["fact-3"])],
    [("Which surprises you more, the fired clay tiles or the walls that kept dry?", [])],
]
F2_COPY = [
    [("By one estimate, about 300 people sheltered in the lower gallery during sieges, local legend says.",
      ["fact-4"])],
    [("Here is what the record shows.", []),
     ("In the lower gallery, excavators found grain jars and sleeping niches used during sieges.", ["fact-5"]),
     ("The jars sat beside the sleeping niches, close to where people sheltered.", ["fact-5"]),
     ("In 1998, surveyors mapped 40 rooms in that part of the gallery, rooms where people could have sheltered.",
      ["fact-6"]),
     ("Whether those 40 rooms ever held crowds under siege is still unknown.", ["fact-4", "fact-6"])],
    [("Which would you trust more, the legend or the grain jars?", [])],
]


def _draft(paragraphs):
    return ft.TextPostDraft(paragraphs=[ft._Paragraph(sentences=[ft._Sentence(text=t, fact_ids=i) for t, i in p])
                                        for p in paragraphs])


class Writer:
    """The writer stand-in: returns the queued drafts in order (the last one again), recording each prompt."""

    def __init__(self, *drafts):
        self.drafts, self.prompts = list(drafts), []

    def __call__(self, system, prompt, schema, **kw):
        assert schema is ft.TextPostDraft
        self.prompts.append(prompt)
        return _draft(self.drafts.pop(0) if len(self.drafts) > 1 else self.drafts[0])


def _checkers(monkeypatch, verdict="traced"):
    """Both fact checks, stubbed at the model call: every claim traced and supported (or `verdict`)."""
    calls = []

    def call(system, prompt, schema, **kw):
        calls.append(schema.__name__)
        if schema is trace_check.TraceReport:
            return trace_check.TraceReport(claims=[trace_check.TracedClaim(
                claim="the post's claim", where="caption", fact_ids=["fact-2"], verdict=verdict, note="checked")])
        return trace_check.EvidenceReport(claims=[trace_check.EvidenceVerdict(
            claim="the post's claim", where="caption", verdict="supported" if verdict == "traced" else "unsupported",
            quote_ids=[1], note="checked")])
    monkeypatch.setattr(free_llm, "call", call)
    monkeypatch.setattr(free_llm, "structured", lambda system, prompt, schema, **kw: call(system, prompt, schema))
    return calls


@pytest.fixture
def setup(db, monkeypatch):
    monkeypatch.setattr(config, "FB_TEXT_POSTS", True)
    monkeypatch.setattr(config, "FB_TEXT_POST_DAYS", ["mon:F1", "fri:F2"])
    monkeypatch.setattr(config, "FB_TEXT_POST_TIME", "09:00")
    # The slots below are read in the audience's zone: an operator elsewhere (DEFAULT_TIMEZONE in the real
    # environment, America/Edmonton in r3's Windows CI) sees their own time first (post_schedule.fmt)
    monkeypatch.setattr(config, "TIMEZONE", config.POST_TIMEZONE)
    monkeypatch.setattr(config, "CAROUSEL_DAYS", ["tue", "wed", "thu"])
    monkeypatch.setattr("src.fact_sheet.load", lambda topic_id, max_age_days=0: json.loads(json.dumps(SHEET)))
    return db


def _run(db, run_id="r_sun", used=("fact-1",), reel_day=MONDAY - timedelta(days=1)):
    """A run whose Reel posted on `reel_day`, its narration tracing to the `used` facts."""
    topic = db.list_all_topics()[0]["id"]
    db.create_run(run_id, topic)
    payload = {"topic_id": topic, "title": "The lower gallery",
               "narration_script": "Beneath the plaza, a gallery was cut 18 metres down.",
               "caption": "A gallery cut beneath a plaza hides a long story. What would you have built?",
               "sentence_trace": [{"sentence": "x", "fact_ids": list(used)}]}
    db.update_run(run_id, "published", script_payload=payload)
    with db._conn() as conn:
        conn.execute("UPDATE runs SET created_at = '2026-12-01T00:00:00+00:00' WHERE run_id = ?", (run_id,))
    reel = db.add_scheduled_post(run_id, "reel", reel_day.replace(hour=12).astimezone(UTC).isoformat(), [],
                                 status="published")
    return run_id, reel


# ------------------------------------------------------------------ selection
def test_f1_takes_a_spare_undisputed_fact_its_reel_did_not_state_and_never_one_on_facebook(setup):
    db = setup
    run_id, _ = _run(db)
    sel = ft.select(db, db.get_run(run_id), SHEET, ft.FORMATS["F1"])
    assert [f["id"] for f in sel.facts] == ["fact-2", "fact-3"]   # fact-1 is the Reel's; sheet order decides
    # once fact-2 is on the Page (any post kind), it is never chosen again
    content_ledger.record(db, content_ledger.PostPlan(sel.topic_id, "fb_text", ["facebook"], post_key="old",
                                                      facts=[SHEET["facts"][1]["statement"]]), "published")
    again = ft.select(db, db.get_run(run_id), SHEET, ft.FORMATS["F1"])
    assert [f["id"] for f in again.facts] == ["fact-3", "fact-5"]
    assert ft.select(db, db.get_run(run_id), SHEET, ft.FORMATS["F1"]).sources(SHEET) == ["Wikipedia"]


def test_f2_takes_a_hedged_fact_with_spare_evidence_and_skips_a_sheet_without_one(setup):
    db = setup
    run_id, _ = _run(db, used=("fact-1", "fact-2", "fact-3"))
    sel = ft.select(db, db.get_run(run_id), SHEET, ft.FORMATS["F2"])
    assert sel.lead["id"] == "fact-4" and [f["id"] for f in sel.support] == ["fact-5", "fact-6"]
    plain = dict(SHEET, facts=[f for f in SHEET["facts"] if f["id"] != "fact-4"])
    assert ft.select(db, db.get_run(run_id), plain, ft.FORMATS["F2"]) is None
    # review T1: a disputed measurement is not a myth, and unrelated evidence never supports one
    measured = dict(SHEET, facts=[dict(f, statement="About 300 people sheltered in the gallery during sieges.")
                                  if f["id"] == "fact-4" else f for f in SHEET["facts"]])
    assert ft.select(db, db.get_run(run_id), measured, ft.FORMATS["F2"]) is None
    unrelated = dict(SHEET, facts=[f for f in SHEET["facts"] if f["id"] not in ("fact-5", "fact-6")] + [
        dict(SHEET["facts"][4], id="fact-7", statement="Masons quarried the plaza stone from a nearby hill.")])
    assert ft.select(db, db.get_run(run_id), unrelated, ft.FORMATS["F2"]) is None


def test_a_fact_the_reel_said_without_a_trace_is_counted_as_used_by_its_words(setup):
    db = setup
    run_id, _ = _run(db, used=())
    payload = dict(db.get_run(run_id)["script_payload"], sentence_trace=[],
                   narration_script="In 1412 workers lined the lower gallery with fired clay tiles.")
    db.update_run(run_id, "published", script_payload=payload)
    assert "fact-2" in ft.run_used(db.get_run(run_id), SHEET)
    assert ft.select(db, db.get_run(run_id), SHEET, ft.FORMATS["F1"]).lead["id"] == "fact-1"


# ------------------------------------------------------------------ the copy gates
def _sel(code="F1"):
    facts = {f["id"]: f for f in SHEET["facts"]}
    if code == "F1":
        return ft.Selection(ft.FORMATS["F1"], "r", "01_topic", facts["fact-2"], [facts["fact-3"]])
    return ft.Selection(ft.FORMATS["F2"], "r", "01_topic", facts["fact-4"], [facts["fact-5"], facts["fact-6"]])


def _body(paragraphs):
    return ft.assemble(_draft(paragraphs))


def test_both_formats_pass_the_rules_as_written():
    for code, copy in (("F1", F1_COPY), ("F2", F2_COPY)):
        body, trace = _body(copy)
        assert ft.copy_problems(body, trace, _sel(code), SHEET, {}) == [], code


@pytest.mark.parametrize("code,old,new,found", [
    ("F1", "Which surprises you more, the fired clay tiles or the walls that kept dry?",
     "Which surprises you more? Let us know in the comments.", "engagement bait"),
    ("F1", "Which surprises you more", "You won't believe which surprises you more", "engagement bait"),
    ("F1", "workers lined", "three hundred workers lined", "300 (in words) is not in the chosen facts"),
    ("F1", "In 1412,", "In the twelfth century,", "the 12th century is not in the chosen facts"),
    ("F1", "Which surprises you more, the fired clay tiles or the walls that kept dry?",
     "Why did the Romans abandon it after the plague?", "cannot be the question"),
    ("F1", "Which surprises you more, the fired clay tiles or the walls that kept dry?",
     "Did the builders abandon the walls after a plague?", "are not in the chosen facts"),
    ("F1", "fired clay tiles.", "fired clay tiles. #History", "hashtag"),
    ("F1", "fired clay tiles.", "fired clay tiles, see en.wikipedia.org.", "link"),
    ("F1", "In 1412,", "In 1312,", "1312 is not in the chosen facts"),
    ("F1", "THE TILES WERE MORE", "THE TILES WERE MORE", None),   # control row: unchanged copy passes
    ("F2", "By one estimate, about 300 people", "Exactly 300 people", "the signed figure is hedged"),
    ("F2", "By one estimate, about 300 people", "About 300 people", "without its hedge"),   # T2: not a hedge
    ("F2", "is still unknown", "is now settled", "calls a contested question settled"),
    ("F2", "is still unknown", "was proven false", "settled"),
    ("F2", "is still unknown", "has been cracked", "settled"),
    ("F2", "is still unknown", "is clear: we now know", "settled"),
    ("F2", "is still unknown", "is established", "settled"),
    ("F2", "Here is what the record shows.", "The builders never finished the work.", "not one of the allowed framing"),
    ("F2", "Here is what the record shows.", "It was a hoax.", "not one of the allowed framing"),
])
def test_a_rule_breaking_draft_is_refused_with_the_reason(code, old, new, found):
    body, trace = _body(F1_COPY if code == "F1" else F2_COPY)
    body = body.replace(old, new)
    for t in trace:
        t["sentence"] = t["sentence"].replace(old, new)
    problems = ft.copy_problems(body, trace, _sel(code), SHEET, {})
    if found is None:
        assert problems == []
    else:
        assert any(found in p for p in problems), problems


def test_length_first_line_and_the_runs_own_sentences_are_held():
    body, trace = _body(F1_COPY[:1])
    assert any("words; F1" in p for p in ft.copy_problems(body, trace, _sel(), SHEET, {}))
    body, trace = _body(F1_COPY)
    reel = {"narration_script": "The tiles were more than a finish: they kept the gallery walls dry through "
                                "seasonal floods. Then the river rose."}
    assert any("repeats the run's own copy" in p for p in ft.copy_problems(body, trace, _sel(), SHEET, reel))
    long_first = body.replace("In 1412, workers lined a buried gallery with fired clay tiles.",
                              "In 1412, long before anyone in the town thought of it, workers lined a buried gallery "
                              "under the square with fired clay tiles.")
    assert any("first line" in p for p in ft.copy_problems(long_first, None, _sel(), SHEET, {}))


# ------------------------------------------------------------------ drafting end to end
def _plan(db, monkeypatch, writer, now=NOW):
    monkeypatch.setattr(script_engine, "_structured", writer)
    current = ft.slot_for   # the draft's card names its slot as of `now`, never the real clock (it failed from 7 Dec)
    planned_at = now
    monkeypatch.setattr(ft, "slot_for", lambda db_, post, now=None: current(db_, post, now or planned_at))
    said = []
    made = ft.plan_drafts(db, now, say=lambda text, buttons=None, **item: said.append((text, buttons, item)))
    return made, said


def test_the_slot_s_draft_is_written_checked_and_put_on_its_review_card(setup, monkeypatch):
    db = setup
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)   # the item's fields (key, section) are sent
    run_id, _ = _run(db)
    checks = _checkers(monkeypatch)
    writer = Writer(F1_COPY)
    made, said = _plan(db, monkeypatch, writer)
    assert len(made) == 1 and len(writer.prompts) == 1
    assert "[fact-2] LEAD" in writer.prompts[0] and "[fact-1]" not in writer.prompts[0]
    assert checks == ["TraceReport", "EvidenceReport"]   # both fact checks ran on it
    post = ft.get(db, made[0])
    assert post["status"] == ft.DRAFT and post["kind"] == "fb_text" and post["run_id"] == run_id
    assert post["due_at"] == MONDAY.astimezone(UTC).isoformat()
    text = post["detail"]["text"]
    assert text.endswith("\n\nSource: Wikipedia") and text.startswith("In 1412, workers lined a buried gallery")
    card, buttons, item = said[0]
    assert item["key"] == f"fbtext:{post['id']}" and item["section"] == "needs"
    assert "word for word" in card and json.dumps(text)[1:-1].replace("\\n", "\n") in card.replace("&#x27;", "'")
    assert "Fact fact-2" in card and "Fact fact-3" in card and "Named in the post: Wikipedia" in card
    assert "F1 The Detail" in card and "Mon 07 Dec 09:00" in card
    data = [b["callback_data"] for row in buttons for b in row]
    assert data == [f"fbtask:{post['id']}", f"fbtedit:{post['id']}", f"fbtskip:{post['id']}"]
    assert all(len(d.encode()) <= 64 for d in data) and not ft.plan_drafts(db, NOW)   # drafted once


def test_a_writer_that_keeps_baiting_gets_one_revision_then_the_slot_is_skipped_with_its_reason(setup, monkeypatch):
    db = setup
    _run(db)
    _checkers(monkeypatch)
    bait = [[(s.replace("kept dry?", "kept dry? Let us know in the comments."), i) for s, i in p]
            for p in F1_COPY]
    writer = Writer(bait)
    made, said = _plan(db, monkeypatch, writer)
    post = ft.get(db, made[0])
    assert len(writer.prompts) == 2 and "Let us know in the comments" in writer.prompts[1]
    assert post["status"] == ft.SKIPPED and "failed the checks" in post["detail"]["reason"]
    assert "Approve" not in json.dumps(said[0][1])


def test_a_draft_the_fact_check_refuses_is_never_offered(setup, monkeypatch):
    db = setup
    _run(db)
    _checkers(monkeypatch, verdict="contradicts")
    made, _ = _plan(db, monkeypatch, Writer(F1_COPY))
    post = ft.get(db, made[0])
    assert post["status"] == ft.SKIPPED and any("fact check" in p for p in post["detail"]["problems"])


def test_a_caption_another_post_carried_is_refused_by_the_ledger(setup, monkeypatch):
    db = setup
    run_id, _ = _run(db)
    _checkers(monkeypatch)
    body, _ = _body(F1_COPY)
    content_ledger.record(db, content_ledger.PostPlan("01_topic", "reel", ["facebook"], run_id="r_other",
                                                      caption=body), "published")
    made, _ = _plan(db, monkeypatch, Writer(F1_COPY))
    post = ft.get(db, made[0])
    assert post["status"] == ft.SKIPPED and any("repeats word for word" in p for p in post["detail"]["problems"])


# ------------------------------------------------------------------ slots
def test_slots_skip_carousel_days_and_hold_one_facebook_feed_post_a_day(setup, monkeypatch):
    db = setup
    monkeypatch.setattr(config, "FB_TEXT_POST_DAYS", ["mon:F1", "tue:F2", "fri:F2", "xyz:F1", "sat:F9"])
    assert ft.slot_days() == {"mon": "F1", "fri": "F2"}        # Tuesday is a carousel day; bad entries dropped
    assert ft.format_for(FRIDAY).code == "F2" and ft.slot_on(MONDAY.date()) == MONDAY
    assert ft.slot_on((MONDAY + timedelta(days=1)).date()) is None
    run_id, _ = _run(db)
    assert ft.source_run(db, MONDAY) == run_id and ft.source_run(db, FRIDAY) is None
    other = db.add_scheduled_post(run_id, "fb_text", MONDAY.astimezone(UTC).isoformat(), [])
    assert ft.feed_day_taken(db, MONDAY.date())                # another text post that day: taken
    assert ft.feed_day_taken(db, MONDAY.date(), exclude_id=other) is None
    monkeypatch.setattr(script_engine, "_structured", Writer(F1_COPY))
    assert ft.plan_drafts(db, NOW) == []                        # Monday has its one feed post: no second draft


# ------------------------------------------------------------------ the card through the bot
def _draft_post(db, monkeypatch):
    _run(db)
    _checkers(monkeypatch)
    made, _ = _plan(db, monkeypatch, Writer(F1_COPY))
    return made[0]


def _wired(db, monkeypatch, tmp_path):
    from tests.test_tg_g4_fix import _bot
    monkeypatch.setattr(post_schedule, "LEAD", timedelta(minutes=10))
    monkeypatch.setattr(ft, "slot_for", _fixed_slot(ft.slot_for))
    bot, wire, _, handle = _bot(db, monkeypatch, tmp_path / "assets", tmp_path)
    wire.messages[42] = {"text": "panel"}
    return bot, wire, handle


def _fixed_slot(real):
    def at_now(db, post, now=None):
        return real(db, post, now or NOW)
    return at_now


def _tap(bot, handle, wire, data):
    from tests.test_tg_g4_fix import _keyboard, _tap as tap
    tap(bot, handle, 42, data)
    return wire.messages[42].get("text") or wire.messages[42].get("caption") or "", _keyboard(wire, 42)


_REPLIES = iter(range(9000, 9500))


def _reply(bot, handle, wire, text, to=42):
    """A message answering the panel message `to` (Telegram's reply_to_message carries its text)."""
    bot._process_update({"message": {"message_id": next(_REPLIES), "text": text, "chat": {"id": 100}, "from": {"id": 7},
                                     "reply_to_message": {"message_id": to,
                                                          "text": wire.messages[to].get("text") or ""}}}, handle)


def _ledger(db, post_id):
    with db._conn() as conn:
        return [dict(r) for r in conn.execute("SELECT item, state, platform, booking_id FROM content_ledger "
                                              "WHERE post_key = ?", (f"fbtext:{post_id}",))]


def test_approve_and_post_books_the_exact_text_once_and_a_second_tap_does_nothing(setup, monkeypatch, tmp_path):
    db = setup
    pid = _draft_post(db, monkeypatch)
    bot, wire, handle = _wired(db, monkeypatch, tmp_path)
    text, keys = _tap(bot, handle, wire, f"fbt:{pid}")
    assert "📝" in text and "Facebook text post" in text and f"fbtask:{pid}" in keys and "cdash:" in keys
    text, keys = _tap(bot, handle, wire, f"fbtask:{pid}")
    go = next(k for k in keys if k.startswith("fbtgo:"))
    assert "Post this on Facebook?" in text and "Mon 07 Dec 09:00" in text and len(go.encode()) <= 64
    assert ft.get(db, pid)["status"] == ft.DRAFT                # asking books nothing
    text, keys = _tap(bot, handle, wire, go)
    post = ft.get(db, pid)
    assert post["status"] == "pending" and post["due_at"] == MONDAY.astimezone(UTC).isoformat()
    assert "Approved · booked" in text and not any(k.startswith(("fbtask", "fbtgo")) for k in keys)
    rows = _ledger(db, pid)
    assert {r["item"] for r in rows} == {"fact", "caption"} and {r["state"] for r in rows} == {"booked"}
    assert all(r["booking_id"] == pid and r["platform"] == "facebook" for r in rows)
    assert not notifications.has_open(db, ft.item_key(pid))
    before = db.list_scheduled_posts(("pending",))
    text, keys = _tap(bot, handle, wire, go)                    # the same old button again
    assert "Nothing changed" in text and "booked" in text
    assert db.list_scheduled_posts(("pending",)) == before and len(_ledger(db, pid)) == len(rows)


def test_a_confirmation_stands_only_for_the_text_it_showed(setup, monkeypatch, tmp_path):
    db = setup
    pid = _draft_post(db, monkeypatch)
    bot, wire, handle = _wired(db, monkeypatch, tmp_path)
    _, keys = _tap(bot, handle, wire, f"fbtask:{pid}")
    go = next(k for k in keys if k.startswith("fbtgo:"))
    text, _ = _tap(bot, handle, wire, f"fbtedit:{pid}")
    assert "Reply to this message" in text
    new = ("In 1412, workers lined the lower gallery with fired clay tiles, and it mattered. The tiles kept the "
           "gallery walls dry through seasonal floods, season after season, while the water rose and fell outside. "
           "A finish that also guards the structure is rare. Which surprises you more, the tiles or the walls that "
           "kept dry?")
    _reply(bot, handle, wire, new)
    post = ft.get(db, pid)
    assert post["status"] == ft.DRAFT and post["detail"]["revision"] == 2 and post["detail"]["edited"]
    assert post["detail"]["text"] == new + "\n\nSource: Wikipedia"
    text, keys = _tap(bot, handle, wire, go)                    # the confirmation given for the old text
    assert "Not booked" in text and "changed since you confirmed" in text and f"fbtask:{pid}" in keys
    assert ft.get(db, pid)["status"] == ft.DRAFT


def test_an_edit_that_breaks_a_rule_is_not_taken(setup, monkeypatch, tmp_path):
    db = setup
    pid = _draft_post(db, monkeypatch)
    bot, wire, handle = _wired(db, monkeypatch, tmp_path)
    old = ft.get(db, pid)["detail"]["text"]
    _tap(bot, handle, wire, f"fbtedit:{pid}")
    _reply(bot, handle, wire, "Tiles from 1412! Share this with a friend who loves history!!")
    post = ft.get(db, pid)
    assert post["detail"]["text"] == old and post["detail"]["revision"] == 1
    assert any("was not taken" in (m.get("text") or "") for m in wire.messages.values())


def test_skip_is_undone_while_its_slot_is_ahead_and_a_second_skip_is_a_no_op(setup, monkeypatch, tmp_path):
    db = setup
    pid = _draft_post(db, monkeypatch)
    bot, wire, handle = _wired(db, monkeypatch, tmp_path)
    text, keys = _tap(bot, handle, wire, f"fbtskip:{pid}")
    assert ft.get(db, pid)["status"] == ft.SKIPPED and f"fbtundo:{pid}" in keys and "Skipped" in text
    text, _ = _tap(bot, handle, wire, f"fbtskip:{pid}")
    assert "Nothing changed" in text and ft.get(db, pid)["status"] == ft.SKIPPED
    _tap(bot, handle, wire, f"fbtundo:{pid}")
    assert ft.get(db, pid)["status"] == ft.DRAFT
    assert _ledger(db, pid) == []                               # nothing booked, nothing held


def test_the_screens_are_registered_with_one_home():
    from src.telegram_ui import SCREENS, with_nav
    for key in ("fbt", "fbtask", "fbtedit", "fbtgo", "fbtskip", "fbtundo", "fbtok", "fbtno"):
        assert key in SCREENS and SCREENS[key][2] == "cposts:"
    rows = with_nav([[{"text": "x", "callback_data": "fbt:1"}], [control.HOME]], "cposts:")
    assert sum(b["callback_data"] == "cdash:" for row in rows for b in row) == 1


# ------------------------------------------------------------------ publishing
def _coordinator(db, publisher, only_promoted):
    c = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    c.db, c.schedule_posts, c.only_promoted = db, True, only_promoted
    c.notices = []
    c._alert = lambda text, **k: c.notices.append(text)
    c.publisher = publisher
    return c


def _booked(db, monkeypatch, tmp_path):
    pid = _draft_post(db, monkeypatch)
    monkeypatch.setattr(ft, "slot_for", _fixed_slot(ft.slot_for))
    token = ft.consent(db, ft.get(db, pid))
    assert ft.handle(db, "fbtgo", f"{pid}:{token}", dry_run=False)
    return ft.get(db, pid)


def test_a_dry_run_daemon_records_the_envelope_and_sends_nothing(setup, monkeypatch, tmp_path):
    db = setup
    post = _booked(db, monkeypatch, tmp_path)
    sent = []
    monkeypatch.setattr("src.publisher.requests.post", lambda *a, **k: sent.append(a) or 1 / 0)
    up = UploadPostPublisher(api_key="k", user="u", facebook_page_id="123")
    c = _coordinator(db, MetaPublisher(db, publishers=[up]), only_promoted=True)
    c._post_one_due(post, MONDAY.astimezone(UTC) + timedelta(minutes=1))
    assert sent == [] and ft.get(db, post["id"])["status"] == "simulated"
    pub = [p for p in db.list_publications(post["run_id"]) if p["channel"] == "upload-post:fb_text"]
    envelope = json.loads(pub[0]["response_payload_json"])["envelope"]
    assert pub[0]["status"] == "simulated" and envelope["endpoint"] == "upload_text"
    assert envelope["text"] == post["detail"]["text"] and envelope["request_id"] == ft.idempotency_key(post)
    assert ft.idempotency_key(post) == f"fbtext-{post['id']}-r1-{ft.text_sha(post['detail']['text'])[:8]}"
    assert ["title", post["detail"]["text"]] in envelope["fields"] and ["facebook_page_id", "123"] in envelope["fields"]
    assert any("dry run" in n for n in c.notices)
    assert {r["state"] for r in _ledger(db, post["id"])} == {"booked"}   # released: the booking did not post
    assert ft.select(db, db.get_run(post["run_id"]), SHEET, ft.FORMATS["F1"]).lead["id"] == "fact-2"


def test_a_live_post_goes_to_upload_text_once_with_its_key_and_is_recorded(setup, monkeypatch, tmp_path):
    db = setup
    post = _booked(db, monkeypatch, tmp_path)
    sent = []

    def fake_post(url, headers=None, data=None, timeout=None, **kw):
        sent.append({"url": url, "headers": headers, "data": data})
        return SimpleNamespace(status_code=200, json=lambda: {"success": True, "results": {
            "facebook": {"success": True, "post_url": "https://facebook.example/post/1"}}})
    monkeypatch.setattr("src.publisher.requests.post", fake_post)
    up = UploadPostPublisher(api_key="k", user="u", facebook_page_id="123")
    c = _coordinator(db, MetaPublisher(db, publishers=[up]), only_promoted=False)
    c._post_one_due(post, MONDAY.astimezone(UTC) + timedelta(minutes=1))
    assert len(sent) == 1 and sent[0]["url"].endswith("/upload_text")
    assert sent[0]["headers"]["Idempotency-Key"] == ft.idempotency_key(post)
    assert ("title", post["detail"]["text"]) in sent[0]["data"] and ("platform[]", "facebook") in sent[0]["data"]
    assert ("facebook_page_id", "123") in sent[0]["data"]
    assert ft.get(db, post["id"])["status"] == "published"
    rows = _ledger(db, post["id"])
    assert {r["state"] for r in rows} == {"published"} and {r["item"] for r in rows} == {"fact", "caption"}
    # never repeated: its facts are on the Page now
    assert ft.select(db, db.get_run(post["run_id"]), SHEET, ft.FORMATS["F1"]).lead["id"] == "fact-5"
    # the receipt and the episode page (History of its posts) show it, with its link
    text, _ = control.posting_episode(db, post["run_id"])
    assert "Facebook text post" in text and "facebook.example/post/1" in control._post_links(db, post["run_id"],
                                                                                               "fb_text")
    assert "facebook.example" not in control._post_links(db, post["run_id"], "reel")
    c._post_one_due(ft.get(db, post["id"]), MONDAY.astimezone(UTC) + timedelta(minutes=2))
    assert len(sent) == 1                                       # a settled booking is never sent again


def test_a_missed_slot_expires_instead_of_posting_late_and_frees_its_facts(setup, monkeypatch, tmp_path):
    db = setup
    post = _booked(db, monkeypatch, tmp_path)
    monkeypatch.setattr("src.publisher.requests.post", lambda *a, **k: 1 / 0)
    c = _coordinator(db, MetaPublisher(db, publishers=[UploadPostPublisher(api_key="k", user="u",
                                                                           facebook_page_id="1")]), False)
    c._post_one_due(post, MONDAY.astimezone(UTC) + timedelta(hours=4))
    assert ft.get(db, post["id"])["status"] == "expired" and any("slot passed" in n for n in c.notices)
    assert ft.select(db, db.get_run(post["run_id"]), SHEET, ft.FORMATS["F1"]).lead["id"] == "fact-2"


def test_a_text_post_stands_when_its_runs_reel_booking_is_cancelled(setup, monkeypatch, tmp_path):
    db = setup
    post = _booked(db, monkeypatch, tmp_path)
    with db._conn() as conn:
        conn.execute("UPDATE runs SET status = 'scheduled' WHERE run_id = ?", (post["run_id"],))
        conn.execute("UPDATE scheduled_posts SET status = 'pending' WHERE kind = 'reel'")
    assert db.cancel_reel_bookings(post["run_id"]) == 1
    assert ft.get(db, post["id"])["status"] == "pending"


def test_a_writer_that_cannot_run_leaves_the_slot_to_the_next_pass(setup, monkeypatch):
    db = setup
    _run(db)
    _checkers(monkeypatch)

    def down(*a, **k):
        raise RuntimeError("quota reached")
    made, said = _plan(db, monkeypatch, down)
    assert made == [] and "not drafted" in said[0][0] and "quota reached" in said[0][0]
    assert not db.list_scheduled_posts((ft.DRAFT, ft.SKIPPED))
    made, _ = _plan(db, monkeypatch, Writer(F1_COPY))        # the next pass drafts it
    assert ft.get(db, made[0])["status"] == ft.DRAFT


def test_only_a_reply_to_the_edit_prompt_is_taken_as_the_new_text(setup, monkeypatch, tmp_path):
    """Lander ruling 2026-12-06 (as QF-165): never any message in the window; only a reply to that post's prompt."""
    db = setup
    pid = _draft_post(db, monkeypatch)
    bot, wire, handle = _wired(db, monkeypatch, tmp_path)
    old = ft.get(db, pid)["detail"]["text"]
    text, _ = _tap(bot, handle, wire, f"fbtedit:{pid}")
    assert f"[text post {pid}@1]" in text and "Reply to this message" in text
    new = ("In 1412, workers lined the lower gallery with fired clay tiles, and it mattered. The tiles kept the "
           "gallery walls dry through seasonal floods, season after season, while the water rose and fell outside. "
           "A finish that also guards the structure is rare. Which surprises you more, the tiles or the walls that "
           "kept dry?")
    from tests.test_tg_g4_fix import _type
    _type(bot, handle, new)                                     # not a reply: not taken
    wire.messages[77] = {"text": "another card"}
    _reply(bot, handle, wire, new, to=77)                       # a reply to another message: not taken
    stale = f"[text post {pid}@0]"
    wire.messages[78] = {"text": f"an older prompt {stale}"}
    _reply(bot, handle, wire, new, to=78)                       # an older revision's prompt: not taken
    assert ft.get(db, pid)["detail"]["text"] == old and ft.get(db, pid)["detail"]["revision"] == 1
    _tap(bot, handle, wire, f"fbtedit:{pid}")
    _reply(bot, handle, wire, new)                              # the prompt itself: taken
    assert ft.get(db, pid)["detail"]["revision"] == 2


def test_the_one_framing_line_comes_from_the_approved_list_and_the_question_from_the_facts():
    """Lander ruling 2026-12-06 (review T3): no free framing text; the question asks, it never claims."""
    body, trace = _body(F2_COPY)
    extra = [("Here is what the sources show.", [])]
    body2, trace2 = _body(F2_COPY[:1] + [F2_COPY[1] + extra] + F2_COPY[2:])
    assert ft.copy_problems(body, trace, _sel("F2"), SHEET, {}) == []
    assert any("at most 1 framing line" in p for p in ft.copy_problems(body2, trace2, _sel("F2"), SHEET, {}))
    assert ft.framing_problem("Here is what the record shows.", _sel("F1")) == ""
    assert ft.framing_problem("The record says otherwise.", _sel("F1"))      # never on F1
    assert ft.framing_problem("the builders never finished the work.", _sel("F2"))
    sel = _sel("F1")
    assert ft.question_problem("Which surprises you more, the fired clay tiles or the walls that kept dry?", sel) == ""
    assert "name" in ft.question_problem("Did Napoleon really order the tiles sealed?", sel)
    assert "number" in ft.question_problem("Were three hundred tiles laid?", sel)
    assert "not in the chosen facts" in ft.question_problem("Why did the workers abandon the walls after the plague?",
                                                            sel)
    assert "over 20 words" in ft.question_problem("Which " + "tiles " * 25 + "?", sel)
    assert ft.FRAMING_LINES["F2"][0] in ft._prompt(_sel("F2"), "t")      # the writer is given the list


def test_a_draft_approved_after_its_slot_waits_for_the_next_day_of_its_own_format(setup, monkeypatch):
    db = setup
    pid = _draft_post(db, monkeypatch)                          # F1, written for Monday 7 Dec
    post = ft.get(db, pid)
    tuesday = MONDAY.astimezone(UTC) + timedelta(days=1)
    slot = ft.slot_for(db, post, now=tuesday)
    assert slot == MONDAY + timedelta(days=7)                   # the next Monday, never Friday's F2 slot
    assert ft.format_for(slot).code == "F1"
    monkeypatch.setattr(ft, "slot_for", lambda db, post, now=None: slot_for_real(db, post, tuesday))
    text, _ = ft.card(db, post)
    assert "Mon 14 Dec 09:00" in text


def test_the_upload_text_request_names_the_vendor_s_fields():
    """docs.upload-post.com/api/upload-text (lander-verified 2026-12-06): title carries the Facebook text; user,
    platform[], title and facebook_page_id are required; the idempotency key also goes as the request id."""
    from src.publisher import text_request
    fields = text_request("u", "123", "The text.", "fbtext-1-r1")
    names = [k for k, _ in fields]
    assert {"user", "platform[]", "title", "facebook_page_id"} <= set(names)
    assert ("title", "The text.") in fields and ("platform[]", "facebook") in fields
    assert ("facebook_page_id", "123") in fields and ("request_id", "fbtext-1-r1") in fields
    assert not {"description", "facebook_title", "link", "photos[]"} & set(names)


# ------------------------------------------------------------------ round 2: real fact sheets (review T1, T2, T6)
SHEETS = Path(__file__).resolve().parents[1] / "data" / "fact_sheets"
REAL = ("richat_structure_sahara_eye", "voynich_manuscript", "antikythera_mechanism", "hal_saflieni_hypogeum",
        "gol_gumbaz_whispering_gallery", "tunguska_event_1908", "wieliczka_salt_mine", "singing_colossi_of_memnon",
        "greek_fire_siphon", "odessa_catacombs", "derinkuyu_underground_city", "nazca_lines_runway_paradox")


def _real(topic):
    return json.loads((SHEETS / f"{topic}.json").read_text(encoding="utf-8"))


def _fact(sheet, fid):
    return next(f for f in sheet["facts"] if f["id"] == fid)


def test_f2_on_the_real_sheets_leads_only_with_a_belief_and_related_evidence(setup):
    db = setup
    topic = db.list_all_topics()[0]["id"]
    db.create_run("r_real", topic)
    db.update_run("r_real", "published", script_payload={"topic_id": topic, "title": "t"})
    richat = _real("richat_structure_sahara_eye")
    assert ft.is_contested(_fact(richat, "fact-13"))        # Plato's Atlantis, "refuted": a recorded belief
    assert not ft.is_contested(_fact(richat, "fact-2"))     # a disputed diameter is not a myth
    assert not ft.is_contested(_fact(_real("hal_saflieni_hypogeum"), "daily_visitor_limit"))
    leads = {}
    for topic_id in REAL:
        sheet = _real(topic_id)
        sel = ft.select(db, {"run_id": "r_real", "topic_id": topic, "script_payload": {}}, sheet, ft.FORMATS["F2"])
        if sel is None:
            continue
        leads[topic_id] = sel.lead["id"]
        assert ft.is_contested(sel.lead), (topic_id, sel.lead["statement"])
        assert sel.support and all(ft.related(sel.lead, f, sheet) and not f.get("disputed") for f in sel.support)
    assert leads.get("richat_structure_sahara_eye") == "fact-13"
    assert "hal_saflieni_hypogeum" not in leads and "gol_gumbaz_whispering_gallery" not in leads
    assert "F2" in ft.skip_reason(ft.FORMATS["F2"]) or "belief" in ft.skip_reason(ft.FORMATS["F2"])


def test_a_disputed_fact_needs_its_own_hedge_or_a_dispute_marker_never_a_bare_approximator():
    richat, voynich, anti = _real("richat_structure_sahara_eye"), _real("voynich_manuscript"), \
        _real("antikythera_mechanism")
    # the three sheets' own hedge wordings pass (review T2's false refusals)
    assert ft.hedged("Field surveys record it at 40 kilometres across, though satellite observations describe it as "
                     "spanning almost 50 km.", _fact(richat, "fact-2"))
    assert ft.hedged("Lexical analyses vary, with counts of unique words ranging from 8,114 to 9,000.",
                     _fact(voynich, "fact-12"))
    assert ft.hedged("Proposals include 204 BC and 23 December 178 BC.", _fact(anti, "calibration-date-debate"))
    # a statement that already carries "approximately" / "up to" / "about" is not hedged by it
    for topic_id in ("gol_gumbaz_whispering_gallery", "tunguska_event_1908", "wieliczka_salt_mine"):
        for f in (f for f in _real(topic_id)["facts"] if f.get("disputed")):
            if not ft.DISPUTE_MARKERS.search(f["statement"]):
                assert not ft.hedged(f["statement"], f), (topic_id, f["id"])
                assert not ft.hedged("Talk about a striking record: " + f["statement"], f)
    assert ft.hedged("By one estimate, the dome is wide.", {"statement": "x", "hedge": ""})


def test_decimal_points_do_not_split_a_sentence_and_the_voynich_hedge_passes():
    voynich = _real("voynich_manuscript")
    f5 = _fact(voynich, "fact-5")
    sentences = [m.group(0).strip() for m in ft._SENTENCE.finditer(f5["hedge"][0].upper() + f5["hedge"][1:])]
    assert len(sentences) == 1
    sel = ft.Selection(ft.FORMATS["F1"], "r", "voynich_manuscript", f5, [])
    body = f5["hedge"][0].upper() + f5["hedge"][1:]
    assert not [p for p in ft.copy_problems(body, None, sel, voynich, {}) if "hedge" in p]


def test_a_fact_the_run_showed_on_screen_or_said_in_its_hedge_words_is_not_spare():
    sheet = _real("voynich_manuscript")
    f12 = _fact(sheet, "fact-12")
    run = {"run_id": "r", "topic_id": "voynich_manuscript", "created_at": None,
           "script_payload": {"stat_cards": [{"value": "9,000", "label": "lexical analyses unique words counts"}]}}
    assert "fact-12" in ft.run_used(run, sheet)
    hedge_only = {"run_id": "r", "topic_id": "v", "created_at": None,
                  "script_payload": {"narration_script": f12["hedge"]}}
    assert "fact-12" in ft.run_used(hedge_only, sheet)
    assert "fact-12" not in ft.run_used({"run_id": "r", "topic_id": "v", "script_payload": {}}, sheet)


# ------------------------------------------------------------------ round 2: cancel, reconcile, undo (C1-C4)
def test_a_booked_text_post_is_cancelled_from_its_card_once_and_its_facts_are_free(setup, monkeypatch, tmp_path):
    db = setup
    post = _booked(db, monkeypatch, tmp_path)
    text, rows = ft.card(db, post)
    assert f"cancelask:{post['id']}" in [b["callback_data"] for row in rows for b in row]
    episode, buttons = control.posting_episode(db, post["run_id"])
    assert f"cancelask:{post['id']}" in [b["callback_data"] for row in buttons for b in row]
    from src.posting_view import confirm_cancel
    ask, keys = confirm_cancel(db, post["id"])
    assert "Only this Facebook text post booking is cancelled" in ask
    c = _coordinator(db, None, False)
    assert "Facebook text post booking cancelled" in c.cancel_post(post["id"])
    assert ft.get(db, post["id"])["status"] == "cancelled"
    assert "no longer pending" in c.cancel_post(post["id"])          # a replayed tap does nothing
    assert ft.select(db, db.get_run(post["run_id"]), SHEET, ft.FORMATS["F1"]).lead["id"] == "fact-2"


def test_cancelling_the_reel_or_remaking_it_says_the_text_post_stays_and_offers_its_cancel(setup, monkeypatch,
                                                                                           tmp_path):
    db = setup
    post = _booked(db, monkeypatch, tmp_path)
    reel = db.add_scheduled_post(post["run_id"], "reel", (MONDAY + timedelta(days=2)).astimezone(UTC).isoformat(), [])
    from src.posting_view import confirm_cancel, confirm_new_version
    for text, rows in (confirm_cancel(db, reel), confirm_new_version(db, post["run_id"])):
        assert "Facebook text post" in text and "stays booked" in text
        assert f"cancelask:{post['id']}" in [b["callback_data"] for row in rows for b in row]
    # C2 (b): its booked ledger rows hold even when its run is superseded
    with db._conn() as conn:
        conn.execute("UPDATE runs SET status = 'rejected' WHERE run_id = ?", (post["run_id"],))
    assert ft.select(db, db.get_run(post["run_id"]), SHEET, ft.FORMATS["F1"]).lead["id"] == "fact-5"


def test_an_unknown_text_post_is_settled_once_by_the_operator(setup, monkeypatch, tmp_path):
    db = setup
    post = _booked(db, monkeypatch, tmp_path)
    db.update_scheduled_post(post["id"], "unknown", detail=post["detail"])
    text, rows = ft.card(db, ft.get(db, post["id"]))
    keys = [b["callback_data"] for row in rows for b in row]
    assert f"fbtok:{post['id']}" in keys and f"fbtno:{post['id']}" in keys
    ft.handle(db, "fbtok", str(post["id"]), dry_run=False)
    assert ft.get(db, post["id"])["status"] == "published"
    assert {r["state"] for r in _ledger(db, post["id"])} == {"published"}
    text, _ = ft.handle(db, "fbtno", str(post["id"]), dry_run=False)   # the other old button: nothing changes
    assert "Nothing changed" in text and ft.get(db, post["id"])["status"] == "published"


def test_undo_skip_puts_the_draft_back_in_needs_you(setup, monkeypatch, tmp_path):
    db = setup
    pid = _draft_post(db, monkeypatch)
    monkeypatch.setattr(ft, "slot_for", _fixed_slot(ft.slot_for))
    ft.handle(db, "fbtskip", str(pid), dry_run=False)
    assert not notifications.has_open(db, ft.item_key(pid))
    ft.handle(db, "fbtundo", str(pid), dry_run=False)
    item = notifications.open_item(db, ft.item_key(pid))
    assert item is not None and item["section"] == "needs" and f"fbtask:{pid}" in json.dumps(item, default=str)


# ------------------------------------------------------------------ round 2: the guards the mutations survived (X1)
def test_a_reel_that_fails_or_goes_unknown_never_cancels_the_runs_text_post(setup, monkeypatch, tmp_path):
    db = setup
    post = _booked(db, monkeypatch, tmp_path)
    due = MONDAY.astimezone(UTC) + timedelta(days=2)
    reel = db.add_scheduled_post(post["run_id"], "reel", due.isoformat(), [])
    story = db.add_scheduled_post(post["run_id"], "story", (due + timedelta(minutes=45)).isoformat(), ["s.jpg"])
    c = _coordinator(db, None, False)
    c._publish_booking = lambda pid, rid: {"status": "failed", "publish_result": {"error": "x"}}
    c._post_one_due(next(p for p in db.list_scheduled_posts(("pending",)) if p["id"] == reel), due)
    assert ft.get(db, post["id"])["status"] == "pending" and ft.get(db, story) is None
    assert next(p for p in db.list_scheduled_posts(("cancelled",)) if p["id"] == story)
    reel2 = db.add_scheduled_post(post["run_id"], "reel", (due + timedelta(days=1)).isoformat(), [])
    c._unknown_booking(next(p for p in db.list_scheduled_posts(("pending",)) if p["id"] == reel2),
                       RuntimeError("timed out"))
    assert ft.get(db, post["id"])["status"] == "pending"


def test_a_confirmation_token_is_used_up_by_its_first_use(setup, monkeypatch):
    db = setup
    pid = _draft_post(db, monkeypatch)
    monkeypatch.setattr(ft, "slot_for", _fixed_slot(ft.slot_for))
    token = ft.consent(db, ft.get(db, pid))
    stale, held = ft.consume(db, pid, token)
    assert stale is None and held["post"] == pid
    stale, held = ft.consume(db, pid, token)
    assert held is None and "already used" in stale


def test_with_text_posts_off_the_planner_never_calls_the_writer(setup, monkeypatch):
    db = setup
    _run(db)
    monkeypatch.setattr(config, "FB_TEXT_POSTS", False)
    writer = Writer(F1_COPY)
    made, said = _plan(db, monkeypatch, writer)
    assert made == [] and said == [] and writer.prompts == [] and not db.list_scheduled_posts((ft.DRAFT, ft.SKIPPED))


def test_set_text_refuses_an_edit_for_an_older_revision(setup, monkeypatch):
    db = setup
    pid = _draft_post(db, monkeypatch)
    text, _ = ft.set_text(db, ft.get(db, pid), "0", "Anything at all.")
    assert "changed since you opened Edit text" in text and ft.get(db, pid)["detail"]["revision"] == 1


# ------------------------------------------------------------------ round 2: schedule (S1)
def test_a_carousel_on_the_day_holds_it_and_a_bad_time_plans_nothing(setup, monkeypatch, tmp_path):
    db = setup
    run_id, _ = _run(db)
    db.add_scheduled_post(run_id, "carousel", MONDAY.replace(hour=19).astimezone(UTC).isoformat(), ["c.jpg"])
    assert "carousel" in ft.feed_day_taken(db, MONDAY.date())
    monkeypatch.setattr(config, "FB_TEXT_POST_TIME", "9:xx")
    assert ft.slot_days() == {} and ft.plan_drafts(db, NOW) == []
    monkeypatch.setattr(config, "FB_TEXT_POST_TIME", "25:00")
    assert ft.slot_days() == {}


def test_a_text_post_whose_day_was_taken_since_is_not_posted(setup, monkeypatch, tmp_path):
    db = setup
    post = _booked(db, monkeypatch, tmp_path)
    db.add_scheduled_post(post["run_id"], "carousel", MONDAY.replace(hour=19).astimezone(UTC).isoformat(),
                          ["c.jpg"], status="published")
    monkeypatch.setattr("src.publisher.requests.post", lambda *a, **k: 1 / 0)
    c = _coordinator(db, MetaPublisher(db, publishers=[UploadPostPublisher(api_key="k", user="u",
                                                                           facebook_page_id="1")]), False)
    c._post_one_due(post, MONDAY.astimezone(UTC) + timedelta(minutes=1))
    assert ft.get(db, post["id"])["status"] == "expired" and any("one non-Reel feed post" in n for n in c.notices)


# ------------------------------------------------------------------ round 3 (lander rulings R2-1..R2-6, bait)
def test_a_friday_slot_with_no_f2_carries_an_f1_recorded_as_f1(setup, monkeypatch):
    db = setup
    run_id, _ = _run(db, reel_day=FRIDAY - timedelta(days=1))
    _checkers(monkeypatch)
    monkeypatch.setattr(script_engine, "_structured", Writer(F1_COPY))
    no_belief = dict(SHEET, facts=[f for f in SHEET["facts"] if f["id"] != "fact-4"])
    post = ft.make_draft(db, FRIDAY, run_id, sheet=no_belief)
    assert post["status"] == ft.DRAFT and post["detail"]["format"] == "F1"
    assert "carries an F1" in post["detail"]["format_note"]
    text, _ = ft.card(db, post)
    assert "F1 The Detail" in text and "F2" not in text.split("\n")[0]
    # real-sheet shape: Hal Saflieni has no belief fact, so its Friday slot is an F1 too
    hal = _real("hal_saflieni_hypogeum")
    run = {"run_id": "r", "topic_id": "hal_saflieni_hypogeum", "script_payload": {}}
    assert ft.select(db, run, hal, ft.FORMATS["F2"]) is None and ft.select(db, run, hal, ft.FORMATS["F1"])


def test_a_hedge_must_govern_the_clause_that_states_the_claim():
    f4 = SHEET["facts"][3]
    assert not ft.hedged("Much here is unknown, but about 300 people sheltered in the gallery during sieges.", f4)
    assert not ft.hedged("Estimates vary for many things; about 300 people sheltered in the gallery.", f4)
    assert ft.hedged("By one estimate, about 300 people sheltered in the gallery, local legend says.", f4)
    richat = _real("richat_structure_sahara_eye")
    assert ft.hedged("Field surveys record it at 40 kilometres across, though satellite observations describe it as "
                     "spanning almost 50 km.", _fact(richat, "fact-2"))


def test_one_stray_word_of_the_hedge_is_not_its_hedge_on_any_real_sheet():
    passed = []
    for topic_id in REAL:
        for f in (f for f in _real(topic_id)["facts"] if f.get("disputed")):
            if ft.DISPUTE_MARKERS.search(f["statement"]):
                continue   # the statement carries its own dispute
            for word in sorted(ft.hedge_words(f)):
                if ft.DISPUTE_MARKERS.search(word):
                    continue
                if ft.hedged(f"The {word} matters here, and {f['statement'][0].lower()}{f['statement'][1:]}", f):
                    passed.append((topic_id, f["id"], word))
    assert passed == []


def test_short_words_of_a_question_are_held_to_the_facts_too():
    sel = _sel("F1")
    assert "not in the chosen facts" in ft.question_problem("Did a god die in the clay tiles?", sel)
    assert "not in the chosen facts" in ft.question_problem("Was the gallery a spy den?", sel)
    assert ft.question_problem("Which surprises you more, the fired clay tiles or the walls that kept dry?", sel) == ""


def test_contrast_framing_only_after_a_refuted_or_revised_lead():
    facts = {f["id"]: f for f in SHEET["facts"]}
    legend = _sel("F2")                                                   # "Local legend says ..."
    assert ft.framing_problem("The record says otherwise.", legend)
    refuted = ft.Selection(ft.FORMATS["F2"], "r", "t", dict(facts["fact-4"], statement=(
        "The idea that 300 people sheltered here was disproved by the 1998 survey.")), [facts["fact-6"]])
    assert ft.framing_problem("The record says otherwise.", refuted) == ""
    theory = ft.Selection(ft.FORMATS["F2"], "r", "t", dict(facts["fact-4"], statement=(
        "One theory holds that 300 people sheltered here.")), [facts["fact-6"]])
    assert ft.framing_problem("The sources tell a different story.", theory)
    assert "The record says otherwise." not in ft._prompt(legend, "t")
    assert "The record says otherwise." in ft._prompt(refuted, "t")


def test_a_small_count_in_words_before_a_noun_must_be_in_the_facts():
    body, trace = _body(F1_COPY)
    bad = body.replace("workers lined", "three workers lined")
    assert any("three workers" in p for p in ft.copy_problems(bad, None, _sel(), SHEET, {}))
    one = body.replace("workers lined", "one crew of workers lined")
    assert not [p for p in ft.copy_problems(one, None, _sel(), SHEET, {}) if "chosen facts" in p]
    sel = ft.Selection(ft.FORMATS["F1"], "r", "t", dict(SHEET["facts"][1], statement=(
        "Three workers lined the lower gallery with fired clay tiles in 1412.")), [SHEET["facts"][2]])
    assert not [p for p in ft.copy_problems(bad, None, sel, SHEET, {}) if "three workers" in p]


def test_a_carousel_retry_posted_today_under_an_older_booking_takes_the_day(setup):
    db = setup
    run_id, _ = _run(db)
    db.add_scheduled_post(run_id, "carousel", (MONDAY - timedelta(days=5)).astimezone(UTC).isoformat(), ["c.jpg"],
                          status="published")
    db.record_publication("01_topic", run_id, "upload-post:carousel", "published",
                          {"platforms": ["facebook"], "request_id": "x"})
    with db._conn() as conn:
        conn.execute("UPDATE publications SET created_at = ? WHERE channel = 'upload-post:carousel'",
                     (MONDAY.replace(hour=13).astimezone(UTC).isoformat(),))
    assert "carousel posted that day" in ft.feed_day_taken(db, MONDAY.date())
    assert ft.feed_day_taken(db, (MONDAY + timedelta(days=4)).date()) is None


def test_the_unknown_card_says_it_did_not_post_with_a_cross(setup, monkeypatch, tmp_path):
    db = setup
    post = _booked(db, monkeypatch, tmp_path)
    db.update_scheduled_post(post["id"], "unknown", detail=post["detail"])
    _, rows = ft.card(db, ft.get(db, post["id"]))
    assert "✖ It didn't post" in [b["text"] for row in rows for b in row]


@pytest.mark.parametrize("text", ["Thoughts?", "Agree?", "Yes or no?", "The walls stayed dry. Thoughts?",
                                  "Any thoughts?", "True or false?"])
def test_a_bare_one_word_engagement_question_is_bait_on_every_platform(text):
    from src import bait_check
    for platform in ("facebook", "instagram", "tiktok", "youtube", None):
        assert [f for f in bait_check.bait_findings(text, platform=platform) if f.kind == bait_check.ASK], platform


@pytest.mark.parametrize("text", ["Do you agree with the survey?",
                                  "Which would you trust more, the legend or the jars?",
                                  "What were their thoughts on the flood?", "Is it true or false that it held?"])
def test_a_real_question_is_not_bait(text):
    from src import bait_check
    assert bait_check.bait_findings(text, platform="facebook") == []


# ------------------------------------------------------------------ round 4
REAL_ALL = sorted(p.stem for p in SHEETS.glob("*.json"))


def test_a_plain_asking_question_passes_on_every_real_f1_pick_and_invented_words_still_fail(setup):
    db = setup
    question = "Which of these would you most want to see for yourself?"
    picks = 0
    for topic_id in REAL_ALL:
        sheet = _real(topic_id)
        sel = ft.select(db, {"run_id": "r", "topic_id": topic_id, "script_payload": {}}, sheet, ft.FORMATS["F1"])
        if sel is None:
            continue
        picks += 1
        assert ft.question_problem(question, sel) == "", topic_id
        assert "not in the chosen facts" in ft.question_problem("Did a god die there?", sel), topic_id
        assert "not in the chosen facts" in ft.question_problem("Was it a spy den?", sel), topic_id
    assert picks >= 14


def test_a_leading_hedge_reaches_only_the_claim_it_leads():
    f4 = SHEET["facts"][3]
    assert ft.hedged("By one estimate, about 300 people sheltered in the gallery during sieges.", f4)
    assert not ft.hedged("Much here is unknown, about 300 people sheltered in the gallery during sieges.", f4)
    assert not ft.hedged("By one estimate, about 300 people sheltered in the gallery, and about 300 people "
                         "sheltered there during sieges.", f4)
    assert not ft.hedged("By one estimate the plaza is old, and about 300 people sheltered in the gallery.", f4)
    voynich = _real("voynich_manuscript")
    f5 = _fact(voynich, "fact-5")
    assert ft.hedged(f5["hedge"][0].upper() + f5["hedge"][1:], f5)   # "comprising ..." continues the hedged claim


def test_the_source_line_names_the_sheets_own_publisher_never_a_host_or_a_name_written_in_code():
    """Lander rulings (qf126; round 6 S1): the publisher comes from the fact sheet's own source record; a source
    whose record names none is left out, never posted as its host (an address)."""
    sheet = {"sources": [
        {"title": "Wikipedia: Lower gallery", "url": "https://en.wikipedia.org/wiki/Lower_gallery"},
        {"title": "UNESCO World Heritage Centre - The site", "url": "https://whc.unesco.org/en/list/1"},
        {"title": "Peer-reviewed journal article (Open Chemistry): Tiles", "url": "https://doi.org/10.1/x"},
        {"title": "Scholarly work: A study of the tiles", "url": "https://doi.org/10.2/y"},
        {"title": "www.bbc.com", "url": "https://www.bbc.com/news/1"}]}

    def named(*urls):
        return ft.source_names({"evidence": [{"url": u} for u in urls]}, sheet)
    assert named("https://en.wikipedia.org/wiki/Lower_gallery", "https://whc.unesco.org/en/list/1") == [
        "Wikipedia", "UNESCO World Heritage Centre"]
    assert named("https://doi.org/10.1/x") == ["Open Chemistry"]
    assert named("https://doi.org/10.2/y") == []                     # a kind of work names no publisher: left out
    assert named("https://www.bbc.com/news/1") == []                 # a bare address is no name: left out
    assert named("https://news.example.org/a") == []                 # no record: left out
    assert named("https://www.bbc.com/news/1", "https://doi.org/10.1/x") == ["Open Chemistry"]
    # no publisher name is written in the text-post code
    code = (Path(__file__).resolve().parents[1] / "src" / "fb_text_post.py").read_text(encoding="utf-8")
    for name in ("Wikipedia", "UNESCO", "Britannica", "Smithsonian", "National Geographic", "BBC", "NASA",
                 "British Museum", "The Met", "HISTORY", "SOURCE_NAMES"):
        assert name not in code, name


def test_a_fact_whose_sources_name_no_publisher_is_not_used_and_the_posted_text_is_held_to_the_link_rule(setup):
    db = setup
    run_id, _ = _run(db)
    sheet = json.loads(json.dumps(SHEET))
    for src in sheet["sources"]:
        if src["url"].endswith("Lower_gallery"):
            src["title"] = "www.example.com"                       # its record names no publisher
    sel = ft.select(db, db.get_run(run_id), sheet, ft.FORMATS["F1"])
    assert all(f["evidence"][0]["url"].split("/")[-1] != "Lower_gallery" for f in sel.facts)
    assert all(not ft._LINK.search(name) for f in sel.facts for name in ft.source_names(f, sheet))
    # the full text, source line included: an address anywhere is refused, a plain name is not
    assert ft.posted_text_problems(ft.full_text("A body.", ["bbc.com"]))
    assert ft.posted_text_problems(ft.full_text("A body.", ["doi.org"]))
    assert ft.posted_text_problems(ft.full_text("A body.", ["Wikipedia", "UNESCO World Heritage Centre"])) == []
    # on the committed sheets no source name is ever shaped like an address
    for path in SHEETS.glob("*.json"):
        real = json.loads(path.read_text(encoding="utf-8"))
        for fact in real.get("facts") or []:
            assert not any(ft._LINK.search(n) or "/" in n for n in ft.source_names(fact, real)), path.name


# ---------------------------------------------- cand14 review S3: sent once, never failed on a guess


@pytest.mark.parametrize("name, errors, answer, posts, status", SEND_ONCE, ids=[s[0] for s in SEND_ONCE])
def test_c14_s3_a_text_post_is_sent_once_and_an_answer_lost_after_the_send_is_unknown(
        setup, monkeypatch, tmp_path, name, errors, answer, posts, status):
    db = setup
    post = _booked(db, monkeypatch, tmp_path)
    wire = Wire(errors, answer)
    monkeypatch.setattr("src.publisher.requests.post", wire)
    up = UploadPostPublisher(api_key="k", user="u", facebook_page_id="123")
    c = _coordinator(db, MetaPublisher(db, publishers=[up]), only_promoted=False)
    c._post_one_due(post, MONDAY.astimezone(UTC) + timedelta(minutes=1))
    assert len(wire.calls) == posts and ft.get(db, post["id"])["status"] == status
    lead = ft.select(db, db.get_run(post["run_id"]), SHEET, ft.FORMATS["F1"]).lead
    # a failed post frees its facts; one that may be live (unknown or posted) keeps them
    assert (lead is not None and lead["id"] == "fact-2") is (status == "failed")
    c._post_one_due(ft.get(db, post["id"]), MONDAY.astimezone(UTC) + timedelta(minutes=2))
    assert len(wire.calls) == posts                               # never sent again by a later pass


def test_c14_s4_an_unknown_text_post_keeps_its_question_until_answered_once(setup, monkeypatch, tmp_path):
    from tests.test_c14_fix import dismissed_notice, question_item
    db = setup
    post = _booked(db, monkeypatch, tmp_path)
    monkeypatch.setattr("src.publisher.requests.post", Wire([publisher_timeout()]))
    up = UploadPostPublisher(api_key="k", user="u", facebook_page_id="123")
    c = _coordinator(db, MetaPublisher(db, publishers=[up]), only_promoted=False)
    c._post_one_due(post, MONDAY.astimezone(UTC) + timedelta(minutes=1))
    assert ft.get(db, post["id"])["status"] == "unknown"
    dismissed_notice(db, post["id"])
    item = question_item(db, post["id"])
    assert [a["callback_data"] for a in item["actions"]][:2] == [f"fbtok:{post['id']}", f"fbtno:{post['id']}"]
    assert "Check the Facebook Page" in item["body"]
    bot, wire, handle = _wired(db, monkeypatch, tmp_path)
    _tap(bot, handle, wire, f"fbtok:{post['id']}")
    assert ft.get(db, post["id"])["status"] == "published" and question_item(db, post["id"]) is None
    text, _ = _tap(bot, handle, wire, f"fbtno:{post['id']}")
    assert "Nothing changed" in text and ft.get(db, post["id"])["status"] == "published"


def publisher_timeout():
    import requests
    return requests.ReadTimeout("read timed out")


@pytest.mark.parametrize("name, errors, answer, posts, status",
                         [s for s in SEND_ONCE if s[0] in ("read timeout", "an explicit rejection")])
def test_c14_n5_the_unknown_and_failed_notices_carry_their_run_and_their_answer(
        setup, monkeypatch, tmp_path, name, errors, answer, posts, status):
    db = setup
    post = _booked(db, monkeypatch, tmp_path)
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)   # the item's fields reach the sender
    monkeypatch.setattr("src.publisher.requests.post", Wire(errors, answer))
    up = UploadPostPublisher(api_key="k", user="u", facebook_page_id="123")
    c = _coordinator(db, MetaPublisher(db, publishers=[up]), only_promoted=False)
    got = []
    c._alert = lambda text, **k: got.append((text, k))
    c._post_one_due(post, MONDAY.astimezone(UTC) + timedelta(minutes=1))
    text, item = next((t, k) for t, k in got if k.get("key") == f"post-failed:{post['id']}")
    assert item["run"] == post["run_id"]                          # G9 groups it with its run
    data = [b["callback_data"] for row in item.get("buttons") or [] for b in row]
    if status == "unknown":
        assert data == [f"fbtok:{post['id']}", f"fbtno:{post['id']}", f"fbt:{post['id']}"]
        assert "Instagram" not in text and "check the Facebook Page" in text
    else:
        assert data == [f"fbt:{post['id']}"]
