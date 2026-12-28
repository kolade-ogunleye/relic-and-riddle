"""rc99: a YouTube Short gets its cover by itself (src/short_cover.py).

YouTube shows a Short's custom thumbnail on the channel's Shorts tab since 3 November 2026; on 27 December 2026 the
button put it on six of six Shorts within seconds. The request QF-83 had dropped is made again, by the recurring
worker."""
import io
import json
import random
import re
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import test_daemon_wiring as wiring
from PIL import Image

import main
from src import config, control, message_table, posting_view, publisher, short_cover as sc, short_upload
from src.db import PipelineDatabase

START = datetime(2026, 12, 28, 18, 0, tzinfo=UTC)
MINUTE = timedelta(minutes=1)
daemon_env = wiring.daemon_env
VIDEO = "Mgox2C31_6w"


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A coordinator, a clock, and YouTube's answers: w.answers holds what it says next ("" for yes)."""
    db = PipelineDatabase(db_path=tmp_path / "s.db")
    clock = SimpleNamespace(at=START)
    monkeypatch.setattr("src.db._now", lambda: clock.at.isoformat())
    coord = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    coord.db, coord.said = db, []
    coord._alert = lambda text, *a, **item: coord.said.append((text, item)) or True
    coord._binding_problem = lambda run_id, **kw: None
    w = SimpleNamespace(db=db, coord=coord, clock=clock, sent=[], answers=[], tmp=tmp_path)

    def send(self, video_id, image):
        w.sent.append((video_id, image.name))
        why = w.answers.pop(0) if w.answers else ""
        return {"set": not why, "error": why or None}
    monkeypatch.setattr(publisher.UploadPostPublisher, "set_youtube_thumbnail", send)
    db.set_setting(control.RUNS_DRY_KEY, "false")     # as a live service records it at its start
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)
    sc.begin(db, START)
    return w


def _run(w, run_id="run_a", cover=True):
    folder = w.tmp / run_id
    folder.mkdir()
    (folder / "thumbnail_cover.jpg").write_bytes(b"jpg") if cover else None
    topic = w.db.list_all_topics()[0]["id"]
    w.db.create_run(run_id, topic)
    w.db.update_run(run_id, "published", master_video_path=folder / "m.mp4",
                    thumbnail_cover_path=folder / "thumbnail_cover.jpg")
    return topic


def _out(w, run_id="run_a", video=VIDEO, status="published", **said):
    w.db.record_publication(w.db.get_run(run_id)["topic_id"], run_id, "youtube-shorts", status,
                            {"post_urls": {"youtube": f"https://youtube.com/shorts/{video}"}, **said})


def _pass(w, at):
    w.clock.at = at
    return sc.work(w.coord, at)


def _receipts(w, run_id="run_a"):
    return [(p["status"], json.loads(p["response_payload_json"])) for p in w.db.list_publications(run_id)
            if p["channel"] == sc.COVER_CHANNEL]


# ------------------------------------------------------------------ 1. when, and how often

def test_the_cover_follows_a_few_minutes_after_the_short_and_once(world):
    w = world
    _run(w)
    _out(w)
    assert _pass(w, START + 2 * MINUTE) == {} and w.sent == []
    assert _pass(w, START + 4 * MINUTE) == {VIDEO: True}
    assert w.sent == [(VIDEO, "thumbnail_cover.jpg")]
    [(status, said)] = _receipts(w)
    assert status == "published" and said["video_id"] == VIDEO and said["set"] is True
    for hours in (1, 5, 24, 200):
        assert _pass(w, START + timedelta(hours=hours)) == {}
    assert len(w.sent) == 1 and w.coord.said == []                             # nothing is said when it worked


def test_the_tries_are_few_and_spaced_and_the_last_says_so_with_the_button(world):
    w = world
    _run(w)
    _out(w)
    w.answers = ["HTTP 503: busy"] * 20
    tried = []
    for minutes in range(0, 60 * 24, 5):
        if _pass(w, START + minutes * MINUTE):
            tried.append(minutes)
        if len(tried) == 3:
            assert w.coord.said == []
            assert "not set; the bot sets it by itself" in _line(w)
    assert tried == [5, 25, 85, 265] and len(w.sent) == 4
    [(text, item)] = w.coord.said
    assert "has no cover" in text and "HTTP 503" in text and item["section"] == "info"
    assert "The Short itself is out" in text
    assert item["actions"][0]["callback_data"] == f"ytthumb:{w.db.run_key('run_a')}"
    assert _line(w).endswith("not set")
    kind = message_table.find("cover-missing:run_a")
    assert kind and kind.where == message_table.WAITS


def _line(w):
    slot = START.isoformat()
    if not w.db.list_scheduled_posts(("published",)):
        w.db.add_scheduled_post("run_a", "reel", slot, [], status="published")
    text = posting_view.posting_episode(w.db, "run_a")[0]
    return next((line for line in text.splitlines() if "YouTube thumbnail" in line), "")


def test_a_try_is_counted_before_it_is_sent_so_a_restart_never_starts_again(world, monkeypatch):
    w = world
    _run(w)
    _out(w)

    class Killed(BaseException):
        pass

    def die(*a):
        w.sent.append(a)
        raise Killed
    with monkeypatch.context() as m:
        m.setattr(publisher.UploadPostPublisher, "set_youtube_thumbnail", die)
        with pytest.raises(Killed):
            _pass(w, START + 5 * MINUTE)
    assert _pass(w, START + 6 * MINUTE) == {} and len(w.sent) == 1             # its pause holds after the restart
    assert _pass(w, START + 25 * MINUTE) == {VIDEO: True}


# ------------------------------------------------------------------ every way a Short becomes published

@pytest.mark.parametrize("how", [{}, {"confirmed_by": publisher.RECHECK_BY}, {"private_first": True},
                                 {"retry_of": "run_a:youtube-short"}])
def test_every_record_of_a_published_short_counts(world, how):
    w = world
    _run(w)
    w.db.record_publication("t", "run_a", "youtube-shorts", "unknown", {})     # before its outcome was known
    assert _pass(w, START + 5 * MINUTE) == {}
    w.clock.at = START + timedelta(hours=9)
    _out(w, **how)
    assert _pass(w, w.clock.at + 4 * MINUTE) == {VIDEO: True}


def _copy(w, run_id="run_a"):
    short_upload.ensure_schema(w.db)
    at = w.clock.at.isoformat()
    with w.db._conn() as conn:
        conn.execute("INSERT INTO short_uploads (run_id, request_id, state, video_id, created_at, updated_at) "
                     "VALUES (?, 'k', 'private', ?, ?, ?)", (run_id, VIDEO, at, at))


def test_a_private_copy_gets_its_cover_before_it_is_public(world):
    """No receipt while it is private: a published receipt of a run is read as "it is out" (its Reel could then not be
    cancelled any more)."""
    w = world
    _run(w)
    _copy(w)
    rows = short_upload.copies(w.db, "run_a")
    assert _pass(w, START + 2 * MINUTE) == {} and _pass(w, START + 5 * MINUTE) == {VIDEO: True}
    assert _receipts(w) == [] and w.db.list_publications("run_a") == []
    assert short_upload.copies(w.db, "run_a") == rows                          # the Short's own state is only read
    w.clock.at = START + timedelta(hours=6)
    _out(w)
    assert _pass(w, w.clock.at + MINUTE) == {VIDEO: True} and len(w.sent) == 1
    assert [s for s, _ in _receipts(w)] == ["published"]


def test_early_tries_say_nothing_and_leave_all_later_ones(world):
    w = world
    _run(w)
    _copy(w)
    w.answers = ["HTTP 404: not processed"] * 6
    for minutes in range(0, 120, 5):
        _pass(w, START + minutes * MINUTE)
    assert len(w.sent) == sc.EARLY and w.coord.said == [] and _receipts(w) == []
    w.clock.at = START + timedelta(hours=6)
    _out(w)
    for minutes in range(0, 60 * 10, 5):
        _pass(w, START + timedelta(hours=6) + minutes * MINUTE)
    assert len(w.sent) == sc.EARLY + 4
    assert len([s for s, _ in _receipts(w) if s == "failed"]) == 4 and len(w.coord.said) == 1


# ------------------------------------------------------------------ 2, 4, 5, 7. what it never does

def test_only_shorts_published_since_it_began(world):
    w = world
    _run(w)
    w.clock.at = START - timedelta(days=2)
    _out(w)
    assert _pass(w, START + timedelta(hours=1)) == {} and w.sent == []
    assert sc.begin(w.db, START + timedelta(days=9)) == START                  # a restart keeps the first start
    assert _line(w).endswith("not set")                                        # the button is there for it


def test_a_dry_run_sends_nothing(world):
    w = world
    w.coord.runs_dry = True
    _run(w)
    _out(w)
    assert _pass(w, START + timedelta(hours=1)) == {} and w.sent == []
    assert "dry run" in w.coord.set_youtube_thumbnail("run_a") and w.sent == []


def test_only_the_cover_you_approved_goes_up(world):
    w = world
    _run(w)
    _out(w)
    w.coord._binding_problem = lambda run_id, **kw: "its cover is not the one you approved" if kw else None
    assert _pass(w, START + 5 * MINUTE) == {VIDEO: False} and w.sent == []
    assert "not the one you approved" in _receipts(w)[0][1]["error"]


def test_a_cover_that_is_gone_is_said_and_nothing_raises(world):
    w = world
    _run(w, cover=False)
    _out(w)
    for minutes in range(0, 60 * 10, 5):
        _pass(w, START + minutes * MINUTE)
    assert w.sent == [] and len(w.coord.said) == 1 and "no longer kept" in w.coord.said[0][0]


def test_one_shorts_fault_never_stops_the_others(world, monkeypatch):
    w = world
    for n, name in enumerate(("run_a", "run_b")):
        _run(w, name)
        _out(w, name, video=f"video_{n}_ab")
    real = w.db.record_publication
    monkeypatch.setattr(w.db, "record_publication",
                        lambda t, run_id, *a: 1 / 0 if run_id == "run_a" else real(t, run_id, *a))
    assert _pass(w, START + 5 * MINUTE) == {"video_1_ab": True}


def test_the_button_still_sets_it_and_closes_the_notice(world, monkeypatch):
    w = world
    _run(w)
    _out(w)
    closed = []
    monkeypatch.setattr(main.notifications, "close_key", lambda db, key, *a: closed.append(key))
    said = w.coord.set_youtube_thumbnail("run_a")
    assert "Shorts tab" in said and "YouTube app" not in said and closed == ["cover-missing:run_a"]
    assert _pass(w, START + timedelta(hours=1)) == {} and len(w.sent) == 1      # and the worker leaves it


def test_the_worker_is_the_recurring_recheck_and_never_the_upload():
    from pathlib import Path
    source = Path(main.__file__).read_text(encoding="utf-8")
    job = source[source.index("        def recheck_shorts():\n            # A YouTube Short"):]
    assert "short_cover.work(coordinator)" in job[:job.index("scheduler.add_job(recheck_shorts")]
    assert source.count("short_cover.work(") == 1
    text = Path(publisher.__file__).read_text(encoding="utf-8").replace("src/short_cover.py", "")
    assert re.findall(r".*short_cover.*", text) == ["        from .short_cover import link_problem"]


# ------------------------------------------------------------------ 3. a cover over 2 MB

def _noise(size=(1080, 1920)):
    random.seed(7)
    small = Image.frombytes("RGB", (540, 960), random.randbytes(540 * 960 * 3))
    return small.resize(size, Image.Resampling.BICUBIC)


@pytest.mark.parametrize("detail", [0.35, 1.0])     # 1.0: at quality 100 more than Pillow's own buffer holds
def test_a_cover_over_two_megabytes_goes_up_as_a_smaller_copy(tmp_path, monkeypatch, detail):
    big = tmp_path / "thumbnail_cover.jpg"
    Image.blend(Image.new("RGB", (1080, 1920), (120, 110, 100)), _noise(), detail).save(
        big, "JPEG", quality=100, subsampling=0)
    before, sent = big.read_bytes(), []
    assert len(before) > publisher.THUMBNAIL_LIMIT

    def post(url, headers, data, files, timeout):
        sent.append(files["thumbnail"][1].read())
        return SimpleNamespace(status_code=200, text="", json=lambda: {"success": True})
    monkeypatch.setattr(publisher.requests, "post", post)
    up = publisher.UploadPostPublisher(api_key="k", user="u", base_url="https://upload.invalid/api")
    assert up.set_youtube_thumbnail(VIDEO, big)["set"] is True
    [data] = sent
    assert len(data) <= publisher.THUMBNAIL_LIMIT and big.read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["thumbnail_cover.jpg"]
    with Image.open(io.BytesIO(data)) as got:
        assert got.size == (1080, 1920) and got.format == "JPEG"
        tables = got.quantization
    # the highest quality that fits: the next one up is over the limit
    for quality in range(50, 101):       # a JPEG's tables are its quality's, whatever the picture
        out = io.BytesIO()
        Image.new("RGB", (8, 8)).save(out, "JPEG", quality=quality, subsampling=0)
        with Image.open(out) as made:
            if made.quantization == tables:
                break
    else:
        raise AssertionError("no quality from 50 has these tables")
    out = io.BytesIO()
    with Image.open(big) as source:
        try:
            source.convert("RGB").save(out, "JPEG", quality=quality + 1, subsampling=0, optimize=True)
        except OSError:       # over Pillow's own buffer, twice the limit
            return
    assert out.tell() > publisher.THUMBNAIL_LIMIT


def test_a_small_cover_goes_up_as_it_is(tmp_path, monkeypatch):
    cover, sent = tmp_path / "c.jpg", []
    cover.write_bytes(b"\xff\xd8" + b"0" * 1000)
    monkeypatch.setattr(publisher.requests, "post", lambda url, files, **k: sent.append(
        files["thumbnail"][1].read()) or SimpleNamespace(status_code=200, text="", json=lambda: {"success": True}))
    up = publisher.UploadPostPublisher(api_key="k", user="u", base_url="https://upload.invalid/api")
    assert up.set_youtube_thumbnail(VIDEO, cover)["set"] and sent == [cover.read_bytes()]


# ------------------------------------------------------------------ 8. what is said of the Shorts tab

def test_nothing_says_any_more_that_the_shorts_tab_shows_a_frame():
    from pathlib import Path
    root = Path(main.__file__).parent
    files = [root / "main.py", root / ".env.example", root / "README.md", *(root / "src").glob("*.py"),
             *(root / "docs").glob("*.md")]
    for path in files:
        text = " ".join(path.read_text(encoding="utf-8").replace("#", " ").split())
        for old in ("shows a frame of the video", "Shorts take a frame", "takes a frame", "only in the YouTube app",
                    "only the YouTube app can change", "Standard thumbnail set"):
            assert old not in text, (path.name, old)
    assert control and config


def test_its_receipts_are_upkeep_and_no_new_post():
    from src.topic_policy import UPKEEP_CHANNELS
    assert sc.COVER_CHANNEL in UPKEEP_CHANNELS          # a cover set later on an old Short spaces no other topic


# ------------------------------------------------------------------ the review of 28 December

class _Wire:
    """Upload-Post's answers to the REAL client: (status, body) or an error to raise; the last one stays."""

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def __call__(self, url, headers, data, files, timeout):
        self.calls.append(dict(data)["video_id"])
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        status, body = answer
        return SimpleNamespace(status_code=status, text="", json=lambda: body)


SET = (200, {"success": True, "video_id": VIDEO})
LATER = (202, {"success": True, "pending": True, "message": "the cover will be set automatically then"})
_client = publisher.UploadPostPublisher.set_youtube_thumbnail


@pytest.fixture
def wire(world, monkeypatch):
    def put(*answers):
        net = _Wire(*answers)
        monkeypatch.setattr(publisher.UploadPostPublisher, "set_youtube_thumbnail", _client)
        monkeypatch.setattr(publisher.requests, "post", net)
        return net
    return put


def _day(w, start=START, hours=10):
    for minutes in range(0, 60 * hours, 15):
        _pass(w, start + minutes * MINUTE)


def test_a_cover_youtube_has_not_taken_yet_is_not_set(world, wire):
    """202, "pending": Upload-Post queued it. It had been recorded as set, whatever became of it."""
    w, net = world, wire(LATER, SET)
    _run(w)
    _out(w)
    assert _pass(w, START + 5 * MINUTE) == {VIDEO: False}
    assert [s for s, _ in _receipts(w)] == ["pending"] and not sc.is_set(w.db, "run_a", VIDEO)
    assert "still processing" in _line(w) and "by itself" in _line(w)
    assert _pass(w, START + 10 * MINUTE) == {} and _pass(w, START + 25 * MINUTE) == {VIDEO: True}
    assert [s for s, _ in sorted(_receipts(w))] == ["pending", "published"] and len(net.calls) == 2
    _day(w)
    assert len(net.calls) == 2 and w.coord.said == []


def test_a_body_that_says_pending_counts_whatever_its_status(world, wire):
    wire((200, {"success": True, "pending": True}))
    assert publisher.UploadPostPublisher(api_key="k", user="u").set_youtube_thumbnail(
        VIDEO, _file(world.tmp)) == {"set": False, "pending": True, "error": None, "status": 200}


def _file(folder):
    path = folder / "c.jpg"
    path.write_bytes(b"jpg")
    return path


def test_pending_to_the_end_is_said_as_that(world, wire):
    w, net = world, wire(LATER)
    _run(w)
    _out(w)
    _day(w)
    assert len(net.calls) == 4 and {s for s, _ in _receipts(w)} == {"pending"}
    [(text, _)] = w.coord.said
    assert "still processing" in text


@pytest.mark.parametrize("answer, words", [
    ((403, {"error": "the channel is not verified"}), "HTTP 403"), ((404, {"error": "no such video"}), "HTTP 404"),
    (publisher.requests.Timeout("no answer"), "could not reach")])
def test_what_the_real_client_is_refused_is_tried_again_and_then_said(world, wire, answer, words):
    w, net = world, wire(answer)
    _run(w)
    _out(w)
    _day(w)
    assert len(net.calls) == 4 and {s for s, _ in _receipts(w)} == {"failed"}
    [(text, _)] = w.coord.said
    assert words in text and ("The Short itself is out" in text) == ("404" not in words)       # perhaps deleted


@pytest.mark.parametrize("then", [SET, (429, {"error": "quota"})])
def test_after_the_daily_quota_the_last_try_comes_after_midnight_pacific(world, wire, then):
    w, net = world, wire((429, {"error": "YouTube API quota exhausted for today."}), then)
    _run(w)
    _out(w)                                                                    # 18:00 UTC: 10:00 Pacific time
    midnight = datetime(2026, 12, 29, 8, 0, tzinfo=UTC)
    _day(w, hours=13)
    assert len(net.calls) == 1 and w.coord.said == []
    _day(w, midnight, hours=30)
    assert len(net.calls) == 2 and len(w.coord.said) == (then is not SET)
    assert sc.is_set(w.db, "run_a", VIDEO) == (then is SET)


def test_a_private_copys_pending_cover_is_not_set_either(world, wire):
    w, net = world, wire(LATER, SET)
    _run(w)
    _copy(w)
    assert _pass(w, START + 5 * MINUTE) == {VIDEO: False} and _pass(w, START + 10 * MINUTE) == {VIDEO: True}
    _day(w)
    assert len(net.calls) == 2 and _receipts(w) == []


def test_the_button_says_that_youtube_is_still_at_it(world, wire):
    w = world
    wire(LATER)
    _run(w)
    _out(w)
    assert "Not set yet" in w.coord.set_youtube_thumbnail("run_a") and [s for s, _ in _receipts(w)] == ["pending"]


def test_a_link_you_gave_waits_for_your_button(world):
    """Only you know that it is this episode's Short; a cover on a wrong video cannot be taken back."""
    w = world
    _run(w)
    _out(w, confirmed_by=publisher.OPERATOR_BY)
    _day(w)
    assert w.sent == [] and w.coord.said == [] and "you gave its link" in _line(w)
    assert "Shorts tab" in w.coord.set_youtube_thumbnail("run_a") and len(w.sent) == 1


@pytest.mark.parametrize("where", ["a receipt", "a private copy"])
def test_another_episodes_short_is_never_touched(world, where):
    w = world
    _run(w, "run_b")
    _out(w, "run_b") if where == "a receipt" else _copy(w, "run_b")
    _run(w)
    link = f"https://youtube.com/shorts/{VIDEO}"
    service = publisher.MetaPublisher(db=w.db, publishers=[])
    w.db.record_publication("t", "run_a", "youtube-shorts", "unknown", {"request_id": "r"})
    out = service.settle_short("run_a", link)
    assert out["status"] == "refused" and "is the YouTube Short of" in out["error"]
    assert service.settle_short("run_a", "https://youtube.com/shorts/other_one1")["status"] == "published"
    _out(w)          # such a record of an earlier release
    assert "Thumbnail not set" in w.coord.set_youtube_thumbnail("run_a")
    _pass(w, START + timedelta(hours=1))
    assert all(json.loads(p["response_payload_json"]).get("video_id") != VIDEO for p in w.db.list_publications("run_a")
               if p["channel"] == sc.COVER_CHANNEL)


def test_a_recovery_copy_sends_nothing_and_uses_up_no_try(world, monkeypatch):
    w = world
    _run(w)
    _out(w)
    with monkeypatch.context() as m:
        m.setattr(publisher, "_assert_recovery_unlocked", _locked)
        _day(w)
        assert w.sent == [] and _receipts(w) == [] and sc._state(w.db, VIDEO) == {}
    assert _pass(w, START + timedelta(hours=11)) == {VIDEO: True}


def _locked():
    raise publisher.PublishFailed("Publishing is disabled in this isolated recovery copy")


@pytest.mark.parametrize("channel, cancels", [("youtube:thumbnail", True), ("facebook:cover", True),
                                              ("instagram", False)])
def test_work_on_an_early_short_never_keeps_its_reel_from_being_cancelled(world, channel, cancels):
    w = world
    topic = _run(w)
    w.db.update_run("run_a", "scheduled")
    w.db.add_scheduled_post("run_a", "reel", START.isoformat(), [])
    _out(w, early=True)
    w.db.record_publication(topic, "run_a", channel, "published", {"video_id": VIDEO})
    assert w.db.cancel_reel_bookings("run_a") == (1 if cancels else None)


def test_the_newest_short_is_the_one_and_an_unnamed_receipt_counts_for_one_short_only(world):
    w = world
    topic = _run(w)
    _out(w, video="first_one1")
    w.db.record_publication(topic, "run_a", sc.COVER_CHANNEL, "published", {"set": True})      # before they named it
    assert sc.is_set(w.db, "run_a", "first_one1")
    _out(w)
    assert sc.video_of(w.db, "run_a") == VIDEO and not sc.is_set(w.db, "run_a", VIDEO)
    assert _pass(w, START + 5 * MINUTE) == {VIDEO: True}


def test_a_bot_that_stops_during_the_last_try_still_says_so_once(world, monkeypatch):
    w = world
    _run(w)
    _out(w)
    w.answers = ["HTTP 503: busy"] * 3
    for minutes in (5, 25, 85):
        _pass(w, START + minutes * MINUTE)

    def die(*a):
        raise KeyboardInterrupt
    with monkeypatch.context() as m:
        m.setattr(publisher.UploadPostPublisher, "set_youtube_thumbnail", die)
        with pytest.raises(KeyboardInterrupt):
            _pass(w, START + 265 * MINUTE)
    assert w.coord.said == []
    _day(w, START + 270 * MINUTE)
    [(text, _)] = w.coord.said
    assert "stopped during the last try" in text and len(w.sent) == 3


def test_a_start_that_cannot_be_kept_never_stops_the_bot(daemon_env, monkeypatch):
    monkeypatch.setattr(sc, "begin", lambda *a, **k: 1 / 0)
    assert main.main(["daemon", "--time", "07:00"]) == 0
    jobs = [getattr(f, "__name__", "") for f, _t, _k in wiring.FakeScheduler.instances[-1].jobs]
    assert "recheck_shorts" in jobs
