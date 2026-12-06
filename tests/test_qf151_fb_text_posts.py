"""QF-151 round 1: Facebook text posts, F1 "The Detail" and F2 "Myth vs evidence", end to end (src/fb_text_post.py).

Selection from the run's fact sheet (a spare fact for F1, a hedged one with spare evidence for F2, never one the content
ledger has on Facebook), copy from the writer held to the format, bait, truth and originality rules and the two fact
checks, the review card and its decisions through the bot's real dispatch (a one-use Approve & post bound to the text
and slot, replay-safe), the slots (one non-Reel Facebook feed post a day), and the publish path (the dry-run envelope,
the live upload_text request with its idempotency key, the receipt, the episode page and the ledger). The writer and
both checkers are stubbed; nothing reaches a network.
"""
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

import main
from src import config, content_ledger, control, fb_text_post as ft, free_llm, notifications, post_schedule
from src import script_engine, trace_check
from src.publisher import MetaPublisher, UploadPostPublisher

slot_for_real = ft.slot_for

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)               # a Saturday
MONDAY = datetime(2026, 12, 7, 9, 0, tzinfo=post_schedule.tz())   # the F1 slot
FRIDAY = datetime(2026, 12, 11, 9, 0, tzinfo=post_schedule.tz())  # the F2 slot


def _wiki(page):
    return [{"url": f"https://en.wikipedia.org/wiki/{page}", "tier": 2, "quote": f"Quote about {page}."}]


SHEET = {
    "topic_id": "01_topic", "built_at": "2026-11-01T00:00:00+00:00", "rules_version": "x",
    "sources": [{"title": "Wikipedia: Lower gallery", "url": "https://en.wikipedia.org/wiki/Lower_gallery", "tier": 2}],
    "facts": [
        {"id": "fact-1", "statement": "The lower gallery was cut 18 metres below the plaza.", "kind": "measurement",
         "disputed": False, "hedge": "", "evidence": _wiki("Lower_gallery")},
        {"id": "fact-2", "statement": "Workers lined the lower gallery with fired clay tiles in 1412.", "kind": "date",
         "disputed": False, "hedge": "", "evidence": _wiki("Lower_gallery")},
        {"id": "fact-3", "statement": "The tiles kept the gallery walls dry through seasonal floods.", "kind": "other",
         "disputed": False, "hedge": "", "evidence": _wiki("Lower_gallery")},
        {"id": "fact-4", "statement": "About 300 people sheltered in the gallery during sieges.", "kind": "count",
         "disputed": True, "hedge": "by one estimate, about 300 people sheltered there",
         "evidence": _wiki("Sieges")},
        {"id": "fact-5", "statement": "Excavators found grain jars along the gallery's north wall.", "kind": "other",
         "disputed": False, "hedge": "", "evidence": _wiki("Excavations")},
        {"id": "fact-6", "statement": "Surveyors mapped 40 rooms in the gallery complex in 1998.", "kind": "count",
         "disputed": False, "hedge": "", "evidence": _wiki("Survey")},
    ],
}

F1_COPY = [  # (sentence, fact ids)
    [("In 1412, workers lined a buried gallery with fired clay tiles.", ["fact-2"])],
    [("The tiles were more than a finish: they kept the gallery walls dry through seasonal floods.", ["fact-3"]),
     ("Every flood season the water came, and the walls behind that fired clay skin stayed dry.", ["fact-3"])],
    [("Which matters more to a builder, the look of a wall or how long it lasts?", [])],
]
F2_COPY = [
    [("It is often said that crowds sheltered in the lower gallery during sieges.", ["fact-4"]),
     ("By one estimate, about 300 people sheltered there.", ["fact-4"])],
    [("What the sources actually record is more ordinary.", []),
     ("Excavators found grain jars along the north wall of the lower gallery.", ["fact-5"]),
     ("In 1998, surveyors mapped 40 rooms in the gallery complex.", ["fact-6"]),
     ("Whether those 40 rooms ever held crowds under siege, as the story goes, is still unknown.",
      ["fact-4", "fact-6"])],
    [("Which would you trust more, a famous story or a row of grain jars?", [])],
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
    plain = dict(SHEET, facts=[f for f in SHEET["facts"] if not f["disputed"]])
    assert ft.select(db, db.get_run(run_id), plain, ft.FORMATS["F2"]) is None
    revision = dict(plain, facts=plain["facts"] + [dict(SHEET["facts"][4], id="fact-9", statement=(
        "The survey overturned the long-held view that the gallery was a tomb."))])
    assert ft.select(db, db.get_run(run_id), revision, ft.FORMATS["F2"]).lead["id"] == "fact-9"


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
    ("F1", "Which matters more to a builder, the look of a wall or how long it lasts?",
     "Which matters more to a builder? Let us know in the comments.", "engagement bait"),
    ("F1", "Which matters more", "You won't believe which matters more", "engagement bait"),
    ("F1", "fired clay tiles.", "fired clay tiles. #History", "hashtag"),
    ("F1", "fired clay tiles.", "fired clay tiles, see en.wikipedia.org.", "link"),
    ("F1", "In 1412,", "In 1312,", "1312 is not in the chosen facts"),
    ("F1", "THE TILES WERE MORE", "THE TILES WERE MORE", None),   # control row: unchanged copy passes
    ("F2", "By one estimate, about 300 people", "Exactly 300 people", "the signed figure is hedged"),
    ("F2", "It is often said that crowds sheltered", "Crowds sheltered", "without its hedge"),
    ("F2", "is still unknown", "is now settled", "calls a contested question settled"),
    ("F2", "is still unknown", "was proven false", "settled"),
    ("F2", "What the sources actually record is more ordinary.", "What the sources record in 1998 is ordinary.",
     "it has a number or date"),
    ("F2", "What the sources actually record is more ordinary.", "What Rome's sources record is more ordinary.",
     "it has a name"),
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
    bait = [[(s.replace("how long it lasts?", "how long it lasts? Let us know in the comments."), i) for s, i in p]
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
           "A finish that also guards the structure is rare. Which would you value more in a wall, its look or its "
           "life?")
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
    for key in ("fbt", "fbtask", "fbtedit", "fbtgo", "fbtskip", "fbtundo"):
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
    assert envelope["text"] == post["detail"]["text"] and envelope["request_id"] == f"fbtext-{post['id']}-r1"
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
    assert sent[0]["headers"]["Idempotency-Key"] == f"fbtext-{post['id']}-r1"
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
           "A finish that also guards the structure is rare. Which would you value more in a wall, its look or its "
           "life?")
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


def test_only_one_short_uncited_framing_line_without_names_or_numbers():
    body, trace = _body(F2_COPY)
    extra = [("None of it answers the question.", [])]
    body2, trace2 = _body(F2_COPY[:1] + [F2_COPY[1] + extra] + F2_COPY[2:])
    assert ft.copy_problems(body, trace, _sel("F2"), SHEET, {}) == []
    assert any("cite no fact; at most 1" in p for p in ft.copy_problems(body2, trace2, _sel("F2"), SHEET, {}))
    assert ft.framing_problem("What the sources actually record is more ordinary.") == ""
    assert ft.framing_problem("What the records from the third century show is ordinary.") == ""
    assert ft.framing_problem("The Romans built it.") == "it has a name"
    assert ft.framing_problem("It was built in 1412.") == "it has a number or date"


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
