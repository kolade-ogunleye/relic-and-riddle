"""QF-151 P1: the Facebook photo fact card, end to end (src/fb_photo_card.py, a lane of src/fb_text_post.py).

The slots (Saturday and Sunday at the Reel's other time, never a carousel or text post day, one non-Reel Facebook feed
post a day), the photo (a credited real photo the vision review kept, never the run's cover or carousel photo, never
one the ledger saw, never an AI still, the one whose record names the fact's own subject; no card under two fitting
photos), the overlay's rules (at most 20 words, number-led only with a signed figure, the figure gate on the drawn
line, never repeated by the caption), the card drawn by the design system with its photo's credit and its contrast
measured as delivered, its AI label from ai_label.assess_photos, the review card and its decisions through the bot's
real dispatch, and the publish path (upload_photos to Facebook with its idempotency key, the dry-run record, the
receipt, the ledger's photo). The writer and both checkers are stubbed; nothing reaches a network.
"""
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from src import ai_label, config, content_ledger, control, fb_photo_card as pc, fb_text_post as ft, post_schedule
from src import script_engine
from src.publisher import MetaPublisher, UploadPostPublisher
from tests.test_c14_fix import SEND_ONCE, Wire  # cand14 review S3: the counted vendor
from tests.test_qf151_fb_text_posts import F1_COPY, SHEET, _checkers, _coordinator
from tests.test_tg_g4_fix import _keyboard as _keyboard_of

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)                     # a Thursday
SATURDAY = datetime(2026, 12, 5, 0, 0, tzinfo=post_schedule.tz())
SUNDAY = datetime(2026, 12, 6, 0, 0, tzinfo=post_schedule.tz())

OVERLAY = "In 1412, workers lined the lower gallery with fired clay tiles."
BY_SA = {"license": "CC BY-SA 3.0", "license_url": "https://creativecommons.org/licenses/by-sa/3.0",
         "attribution_required": True, "artist": "A. Surveyor"}


def _photo(path, seed):
    im = Image.new("RGB", (1600, 1200), (60 + seed * 30, 50, 40))
    d = ImageDraw.Draw(im)
    for k in range(0, 1600, 40):
        d.line([(k, 0), (k + seed * 50, 1200)], fill=(200 - seed * 20, 160, 90 + seed * 10), width=6)
    im.save(path, quality=92)


def _pool(folder, entries):
    folder.mkdir(parents=True, exist_ok=True)
    rows = []
    for i, (name, title, shows, extra) in enumerate(entries):
        _photo(folder / name, i)
        rows.append({"file": name, "title": f"File:{title}.jpg", "description": title,
                     "source_url": f"https://commons.wikimedia.org/wiki/File:{title.replace(' ', '_')}.jpg",
                     **BY_SA, **extra, "vision_review": {"shows_topic": shows, "usable": True, "safe": True,
                                                         "kept": True, "reason": title}})
    (folder / "credits.json").write_text(json.dumps({"images": rows}), encoding="utf-8")


POOL = [("01_commons.jpg", "Fired clay tiles of the lower gallery", "yes", {}),
        ("02_commons.jpg", "Grain jars in a sleeping niche", "yes", {}),
        ("03_commons.jpg", "Fired clay tiles close up", "no", {}),     # the vision review: not the topic
        ("gen_tiles.jpg", "Fired clay tiles reconstruction", "yes", {})]  # an AI still, whatever its record says


@pytest.fixture
def setup(db, monkeypatch, tmp_path):
    monkeypatch.setattr("src.credits.share_alike_kept", lambda: True)   # its photos are CC BY-SA
    monkeypatch.setattr(config, "FB_PHOTO_CARDS", True)
    monkeypatch.setattr(config, "FB_PHOTO_CARD_DAYS", ["sat", "sun"])
    monkeypatch.setattr(config, "FB_TEXT_POSTS", True)
    monkeypatch.setattr(config, "FB_TEXT_POST_DAYS", ["mon:F1", "fri:F2"])
    monkeypatch.setattr(config, "FB_TEXT_POST_TIME", "09:00")
    monkeypatch.setattr(config, "TIMEZONE", config.POST_TIMEZONE)   # the slots below are the audience's (r3)
    monkeypatch.setattr(config, "CAROUSEL_DAYS", ["tue", "wed", "thu"])
    monkeypatch.setattr(config, "REEL_POST_TIMES", ["12:00", "19:00"])
    monkeypatch.setattr(config, "ASSETS_DIR", tmp_path / "assets")
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "output")
    monkeypatch.setattr("src.fact_sheet.load", lambda topic_id, max_age_days=0: json.loads(json.dumps(SHEET)))
    topic = db.list_all_topics()[0]["id"]
    _pool(tmp_path / "assets" / topic, POOL)
    return db


def _fixed_slot(real, now):
    def at_now(db, post, when=None):
        return real(db, post, when or now)
    return at_now


def _run(db, run_id="r_fri", used=("fact-1",), reel_day=SATURDAY - timedelta(days=1), tmp_path=None):
    topic = db.list_all_topics()[0]["id"]
    db.create_run(run_id, topic)
    payload = {"topic_id": topic, "title": "The lower gallery",
               "narration_script": "Beneath the plaza, a gallery was cut 18 metres down.",
               "caption": "A gallery cut beneath a plaza hides a long story. What would you have built?",
               "sentence_trace": [{"sentence": "x", "fact_ids": list(used)}]}
    db.update_run(run_id, "published", script_payload=payload)
    with db._conn() as conn:
        conn.execute("UPDATE runs SET created_at = '2026-12-01T00:00:00+00:00' WHERE run_id = ?", (run_id,))
    db.add_scheduled_post(run_id, "reel", reel_day.replace(hour=12).astimezone(UTC).isoformat(), [],
                          status="published")
    return run_id


class Writer:
    def __init__(self, overlay=OVERLAY, paragraphs=F1_COPY, ids=("fact-2",)):
        self.overlay, self.paragraphs, self.ids, self.prompts, self.schemas = overlay, paragraphs, ids, [], []

    def __call__(self, system, prompt, schema, **kw):
        self.prompts.append(prompt)
        self.schemas.append(schema)
        return pc.PhotoCardDraft(overlay=ft._Sentence(text=self.overlay, fact_ids=list(self.ids)), paragraphs=[
            ft._Paragraph(sentences=[ft._Sentence(text=t, fact_ids=i) for t, i in p]) for p in self.paragraphs])


def _vision(monkeypatch, shows="yes"):
    """The subject check's model call answers `shows` (one answer, or a list taken in order, the last repeated; an
    exception is raised); every other call (the two fact checks) goes to whatever stands in for free_llm.call
    already. Returns the photos it was shown, one list per call."""
    from src import free_llm
    before, seen = free_llm.call, []
    answers = list(shows) if isinstance(shows, list) else [shows]

    def call(system, content, schema, **kw):
        if schema is pc.SubjectVerdict:
            seen.append([c for c in content if c.get("type") != "text"])
            answer = answers.pop(0) if len(answers) > 1 else answers[0]
            if isinstance(answer, Exception):
                raise answer
            return pc.SubjectVerdict(subject="fired clay tiles", shows=answer,
                                     reason="the tiled gallery wall is in view")
        return before(system, content, schema, **kw)
    monkeypatch.setattr(free_llm, "call", call)
    return seen


def _plan(db, monkeypatch, writer, now=NOW, shows="yes"):
    monkeypatch.setattr(script_engine, "_structured", writer)
    _vision(monkeypatch, shows)
    if getattr(pc.slot_for, "__name__", "") != "at_now":
        monkeypatch.setattr(pc, "slot_for", _fixed_slot(pc.slot_for, now))
    said = []
    made = pc.plan_drafts(db, now, say=lambda text, buttons=None, **item: said.append((text, buttons, item)))
    return made, said


# ------------------------------------------------------------------ slots
def test_cards_go_on_saturday_and_sunday_at_the_reels_other_time_never_on_a_carousel_or_text_day(setup, monkeypatch):
    slots = pc.slots_between(NOW, NOW + timedelta(days=7))
    assert [s.strftime("%a %H:%M") for s in slots] == ["Sat 12:00", "Sun 19:00"]
    for day in (SATURDAY.date(), SUNDAY.date()):   # the other time than the day's Reel
        assert pc.slot_on(day).time() != post_schedule.reel_time(day).time()
    monkeypatch.setattr(config, "FB_PHOTO_CARD_DAYS", ["sat", "tue", "mon", "xyz"])   # carousel, text, unknown
    assert pc.slot_days() == ["sat"]
    monkeypatch.setattr(config, "FB_PHOTO_CARDS", False)
    assert pc.plan_drafts(setup, NOW) == []


def test_the_photo_is_a_reviewed_real_one_of_the_facts_subject_never_the_runs_own_or_one_the_ledger_saw(
        setup, monkeypatch, tmp_path):
    db = setup
    run = db.get_run(_run(db))
    photos, _ = pc.fitting_photos(db, run, run["topic_id"])
    assert [Path(p["path"]).name for p in photos] == ["01_commons.jpg", "02_commons.jpg"]   # no "no", no gen_ still
    choice, why = pc.select(db, run, SHEET)
    assert why == "" and choice.sel.lead["id"] == "fact-2" and Path(choice.photo["path"]).name == "01_commons.jpg"
    assert [f["id"] for f in choice.sel.support] == ["fact-3"]
    # the run's Reel cover shows 01: it is never the card's, and one fitting photo is too few for a card
    folder = tmp_path / "assets" / run["topic_id"]
    monkeypatch.setattr(content_ledger, "hero_photo", lambda run_dir: str(folder / "01_commons.jpg"))
    photos, left = pc.fitting_photos(db, run, run["topic_id"])
    assert [Path(p["path"]).name for p in photos] == ["02_commons.jpg"] and "cover or carousel" in left[0]
    choice, why = pc.select(db, run, SHEET)
    assert choice is None and "1 fitting photo" in why
    monkeypatch.undo()


def test_a_card_skips_a_photo_whose_formatted_credit_drops_its_author(setup, tmp_path):
    from test_r3_fixes_b import _CORBRIDGE

    from src import credits

    run = setup.get_run(_run(setup))
    folder = tmp_path / "assets" / run["topic_id"]
    current = credits.load_credits(folder)
    row = next(r for r in current["images"] if r["file"] == "01_commons.jpg")
    row.update(artist=_CORBRIDGE["artist"], license="CC BY 4.0", license_url="https://example.org/license",
               source_url="https://example.org/one", attribution_required=True)
    credits.save_credits(folder, current)
    photos, left = pc.fitting_photos(setup, run, run["topic_id"])
    assert [Path(p["path"]).name for p in photos] == ["02_commons.jpg"]
    assert any("01_commons.jpg" in note and "author missing from credit" in note for note in left)


def test_a_photo_another_post_showed_is_not_used_and_a_fact_needs_a_photo_of_its_own_subject(setup, tmp_path):
    db = setup
    run = db.get_run(_run(db))
    folder = tmp_path / "assets" / run["topic_id"]
    other = db.add_scheduled_post(run["run_id"], "fb_photo", NOW.isoformat(), [], status="pending")
    content_ledger.record(db, content_ledger.PostPlan(topic_id=run["topic_id"], kind="fb_photo",
                                                      platforms=["facebook"], run_id=run["run_id"],
                                                      photos=[str(folder / "02_commons.jpg")],
                                                      post_key="fbphoto:other"), "booked", booking_id=other)
    photos, left = pc.fitting_photos(db, run, run["topic_id"])
    assert [Path(p["path"]).name for p in photos] == ["01_commons.jpg"] and "photo card" in left[0]
    # a photo sharing only the topic's common words ("gallery") does not show the fact's subject
    common = pc.common_words(SHEET, run["topic_id"])
    assert "gallery" in common
    entry = {"path": "x", "words": ft._content_words("The lower gallery seen from the plaza")}
    assert pc.best_photo(SHEET["facts"][2], [entry], common) is None


# ------------------------------------------------------------------ the overlay
def _choice():
    lead, ctx = SHEET["facts"][1], SHEET["facts"][2]
    return ft.Selection(ft.PHOTO, "r", "01_topic", lead, [ctx])


BODY = ft.assemble(ft.TextPostDraft(paragraphs=[ft._Paragraph(sentences=[ft._Sentence(text=t, fact_ids=i)
                                                                         for t, i in p]) for p in F1_COPY]))[0]


@pytest.mark.parametrize("line,ids,found", [
    (OVERLAY, ["fact-2"], None),
    ("Workers lined the lower gallery with fired clay tiles in 1412, a job that took many long years of hard work.",
     ["fact-2"], "words; at most 20"),
    ("1412 was the year workers lined the lower gallery with fired clay tiles.", ["fact-2"], None),   # signed figure
    ("Eighteen workers lined the lower gallery with fired clay tiles in 1412.", ["fact-2"], "leads with a number"),
    ("In 1415, workers lined the lower gallery with fired clay tiles.", ["fact-2"], "1415 is not in the lead fact"),
    ("Workers lined the lower gallery with tiles in 1412?", ["fact-2"], "no question"),
    ("In 1412, workers lined the lower gallery with fired clay tiles.", ["fact-3"], "lead fact fact-2 only"),
    ("In 1412, workers lined a buried gallery with fired clay tiles.", ["fact-2"], "caption repeats the overlay"),
    ("You won't believe the fired clay tiles workers laid in 1412.", ["fact-2"], "bait"),
])
def test_the_overlay_is_one_signed_fact_line_the_caption_never_repeats(line, ids, found):
    problems = pc.overlay_problems(line, ids, _choice(), BODY, {})
    if found is None:
        assert problems == []
    else:
        assert any(found in p for p in problems), problems


# ------------------------------------------------------------------ drafting and the card
def test_the_slots_card_is_written_drawn_checked_and_put_on_its_review_card(setup, monkeypatch, tmp_path):
    db = setup
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)
    run_id = _run(db)
    checks = _checkers(monkeypatch)
    spy = []
    real_assess = ai_label.assess_photos
    monkeypatch.setattr(ai_label, "assess_photos", lambda photos: spy.append(list(photos)) or real_assess(photos))
    writer = Writer()
    made, said = _plan(db, monkeypatch, writer)
    assert len(made) == 1 and writer.schemas == [pc.PhotoCardDraft] and "[fact-2] LEAD" in writer.prompts[0]
    assert checks == ["TraceReport", "EvidenceReport"]
    post = ft.get(db, made[0], "fb_photo")
    d = post["detail"]
    assert post["status"] == ft.DRAFT and post["kind"] == "fb_photo" and post["run_id"] == run_id
    assert post["due_at"] == SATURDAY.replace(hour=12).astimezone(UTC).isoformat()
    assert d["overlay"] == OVERLAY and d["text"].endswith("Source: Wikipedia")
    assert Path(d["photo"]).name == "01_commons.jpg"
    card = Path(d["card"])
    assert card.is_file() and card.parent.name == "fb_photo"
    # the card's record: drawn by the carousel's immersive slide, every line at its gate as delivered
    entry = json.loads((card.parent / "still_layout.json").read_text(encoding="utf-8"))[card.name]
    assert entry["problems"] == [] and entry["recipe"]["photo"] == d["photo"]
    assert entry["recipe"]["card"]["body"] == OVERLAY
    body = next(e for e in entry["elements"] if e["name"] == "body")
    assert body["contrast"] >= 4.5 and d["contrast_min"] >= 4.5
    # the credit as its licence asks it, the licence string word for word, a CC BY-SA photo's card under CC BY-SA
    assert d["license"] == "CC BY-SA 3.0" and d["share_alike"] is True
    assert pc.credit_problems(entry, d["photo"], d["text"]) == []
    credit = d["credit"]
    assert "CC BY-SA 3.0" in credit[0] and credit[1].startswith("This frame: CC BY-SA 4.0")
    if d["credit_place"] == "image":   # drawn only when it clears the gate after the platform re-encode too
        assert any(e["name"] == "photo_credit" and e["contrast"] >= 4.5 and e["contrast_platform"] >= 4.5
                   for e in entry["elements"])
    else:
        assert d["text"].startswith(credit[0] + "\n" + credit[1] + "\n\n")
    # the AI label: computed by ai_label.assess_photos on the card itself, off for a real photo
    assert [str(card)] in [[str(p) for p in s] for s in spy] and d["ai_label"]["on"] is False
    text, buttons, item = said[0]
    assert item["key"] == f"fbphoto:{post['id']}" and item["section"] == "needs"
    assert "Facebook photo card" in text and "Sat 05 Dec 12:00" in text and "The caption, word for word" in text
    assert "On the card" in text and "CC BY-SA 3.0" in text and "AI label: none" in text
    data = [b["callback_data"] for row in buttons for b in row]
    assert data == [f"fbpask:{post['id']}", f"fbp:{post['id']}", f"fbpskip:{post['id']}"]
    assert all(len(x.encode()) <= 64 for x in data) and not pc.plan_drafts(db, NOW)   # drafted once


def test_a_card_whose_overlay_keeps_breaking_a_rule_is_never_drawn_or_offered(setup, monkeypatch):
    db = setup
    _run(db)
    _checkers(monkeypatch)
    drawn = []
    monkeypatch.setattr(pc, "render", lambda *a, **k: drawn.append(a) or 1 / 0)
    writer = Writer(overlay="Eighteen workers lined the lower gallery with fired clay tiles in 1412.")
    made, _ = _plan(db, monkeypatch, writer)
    post = ft.get(db, made[0], "fb_photo")
    assert post["status"] == ft.SKIPPED and len(writer.prompts) == 2 and drawn == []
    assert "leads with a number" in " ".join(post["detail"]["problems"])
    assert "Your last draft was refused" in writer.prompts[1]


def test_a_topic_with_too_few_fitting_photos_gets_no_card_and_no_writer_call(setup, monkeypatch, tmp_path):
    db = setup
    topic = db.list_all_topics()[0]["id"]
    _pool(tmp_path / "assets" / topic, POOL[:1])
    _run(db)
    writer = Writer()
    made, _ = _plan(db, monkeypatch, writer)
    assert made == [] and writer.prompts == []                    # the day stays empty, and it says so
    assert "at least 2" in pc.find(db, SATURDAY.replace(hour=12))[1]
    from src import fb_text_week
    assert "Saturday: no draft" in fb_text_week.screen(db, NOW)[0]


# ------------------------------------------------------------------ the review card's decisions, through the bot
def _draft(db, monkeypatch):
    _run(db)
    _checkers(monkeypatch)
    made, _ = _plan(db, monkeypatch, Writer())
    return made[0]


def _wired(db, monkeypatch, tmp_path):
    from tests.test_tg_g4_fix import _bot
    monkeypatch.setattr(pc, "slot_for", _fixed_slot(pc.slot_for, NOW))
    bot, wire, _, handle = _bot(db, monkeypatch, tmp_path / "assets", tmp_path)
    wire.messages[42] = {"text": "panel"}
    return bot, wire, handle


def _tap(bot, handle, wire, data):
    from tests.test_tg_g4_fix import _tap as tap
    tap(bot, handle, bot._current_panel(42), data)
    at = bot._current_panel(42)   # rc102: the card's picture is the page, so a page of words after it is a new message
    return wire.messages[at].get("text") or wire.messages[at].get("caption") or "", _keyboard_of(wire, at)


def _ledger(db, post_id):
    with db._conn() as conn:
        return [dict(r) for r in conn.execute("SELECT item, state, platform, booking_id FROM content_ledger "
                                              "WHERE post_key = ?", (f"fbphoto:{post_id}",))]


def test_the_card_shows_its_image_and_approve_and_post_books_it_once(setup, monkeypatch, tmp_path):
    db = setup
    pid = _draft(db, monkeypatch)
    bot, wire, handle = _wired(db, monkeypatch, tmp_path)
    _tap(bot, handle, wire, f"fbp:{pid}")
    photos = [(m, d) for m, d in wire.calls if m in ("sendPhoto", "editMessageMedia")]
    assert photos, "the card's own screen shows its image"
    assert any("Facebook photo card" in str(d) and f"fbpask:{pid}" in str(d) for _, d in photos)
    text, keys = _tap(bot, handle, wire, f"fbpask:{pid}")
    go = next(k for k in keys if k.startswith("fbpgo:"))
    assert "Post this on Facebook?" in text and "Sat 05 Dec 12:00" in text and OVERLAY in text
    assert len(go.encode()) <= 64 and ft.get(db, pid, "fb_photo")["status"] == ft.DRAFT
    text, keys = _tap(bot, handle, wire, go)
    post = ft.get(db, pid, "fb_photo")
    assert post["status"] == "pending" and "Approved · booked" in text and f"cancelask:{pid}" in keys
    rows = _ledger(db, pid)
    assert {r["item"] for r in rows} == {"fact", "caption", "photo"} and {r["state"] for r in rows} == {"booked"}
    assert all(r["booking_id"] == pid for r in rows)
    text, _ = _tap(bot, handle, wire, go)                         # the same old button again
    assert "Nothing changed" in text and len(_ledger(db, pid)) == len(rows)
    # one non-Reel Facebook feed post a day: the booked card holds its Saturday
    assert ft.feed_day_taken(db, SATURDAY.date())


def test_a_confirmation_stands_only_for_the_card_it_showed(setup, monkeypatch, tmp_path):
    db = setup
    pid = _draft(db, monkeypatch)
    monkeypatch.setattr(pc, "slot_for", _fixed_slot(pc.slot_for, NOW))
    token = pc.ft.consent(db, ft.get(db, pid, "fb_photo"))
    card = Path(ft.get(db, pid, "fb_photo")["detail"]["card"])
    card.write_bytes(card.read_bytes() + b"\0")                   # the card drawn again since
    text, _ = ft.handle(db, "fbpgo", f"{pid}:{token}", dry_run=False)
    assert "Not booked" in text and ft.get(db, pid, "fb_photo")["status"] == ft.DRAFT


def test_skip_and_undo_skip_and_the_screens_are_registered(setup, monkeypatch):
    from src.telegram_ui import NOT_REPLAYABLE, SCREENS
    db = setup
    pid = _draft(db, monkeypatch)
    monkeypatch.setattr(pc, "slot_for", _fixed_slot(pc.slot_for, NOW))
    text, rows = ft.handle(db, "fbpskip", str(pid), dry_run=False)
    assert "Skipped" in text and ft.get(db, pid, "fb_photo")["status"] == ft.SKIPPED
    assert "Nothing changed" in ft.handle(db, "fbpskip", str(pid), dry_run=False)[0]
    text, rows = ft.handle(db, "fbpundo", str(pid), dry_run=False)
    assert "Back for your review" in text and ft.get(db, pid, "fb_photo")["status"] == ft.DRAFT
    for cmd in ("fbp", "fbpask", "fbpgo", "fbpskip", "fbpundo", "fbpok", "fbpno"):
        assert cmd in SCREENS and cmd in ft.COMMANDS and len(SCREENS[cmd][1]) <= 28
        assert (cmd in NOT_REPLAYABLE) == (cmd != "fbp")


# ------------------------------------------------------------------ posting
def _booked(db, monkeypatch):
    pid = _draft(db, monkeypatch)
    monkeypatch.setattr(pc, "slot_for", _fixed_slot(pc.slot_for, NOW))
    token = ft.consent(db, ft.get(db, pid, "fb_photo"))
    assert ft.handle(db, "fbpgo", f"{pid}:{token}", dry_run=False)
    return ft.get(db, pid, "fb_photo")


def test_a_live_card_goes_to_upload_photos_on_facebook_once_with_its_key(setup, monkeypatch):
    db = setup
    post = _booked(db, monkeypatch)
    sent = []
    spy = []
    real_assess = ai_label.assess_photos
    monkeypatch.setattr(ai_label, "assess_photos", lambda photos: spy.append(list(photos)) or real_assess(photos))

    def fake_post(url, headers=None, data=None, files=None, timeout=None, **kw):
        sent.append({"url": url, "headers": headers, "data": data, "files": [f[1][0] for f in files or []]})
        return SimpleNamespace(status_code=200, json=lambda: {"success": True, "results": {
            "facebook": {"success": True, "post_url": "https://facebook.example/photo/1"}}})
    monkeypatch.setattr("src.publisher.requests.post", fake_post)
    up = UploadPostPublisher(api_key="k", user="u", facebook_page_id="123")
    c = _coordinator(db, MetaPublisher(db, publishers=[up]), only_promoted=False)
    due = post_schedule.booking_time(post["due_at"])
    c._post_one_due(post, due + timedelta(minutes=1))
    assert len(sent) == 1 and sent[0]["url"].endswith("/upload_photos")
    key = f"{post['run_id']}-fb_photo-1-{pc.retry_tag(post)}"
    assert sent[0]["headers"]["Idempotency-Key"] == key and ("request_id", key) in sent[0]["data"]
    data = sent[0]["data"]
    assert ("platform[]", "facebook") in data and ("platform[]", "instagram") not in data
    assert ("title", post["detail"]["text"]) in data and ("description", post["detail"]["text"]) in data
    assert ("facebook_page_id", "123") in data and ("is_ai_generated", "true") not in data
    assert sent[0]["files"] == [Path(post["detail"]["card"]).name]
    assert [str(p) for p in spy[0]] == [post["detail"]["card"]]   # the label the request carries is the card's
    assert ft.get(db, post["id"], "fb_photo")["status"] == "published"
    rows = _ledger(db, post["id"])
    assert {r["state"] for r in rows} == {"published"} and {r["item"] for r in rows} == {"fact", "caption", "photo"}
    assert "facebook.example/photo/1" in control._post_links(db, post["run_id"], "fb_photo")
    assert "facebook.example" not in control._post_links(db, post["run_id"], "reel")
    c._post_one_due(ft.get(db, post["id"], "fb_photo"), due + timedelta(minutes=2))
    assert len(sent) == 1
    # never again: its photo and its fact are on the Page now
    assert "photo card" in (content_ledger.photo_in_use(db, post["detail"]["photo"], "another", kind="fb_photo") or "")


def test_a_dry_run_daemon_records_the_card_request_and_sends_nothing(setup, monkeypatch):
    db = setup
    post = _booked(db, monkeypatch)
    sent = []
    monkeypatch.setattr("src.publisher.requests.post", lambda *a, **k: sent.append(a) or 1 / 0)
    up = UploadPostPublisher(api_key="k", user="u", facebook_page_id="123")
    c = _coordinator(db, MetaPublisher(db, publishers=[up]), only_promoted=True)
    c._post_one_due(post, post_schedule.booking_time(post["due_at"]) + timedelta(minutes=1))
    assert sent == [] and ft.get(db, post["id"], "fb_photo")["status"] == "simulated"
    pub = [p for p in db.list_publications(post["run_id"]) if p["channel"] == "upload-post:fb_photo"]
    rec = json.loads(pub[0]["response_payload_json"])
    assert pub[0]["status"] == "simulated" and rec["photos"] == [post["detail"]["card"]]
    assert rec["caption"] == post["detail"]["text"] and rec["platforms"] == ["facebook"]
    assert rec["is_ai_generated"] is False and any("dry run" in n for n in c.notices)


def test_cancelling_the_reel_says_the_photo_card_stays_and_offers_its_cancel(setup, monkeypatch):
    db = setup
    post = _booked(db, monkeypatch)
    said, buttons = ft.stays(db, post["run_id"])
    assert "Facebook photo card" in said and buttons == [{"text": "⏹ Cancel photo card",
                                                         "callback_data": f"cancelask:{post['id']}"}]


def test_a_credit_wrapped_inside_an_address_is_still_the_photos_credit_and_a_changed_one_is_not(setup, tmp_path):
    from src.multi_format import frame_credit
    topic = setup.list_all_topics()[0]["id"]
    photo = str(tmp_path / "assets" / topic / "01_commons.jpg")
    lines = frame_credit(photo)["lines"]
    address = lines[0].index("commons.wikimedia.org") + 30   # a line broken inside the page's address (QF-126c)
    drawn = [lines[0][:address], lines[0][address:], *lines[1:]]
    entry = {"recipe": {"credit_place": "image", "credit_drawn": drawn}}
    assert pc.credit_problems(entry, photo) == []
    entry["recipe"]["credit_drawn"] = [ln.replace("CC BY-SA 3.0", "CC BY 3.0") for ln in drawn]
    assert any("licence string" in p for p in pc.credit_problems(entry, photo))


# ------------------------------------------------------------------ round 2
def test_the_vision_check_looks_at_the_one_chosen_photo_once(setup, monkeypatch):
    db = setup
    _run(db)
    _checkers(monkeypatch)
    monkeypatch.setattr(script_engine, "_structured", Writer())
    seen = _vision(monkeypatch, "yes")
    monkeypatch.setattr(pc, "slot_for", _fixed_slot(pc.slot_for, NOW))
    made = pc.plan_drafts(db, NOW)
    assert len(seen) == 1 and len(seen[0]) == 1   # one call, one image
    assert ft.get(db, made[0], "fb_photo")["detail"]["subject_check"]["shows"] is True


def test_a_credit_that_fails_after_the_platform_re_encode_goes_to_the_caption(setup, monkeypatch, tmp_path):
    from src import multi_format
    topic = setup.list_all_topics()[0]["id"]
    photo = str(tmp_path / "assets" / topic / "01_commons.jpg")
    monkeypatch.setattr(pc, "_platform_ratio", lambda im, plates: 3.2)   # every tier short after the re-encode
    entry = pc.render(tmp_path / "card" / "c.jpg", photo, OVERLAY, "")
    recipe = entry["recipe"]
    assert recipe["credit_place"] == "caption" and recipe["credit_drawn"] == []
    assert [t["fill"] for t in recipe["credit_trials"]] in (["STONE_LT", "BONE"], ["STONE_LT"])
    assert not any(e["name"] == "photo_credit" for e in entry["elements"]) and entry["problems"] == []
    text = pc.with_credit(recipe["credit"], "The caption.")
    assert pc.credit_problems(entry, photo, text) == [] and multi_format.frame_credit(photo)["share_alike"]


def test_the_card_is_drawn_from_the_photo_as_its_source_published_it(setup, monkeypatch, tmp_path):
    from src import multi_format
    topic = setup.list_all_topics()[0]["id"]
    photo = tmp_path / "assets" / topic / "01_commons.jpg"
    drawn = []
    real = multi_format.MultiFormatGenerator._render_carousel_slide

    def slide(self, archetype, picture, following, *a, **k):
        drawn.extend([picture, following])
        return real(self, archetype, picture, following, *a, **k)
    monkeypatch.setattr(multi_format.MultiFormatGenerator, "_render_carousel_slide", slide)
    entry = pc.render(tmp_path / "card" / "c.jpg", str(photo), OVERLAY, "")
    assert drawn and set(drawn) == {photo}
    recipe = entry["recipe"]
    text = pc.with_credit(recipe["credit"], "Text.") if recipe["credit_place"] == "caption" else ""
    assert entry["problems"] == [] and pc.credit_problems(entry, str(photo), text) == []
    assert recipe["photo"] == str(photo)


def _slide(folder, name, photo, archetype="immersive"):
    from src import still_layout
    folder.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (8, 8)).save(folder / name)
    lay = still_layout.Layout("carousel", (8, 8), (0, 0, 8, 8))
    still_layout.save(folder / name, lay, {"archetype": archetype, "photo": str(photo), "photo_next": str(photo)})


def test_the_ledger_counts_the_carousel_photos_drawn_never_the_pool_it_may_draw_from(tmp_path):
    pool = tmp_path / "assets"
    pool.mkdir()
    photos = []
    for i in range(4):
        _photo(pool / f"{i:02d}.jpg", i)
        photos.append(pool / f"{i:02d}.jpg")
    run = tmp_path / "run_x"
    run.mkdir()
    (run / "carousel_plan.json").write_text(json.dumps({"version": 2, "stills": [
        {"path": str(p), "sha256": "x"} for p in photos]}), encoding="utf-8")
    assert content_ledger.carousel_photos(run) == []                 # planned, nothing drawn: nothing shown
    _slide(run / "carousel_draw" / "carousel", "carousel_slide_01.jpg", photos[1])   # staged for the preview
    assert content_ledger.carousel_photos(run) == [str(photos[1])]
    _slide(run / "carousel", "carousel_slide_01.jpg", photos[2])
    _slide(run / "carousel_fb", "carousel_slide_01.jpg", photos[2])
    _slide(run / "carousel", "carousel_slide_02.jpg", tmp_path / "graphic_map.jpg", archetype="diagram")
    assert content_ledger.carousel_photos(run) == [str(photos[2])]  # the installed copies: what posts


# ------------------------------------------------------------------ round 4 (review REVIEW-QF151-P1, lander rulings)
def test_a_vision_no_or_uncertain_skips_the_card_and_a_no_tries_the_next_photo_once(setup, monkeypatch, tmp_path):
    db = setup
    topic = db.list_all_topics()[0]["id"]
    _pool(tmp_path / "assets" / topic, POOL[:2] + [("04_commons.jpg", "Fired clay tiles on the lower gallery wall",
                                                    "yes", {})])
    _run(db)
    _checkers(monkeypatch)
    for shows, looks, status, photo in ((["no", "yes"], 2, ft.DRAFT, "04_commons.jpg"),
                                        (["no", "no"], 2, ft.SKIPPED, None),
                                        (["uncertain"], 1, ft.SKIPPED, None)):
        with db._conn() as conn:
            conn.execute("DELETE FROM scheduled_posts WHERE kind = 'fb_photo'")
        writer = Writer()
        monkeypatch.setattr(script_engine, "_structured", writer)
        seen = _vision(monkeypatch, shows)
        monkeypatch.setattr(pc, "slot_for", _fixed_slot(pc.slot_for, NOW))
        post = ft.get(db, pc.plan_drafts(db, NOW)[0], "fb_photo")
        assert len(seen) == looks and post["status"] == status, shows       # at most one more look
        check = post["detail"]["subject_check"]
        assert [x["photo"] for x in check["looks"]] == ["01_commons.jpg", "04_commons.jpg"][:looks]
        if photo:
            assert Path(post["detail"]["photo"]).name == photo and writer.prompts
        else:
            assert writer.prompts == [] and "not confirmed to show the fact's subject" in post["detail"]["reason"]


def test_a_vision_outage_leaves_the_slot_to_the_next_pass_never_a_textless_draft(setup, monkeypatch):
    from src.llm import LLMError
    db = setup
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)
    _run(db)
    _checkers(monkeypatch)
    for n, outage in enumerate((LLMError("busy"), RuntimeError("unexpected"))):
        writer = Writer()
        made, _ = _plan(db, monkeypatch, writer, now=NOW + timedelta(minutes=61 * n), shows=outage)
        assert made == [] and writer.prompts == [], outage
        assert not [p for p in db.list_scheduled_posts(("draft", "skipped", "pending")) if p["kind"] == "fb_photo"]
        assert ("did not answer" if n == 0 else "an error in the bot") in (db.get_setting("fb_week_empty") or "")
    made, _ = _plan(db, monkeypatch, Writer(), now=NOW + timedelta(hours=5), shows="yes")   # a later pass drafts it
    assert ft.get(db, made[0], "fb_photo")["status"] == ft.DRAFT


def test_a_theory_or_etymology_never_leads_and_dates_or_connectives_never_match_a_photo(setup):
    # the Damascus shape: an origin someone proposed is a theory, not a fact a photo shows
    for line in ("One proposed origin for the name derives from the Arabic word damas.",
                 "The name may derive from the city where the blades were sold.",
                 "The pattern is thought to come from carbide bands.",
                 "The blades were possibly forged from imported ingots."):
        assert pc.is_tentative({"statement": line}), line
    # the Wieliczka shape: a rock-salt chandelier shares only a date word, a connective and "rock" with the fact
    fact = {"statement": "Brine was harvested at the surface until the 13th century, when shafts were cut into rock."}
    words = ft._content_words("Rock salt chandelier, 19th century chapel, until today")
    chandelier = {"path": "13.jpg", "words": words}
    assert pc.ranked_photos(fact, [chandelier]) == []
    # a contested lead never leads a card, whatever photo it has
    db = setup
    run = db.get_run(_run(db))
    sheet = json.loads(json.dumps(SHEET))
    sheet["facts"][1]["statement"] = "Workers possibly lined the lower gallery with fired clay tiles in 1412."
    choice, _ = pc.select(db, run, sheet)
    assert choice is None or choice.sel.lead["id"] != "fact-2"


def test_a_photo_sharing_only_the_topics_common_words_shows_the_topic_not_the_fact():
    fact = {"statement": "The lower gallery was cut 18 metres below the plaza."}
    entry = {"path": "x.jpg", "words": {"lower", "gallery"}}
    assert pc.best_photo(fact, [entry], {"lower", "gallery"}) is None
    assert pc.best_photo(fact, [entry], set()) is entry


def test_a_card_credit_needs_its_page_and_licence_address(setup, monkeypatch, tmp_path):
    db = setup
    run = db.get_run(_run(db))
    assert [Path(p["path"]).name for p in pc.fitting_photos(db, run, run["topic_id"])[0]] == [
        "01_commons.jpg", "02_commons.jpg"]
    folder = tmp_path / "assets" / run["topic_id"]
    rows = json.loads((folder / "credits.json").read_text(encoding="utf-8"))
    rows["images"][0]["source_url"] = ""
    (folder / "credits.json").write_text(json.dumps(rows), encoding="utf-8")
    photos, left = pc.fitting_photos(db, run, run["topic_id"])
    assert [Path(p["path"]).name for p in photos] == ["02_commons.jpg"] and "licence address" in left[0]


SHORT = {"license": "CC BY 4.0", "license_url": "https://creativecommons.org/licenses/by/4.0",
         "attribution_required": True, "artist": "A. B"}


def test_a_credit_that_fits_on_the_card_is_drawn_only_when_it_clears_the_gate_after_the_re_encode(setup, monkeypatch,
                                                                                              tmp_path):
    folder = tmp_path / "short"
    _pool(folder, [("t.jpg", "Tiles", "yes", SHORT)])
    for ratio, place in ((5.2, "image"), (3.6, "caption")):
        monkeypatch.setattr(pc, "_platform_ratio", lambda im, plates, r=ratio: r)
        entry = pc.render(tmp_path / f"card_{place}" / "c.jpg", str(folder / "t.jpg"), OVERLAY, "")
        recipe = entry["recipe"]
        assert recipe["credit_place"] == place and all(t["fits"] for t in recipe["credit_trials"])
        drawn = [e for e in entry["elements"] if e["name"] == "photo_credit"]
        assert bool(drawn) == (place == "image") and entry["problems"] == []
        if place == "caption":
            assert [t["fill"] for t in recipe["credit_trials"]] == ["STONE_LT", "BONE"]
            assert pc.credit_problems(entry, str(folder / "t.jpg"),
                                      pc.with_credit(recipe["credit"], "Caption.")) == []


def test_credit_refusals_a_by_sa_card_unmarked_and_a_caption_head_that_is_not_the_credit(setup, tmp_path):
    from src.multi_format import frame_credit
    topic = setup.list_all_topics()[0]["id"]
    photo = str(tmp_path / "assets" / topic / "01_commons.jpg")
    lines = frame_credit(photo)["lines"]
    unmarked = {"recipe": {"credit_place": "image", "credit_drawn": lines[:1]}}
    assert any("not marked CC BY-SA" in p for p in pc.credit_problems(unmarked, photo))
    head = {"recipe": {"credit_place": "caption"}}
    assert pc.credit_problems(head, photo, pc.with_credit(lines, "Caption.")) == []
    altered = pc.with_credit([lines[0].replace("A. Surveyor", "B. Surveyor"), *lines[1:]], "Caption.")
    assert any("not the photo's credit" in p for p in pc.credit_problems(head, photo, altered))


def test_a_card_that_changed_after_approval_is_held_and_never_sent(setup, monkeypatch):
    db = setup
    post = _booked(db, monkeypatch)
    card = Path(post["detail"]["card"])
    card.write_bytes(card.read_bytes() + b"\0")
    sent = []
    monkeypatch.setattr("src.publisher.requests.post", lambda *a, **k: sent.append(a) or 1 / 0)
    up = UploadPostPublisher(api_key="k", user="u", facebook_page_id="123")
    c = _coordinator(db, MetaPublisher(db, publishers=[up]), only_promoted=False)
    c._post_one_due(post, post_schedule.booking_time(post["due_at"]) + timedelta(minutes=1))
    assert sent == [] and ft.get(db, post["id"], "fb_photo")["status"] == "failed"
    assert any("changed since you approved it" in n for n in c.notices)


# ------------------------------------------------------------------ round 6 (re-review S2, N1, N2, N4)
def test_a_tentative_claim_never_leads_a_card_and_the_text_lanes_f2_leads_are_unchanged():
    def real(topic, fid):
        sheet = json.loads((Path(__file__).resolve().parents[1] / "data" / "fact_sheets" / f"{topic}.json")
                           .read_text(encoding="utf-8"))
        return next(f for f in sheet["facts"] if f["id"] == fid)
    fact6 = real("trepanation_miracle", "fact-6")   # "Physical evidence suggests ... served as emergency surgery"
    assert not ft.is_contested(fact6) and pc.is_tentative(fact6)   # never an F2 lead; never a card's lead
    damascus = real("damascus_steel_nanotubes", "damascus-05")      # a proposed etymology
    assert not ft.is_contested(damascus) and pc.is_tentative(damascus)
    assert pc.is_tentative({"statement": "Local legend says about 300 people sheltered there."})   # contested too


def test_the_review_card_shows_the_subject_check_and_its_named_subject(setup, monkeypatch):
    db = setup
    pid = _draft(db, monkeypatch)
    post = ft.get(db, pid, "fb_photo")
    assert "(subject: fired clay tiles)" in post["detail"]["subject_check"]["why"]
    text, _ = pc.card(db, post)
    assert "Subject check" in text and "the vision check says yes (subject: fired clay tiles)" in text
    assert "name" in pc.SUBJECT_SYSTEM.split("Then")[0] and "fact's own subject" in pc.SUBJECT_SYSTEM


def test_a_photo_another_post_showed_since_the_draft_is_refused_at_approval_and_held_at_posting(setup, monkeypatch,
                                                                                             tmp_path):
    db = setup
    pid = _draft(db, monkeypatch)
    monkeypatch.setattr(pc, "slot_for", _fixed_slot(pc.slot_for, NOW))
    photo = ft.get(db, pid, "fb_photo")["detail"]["photo"]
    token = ft.consent(db, ft.get(db, pid, "fb_photo"))
    other = content_ledger.PostPlan(topic_id="01_topic", kind="reel", platforms=["facebook"], run_id="r_other",
                                    photos=[photo], post_key="r_other:reel")
    content_ledger.record(db, other, "published")                   # another run's cover showed it since the draft
    text, _ = ft.handle(db, "fbpgo", f"{pid}:{token}", dry_run=False)
    assert "Not booked" in text and "01_commons.jpg" in text and ft.get(db, pid, "fb_photo")["status"] == ft.DRAFT
    # booked before the other post showed it: held at its slot, never sent
    with db._conn() as conn:
        conn.execute("DELETE FROM content_ledger WHERE post_key = 'r_other:reel'")
    token = ft.consent(db, ft.get(db, pid, "fb_photo"))
    ft.handle(db, "fbpgo", f"{pid}:{token}", dry_run=False)
    post = ft.get(db, pid, "fb_photo")
    assert post["status"] == "pending"
    content_ledger.record(db, other, "published")
    sent = []
    monkeypatch.setattr("src.publisher.requests.post", lambda *a, **k: sent.append(a) or 1 / 0)
    up = UploadPostPublisher(api_key="k", user="u", facebook_page_id="123")
    c = _coordinator(db, MetaPublisher(db, publishers=[up]), only_promoted=False)
    c._post_one_due(post, post_schedule.booking_time(post["due_at"]) + timedelta(minutes=1))
    assert sent == [] and ft.get(db, pid, "fb_photo")["status"] == "failed"
    assert any("01_commons.jpg" in n for n in c.notices)


# ---------------------------------------------- cand14 review S3: sent once, never failed on a guess


@pytest.mark.parametrize("name, errors, answer, posts, status", SEND_ONCE, ids=[s[0] for s in SEND_ONCE])
def test_c14_s3_a_photo_card_is_sent_once_and_an_answer_lost_after_the_send_is_unknown(
        setup, monkeypatch, name, errors, answer, posts, status):
    db = setup
    post = _booked(db, monkeypatch)
    wire = Wire(errors, answer)
    monkeypatch.setattr("src.publisher.requests.post", wire)
    up = UploadPostPublisher(api_key="k", user="u", facebook_page_id="123")
    c = _coordinator(db, MetaPublisher(db, publishers=[up]), only_promoted=False)
    due = post_schedule.booking_time(post["due_at"])
    c._post_one_due(post, due + timedelta(minutes=1))
    assert len(wire.calls) == posts and ft.get(db, post["id"], "fb_photo")["status"] == status
    held = content_ledger.photo_in_use(db, post["detail"]["photo"], "another", kind="fb_photo")
    assert bool(held) is (status != "failed")                     # its photo is free again only when it failed
    c._post_one_due(ft.get(db, post["id"], "fb_photo"), due + timedelta(minutes=2))
    assert len(wire.calls) == posts


def test_c14_s4_an_unknown_photo_card_keeps_its_question_until_answered_once(setup, monkeypatch, tmp_path):
    import requests

    from tests.test_c14_fix import dismissed_notice, question_item
    db = setup
    post = _booked(db, monkeypatch)
    monkeypatch.setattr("src.publisher.requests.post", Wire([requests.ReadTimeout("read timed out")]))
    up = UploadPostPublisher(api_key="k", user="u", facebook_page_id="123")
    c = _coordinator(db, MetaPublisher(db, publishers=[up]), only_promoted=False)
    c._post_one_due(post, post_schedule.booking_time(post["due_at"]) + timedelta(minutes=1))
    assert ft.get(db, post["id"], "fb_photo")["status"] == "unknown"
    dismissed_notice(db, post["id"])
    item = question_item(db, post["id"])
    assert [a["callback_data"] for a in item["actions"]][:2] == [f"fbpok:{post['id']}", f"fbpno:{post['id']}"]
    bot, wire, handle = _wired(db, monkeypatch, tmp_path)
    from tests.test_tg_g4_fix import _tap as tap
    tap(bot, handle, 42, f"fbpno:{post['id']}")
    assert ft.get(db, post["id"], "fb_photo")["status"] == "failed" and question_item(db, post["id"]) is None
    assert not content_ledger.photo_in_use(db, post["detail"]["photo"], "another", kind="fb_photo")   # freed
    tap(bot, handle, 42, f"fbpok:{post['id']}")                    # the other old button: nothing changes
    assert ft.get(db, post["id"], "fb_photo")["status"] == "failed"
