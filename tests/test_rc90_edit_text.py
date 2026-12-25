"""Edit text on a review: what it refuses, how it answers, and one edit at a time (rc90's fix rounds). Written with the
Story text edit, which went with the Story pictures (2026-12-24); these guards hold for every field that is left."""
import hashlib
import json
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

import main
from src import edit_refusal, fact_evidence, fact_sheet, trace_check
from src.control import make_command_handler
from src.story_retired import EDIT_REFUSED
from src.telegram_state import review_fingerprint
from tests.conftest import stamp_as_checked
from tests.test_telegram_release_safety import ready_review

SHEET = {"topic_id": "t", "facts": [
    {"id": "F1", "statement": "The harbour wall is 12 metres high.", "kind": "number", "disputed": False, "hedge": "",
     "evidence": [{"url": "https://example.org/x", "quote": "The wall is 12 metres high."}]}]}


def _payload():
    return {"title": "The harbour wall", "caption": "A wall by the sea.\n\n#History", "first_comment": "Seen it?",
            "narration_script": "Waves cannot break this wall. It is 12 metres high.", "hashtags": ["#History"],
            "guardrail_passed": True}


@pytest.fixture
def run(db, tmp_path, monkeypatch):
    run_dir = ready_review(db, tmp_path)
    for name in ("voiceover.mp3", "ambient_bed.wav", "thumbnail_profile_grid.jpg", "companion_posting.json"):
        (run_dir / name).write_bytes(name.encode())
    sheet = tmp_path / "sheet.json"
    sheet.write_text(json.dumps(SHEET), encoding="utf-8", newline="\n")
    monkeypatch.setattr(main, "fact_sheet_path", lambda topic_id: sheet)
    monkeypatch.setattr(fact_sheet, "used_sheet", lambda topic_id, topic, data: data)
    payload = _payload()
    stamp_as_checked(payload, sheet)
    db.update_run("review", "pending_approval", script_payload=payload)
    monkeypatch.setattr("src.release.write_release_report", lambda run: {"checks": []})
    monkeypatch.setattr("src.telegram_state.proven_review_proxy", lambda run: Path(run["master_video_path"]))
    judged = []

    def check(payload, sheet, *, only=None):
        judged.append(only)
        return True, 100.0, [{"claim": t, "where": w, "fact_ids": ["F1"], "claim_type": "domain_fact",
                              "verdict": "traced", "note": ""} for w, t in only or []], "All claims trace."

    def evidence(payload, sheet, *, only=None):
        return "pass", 100.0, [{"claim": t, "where": w, "claim_type": "domain_fact", "verdict": "supported",
                                "quote_ids": [1], "note": ""} for w, t in only or []], "Supported."
    monkeypatch.setattr(trace_check, "check", check)
    monkeypatch.setattr(trace_check, "evidence_check", evidence)
    sent = []
    c = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    c.db = db
    c.topic_engine = SimpleNamespace(get_topic_by_id=db.get_topic_by_id)
    c.told = []
    c.telegram_bot = SimpleNamespace(_strip_buttons=lambda mid: None,
                                     notify=lambda text, **kw: c.told.append((text, len(sent))),
                                     send_approval_request=lambda *a: sent.append(review_fingerprint(db, "review")))
    c.run_dir, c.judged, c.sent = run_dir, judged, sent
    return c


def files(root):
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file()}


@pytest.mark.parametrize(("payload", "only", "asked"), [
    ({"narration_script": "Frost cannot split this glass.", "title": "Frost split the glass"}, None, True),
    ({"narration_script": "Frost cannot split this glass.", "caption": "New words."}, [("caption", "New words.")],
     False),
    ({"title": "Frost split the glass"}, None, False),            # nothing to hold it to
])
def test_the_first_check_is_asked_to_hold_the_headlines_to_the_narration_in_the_same_call(monkeypatch, payload, only,
                                                                                         asked):
    calls = []

    def call(system, prompt, model, **kw):
        calls.append(prompt)
        return trace_check.TraceReport(claims=[trace_check.TracedClaim(
            claim="Frost split the glass", where="title", fact_ids=["F1"], verdict="contradicts",
            note="the narration says frost cannot split it")])
    monkeypatch.setattr(trace_check.free_llm, "call", call)
    passed, _, _, notes = trace_check.check(payload, SHEET, only=only)
    assert len(calls) == 1 and (trace_check.SELF_CONSISTENCY_NOTE in calls[0]) is asked
    assert not passed and notes.items[0]["why"].startswith("contradicts")


def answered(bot):
    """Waits for the jobs the panel started beside itself."""
    from tests.test_ui01e_review_panel import settled
    settled(bot)


HIDDEN = {"right-to-left override": "THE \u202eLLAW", "bell": "THE \x07WALL", "nul": "THE\x00 WALL",
          "zero width": "900\u200b0", "soft hyphen": "The wa\u00adll.", "joiner between letters": "wa\u200dll",
          "accents": "W" + "\u0301" * 70 + "ALL"}


@pytest.mark.parametrize("field", ["title", "caption", "carousel_caption", "first_comment"])
@pytest.mark.parametrize("name", HIDDEN)
def test_f1_a_hidden_character_is_refused_in_every_field_and_named(run, db, field, name):
    before = files(run.run_dir)
    reply = run.edit_copy("review", {field: HIDDEN[name]})
    assert reply.startswith("❌ Not changed: the new") and "type that part again by hand" in reply, reply
    assert ("more than 2 accents" if name == "accents" else "hidden character (U+") in reply
    assert files(run.run_dir) == before and run.judged == []


@pytest.mark.parametrize("text", [
    "Café, Nguyễn, Łódź and e\u0301", "Two lines.\nAnd a tab\there.", "Farmers \U0001f469\u200d\U0001f33e at work",
    "\u2764\ufe0f\u200d\U0001f525 and 1\ufe0f\u20e3",
    "\U0001f3f4\U000e0067\U000e0062\U000e0065\U000e006e\U000e0067\U000e007f",
    "\U0001f468\U0001f3fd\u200d\U0001f33e", "\u0645\u062f\u064a\u0646\u0629"])
def test_f1_accents_line_breaks_and_joined_emoji_stay(text):
    assert edit_refusal.unreadable(text) == ""


def test_f1_a_caption_with_a_joined_emoji_saves(run, db):
    caption = "Farmers \U0001f469\u200d\U0001f33e built it.\nBy hand."
    assert run.edit_copy("review", {"caption": caption}).startswith("✅")
    assert "\U0001f469\u200d\U0001f33e" in db.get_run("review")["script_payload"]["caption"]


def panel(db, tmp_path, monkeypatch):
    from src import config
    from tests.test_ui01e_review_panel import a_review, callback_for, deliver, make_bot, tap
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)
    bot, wire = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, "one")
    mid = deliver(bot, db, root, payload, "one")
    tap(bot, callback_for(wire, mid, "Edit text"), mid, "edit")
    return bot, wire, mid


def test_f2_the_panel_gets_its_buttons_back_when_the_edit_fails(db, tmp_path, monkeypatch):
    from tests.test_ui01e_review_panel import caption, rows, typed
    bot, wire, mid = panel(db, tmp_path, monkeypatch)

    def broken(command, args):
        raise ZeroDivisionError("inner detail")
    typed(bot, "A new caption.", handler=broken)
    answered(bot)
    assert "could not be finished" in caption(wire, mid) and "inner detail" not in caption(wire, mid)
    assert [b for row in rows(wire, mid) for b in row]


def test_f6_the_rule_names_both_places_the_narration_can_be_and_spares_myths_and_open_questions():
    note = trace_check.SELF_CONSISTENCY_NOTE
    assert "it is in <package>, or in <checked_copy> when only an edit is judged" in note
    for spared in ("itself presents a belief as a belief", "corrects it in the same title or cover",
                   "nobody knows"):
        assert spared in note


def test_r1_the_contradiction_the_rule_was_written_for_is_named_and_not_excused():
    note = trace_check.SELF_CONSISTENCY_NOTE
    assert "'X CRUSHED Y' over a narration that says 'X cannot crush Y' contradicts it, also when the narration" in note
    assert "states a popular belief" not in note


def _handler(db, edits, sent=None):
    return make_command_handler(db, lambda: None, lambda: "", send_message=(lambda t, b=None: sent.append((t, b)))
                                if sent is not None else None,
                                run_actions={"edit": lambda run, changes, **kw: edits.append(changes) or "Edited"})


@pytest.mark.parametrize("words", ["Part of a series.\nStory 2 of 5: the wall",
                                   "The harbour.\nStory 1: how it was built", "Story 1 line 1 is my favourite."])
def test_f11_a_caption_that_only_contains_such_words_saves(run, db, words):
    edits = []
    _handler(db, edits)("edittext", f"{db.run_key('review')}@0 caption: {words}")
    assert edits == [{"caption": words}]
    _handler(db, edits)("edittext", f"{db.run_key('review')}@0 Story 2 of 5: the wall")
    assert edits[1:] == [{"caption": "Story 2 of 5: the wall"}]
    # a text sent back from a card of the release that edited Story pictures is refused in words, never a caption
    reply = _handler(db, edits)("edittext", f"{db.run_key('review')}@0 story 1 line 1: NO WAVE")
    assert reply == EDIT_REFUSED and len(edits) == 2


def test_an_edit_runs_beside_the_panel_and_one_at_a_time(db, tmp_path, monkeypatch):
    """R2: a second edit, a caption's too, is refused in words while one runs. The bot answers every update on one
    thread: a check of about a minute on it held up every other tap."""
    from tests.test_ui01e_review_panel import callback_for, caption, rows, tap, typed
    bot, wire, mid = panel(db, tmp_path, monkeypatch)
    go, calls = threading.Event(), []

    def slow(command, args):
        calls.append(args)
        go.wait(30)
        return "❌ Not changed: a reason."
    try:
        typed(bot, "A new caption.", handler=slow, wait=False)          # returns while the edit still runs
        assert not go.is_set() and "The facts are checked again" in caption(wire, mid)
        tap(bot, callback_for(wire, mid, "← Back to the review"), mid, "meanwhile")
        assert "The facts are checked again" not in caption(wire, mid)
        tap(bot, callback_for(wire, mid, "Edit text"), mid, "again")
        typed(bot, "Another caption.", 901, handler=slow, wait=False)
        assert "another edit of this episode" in caption(wire, mid) and len(calls) == 1
    finally:
        go.set()
    answered(bot)
    assert "Not changed: a reason." in caption(wire, mid)        # said though the owner had gone on
    assert [b for row in rows(wire, mid) for b in row]


def test_r2_a_caption_edit_the_owner_left_is_answered_too(db, tmp_path, monkeypatch):
    """A new review came, or the owner went to Summary, before the caption's answer: it was dropped in silence."""
    from tests.test_ui01e_review_panel import callback_for, caption, tap, typed
    bot, wire, mid = panel(db, tmp_path, monkeypatch)
    go = threading.Event()

    def slow(command, args):
        go.wait(30)
        return main.EDIT_OVERTAKEN
    try:
        typed(bot, "A new caption.", handler=slow, wait=False)
        tap(bot, callback_for(wire, mid, "← Back to the review"), mid, "meanwhile")
    finally:
        go.set()
    answered(bot)
    assert "Review changed while checking the edit" in caption(wire, mid)


def test_r2_an_answer_with_no_panel_left_is_a_notice(db, tmp_path, monkeypatch):
    bot, _wire, _mid = panel(db, tmp_path, monkeypatch)
    said = []
    monkeypatch.setattr(bot.review, "message", lambda: None)
    monkeypatch.setattr(bot.review, "board", lambda: None)
    monkeypatch.setattr(bot, "notify", lambda text, **kw: said.append(text))
    bot.review._edit_result("one", 99, "❌ Not changed: a reason.")
    assert len(said) == 1 and "Not changed: a reason." in said[0]


@pytest.mark.parametrize("saved", [False, True])
def test_r3_an_edit_a_restart_ended_is_said_and_the_panel_is_free(db, tmp_path, monkeypatch, saved):
    from tests.test_ui01e_review_panel import caption, items, typed
    bot, wire, mid = panel(db, tmp_path, monkeypatch)
    go = threading.Event()
    try:
        typed(bot, "A new caption.", handler=lambda c, a: go.wait(30) and "", wait=False)
        bot.review.tick()
        assert "The facts are checked again" in caption(wire, mid)          # its own process: still checking
        if saved:
            with db._conn() as conn:
                conn.execute("UPDATE approvals SET revision = revision + 1 WHERE run_id = 'one'")
        monkeypatch.setattr(bot.review, "_process", lambda: "another process")
        bot.review.start_up()                                                 # the next process: the video goes
        [said] = items(db, "typed-while-off")
        assert ("Your edit was saved" if saved else "Not done: send it again") in said["title"]
        assert saved or "A new caption." in said["body"]                      # the words are not lost
        assert mid not in wire.messages
    finally:
        go.set()
    answered(bot)


WRITING = {
    "Persian with a non-joiner": "\u0645\u06cc\u200c\u0631\u0648\u062f",
    "Hindi with a joiner": "\u0915\u094d\u200d\u0937",
    "Malayalam final consonant": "\u0d05\u0d35\u0d28\u0d4d\u200d", "Bengali": "\u09b0\u200d\u09cd\u09af\u09be\u09ac",
    "Sinhala": "\u0dc1\u0dca\u200d\u0dbb\u0dd3",
    "Arabic with a direction mark": "\u0645\u062f\u064a\u0646\u0629\u200f 12",
    "Hebrew with a direction mark": "\u05e2\u05d9\u05e8\u200e!",
    "marked Arabic": "\u0645\u064f\u062d\u064e\u0645\u0651\u064e\u062f",
    "pointed Hebrew": "\u05e9\u05c1\u05b8\u05bc\u05dc\u05d5\u05b9\u05dd",
    "Hindi with three marks": "\u0915\u093c\u0941\u0902\u0926\u0942\u091c\u093c"}


STILL = {"override": "\u0645\u202e\u062f", "isolate": "\u0645\u2066\u062f", "zero width space": "\u0645\u200b\u062f",
         "soft hyphen": "\u0645\u00ad\u062f", "byte order mark": "\ufeff\u0645", "Latin joiner": "wa\u200cll",
         "direction mark in Latin": "the\u200f wall", "joiner at a word's edge": "\u0645\u200d",
         "five marks": "\u05d0" + "\u05b8" * 5}


@pytest.mark.parametrize("name", WRITING)
def test_r4_real_writing_is_kept_in_a_caption(name):
    assert edit_refusal.unreadable(WRITING[name]) == ""


@pytest.mark.parametrize("name", STILL)
def test_r4_what_hides_or_turns_words_is_refused_in_any_script(name):
    assert edit_refusal.unreadable(STILL[name])


def test_r4_the_place_is_named_in_any_script():
    word = "\u0645\u062f\u064a\u0646\u0629"
    assert f"after “{word}”" in edit_refusal.unreadable(f"{word} \u202e12")


def test_r5_cancel_job_during_the_check_changes_nothing_and_says_so(run, db, monkeypatch):
    from src.operator_jobs import JobCancelled, cancellable
    before, event, passing = files(run.run_dir), threading.Event(), trace_check.check

    def cancelled_meanwhile(payload, sheet, *, only=None):
        event.set()
        return passing(payload, sheet, only=only)
    monkeypatch.setattr(trace_check, "check", cancelled_meanwhile)
    with pytest.raises(JobCancelled), cancellable(event):
        run.edit_copy("review", {"caption": "A new caption."})
    assert files(run.run_dir) == before and run.sent == []
    assert db.get_run("review")["script_payload"]["caption"] == _payload()["caption"]


def test_r5_the_panel_says_a_cancelled_edit(db, tmp_path, monkeypatch):
    from src.operator_jobs import checkpoint
    from tests.test_ui01e_review_panel import caption, typed
    bot, wire, mid = panel(db, tmp_path, monkeypatch)

    def cancelled(command, args):
        bot.jobs.cancel(next(iter(bot.jobs.active)))
        checkpoint()
    typed(bot, "A new caption.", handler=cancelled)
    assert "Not changed: the edit was cancelled." in caption(wire, mid)


# ------------------------------------------------------------------ what an edit is held to, and when it is refused
def test_the_rules_every_fact_review_is_signed_under_are_unchanged():
    """Every review of rc89 and rc90 is signed under these rules: another value makes all of them out of date. Change
    it only with a decision to check every waiting and booked episode again."""
    assert fact_evidence.review_rules_fingerprint() == (
        "144d754f7bf329d550b82ffd01b4a560a9b74b4bf93652e16cd75085049f0202")


@pytest.mark.parametrize("state, words", [
    ("approved", "it is approved. If the review still offers Undo approval, tap it, then edit the text."),
    ("booked", "it is approved and booked to post, so its text stays as it is."),
    ("posted", "it has been posted, so its text stays as it is.")])
def test_a_text_that_can_no_longer_be_changed_says_why(run, db, state, words):
    db.update_approval_decision("review", "approved")
    db.update_run("review", {"approved": "approved", "booked": "scheduled", "posted": "published"}[state])
    if state != "approved":
        db.add_scheduled_post("review", "reel", "2030-01-01T00:00:00+00:00", [])
    before = files(run.run_dir)
    assert run.edit_copy("review", {"caption": "New words."}) == f"That run is no longer waiting for review: {words}"
    assert files(run.run_dir) == before and run.judged == []


def test_after_undo_approval_the_waiting_revision_is_edited_like_any_other(run, db):
    db.update_approval_decision("review", "approved")
    assert db.undo_review_decision("review", "approved", 202, 600)
    revision = db.get_approval("review")["revision"]
    assert run.edit_copy("review", {"caption": "New words."}, expected_revision=revision).startswith("✅")
    assert db.get_run("review")["script_payload"]["caption"].startswith("New words.")


@pytest.mark.parametrize("during", ["approved", "revision"])
def test_a_review_decided_or_edited_during_the_check_is_not_changed(run, db, monkeypatch, during):
    passing = trace_check.check

    def meanwhile(payload, sheet, *, only=None):
        if during == "approved":
            db.update_approval_decision("review", "approved")
        else:
            row = db.get_run("review")["script_payload"]
            assert db.commit_review_copy("review", db.get_approval("review")["revision"], row)
        return passing(payload, sheet, only=only)
    monkeypatch.setattr(trace_check, "check", meanwhile)
    before = files(run.run_dir)
    assert run.edit_copy("review", {"caption": "New words."}) == main.EDIT_OVERTAKEN
    assert files(run.run_dir) == before and run.sent == []
    assert db.get_run("review")["script_payload"]["caption"] == _payload()["caption"]
