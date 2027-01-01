"""rc98: every post is rehearsed with its slot's own code before its review and in the week before its slot.

Production, 26 December 2026: the Colossi carousel was drawn at its slot (18:00) and held at 18:13, for a credit record
of our own map. Four more booked carousels would have been held the same way, one a day."""
import ast
import hashlib
import json
import sqlite3
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from src import carousel_lazy, config, rehearsal
from src import post_schedule as ps
from src.publisher import UploadPostPublisher
from tests import test_daemon_wiring as wiring
from tests import test_qf81_lazy_carousels as lazy
from tests.test_qf81_lazy_carousels import TUE, _carousels, _slot

ROOT = Path(__file__).resolve().parent.parent
SLOT = ps.carousel_time(TUE.date())
coord = lazy.coord     # the slot's own fixture
daemon_env = wiring.daemon_env


@pytest.fixture
def booked(coord, monkeypatch):
    """A coordinator with a real publisher and an uploader that would really send (a request fails the test)."""
    def sent(*a, **k):
        raise AssertionError("a rehearsal sent something")
    for name in ("post", "get", "request"):
        monkeypatch.setattr(f"src.publisher.requests.{name}", sent)
    coord.publisher.publishers = [UploadPostPublisher(api_key="k", user="u")]
    monkeypatch.setattr(config, "DATA_DIR", Path(coord.db.db_path).parent / "data")
    return coord


def _waiting(c, run_id="r1"):
    return next(p for p in _carousels(c, run_id) if p["status"] == "waiting")


def _files(folder):
    """Every file of a run's folder but the staged drawing, which the slot reuses."""
    return {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in Path(folder).rglob("*") if p.is_file() and carousel_lazy.STAGE not in p.parts}


def _rows(db):
    conn = sqlite3.connect(str(db.db_path))
    try:
        return list(conn.iterdump())
    finally:
        conn.close()


def _own_map(monkeypatch, answer):
    """Today's deck: one slide shows the run's own map, whose ledger record says what `answer` is: None under rc96
    (nothing says what credit it asks), [] since rc97 (it asks for none)."""
    monkeypatch.setattr("src.multi_format.carousel_credits", lambda slides: ([], True))
    monkeypatch.setattr("src.multi_format.slide_photos", lambda slide: [Path(slide).with_name("graphic_map.jpg")])
    monkeypatch.setattr("src.multi_format.photo_credit", lambda photo: None)
    monkeypatch.setattr("src.credits.withdrawn_credit", lambda photo: "")
    monkeypatch.setattr("src.credits.ledger_photo_credits", lambda ledger, photo: answer)


def test_todays_carousel_is_found_days_before_its_slot(booked, monkeypatch):
    """Replayed with rc96's rule: the slot's own refusal, days ahead, and nothing is changed or sent."""
    _own_map(monkeypatch, None)
    run_dir, _ = booked.make("r1", TUE - timedelta(days=3))
    post, rows, files = _waiting(booked), _rows(booked.db), _files(run_dir)
    found = rehearsal.rehearse(booked, post, SLOT)
    assert found.sure and "nothing says what credit their licences ask" in found.problem
    assert "does not hold those photos with a licence" in found.problem   # its record was read, not carousel_draw's
    assert _rows(booked.db) == rows and _files(run_dir) == files and booked.alerts == []
    assert not (run_dir / "carousel").exists()                            # nothing where the publisher posts from


def test_since_rc97_the_same_carousel_passes_and_its_slot_posts_that_drawing(booked, monkeypatch):
    _own_map(monkeypatch, [])
    run_dir, _ = booked.make("r1", TUE - timedelta(days=3))
    assert rehearsal.rehearse(booked, _waiting(booked), SLOT).problem == ""
    seen = [s["sha256"] for s in carousel_lazy.load(run_dir)["slides"]["carousel"]]
    assert len(booked.drawn) == 2
    sent = []
    monkeypatch.setattr(booked.publisher, "publish_photos", lambda *a, **k: sent.append(a) or {"status": "published"})
    _slot(booked, TUE)
    assert len(booked.drawn) == 2                                         # not drawn again
    assert [hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in sent[0][3]] == seen


def test_the_rehearsal_reaches_the_request_of_each_platform(booked, monkeypatch):
    """What only the uploader checks is checked too: its fields are made, and it stops before its first request."""
    made = []
    real = UploadPostPublisher.publish_photos

    def spy(self, *a, **k):
        made.append(a[3])
        return real(self, *a, **k)
    monkeypatch.setattr(UploadPostPublisher, "publish_photos", spy)
    monkeypatch.setattr("src.ai_label.assess_photos", lambda stills: {"on": False, "facebook_hold": False})
    booked.make("r1", TUE - timedelta(days=3))
    assert rehearsal.rehearse(booked, _waiting(booked), SLOT) == rehearsal.Result()
    assert made == [["instagram"], ["facebook"]]


def test_facebooks_own_copy_is_checked_too(booked, monkeypatch):
    real = UploadPostPublisher.publish_photos

    def refuse(self, kind, photos, caption, platforms, *a, **k):
        if platforms == ["facebook"]:
            raise ValueError("Facebook's slides cannot be read")
        return real(self, kind, photos, caption, platforms, *a, **k)
    monkeypatch.setattr(UploadPostPublisher, "publish_photos", refuse)
    monkeypatch.setattr("src.ai_label.assess_photos", lambda stills: {"on": False, "facebook_hold": False})
    booked.make("r1", TUE - timedelta(days=3))
    found = rehearsal.rehearse(booked, _waiting(booked), SLOT)
    assert found.sure and "Facebook's slides cannot be read" in found.problem


@pytest.mark.parametrize("case, words, final", [
    ("a photo changed", "changed since the run was made", False),
    ("its plan is gone", "is missing", True),
    ("its look holds it", "Slide 2: text cut off", False),
    ("its photo was shown", "shown by the Reel of", False),
    ("another caption", "is not what the review card showed", True),
])
def test_each_kind_of_carousel_hold_is_found(booked, monkeypatch, case, words, final):
    run_dir, _ = booked.make("r1", TUE - timedelta(days=3))
    if case == "a photo changed":
        (run_dir / "photos" / "p2.jpg").write_bytes(b"other")
    elif case == "its plan is gone":
        (run_dir / carousel_lazy.PLAN).unlink()
    elif case == "its look holds it":
        booked.audit = {"issues": [{"type": "look", "severity": "major", "issue": "Slide 2: text cut off"}]}
    elif case == "its photo was shown":
        monkeypatch.setattr(type(booked), "_carousel_repeat", lambda self, post, run: "it was shown by the Reel of X")
    else:
        from src import publishable
        monkeypatch.setattr(publishable, "load_record", lambda db, run_id: {"copy": {"carousel.instagram": "Another"}})
    found = rehearsal.rehearse(booked, _waiting(booked), SLOT)
    assert found.sure and words in found.problem and found.final is final


def test_what_nobody_can_know_before_is_no_finding(booked, monkeypatch):
    """The look or the photo match could not run now; a slot may meet a model that answers."""
    def broken(self, d, payload=None):
        raise RuntimeError("the model is down")
    monkeypatch.setattr("main.QualityAuditor.audit_carousel_slides", broken)
    booked.make("r1", TUE - timedelta(days=3))
    assert not rehearsal.rehearse(booked, _waiting(booked), SLOT).sure


def test_a_deck_not_drawn_yet_waits_when_the_days_calls_are_used(booked):
    booked.make("r1", TUE - timedelta(days=3))
    assert not rehearsal.rehearse(booked, _waiting(booked), SLOT, may_draw=False).sure and booked.drawn == []
    rehearsal.rehearse(booked, _waiting(booked), SLOT)
    assert rehearsal.rehearse(booked, _waiting(booked), SLOT, may_draw=False).problem == ""


# ------------------------------------------------------------------ the Reel and its Short
def _reel(c, due, run_id="r1"):
    c.make(run_id, TUE - timedelta(days=30))
    with c.db._conn() as conn:
        conn.execute("DELETE FROM scheduled_posts WHERE run_id = ?", (run_id,))
    c.db.update_run(run_id, "scheduled")
    pid = c.db.add_scheduled_post(run_id, "reel", due.isoformat(), [])
    return next(p for p in c.db.list_scheduled_posts(("pending",)) if p["id"] == pid)


@pytest.fixture
def licensed(monkeypatch):
    monkeypatch.setattr("src.publisher.MetaPublisher.voice_gate",
                        lambda self, run_id, what="Reel": {"blocked": False, "licensed": True, "provider": "x"})


def test_a_reel_and_its_short_are_rehearsed_up_to_sending(booked, monkeypatch, licensed):
    asked = []
    for name in ("publish", "publish_short"):
        real = getattr(UploadPostPublisher, name)
        monkeypatch.setattr(UploadPostPublisher, name,
                            lambda self, envelope, real=real, name=name: asked.append(name) or real(self, envelope))
    monkeypatch.setattr(config, "YOUTUBE_SHORTS", True)
    post = _reel(booked, TUE)
    run_dir = Path(booked.db.get_run("r1")["master_video_path"]).parent
    rows, files = _rows(booked.db), _files(run_dir)
    assert rehearsal.rehearse(booked, post, TUE) == rehearsal.Result()
    assert asked == ["publish", "publish_short"]
    assert _rows(booked.db) == rows and _files(run_dir) == files and booked.alerts == []


@pytest.mark.parametrize("case", ["the gate", "a repeat", "the envelope", "the voice", "the short"])
def test_each_kind_of_reel_hold_is_found(booked, monkeypatch, licensed, case):
    from src.release import ReleaseBlocked
    words = f"{case} says no"

    def refuse(*a, **k):
        raise (ReleaseBlocked if case == "the gate" else ValueError)(words)
    if case == "the gate":
        monkeypatch.setattr("src.release.require_release", refuse)
    elif case == "a repeat":
        class No(str):
            ok = False
        monkeypatch.setattr(type(booked), "_ledger_check", lambda self, run, kind, plan=None: No(words))
    elif case == "the envelope":
        monkeypatch.setattr("src.publisher.MetaPublisher.build_envelope", refuse)
    elif case == "the voice":
        monkeypatch.setattr("src.publisher.MetaPublisher.voice_gate",
                            lambda self, run_id, what="Reel": {"blocked": True, "error": words, "provider": "x"})
    else:
        monkeypatch.setattr(config, "YOUTUBE_SHORTS", True)
        monkeypatch.setattr(UploadPostPublisher, "short_request", refuse)
    found = rehearsal.rehearse(booked, _reel(booked, TUE), TUE)
    assert found.sure and words in found.problem
    assert booked.db.list_scheduled_posts(("pending",))[0]["detail"] in ({}, None)


def test_a_checker_without_a_verdict_is_no_finding(booked, monkeypatch, licensed):
    from src.fact_evidence import RecheckUnavailable

    def no_verdict(*a, **k):
        raise RecheckUnavailable("the quota is used up")
    monkeypatch.setattr(type(booked), "_recheck_facts", no_verdict)
    assert not rehearsal.rehearse(booked, _reel(booked, TUE), TUE).sure


def test_what_the_gate_writes_goes_to_the_rehearsals_own_folder(tmp_path):
    from src import release
    run = tmp_path / "run"
    run.mkdir()
    (run / "release_report.json").write_text('{"status": "approved with this"}')
    token = rehearsal._SIDE.set(tmp_path)
    try:
        release._save_report(run / "release_report.json", {"status": "fail"})
        assert json.loads((tmp_path / "release_report.json").read_text()) == {"status": "fail"}
    finally:
        rehearsal._SIDE.reset(token)
    assert json.loads((run / "release_report.json").read_text()) == {"status": "approved with this"}


def test_no_request_of_an_uploader_can_leave_in_a_rehearsal():
    """Every request takes its headers from `_headers` or goes through `_call`, the two a rehearsal stops at. A new
    request that does neither would be sent by a rehearsal: it fails here."""
    tree = ast.parse((ROOT / "src" / "publisher.py").read_text(encoding="utf-8"))
    loose = []
    for cls in (n for n in tree.body if isinstance(n, ast.ClassDef)):
        for call in (n for n in ast.walk(cls) if isinstance(n, ast.Call)):
            if ast.unparse(call.func) not in ("requests.post", "requests.get", "requests.request", "requests.put"):
                continue
            around = next(f for f in cls.body if isinstance(f, ast.FunctionDef)
                          and f.lineno <= call.lineno <= f.end_lineno)
            if around.name != "_call" and "self._headers(" not in ast.unparse(call):
                loose.append(f"{cls.name}.{around.name}")
    assert loose == []


# ------------------------------------------------------------------ before the review, and the preview
def test_a_finished_package_is_rehearsed_before_its_review(booked, monkeypatch):
    _own_map(monkeypatch, None)
    run_dir, _ = booked.make("r1", TUE)
    with booked.db._conn() as conn:
        conn.execute("DELETE FROM scheduled_posts")
    booked.db.update_run("r1", "producing")
    booked._draw_carousel_for_review("r1", run_dir, booked.db.get_run("r1")["script_payload"], dry_run=False)
    rows, files = _rows(booked.db), _files(run_dir)
    found = rehearsal.before_review(booked, "r1", ("carousel",))
    assert "nothing says what credit" in found["carousel"].problem
    note = rehearsal.review_note(found)
    assert note.startswith("🎭 The carousel would not post like this: ")
    assert note.endswith(rehearsal.MENDS["carousel"])
    assert _rows(booked.db) == rows and _files(run_dir) == files          # no approval, no booking, no card
    _own_map(monkeypatch, [])
    assert rehearsal.before_review(booked, "r1", ("carousel",)) == {}
    assert len(booked.drawn) == 2                                         # looked at as it was drawn, never again


def test_the_preview_says_what_the_slot_would_refuse(booked, monkeypatch):
    _own_map(monkeypatch, None)
    booked.make("r1", TUE - timedelta(days=3))
    assert "nothing says what credit" in booked.preview_carousel("r1")["held"]
    assert carousel_lazy.load(booked.preview_carousel("r1")["run_dir"])["held"] == ""      # the drawing is not to blame
    _own_map(monkeypatch, [])
    checked = booked.preview_carousel("r1")
    assert checked["held"] == "" and checked["rehearsal_passed"] is True


@pytest.mark.parametrize("broken", [False, True])
def test_a_drawn_preview_is_not_a_confirmed_post_when_the_rehearsal_is_uncertain(booked, monkeypatch, broken):
    from src import control

    _own_map(monkeypatch, [])
    booked.make("r1", TUE - timedelta(days=3))

    def uncertain(*args):
        if broken:
            raise RuntimeError("could not check")
        return {"carousel": rehearsal.Result(sure=False)}

    monkeypatch.setattr(rehearsal, "asked", uncertain)
    result = booked.preview_carousel("r1")
    assert result["slides"] and not result["held"]
    verdict = control.carousel_preview_verdict(result)
    assert "posting check could not be completed" in verdict and "checks pass" not in verdict
    assert "rehearsal_passed" not in carousel_lazy.load(result["run_dir"])


def test_a_rehearsal_that_breaks_never_costs_the_review(booked, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("no room")
    monkeypatch.setattr(rehearsal, "before_review", broken)
    assert booked._rehearsed("r1", {"checks": []}, False, True) == ""


# ------------------------------------------------------------------ the nightly round
class _Night:
    def __init__(self, c, monkeypatch):
        self.c, self.free, self.now = c, True, SLOT - timedelta(days=2)
        c.notices = []
        monkeypatch.setattr("main._notice", lambda owner, text, **k: c.notices.append((text, k)) or True)
        monkeypatch.setattr("src.release_info.release_label", lambda root=None: self.version)
        self.version = "v1"

    @contextmanager
    def idle(self):
        yield self.free

    def work(self, **later):
        self.now += timedelta(**later)
        return rehearsal.work(self.c, self.idle, lambda: self.now)


@pytest.fixture
def night(booked, monkeypatch):
    from tests.test_qf81_lazy_carousels import _Frozen
    n = _Night(booked, monkeypatch)
    monkeypatch.setattr(_Frozen, "now_value", n.now)
    return n


def test_a_problem_rings_once_days_ahead_and_leaves_when_it_is_mended(night, monkeypatch):
    _own_map(monkeypatch, None)
    night.c.make("r1", TUE - timedelta(days=3))
    assert night.work() == 1 and night.work() == 0                       # one round a night
    (text, item), = night.c.notices
    assert "its carousel (" in text and "would not post" in text and "nothing says what credit" in text
    assert item["section"] == "needs" and item["key"].startswith("rehearsal:")
    assert item["buttons"][0][0]["callback_data"].startswith("ccar:")
    assert "1 would not post" in rehearsal.line(night.c.db)
    night.work(days=1)
    assert len(night.c.notices) == 1                                     # said once, not each night
    closed = []
    monkeypatch.setattr("src.notifications.close_key", lambda db, key, *a: closed.append(key))
    _own_map(monkeypatch, [])
    night.version = "v2"                                                 # a new version of the bot: once, at once
    assert night.work(minutes=10) == 1 and closed == [item["key"]]
    assert "all would post" in rehearsal.line(night.c.db) and len(night.c.notices) == 1


def test_a_deck_its_look_holds_is_drawn_afresh_twice_then_offered(night):
    """rc98 review: "tried again tonight" gave the held drawing back each night, and nothing was drawn."""
    night.now = SLOT - timedelta(days=5)
    night.c.make("r1", TUE - timedelta(days=3))
    night.c.audit = {"issues": [{"type": "look", "severity": "major", "issue": "Slide 2: text cut off"}]}
    drawn, said = [], []
    for _ in range(4):
        night.work()
        drawn.append(len(night.c.drawn) // 2)
        said.append(night.c.notices[-1])
        night.now += timedelta(days=1)
    assert drawn == [1, 2, 3, 3]                                         # drawn, then afresh twice, never more
    assert [("drawn again tonight" in t) for t, _k in said] == [True, True, False, False]
    text, item = said[-1]
    assert "Drawn again 2 times" in text and item["buttons"][0][0]["text"] == "🔁 Redraw" and len(night.c.notices) == 2


def test_a_deck_drawn_afresh_may_pass(night, monkeypatch):
    closed = []
    monkeypatch.setattr("src.notifications.close_key", lambda db, key, *a: closed.append(key))
    night.now = SLOT - timedelta(days=5)
    night.c.make("r1", TUE - timedelta(days=3))
    night.c.audit = {"issues": [{"type": "look", "severity": "major", "issue": "Slide 2: text cut off"}]}
    night.work()
    night.c.audit = {"issues": []}
    night.work(days=1)
    assert len(night.c.drawn) == 4 and closed == [night.c.notices[0][1]["key"]]
    (text, item), = night.c.notices[1:]                                  # other slides than were seen: told, quietly
    assert "its carousel was drawn again and now passes" in text and item["section"] == "info"
    assert item["buttons"][0][0]["callback_data"].startswith("ccar:")
    _slot(night.c, TUE)
    assert len(night.c.drawn) == 4                                       # its slot posts the one that passed


def test_a_preview_draws_a_held_deck_anew_and_answers_the_message(night, monkeypatch):
    closed = []
    monkeypatch.setattr("src.notifications.close_key", lambda db, key, *a: closed.append(key))
    night.c.make("r1", TUE - timedelta(days=3))
    night.c.audit = {"issues": [{"type": "look", "severity": "major", "issue": "Slide 2: text cut off"}]}
    night.work()
    post = _waiting(night.c)
    assert "text cut off" in rehearsal.would_not_post(night.c.db, post["id"])
    night.c.audit = {"issues": []}
    assert night.c.preview_carousel("r1")["held"] == "" and len(night.c.drawn) == 4
    assert closed == [f"rehearsal:{post['id']}"] and rehearsal.would_not_post(night.c.db, post["id"]) == ""


def _two(night):
    night.c.make("r1", TUE - timedelta(days=3))
    night.c.make("r2", TUE - timedelta(days=4))


def test_a_round_that_did_not_run_says_so(night):
    """rc98 review: yesterday's "all would post" stood on while nothing of the new round was rehearsed."""
    _two(night)
    night.work()
    assert "2 booked posts rehearsed" in rehearsal.line(night.c.db, night.now)
    assert "all would post" in rehearsal.line(night.c.db, night.now)
    night.free = "everything is paused"
    night.work(days=1)
    assert rehearsal.line(night.c.db, night.now) == "🎭 2 booked posts not rehearsed yet"
    late = rehearsal.line(night.c.db, night.now + timedelta(hours=3))    # all night, and one goes out within a day
    assert "1 of them goes out within a day; what kept the check from running: everything is paused (since " in late
    night.free = True
    night.work(minutes=10)
    assert "all would post" in rehearsal.line(night.c.db, night.now + timedelta(hours=3))
    assert len(night.c.notices) == 0                                     # never a ring


def test_a_round_that_stopped_half_way_says_how_many_are_left(night):
    _two(night)
    turns = iter([True, False])

    @contextmanager
    def idle():
        yield next(turns)
    night.idle = idle
    assert night.work() == 1
    said = rehearsal.line(night.c.db, night.now)
    assert "1 booked post rehearsed" in said and "1 not rehearsed yet" in said and "all would post" not in said


def test_a_drawing_that_failed_on_the_way_is_drawn_anew_each_night(night, monkeypatch):
    """rc98 review: a disk that was full three nights left the deck held for good, though it had room again."""
    night.now = SLOT - timedelta(days=5)
    night.c.make("r1", TUE - timedelta(days=3))
    real, tries = night.c.multiformat_gen.generate_carousel_sequence, []

    def full(*a, **k):
        tries.append(1)
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(night.c.multiformat_gen, "generate_carousel_sequence", full)
    for _ in range(3):
        night.work()
        night.now += timedelta(days=1)
    assert len(tries) == 3 and "drawn again tonight" in night.c.notices[-1][0]
    monkeypatch.setattr(night.c.multiformat_gen, "generate_carousel_sequence", real)
    night.work()
    assert rehearsal.would_not_post(night.c.db, _waiting(night.c)["id"]) == ""


def test_a_booking_cancelled_during_its_rehearsal_never_rings(night, monkeypatch):
    real = rehearsal.rehearse

    def cancelled(c, post, at, **k):
        found = real(c, post, at, **k)
        c.db.update_scheduled_post(post["id"], "cancelled")
        return found
    monkeypatch.setattr(rehearsal, "rehearse", cancelled)
    night.c.make("r1", TUE - timedelta(days=3))
    night.c.audit = {"issues": [{"type": "look", "severity": "major", "issue": "Slide 2: text cut off"}]}
    assert night.work() == 1 and night.c.notices == [] and rehearsal.line(night.c.db, night.now) is None


def test_a_booking_held_past_its_time_does_not_stop_the_others(night):
    night.c.make("r1", TUE - timedelta(days=3))
    night.c.make("r2", TUE - timedelta(days=4))
    with night.c.db._conn() as conn:
        conn.execute("DELETE FROM scheduled_posts WHERE run_id = 'r2'")
    night.c.db.add_scheduled_post("r2", "reel", (night.now - timedelta(minutes=30)).isoformat(), [])
    assert night.work() == 1


def test_a_missing_key_is_a_setting_and_no_problem_of_the_post(booked):
    from src.publisher import FacebookPageReelsPublisher, InstagramGraphPublisher
    booked.publisher.publishers = [
        UploadPostPublisher(api_key="", user=""), InstagramGraphPublisher(token="", ig_user_id=""),
        FacebookPageReelsPublisher(token="", page_id="")]
    booked.make("r1", TUE - timedelta(days=3))
    assert not rehearsal.rehearse(booked, _waiting(booked), SLOT).sure
    for said in ("UPLOAD_POST_API_KEY / UPLOAD_POST_USER not set", "META_PAGE_ID / page access token not set"):
        assert rehearsal.NOT_SET.search(said)
    assert not rehearsal.NOT_SET.search("its text cannot be set whole (the title is not set on two lines)")


def test_a_carousel_without_its_facebook_copy_is_told_and_never_rings(night, monkeypatch):
    monkeypatch.setattr("src.ai_label.assess_photos", lambda stills: {
        "on": True, "facebook_hold": True, "facebook_reasons": ["it shows an AI picture"]})
    night.c.make("r1", TUE - timedelta(days=3))
    assert night.work() == 1 and night.c.notices == []
    assert "all would post, 1 without Facebook (no AI label for photos there)" in rehearsal.line(night.c.db)


def test_the_days_message_has_the_line(db, monkeypatch):
    from src import daily_message
    monkeypatch.setattr(rehearsal, "line", lambda db: "🎭 9 booked posts rehearsed")
    monkeypatch.setattr("src.stock.line", lambda db: "🗂 stock")
    assert "🗂 stock\n🎭 9 booked posts rehearsed" in daily_message.text(db)


@pytest.mark.parametrize("passes", [False, True])
def test_a_fact_check_asked_again_is_one_answer_for_the_rehearsal_and_the_slot(booked, monkeypatch, licensed, passes):
    """rc98 review: the rehearsal kept its answer to itself, so the slot asked again, and the two could disagree."""
    from src import fact_evidence as fe
    from src import release, trace_check
    post, asked = _reel(booked, TUE), []
    monkeypatch.setattr(fe, "fact_review_problem", lambda payload: "older rules")
    monkeypatch.setattr(fe, "drift_only", lambda payload: True)
    monkeypatch.setattr(fe, "recheck_subject", lambda payload, approved: {"approved": approved, "rules": rules[0]})
    monkeypatch.setattr("src.record_signing.problem", lambda kind, rec: "")
    monkeypatch.setattr(type(booked), "_approved_fingerprint", lambda self, run_id: "card 1")
    monkeypatch.setattr(trace_check, "checker_models", lambda: {"trace_check": "gemini", "evidence_check": "gemini"})
    rules = ["r1"]

    def ask(payload, approved):
        asked.append(rules[0])
        return {"passed": passes if len(asked) == 1 else not passes, "approved": approved, "rules": rules[0]}
    monkeypatch.setattr(fe, "run_recheck", ask)

    def gate(run, dry_run=False):   # as release._rechecked_facts reads it, beside the master
        rec = json.loads((Path(run["master_video_path"]).parent / fe.RECHECK_FILE).read_text())
        if not rec["passed"]:
            raise release.ReleaseBlocked("the fact check did not pass")
    monkeypatch.setattr(release, "require_release", gate)
    nights = [rehearsal.rehearse(booked, post, TUE).problem for _ in range(2)]
    booked._recheck_facts(booked.db.get_run("r1"))                       # the slot
    assert asked == ["r1"] and nights == ([""] * 2 if passes else ["the fact check did not pass"] * 2)
    if not passes:                                                       # the slot refuses it for the same reason
        with pytest.raises(release.ReleaseBlocked):
            booked._require_release(booked.db.get_run("r1"))
    rules[0] = "r2"                                                      # other rules: asked anew, by either
    rehearsal.rehearse(booked, post, TUE)
    assert asked == ["r1", "r2"]


def test_it_waits_while_something_is_made_or_a_post_is_close(night):
    night.c.make("r1", TUE - timedelta(days=3))
    night.free = False
    assert night.work() == 0 and night.c.drawn == []
    night.free, night.now = True, SLOT - timedelta(minutes=10)
    assert night.work() == 0 and night.c.drawn == []


def test_a_day_has_a_limit_of_model_calls(night, monkeypatch):
    monkeypatch.setattr(config, "REHEARSAL_CALLS_PER_DAY", rehearsal.DECK_CALLS - 1)
    night.c.make("r1", TUE - timedelta(days=3))
    assert night.work() == 1 and night.c.drawn == [] and night.c.notices == []
    assert "1 not judged yet" in rehearsal.line(night.c.db)


def test_nothing_of_a_booking_that_is_gone_stays(night, monkeypatch):
    night.c.db.set_setting("rehearsal:999", json.dumps({"problem": "x", "said": "x"}))
    closed = []
    monkeypatch.setattr("src.notifications.close_key", lambda db, key, *a: closed.append(key))
    night.work()
    assert closed == ["rehearsal:999"] and not night.c.db.get_setting("rehearsal:999")


def test_a_video_that_would_not_post_can_be_made_again_from_its_message(night, monkeypatch, licensed):
    from src.release import ReleaseBlocked

    def refuse(*a, **k):
        raise ReleaseBlocked("its cover photo was shown on Monday")
    post = _reel(night.c, night.now + timedelta(days=1))
    assert night.c.prepare_new_version("r1") == "That episode has no blocked booking."
    monkeypatch.setattr("src.release.require_release", refuse)
    night.work()
    (_text, item), = night.c.notices
    assert item["buttons"][0][0]["callback_data"].startswith("newversionask:")
    assert "shown on Monday" in rehearsal.would_not_post(night.c.db, post["id"])
    assert night.c.prepare_new_version("r1") is None and night.c.db.get_run("r1")["status"] == "regenerate"


# ------------------------------------------------------------------ every hold in main.py, and whether it is found
FOUND, LATER, ELSE = "found", "not known before", "not at a slot"
# function: (how many holds it holds, whether a rehearsal finds them, why). A hold added to main.py changes the count.
HOLDS = {
    "_private_short_envelope": (1, FOUND, "the approval's binding, asked for the Reel with the same reader"),
    "_after_approval": (1, ELSE, "the replacement cannot bypass booking for an immediate post"),
    "_keep_slots": (1, ELSE, "a transfer error stops approval before the booking changes owner"),
    "_schedule_run": (2, ELSE, "approval checks the script and refuses to move a replacement to a new time"),
    "_book_followers": (1, ELSE, "held when it is booked"),
    "_post_one_due": (3, ELSE, "an unreadable time is said at the next pass, a minute later"),
    "_post_fb_text": (2, LATER, "its slot passed, or another post took its day since"),
    "_post_tiktok": (4, FOUND, "but for a slot that passed while the bot was off"),
    "_block_booking": (3, FOUND, "whatever the release checks refuse"),
    "_post_gallery": (2, FOUND, "a carousel's Facebook gallery: its files, approval, AI label, credits, a repeat"),
    "_carousel_request": (5, FOUND, "credits and captions, from the staged slides"),
    "_ledger_credited_carousel": (5, FOUND, "credits of slides without a record"),
    "_post_photos": (5, FOUND, "files, binding, credits, caption"),
    "_expire_held_carousels": (1, ELSE, "a carousel held already"),
    "_expire_carousel": (1, LATER, "its window ended"),
    "_say_carousel_expired": (1, ELSE, "a carousel that expired already"),
    "expire_spaced_carousel": (1, ELSE, "your tap"),
    "_carousel_refused": (3, FOUND, "slides or plan gone or changed"),
    "_send_carousel": (3, FOUND, "drawing, look, a repeated photo"),
    "_require_binding": (1, FOUND, "the approval's binding"),
    "_require_release": (1, FOUND, "its topic was made again"),
    "_need_second_check": (1, FOUND, "the second fact check made up since said no (rc102: asked by the same gate)"),
    "_ledger_gate": (1, FOUND, "a repeated caption or cover"),
    "_hold_carousel": (2, FOUND, "the carousel holds above"),
    "redraw_carousel": (1, ELSE, "your tap"),
    "_publish_run_locked": (1, FOUND, "an unreviewed curated script"),
}


def _holds():
    tree = ast.parse((ROOT / "main.py").read_text(encoding="utf-8"))
    owner = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "PipelineCoordinator")
    errors = {"ReleaseBlocked", "CarouselCreditHold", "CarouselHeld", "UnreadableBooking"}
    count: dict[str, int] = {}
    for function in (n for n in owner.body if isinstance(n, ast.FunctionDef)):
        for call in (n for n in ast.walk(function) if isinstance(n, ast.Call)):
            name = call.func.attr if isinstance(call.func, ast.Attribute) else getattr(call.func, "id", "")
            words = {a.value for a in call.args if isinstance(a, ast.Constant)}
            writes = name in ("_write_booking", "update_scheduled_post") and words & {"failed", "expired", "blocked"}
            if name in errors or writes or name == "settle" and words & {"cancelled", "expired", "failed"}:
                count[function.name] = count.get(function.name, 0) + 1
    return count


def test_every_hold_says_whether_a_rehearsal_finds_it():
    assert _holds() == {name: row[0] for name, row in HOLDS.items()}, (
        "a hold was added to or taken from main.py: say in HOLDS whether a rehearsal finds it, and test that it does")
    assert all(row[1] in (FOUND, LATER, ELSE) and row[2] for row in HOLDS.values())


def test_the_daemon_rehearses_only_what_it_posts():
    source = (ROOT / "main.py").read_text(encoding="utf-8")
    at = source.index("scheduler.add_job(rehearse_posts")
    assert "if POST_SCHEDULING and not args.dry_run:" in source[at - 80:at]


# ------------------------------------------------------------------ the daemon: it makes way, and says what it does
@pytest.fixture
def daemon(db, monkeypatch, daemon_env):
    """The daemon's own closures: `job` (rehearse_posts), `render` (a video asked for), its scheduler's jobs."""
    import main
    from tests.test_daemon_wiring import FakeScheduler, _stand_in_handler
    handlers = []
    monkeypatch.setattr(main, "make_command_handler", lambda *a, **k: handlers.append(a) or _stand_in_handler())
    monkeypatch.setattr(main, "POST_SCHEDULING", True)
    made = main.PipelineCoordinator()
    made.db = db
    assert main.main(["daemon", "--time", "07:00"]) == 0
    jobs = FakeScheduler.instances[-1].jobs
    job = next(f for f, _t, _k in jobs if getattr(f, "__name__", "") == "rehearse_posts")
    return SimpleNamespace(job=job, render=handlers[-1][2], jobs=jobs, db=db, main=main, said=[])


def _free(daemon, monkeypatch, inside=lambda: None):
    """Whether the rehearsal would start now; `inside` runs while it does."""
    seen = []

    def work(coordinator, idle, now=None):
        with idle() as free:
            seen.append(free)
            daemon.said.append(free)
            if free is True:
                inside()
        return 0
    monkeypatch.setattr(rehearsal, "work", work)
    daemon.job()
    return seen == [True]


def test_a_rehearsal_makes_way_for_a_pause_an_install_and_the_daily_run(daemon, monkeypatch):
    from src.control import PAUSED_KEY
    assert _free(daemon, monkeypatch)
    monkeypatch.setattr(daemon.main, "is_paused", lambda db: db.get_setting(PAUSED_KEY) == "true")
    daemon.db.set_setting(PAUSED_KEY, "true")
    assert not _free(daemon, monkeypatch)
    daemon.db.set_setting(PAUSED_KEY, "false")
    monkeypatch.setattr("src.control.release_waits", lambda: True)
    assert not _free(daemon, monkeypatch)
    monkeypatch.setattr("src.control.release_waits", lambda: False)
    assert _free(daemon, monkeypatch)
    assert daemon.said == [True, "everything is paused", "a new version waits to be installed", True]
    source = (ROOT / "main.py").read_text(encoding="utf-8")
    waits = source[source.index("        def nothing_waits()"):]
    assert "daily_due_soon()" in waits[:waits.index("        def own_start()")]
    idle = source[source.index("            def idle():"):]
    assert "nothing_waits()" in idle[:idle.index("yield goes_first()")]


def test_a_video_asked_for_during_a_rehearsal_is_told_what_runs_and_starts_after_it(daemon, monkeypatch):
    said, before = [], len(daemon.jobs)
    assert _free(daemon, monkeypatch, lambda: said.append(daemon.render()))
    assert "checking the posts booked" in said[0] and "starts right after it" in said[0]
    assert "in progress" not in said[0]
    (_run, _trigger, how), = daemon.jobs[before:]
    assert how["kwargs"]["manual"] is True                               # queued behind it by the run's own start
    assert "Starting a run now" in daemon.render()                       # and as before once it has ended


def test_a_rehearsals_model_calls_are_its_own_cost_never_the_writers(monkeypatch):
    from src import llm
    from src.run_cost import current_run_id, current_stage
    seen = []

    def asked(twin, post, at):
        with llm.task("scene_plan"):
            seen.append((current_run_id(), current_stage()))
        return rehearsal.Result("")
    monkeypatch.setattr(rehearsal, "_asked", asked)
    rehearsal._run(None, {"run_id": "r1"}, None)
    assert seen == [("r1", "rehearsal")]
