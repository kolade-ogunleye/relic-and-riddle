"""rc90 (SHORTS_PRIVATE_FIRST, src/short_upload.py): the YouTube Short is uploaded early as a private video, soon after
YouTube's daily upload limit for Upload-Post resets, and that same video is made public once its Reel has posted.

Production 22 and 24 Dec 2026: a Short uploaded at its Reel's slot was refused, the shared limit being used up by then.
What is proven here: nothing public can go up twice, whatever ends in the middle; a private copy never goes public
without a posted Reel; nothing runs while posting is paused or a release is being installed; and with the switch off
every request and screen is the earlier release's.

YouTube and Upload-Post are one fake (Service): it keeps the channel's videos and answers in the documented shapes of
docs.upload-post.com (api/upload-status, api/edit-post, api/youtube-videos, api/comments). No network."""
import json
import sqlite3
import threading
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import requests

import main
from scripts import release_gate
from src import config, notifications, posting_view, publisher, short_upload, telegram_bot
from src.publisher import MetaPublisher, UploadPostPublisher

RUN = "run_fixture_private_1"
NIGHT = datetime(2026, 12, 26, 8, 20, tzinfo=UTC)    # 5 minutes into the winter window (08:15 to 12:00)
SLOT = datetime(2026, 12, 26, 17, 0, tzinfo=UTC)     # the Reel's slot that day
COMMENT = "Fixture: What would you ask?"             # the Short's own first comment (platform_copy)
LIMIT = {"platform": "youtube", "success": False, "error_code": "youtube_project_daily_upload_limit",
         "error_message": "YouTube's daily upload limit of Upload-Post's project is used up. It resets at midnight "
                          "Pacific Time (2026-12-27 08:00 UTC)."}


CLOCK = datetime(2026, 12, 25, 20, 0, tzinfo=UTC)    # the tests' own "now", outside the upload window


class _OneClass(type(datetime)):
    def __instancecheck__(cls, value):
        return isinstance(value, datetime)


class _Clock(datetime, metaclass=_OneClass):
    """datetime whose now() is CLOCK: what a Short waits for depends on the hour, a test's result never on the hour
    it is run at."""
    @classmethod
    def now(cls, tz=None):
        return CLOCK.astimezone(tz) if tz else CLOCK.replace(tzinfo=None)


def _now():
    return CLOCK


OURS = "UCfixtureOurChannel00000"


class Service:
    """Upload-Post and the channel behind it. `videos`: {id: privacy}, every upload that YouTube took."""

    def __init__(self, monkeypatch):
        self.videos, self.keys, self.uploads, self.edits, self.comments, self.calls = {}, {}, [], [], [], []
        self.upload = None      # a callable(fields) giving (code, body) or raising, instead of taking the video
        self.edit = None        # (code, body) or an exception, instead of making the change
        self.status = {}        # request id -> the status answer, instead of what became of it
        self.read = None        # what a video read gives instead: (code, body)
        self.comment = (200, {"success": True, "id": "c1"})
        self.owner = {}         # video id -> another channel's id
        self.history = {}       # request id -> its items in the upload history
        self.echo_ai = True     # what YouTube's record says of the AI label
        monkeypatch.setattr(publisher.requests, "post", self._post)
        monkeypatch.setattr(publisher.requests, "get", self._get)
        monkeypatch.setattr(requests, "request", self._request)

    @staticmethod
    def _answer(code, body):
        return SimpleNamespace(status_code=code, json=lambda: body, text=json.dumps(body))

    def take(self, fields):
        """YouTube takes the video at the privacy asked for."""
        video = f"vid{len(self.videos) + 1:08d}"
        self.videos[video] = dict(fields)["privacyStatus"]
        self.keys[dict(fields)["request_id"]] = video
        return video

    def _post(self, url, headers=None, data=None, files=None, timeout=None, **kw):
        assert url.endswith("/api/upload"), url
        self.calls.append("upload")
        self.uploads.append(list(data))
        if self.upload:
            return self._answer(*self.upload(data))
        self.take(data)
        return self._answer(200, {"success": True, "request_id": dict(data)["request_id"]})

    def _get(self, url, headers=None, params=None, timeout=None):
        rid = (params or {}).get("request_id")
        self.calls.append(url.rsplit("/", 1)[-1])
        if url.endswith("/history"):
            return self._answer(200, {"history": self.history.get(rid, []), "in_progress": []})
        if rid in self.status:
            return self._answer(200, self.status[rid])
        if rid in self.keys:
            return self._answer(200, {"status": "completed", "results": [{
                "platform": "youtube", "success": True, "platform_post_id": self.keys[rid],
                "post_url": f"https://www.youtube.com/watch?v={self.keys[rid]}"}]})
        return self._answer(404, {"status": "not_found"})

    def _request(self, method, url, headers=None, timeout=None, json=None, params=None):
        self.calls.append(url.split("/uploadposts/")[1])
        if url.endswith("/posts/edit"):
            self.edits.append(json)
            if isinstance(self.edit, Exception):
                raise self.edit
            if self.edit:
                return self._answer(*self.edit)
            if json["post_id"] not in self.videos:
                return self._answer(404, {"success": False, "error": "no post found"})
            self.videos[json["post_id"]] = json["privacyStatus"]
            status = {"privacyStatus": json["privacyStatus"]}
            if self.echo_ai is not None:
                status["containsSyntheticMedia"] = self.echo_ai
            return self._answer(200, {"success": True, "platform": "youtube", "status": status})
        if url.endswith("/youtube/channel"):
            return self._answer(200, {"success": True, "channel": {"id": OURS}})
        if url.endswith("/youtube/videos"):
            if self.read:
                return self._answer(*self.read)
            ids = params["ids"].split(",")
            assert params["parts"] == "status,snippet"
            return self._answer(200, {"success": True, "not_found": [v for v in ids if v not in self.videos], "items": [
                {"id": v, "status": {"privacyStatus": self.videos[v]},
                 "snippet": {"channelId": self.owner.get(v, OURS)}} for v in ids if v in self.videos]})
        assert url.endswith("/comments/create"), url
        self.comments.append(json)
        if isinstance(self.comment, Exception):
            raise self.comment
        return self._answer(*self.comment)

    def public(self):
        return [v for v, privacy in self.videos.items() if privacy == "public"]


@pytest.fixture
def service(monkeypatch):
    monkeypatch.setattr(config, "YOUTUBE_SHORTS", True)
    monkeypatch.setattr(config, "SHORTS_PRIVATE_FIRST", True)
    monkeypatch.setattr(config, "YOUTUBE_SHORTS_PRIVACY", "public")
    monkeypatch.setattr(config, "BOT_RUNS_DRY", False)
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)
    monkeypatch.setattr(config, "TIMEZONE", "America/Edmonton")
    monkeypatch.setattr(config, "POST_TIMEZONE", "America/New_York")
    monkeypatch.setattr(config, "REEL_POST_TIMES", ["12:00", "19:00"])
    monkeypatch.setattr(posting_view, "_short_hold", lambda db, run_id: None)
    monkeypatch.setattr(publisher, "attempted_platforms", lambda *a, **k: ["instagram", "facebook", "youtube-short"])
    monkeypatch.delenv(main.RELEASE_RECEIPT_ENV, raising=False)
    short_upload._CHANNEL.clear()
    monkeypatch.setattr(short_upload, "datetime", _Clock)
    monkeypatch.setattr(main, "datetime", _Clock)
    return Service(monkeypatch)


def _coordinator(db, tmp_path):
    coord = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    coord.db, coord.only_promoted, coord.runs_dry = db, False, False
    coord.publisher = MetaPublisher(db=db, publishers=[UploadPostPublisher(
        api_key="k" * 20, user="profile", base_url="https://api.upload-post.com/api", poll_interval=0)])
    coord.publisher.voice_gate = lambda run_id, what="Reel": {"blocked": False, "error": "", "why": "", "provider": "x"}
    coord.notes = []
    coord._alert = lambda text, **item: coord.notes.append((text, item))
    coord._binding_problem = lambda *a, **k: None
    coord.checks = []
    coord._require_release = lambda run, **kw: coord.checks.append(kw)
    coord.meta = {"title": "Fixture", "caption": "Checked fixture", "hashtags": ["#one"], "is_ai_generated": True,
                  "first_comment": "What would you ask?"}
    coord.publisher.build_envelope = lambda run_id, video, *a, **k: {
        "topic_id": db.get_run(run_id)["topic_id"], "run_id": run_id, "platforms": ["instagram", "facebook"],
        "media": {"video_path": str(video)}, "metadata": dict(coord.meta)}
    return coord


def _booked(db, tmp_path, run_id=RUN, due=SLOT, status="scheduled", *, topic=None):
    topic = topic or db.list_all_topics()[0]["id"]
    video = tmp_path / f"{run_id}.mp4"
    video.write_bytes(b"offline fixture " + run_id.encode())
    video.with_suffix(".srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nHello\n", encoding="utf-8")
    db.create_run(run_id, topic)
    db.update_run(run_id, status, master_video_path=video, thumbnail_cover_path=video, thumbnail_grid_path=video,
                  script_payload={"title": "Fixture", "caption": "Checked fixture", "topic_id": topic})
    return db.add_scheduled_post(run_id, "reel", due.isoformat(), [])


@pytest.fixture
def coord(db, service, tmp_path):
    _booked(db, tmp_path)
    return _coordinator(db, tmp_path)


def _posted(coord, run_id=RUN):
    """The Reel posted at its slot (claimed, uploaded), and the slot's own part of the Short."""
    if coord.db.get_run(run_id)["status"] != "published":
        assert coord.db.claim_publication(run_id, **coord._claim_with(run_id, True))
    coord.db.update_run(run_id, "published")
    run = coord.db.get_run(run_id)
    return coord._private_first(run_id, coord.publisher.build_envelope(run_id, run["master_video_path"]), False)


def _copy(coord, run_id=RUN):
    return short_upload.copies(coord.db, run_id)[-1]


def _states(coord, run_id=RUN):
    return [c["state"] for c in short_upload.copies(coord.db, run_id)]


def _published(db, run_id=RUN):
    return [json.loads(p["response_payload_json"]) for p in db.list_publications(run_id)
            if p["channel"] == "youtube-shorts" and p["status"] == "published"]


def _needs(coord):
    return [(text, item) for text, item in coord.notes if item.get("section") == "needs"]


# ------------------------------------------------------------------------------------------------ the whole way
def test_a_short_is_uploaded_private_in_the_window_and_made_public_at_its_reels_slot(coord, service):
    coord.upload_private_shorts(NIGHT)
    assert list(service.videos.values()) == ["private"] and _states(coord) == ["private"]
    fields = dict(service.uploads[0])
    assert fields["privacyStatus"] == "private" and "youtube_first_comment" not in fields   # none on a private video
    assert fields["containsSyntheticMedia"] == "true" and fields["selfDeclaredMadeForKids"] == "false"
    assert "youtube_publish_at" not in fields                          # nothing publishes it but the release
    assert fields["request_id"] == f"{RUN}:youtube-short:early:1"      # never a key of the public upload
    assert coord.checks == [{"recheck": False}]                        # the slot's checks, its re-check tries kept
    coord.checks.clear()
    assert not coord.db.list_publications(RUN)                         # no record of a Short yet

    out = _posted(coord)
    video = next(iter(service.videos))
    assert out == {"status": "published", "post_urls": {"youtube": f"https://www.youtube.com/shorts/{video}"}}
    assert service.public() == [video] and len(service.uploads) == 1
    assert coord.checks == []                                          # the slot has just checked it
    assert service.edits == [{"platform": "youtube", "user": "profile", "post_id": video, "privacyStatus": "public",
                              "containsSyntheticMedia": True}]
    assert _published(coord.db)[0]["request_id"] == f"{RUN}:youtube-short:early:1"   # what its metrics are read by
    assert _needs(coord) == []

    for _ in range(3):   # later passes change nothing, and its first comment goes once
        coord.upload_private_shorts(SLOT + timedelta(days=1))
        coord.release_private_shorts(SLOT + timedelta(minutes=1))
    assert len(service.uploads) == 1 and len(service.edits) == 1 and len(_published(coord.db)) == 1
    assert [c["message"] for c in service.comments] == [COMMENT]


def test_without_a_call_from_us_a_private_copy_stays_private(coord, service):
    coord.upload_private_shorts(NIGHT)
    for status in ("scheduled", "failed", "publish_unknown", "simulated", "approved", "rejected", "regenerate"):
        coord.db.update_run(RUN, status)                               # the Reel is held, failed, unknown, cancelled
        coord.release_private_shorts(SLOT + timedelta(hours=5))
        assert coord._private_shorts().release(RUN)["state"] == "none"
    assert service.public() == [] and service.edits == []


# --------------------------------------------------------------------------------------------------- the window
@pytest.mark.parametrize("day, reset", [
    ("2026-12-26", 8), ("2027-03-13", 8), ("2027-03-14", 8), ("2027-03-15", 7), ("2027-07-01", 7),
    ("2027-11-07", 7), ("2027-11-08", 8)])
def test_the_window_follows_midnight_pacific_across_summer_time(day, reset):
    start = datetime.fromisoformat(f"{day}T{reset:02d}:00:00+00:00")
    assert short_upload.last_reset(start) == start
    assert short_upload.last_reset(start - timedelta(seconds=1)) < start
    assert short_upload.next_window(start) == start + timedelta(minutes=15)
    assert [short_upload.in_window(start + timedelta(minutes=m)) for m in (14, 15, 239, 240)] == [
        False, True, True, False]


def test_only_reels_of_the_next_two_days_are_uploaded_soonest_first(coord, db, service, tmp_path):
    _booked(db, tmp_path, "run_fixture_later", SLOT + timedelta(days=1))
    _booked(db, tmp_path, "run_fixture_far", SLOT + timedelta(days=3))
    assert coord._private_shorts().due(NIGHT) == [RUN, "run_fixture_later"]
    assert coord._private_shorts().due(NIGHT + timedelta(hours=5)) == [RUN]   # outside it: only today's, untried


@pytest.mark.parametrize("answer, tries_today", [("taken", 1), ("limit", 1)])
def test_an_episode_approved_after_the_window_tries_once_at_once_then_in_the_next_window(
        coord, service, answer, tries_today):
    noon = NIGHT + timedelta(hours=6)   # 14:20 UTC: past the window, before its slot
    if answer == "limit":
        service.upload = lambda fields: (429, {"success": False, **LIMIT})
    for minute in range(3):
        coord.upload_private_shorts(noon + timedelta(minutes=minute))
    assert len(service.uploads) == tries_today
    out = _posted(coord)
    if answer == "taken":
        assert out["status"] == "published"
        return
    assert out["status"] == "later" and "daily limit" in out["error"] and _published(coord.db) == []
    service.upload = None
    night = NIGHT + timedelta(days=1)
    short_upload.owe(coord.db, RUN, SLOT)
    coord.upload_private_shorts(night)
    coord.release_private_shorts(night + timedelta(minutes=5))
    assert _states(coord) == ["refused", "private"] and service.public() == []    # not public in the night
    coord.release_private_shorts(SLOT + timedelta(days=1))                        # at the next Reel posting time
    assert len(service.public()) == 1 and _needs(coord) == []


# ------------------------------------------------------------------------------------------- never public twice
def _upload_ends(service, how):
    """An upload whose answer never comes, with or without YouTube having taken the video."""
    def ends(fields):
        if "taken" in how:
            service.take(fields)
            service.keys.clear()                                       # Upload-Post does not say so
        if "timeout" in how:
            raise requests.ReadTimeout("read timed out")
        if "reset" in how:
            raise requests.ConnectionError("connection reset by peer")
        if "500" in how:
            return 502, {"raw": "<html>bad gateway</html>"}
        return 200, {"success": True, "results": [{"platform": "youtube", "success": True}]}   # no link, no id
    return ends


@pytest.mark.parametrize("how", ["timeout", "timeout taken", "reset", "reset taken", "500 taken", "no id taken"])
def test_an_upload_with_no_answer_can_only_leave_a_private_spare(coord, service, how):
    service.upload = _upload_ends(service, how)
    coord.upload_private_shorts(NIGHT)
    assert _states(coord) == ["unconfirmed"]
    coord.release_private_shorts(NIGHT + timedelta(minutes=11))        # it is asked about; nothing is sent
    coord.upload_private_shorts(NIGHT + timedelta(minutes=12))
    assert len(service.uploads) == 1
    out = _posted(coord)
    assert out["status"] == "later" and service.public() == []
    service.upload = None
    night = NIGHT + timedelta(days=1)
    coord.upload_private_shorts(night)                                 # the next window: one more private copy
    coord.release_private_shorts(SLOT + timedelta(days=1))
    assert _states(coord) == ["set_aside", "public"]
    assert len(service.public()) == 1 and len(_published(coord.db)) == 1
    assert any("never confirmed: 1" in line for line in short_upload.spare_lines(coord.db, RUN))


def test_an_unconfirmed_upload_is_used_once_upload_post_names_it(coord, service):
    service.upload = lambda fields: (service.take(fields), (504, {"raw": "gateway timeout"}))[1]
    coord.upload_private_shorts(NIGHT)
    assert _states(coord) == ["unconfirmed"]
    coord.release_private_shorts(NIGHT + timedelta(minutes=11))
    assert _states(coord) == ["private"]
    assert _posted(coord)["status"] == "published" and len(service.uploads) == 1


def test_a_program_that_stops_while_uploading_leaves_an_unconfirmed_upload(coord, service, monkeypatch):
    coord.upload_private_shorts(NIGHT)
    with coord.db._conn() as conn:   # as it stood when the program (another than this one) stopped
        conn.execute("UPDATE short_uploads SET state = 'sending', video_id = NULL, "
                     "detail_json = json_set(detail_json, '$.pid', 1)")
    monkeypatch.setattr(short_upload, "_sender_alive", lambda said: True)
    coord.release_private_shorts(NIGHT + timedelta(minutes=5))
    assert _states(coord) == ["sending"]                               # its program is alive: left alone
    monkeypatch.setattr(short_upload, "_sender_alive", lambda said: False)
    coord.release_private_shorts(NIGHT + timedelta(minutes=6))
    assert _states(coord) == ["unconfirmed"]
    coord.release_private_shorts(NIGHT + timedelta(minutes=20))
    assert _states(coord) == ["private"] and len(service.uploads) == 1


def test_a_connection_that_never_opened_is_tried_again_in_the_same_window(coord, service):
    def refused(fields):
        raise requests.ConnectionError("Failed to establish a new connection")
    service.upload = refused
    coord.upload_private_shorts(NIGHT)
    service.upload = None
    coord.upload_private_shorts(NIGHT + timedelta(minutes=5))
    assert _states(coord) == ["refused"]
    coord.upload_private_shorts(NIGHT + timedelta(minutes=11))
    assert _states(coord) == ["refused", "private"]


@pytest.mark.parametrize("crash", ["before the answer is read back", "before the copy is marked public"])
def test_a_program_that_stops_while_releasing_goes_on_with_the_same_video(coord, service, monkeypatch, crash):
    coord.upload_private_shorts(NIGHT)
    target = (short_upload.YouTubeVideos, "make_public") if "read" in crash else (
        coord.publisher, "_short_published")
    real = getattr(*target)

    def stops(*a, **k):
        real(*a, **k)
        raise RuntimeError("the program stopped here")
    monkeypatch.setattr(*target, stops)
    assert _posted(coord)["status"] == "later" and _states(coord) == ["releasing"]
    monkeypatch.setattr(*target, real)
    coord.upload_private_shorts(NIGHT + timedelta(days=1))             # nothing else is uploaded meanwhile
    coord.release_private_shorts(SLOT + timedelta(minutes=1))
    assert _states(coord) == ["public"] and len(service.uploads) == 1
    assert {e["post_id"] for e in service.edits} == {next(iter(service.videos))}
    assert len(_published(coord.db)) == 1


def test_two_releases_at_once_choose_one_copy(coord, service):
    coord.upload_private_shorts(NIGHT)
    row = _copy(coord)
    second = short_upload._insert(coord.db, RUN, "start", f"{RUN}:youtube-short:early:2", dict(row["detail"]),
                                  content=row["content"])
    with coord.db._conn() as conn:
        conn.execute("UPDATE short_uploads SET video_id = 'vidSECOND01', state = 'private' WHERE id = ?", (second,))
    service.videos["vidSECOND01"] = "private"
    coord.db.update_run(RUN, "published")
    short_upload.owe(coord.db, RUN)
    threads = [threading.Thread(target=coord._private_shorts().release, args=(RUN,)) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(service.public()) == 1 and len(_published(coord.db)) == 1
    with pytest.raises(sqlite3.IntegrityError), coord.db._conn() as conn:   # the database itself refuses a second
        conn.execute("UPDATE short_uploads SET state = 'releasing' WHERE run_id = ?", (RUN,))


@pytest.mark.parametrize("status", ["unknown", "failed", "published", "undone"])
def test_a_run_with_a_public_flow_record_is_never_touched(coord, service, status):
    """The operator ruling of 2026-12-19 holds for it as before."""
    coord.upload_private_shorts(NIGHT)
    coord.db.record_publication(coord.db.get_run(RUN)["topic_id"], RUN, "youtube-shorts", status,
                                {"request_id": f"{RUN}:youtube-short"})
    coord.db.update_run(RUN, "published")
    short_upload.owe(coord.db, RUN)
    assert coord._private_first(RUN, {}, False)["status"] == (         # and its slot uploads nothing beside it
        "published" if status == "published" else "unknown")
    coord.release_private_shorts(SLOT + timedelta(minutes=5))
    coord.upload_private_shorts(NIGHT + timedelta(days=1))
    assert service.public() == [] and len(service.uploads) == 1


# ------------------------------------------------------------------------------------------- refusals, postponed
def test_a_postponed_upload_is_waited_for_and_never_sent_again(coord, service):
    key = f"{RUN}:youtube-short:early:1"
    retry_at = "2026-12-27T08:23:00+00:00"
    service.status[key] = {"status": "completed", "results": [{**LIMIT, "retry_at": retry_at}]}
    service.upload = lambda fields: (200, {"success": True, "request_id": key})
    coord.upload_private_shorts(NIGHT)
    assert _states(coord) == ["deferred"]
    assert "Upload-Post sends it by itself after 02:23 ABT on 27 Dec" in short_upload.state(
        coord.db, RUN, {"status": "pending", "due_at": SLOT.isoformat()}, NIGHT)[1]
    coord.upload_private_shorts(NIGHT + timedelta(days=1))
    assert len(service.uploads) == 1
    service.status.clear()
    service.take(service.uploads[0])                                   # Upload-Post sent it, still private
    coord.release_private_shorts(datetime(2026, 12, 27, 8, 34, tzinfo=UTC))
    assert _states(coord) == ["private"] and service.public() == []
    assert _posted(coord)["status"] == "published" and len(service.uploads) == 1


def test_a_postponed_upload_that_never_comes_is_given_up(coord, service):
    """Asked about past its time, its time is not moved on: 2 hours later it is unconfirmed, and a new one follows."""
    postponed = {**LIMIT, "retry_at": "2026-12-27T08:05:00Z"}
    service.upload = lambda fields: (200, {"success": True, "results": [postponed]})
    coord.upload_private_shorts(NIGHT)
    _posted(coord)
    service.upload = None
    _passes(coord, 0, 1, start=NIGHT + timedelta(days=1))
    assert _states(coord) == ["deferred"] and len(service.uploads) == 1
    _passes(coord, 2, 2.1, 2.2, start=NIGHT + timedelta(days=1))
    assert _states(coord) == ["set_aside", "private"] and len(service.uploads) == 2


def test_three_days_at_the_daily_limit_need_you_and_it_goes_on(coord, service):
    service.upload = lambda fields: (200, {"success": True, "results": [LIMIT]})
    coord.db.update_run(RUN, "published")
    short_upload.owe(coord.db, RUN)
    for day in range(5):
        for minute in (0, 30, 400):
            coord.upload_private_shorts(NIGHT + timedelta(days=day, minutes=minute))
        assert len(service.uploads) == day + 1                         # one try a day
        assert len(_needs(coord)) == (1 if day >= 2 else 0)
    text, item = _needs(coord)[0]
    assert item["key"] == f"short:{RUN}" and "refused several days in a row" in text
    assert short_upload.spare_lines(coord.db, RUN) == []               # a clear refusal leaves no copy


# ------------------------------------------------------------------------------------------------- the release
def test_a_release_that_fails_repeats_for_the_same_video_with_growing_pauses(coord, service):
    coord.upload_private_shorts(NIGHT)
    service.edit = (502, {"success": False, "error": "YouTube did not answer.", "error_code": "youtube_unreachable"})
    out = _posted(coord)
    assert out["status"] == "later" and "not public yet: YouTube did not answer" in out["error"]
    start, tries = _now(), []
    for minute in range(0, 420):
        before = len(service.edits)
        coord.release_private_shorts(start + timedelta(minutes=minute))
        if len(service.edits) > before:
            tries.append(minute)
    gaps = [b - a for a, b in zip(tries, tries[1:], strict=False)]
    assert gaps[:4] == sorted(gaps[:4]) and max(gaps) == 30 and gaps[-1] == 30   # it grows, and it never stops
    assert len({e["post_id"] for e in service.edits}) == 1 and len(service.uploads) == 1
    assert len(_needs(coord)) == 1                                     # said once, after 3 hours
    text, item = _needs(coord)[0]
    assert item["key"] == f"short:{RUN}" and item["replace"] is True and "set the Short to Public" in text
    service.edit = None
    coord.release_private_shorts(start + timedelta(minutes=460))
    assert len(service.public()) == 1 and any("YouTube Short posted" in t for t, _ in coord.notes)


@pytest.mark.parametrize("code, body", [
    (429, {"success": False, "error_code": "youtube_quota_exhausted", "error": "used up"}),
    (429, {"success": False, "error_code": "youtube_shared_budget_exhausted", "error": "used up"}),
    (403, {"success": False, "error": "The request cannot be completed because you have exceeded your quota."})])
def test_a_used_up_allowance_for_changes_is_said_plainly_and_waited_out(coord, service, code, body):
    coord.upload_private_shorts(NIGHT)
    resets = _now() + timedelta(hours=9)
    service.edit = (code, {**body, "resets_at": resets.isoformat()})
    out = _posted(coord)
    assert "YouTube's daily allowance for changes through Upload-Post is used up" in out["error"]
    assert _copy(coord)["next_at"] == pytest.approx(resets.timestamp())
    coord.release_private_shorts(_now() + timedelta(hours=2))
    assert _needs(coord) == []
    for hours in (3.1, 4, 5):                                          # said after 3 h, though its next try is later
        coord.release_private_shorts(_now() + timedelta(hours=hours))
    assert len(_needs(coord)) == 1 and len(service.edits) == 1 and "allowance for changes" in _needs(coord)[0][0]
    service.edit = None
    coord.release_private_shorts(resets + timedelta(seconds=1))
    assert len(service.public()) == 1


def test_one_you_made_public_in_studio_is_recorded(coord, service):
    coord.upload_private_shorts(NIGHT)
    service.videos[_copy(coord)["video_id"]] = "public"
    service.edit = (502, {"success": False, "error": "no answer"})
    assert _posted(coord)["status"] == "published" and len(_published(coord.db)) == 1


@pytest.mark.parametrize("echo", [False, None])
def test_an_ai_label_youtube_does_not_confirm_needs_you(coord, service, echo):
    coord.upload_private_shorts(NIGHT)
    service.echo_ai = echo
    assert _posted(coord)["status"] == "published"
    (text, item), = _needs(coord)
    assert item["key"] == f"short-ai:{RUN}" and "AI label" in text and "Altered content" in text


def test_a_short_that_shows_no_ai_media_declares_and_asks_nothing(coord, service):
    coord.meta["is_ai_generated"] = False
    service.echo_ai = None
    coord.upload_private_shorts(NIGHT)
    assert _posted(coord)["status"] == "published"
    assert "containsSyntheticMedia" not in service.edits[0] and _needs(coord) == []


@pytest.mark.parametrize("answer, sent, ends", [
    ((200, {"success": True}), 1, "sent"), ((502, {"success": False}), 1, "unclear"),
    (requests.ReadTimeout("no answer"), 1, "unclear"), ((403, {"success": False, "error": "disabled"}), 1, "refused")])
def test_a_first_comment_is_sent_once_whatever_the_answer(coord, service, answer, sent, ends):
    coord.upload_private_shorts(NIGHT)
    _posted(coord)
    service.comment = answer
    for minute in range(0, 120, 5):
        coord.release_private_shorts(_now() + timedelta(minutes=minute))
    assert len(service.comments) == sent and _copy(coord)["detail"]["comment_state"] == ends


# -------------------------------------------------------------------------------------- what changed since the upload
@pytest.mark.parametrize("changed", ["video", "captions", "title", "AI label"])
def test_a_copy_of_another_version_is_never_made_public(coord, db, service, tmp_path, changed):
    coord.upload_private_shorts(NIGHT)
    old = _copy(coord)["video_id"]
    if changed == "video":
        (tmp_path / f"{RUN}.mp4").write_bytes(b"rendered again")
    elif changed == "captions":
        (tmp_path / f"{RUN}.srt").write_text("other", encoding="utf-8")
    elif changed == "title":
        coord.meta["title"] = "Another title"
    else:
        coord.meta["is_ai_generated"] = False
    assert _posted(coord)["status"] == "later" and _states(coord) == ["set_aside"]
    coord.upload_private_shorts(NIGHT + timedelta(days=1))
    coord.release_private_shorts(SLOT + timedelta(days=1))
    assert len(service.public()) == 1 and old not in service.public()
    line, = short_upload.spare_lines(db, RUN)                          # ruling 5: counted and named, never deleted
    assert "Spare private Shorts on YouTube: 1" in line and old in line and "YouTube Studio" in line
    text, buttons = posting_view.posting_episode(db, RUN)
    assert old in text and any("studio.youtube.com" in b.get("url", "") for row in buttons for b in row)


def test_release_checks_that_refuse_now_upload_nothing_and_are_asked_again_later(coord, service):
    from src.release import ReleaseBlocked
    checks = []

    def refuses(run, **kw):
        checks.append(1)
        raise ReleaseBlocked("a fact check is out of date")
    coord._require_release = refuses
    for minute in range(0, 60, 5):
        coord.upload_private_shorts(NIGHT + timedelta(minutes=minute))
    assert service.calls == [] and len(checks) == 1 and _states(coord) == ["held"]
    coord._require_release = lambda run, **kw: None
    coord.upload_private_shorts(NIGHT + timedelta(minutes=61))
    assert _states(coord) == ["held", "private"]


def test_an_unlicensed_voice_is_neither_uploaded_nor_made_public(coord, service):
    blocked = {"blocked": True, "error": "blocked: the voice is not licensed", "why": "x", "provider": "x"}
    allowed, coord.publisher.voice_gate = coord.publisher.voice_gate, lambda run_id, what="Reel": blocked
    coord.upload_private_shorts(NIGHT)
    assert service.calls == [] and _states(coord) == ["held"]
    coord.publisher.voice_gate = allowed
    coord.upload_private_shorts(NIGHT + timedelta(minutes=61))
    coord.publisher.voice_gate = lambda run_id, what="Reel": blocked   # refused only now, at the slot
    assert _posted(coord)["status"] == "later"
    assert service.public() == [] and service.edits == [] and "not licensed" in _needs(coord)[0][0]


def test_the_early_check_never_spends_the_slots_fact_recheck_tries(db, monkeypatch):
    coord = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    coord.db, asked = db, []
    coord._require_binding = lambda run_id: None
    coord._recheck_facts = lambda run, retry_now=False: asked.append(retry_now)
    coord._ledger_gate = lambda run: None
    monkeypatch.setattr("src.release.require_release", lambda run, dry_run=False: {})
    coord._require_release({"run_id": RUN}, recheck=False)
    assert asked == []
    coord._require_release({"run_id": RUN})
    assert asked == [False]


# ------------------------------------------------------------------------------------- pause, an install, the slot
@pytest.mark.parametrize("held", ["paused", "installing"])
def test_nothing_is_sent_while_posting_is_paused_or_a_release_is_installed(coord, service, monkeypatch, tmp_path, held):
    coord.upload_private_shorts(NIGHT)
    coord.db.update_run(RUN, "published")
    short_upload.owe(coord.db, RUN)
    if held == "paused":
        coord.db.set_setting("scheduler_paused", "true")
    else:
        monkeypatch.setenv(main.RELEASE_RECEIPT_ENV, str(tmp_path / "release.json"))
        (tmp_path / "Pipeline.hold").write_text("", encoding="utf-8")
    service.calls.clear()
    _booked(coord.db, tmp_path, "run_fixture_other", SLOT + timedelta(days=1))
    coord.upload_private_shorts(NIGHT)
    coord.release_private_shorts(SLOT)
    assert service.calls == [] and service.public() == []


def test_an_upload_never_keeps_a_slot_waiting(coord, service, tmp_path):
    """While the early upload runs, the posting lock and the run's own upload lock are free, and the slot's part of
    the Short answers at once; the Short follows when its upload has ended."""
    from src.publication_lock import exclusive
    seen = {}

    def during(fields):
        with exclusive(coord.db.db_path, main.SCHEDULED_POSTING_LOCK) as mine:
            seen["posting lock free"] = mine
        with exclusive(coord.db.db_path, RUN) as mine:
            seen["run's upload lock free"] = mine
        seen["slot"] = _posted(coord)
        short_upload.owe(coord.db, RUN, NIGHT)                         # the slot was claimed on the night's clock
        seen["gate"] = [r for r in release_gate.check(str(coord.db.db_path), now=NIGHT) if "Short" in r]
        service.take(fields)
        return 200, {"success": True, "request_id": dict(fields)["request_id"]}
    service.upload = during
    coord.upload_private_shorts(NIGHT)
    assert seen["posting lock free"] and seen["run's upload lock free"]
    assert seen["slot"] == {"status": "later", "error": "uploading as private now"}
    assert seen["gate"] == ["a YouTube Short is being uploaded"]       # an install waits for it
    assert not [r for r in release_gate.check(str(coord.db.db_path), now=NIGHT) if "Short" in r]
    coord.release_private_shorts(_now() + timedelta(minutes=1))
    assert len(service.public()) == 1


def test_the_release_gate_reads_a_database_without_the_table_and_forgets_a_dead_upload(coord, db):
    assert not [r for r in release_gate.check(str(db.db_path), now=NIGHT) if "Short" in r]
    short_upload.ensure_schema(db)
    short_upload._insert(db, RUN, "start", "k:1", {}, at=NIGHT)
    assert [r for r in release_gate.check(str(db.db_path), now=NIGHT + timedelta(hours=5)) if "Short" in r]
    assert not [r for r in release_gate.check(str(db.db_path), now=NIGHT + timedelta(hours=7)) if "Short" in r]


# ----------------------------------------------------------------------------------------- a dry run (ruling 7)
@pytest.mark.parametrize("why", ["no key", "dry service"])
def test_a_dry_run_builds_and_logs_every_request_and_sends_nothing(coord, service, caplog, why):
    if why == "no key":
        coord.publisher.publishers = [UploadPostPublisher(api_key="", user="")]
    else:
        coord.runs_dry = True
    with caplog.at_level("INFO"):
        for minute in range(3):
            coord.upload_private_shorts(NIGHT + timedelta(minutes=minute))
        coord.db.update_run(RUN, "published")
        short_upload.owe(coord.db, RUN)
        coord.release_private_shorts(SLOT)
    assert service.calls == [] and _states(coord) == ["held"]          # nothing but the log line is kept
    logged = [r.getMessage() for r in caplog.records if "was not sent. Its requests" in r.getMessage()]
    assert len(logged) == 1
    said = json.loads(logged[0].partition("Its requests: ")[2])
    assert ["privacyStatus", "private"] in said["upload"] and said["release"]["privacyStatus"] == "public"
    assert said["first_comment"] == COMMENT and ["youtube_subtitle_language", "en"] in said["upload"]
    assert "profile" not in logged[0]                                  # the account is not in it


def test_a_simulated_publish_logs_the_requests_and_keeps_its_old_record(coord, service, caplog):
    with caplog.at_level("INFO"):
        run = coord.db.get_run(RUN)
        envelope = coord.publisher.build_envelope(RUN, run["master_video_path"])
        assert coord._private_first(RUN, envelope, True) is None       # then recorded "simulated" as before
    assert service.calls == [] and any("Its requests" in r.getMessage() for r in caplog.records)


# --------------------------------------------------------------------------------------------- off is the old release
def _golden(privacy, comment, captions):
    """The Short's upload as v1.0.0-rc89 builds it (5618fc53, UploadPostPublisher.publish_short)."""
    return [("user", "profile"), ("platform[]", "youtube"), ("title", "Fixture"), ("youtube_title", "Fixture"),
            ("youtube_description", "Fixture: Checked fixture\n\n#one"), ("tags[]", "one"), ("categoryId", "27"),
            ("privacyStatus", privacy), ("selfDeclaredMadeForKids", "false"), ("containsSyntheticMedia", "true"),
            ("defaultLanguage", "en"), ("defaultAudioLanguage", "en"), ("async_upload", "true"),
            ("request_id", f"{RUN}:youtube-short"), *([("youtube_first_comment", comment)] if comment else []),
            *([("youtube_subtitle_language", "en"), ("youtube_subtitle_name", "English")] if captions else [])]


@pytest.mark.parametrize("privacy", ["public", "unlisted", "private"])
@pytest.mark.parametrize("captions", [True, False])
def test_off_sends_the_earlier_releases_request(coord, service, monkeypatch, tmp_path, privacy, captions):
    monkeypatch.setattr(config, "SHORTS_PRIVATE_FIRST", False)
    monkeypatch.setattr(config, "YOUTUBE_SHORTS_PRIVACY", privacy)
    if not captions:
        (tmp_path / f"{RUN}.srt").unlink()
    coord.upload_private_shorts(NIGHT)
    assert service.calls == [] and _states(coord) == []                # no early upload, and no table made
    assert coord._private_first(RUN, {}, False) is None
    run = coord.db.get_run(RUN)
    envelope = coord.publisher.build_envelope(RUN, run["master_video_path"])
    assert coord.publisher.publish_short(envelope)["status"] == "published"
    comment = publisher.youtube_short_fields(coord.meta)["first_comment"]
    assert service.uploads == [_golden(privacy, comment, captions)]


def test_off_keeps_every_screen_and_registers_no_job(coord, db, monkeypatch):
    monkeypatch.setattr(config, "SHORTS_PRIVATE_FIRST", False)
    reel = {"status": "pending", "due_at": SLOT.isoformat()}
    assert posting_view.short_state(db, RUN, reel) == (posting_view.POST_ICON["pending"], "goes with the Reel")
    assert short_upload.spare_lines(db, RUN) == [] and main.private_short_jobs(coord) == []
    db.update_run(RUN, "published")
    assert "private" not in posting_view.posting_episode(db, RUN)[0]
    assert "private" not in str(telegram_bot._also_posted({"shorts": True, "hashtags": []}, {"short.title": "t"}))


def test_turned_off_while_a_copy_is_being_made_public_ends_that_and_uploads_nothing_else(coord, service, monkeypatch):
    coord.upload_private_shorts(NIGHT)
    service.edit = (502, {"success": False, "error": "no answer"})
    _posted(coord)
    monkeypatch.setattr(config, "SHORTS_PRIVATE_FIRST", False)
    assert [name for name, _ in main.private_short_jobs(coord)] == ["upload_private_shorts", "release_private_shorts"]
    service.edit = None
    assert "YouTube Short posted" in coord.post_youtube_short(RUN)
    assert len(service.uploads) == 1 and len(service.public()) == 1


def test_an_earlier_release_uploads_its_own_public_short_and_ours_stays_private(coord, service, monkeypatch):
    """A rollback: rc89 knows nothing of the table and sends its own upload, under its own key."""
    coord.upload_private_shorts(NIGHT)
    monkeypatch.setattr(config, "SHORTS_PRIVATE_FIRST", False)
    coord.db.update_run(RUN, "published")
    envelope = coord.publisher.build_envelope(RUN, coord.db.get_run(RUN)["master_video_path"])
    coord.publisher.publish_short(envelope)
    monkeypatch.setattr(config, "SHORTS_PRIVATE_FIRST", True)          # and back on the new one
    short_upload.owe(coord.db, RUN)
    coord.release_private_shorts(SLOT + timedelta(hours=1))
    assert len(service.public()) == 1 and len(_published(coord.db)) == 1
    assert "Spare private Shorts on YouTube: 1" in short_upload.spare_lines(coord.db, RUN)[0]


# ------------------------------------------------------------------------------------------------------- screens
def test_what_posting_says_at_each_step(coord, db, service):
    reel = {"status": "pending", "due_at": SLOT.isoformat()}

    def says(now, booking=reel):
        return short_upload.state(db, RUN, booking, now)[1]
    assert says(SLOT - timedelta(days=3)) == (
        "uploads as private from 02:15 ABT on 25 Dec, goes public after the Reel posts")
    assert says(NIGHT) == "uploads as private soon, goes public after the Reel posts"
    service.upload = lambda fields: (429, {"success": False, **LIMIT})
    coord.upload_private_shorts(NIGHT)
    assert says(NIGHT) == ("YouTube's daily limit for Upload-Post was reached; next try from 02:15 ABT on 27 Dec")
    service.upload = None
    later = (SLOT + timedelta(days=1)).isoformat()
    db.update_scheduled_post(db.list_scheduled_posts(("pending",), run_id=RUN)[0]["id"], "pending", due_at=later)
    coord.upload_private_shorts(NIGHT + timedelta(days=1))
    assert says(NIGHT) == "private on YouTube, goes public after the Reel posts"
    assert says(NIGHT, dict(reel, status="blocked")) == "private on YouTube, waits for the Reel"
    text, _ = posting_view.posting_episode(db, RUN)
    assert "YouTube Short: private on YouTube, goes public after the Reel posts" in text
    assert "@" not in text                                            # no key, address or record on a screen


def test_cancelling_the_booking_says_the_short_stays_private(coord, db, service):
    coord.upload_private_shorts(NIGHT)
    post = db.list_scheduled_posts(("pending",), run_id=RUN)[0]
    coord.topic_engine = SimpleNamespace(record_status=lambda *a, **k: None)
    said = coord.cancel_post(post["id"])
    assert "Its Short stays private on YouTube." in said
    assert "used if this Reel posts" in short_upload.spare_lines(db, RUN)[0] and service.public() == []


def test_the_receipt_lists_a_later_short_and_still_says_posted(monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)
    sent = []
    bot = SimpleNamespace(notify=lambda text, **k: sent.append((text, k)), db=None)
    receipt = telegram_bot.PublishReceipt(bot, RUN, "Fixture", platforms=["instagram", "youtube"],
                                          initial={"instagram": {"status": "live", "url": "https://i/1"}})
    receipt.update_platform("youtube", "later", error="private on YouTube, goes public next")
    receipt.finalize()
    text, item = sent[-1]
    assert "✅ <b>Posted</b>" in text and "◽ YouTube Short: private on YouTube, goes public next" in text
    assert item["section"] == "info"


def test_the_review_card_says_the_short_goes_up_early_as_private(service):
    items = telegram_bot._also_posted({"shorts": True, "hashtags": []}, {"short.title": "t"})
    assert any("uploaded early as private, it goes public after the Reel posts" in i for i in items)


def test_a_reel_posted_without_a_booking_shows_its_short(coord, db, service):
    coord.upload_private_shorts(NIGHT)
    db.update_scheduled_post(db.list_scheduled_posts(("pending",), run_id=RUN)[0]["id"], "deleted")
    service.edit = (502, {"success": False, "error": "no answer"})
    _posted(coord)
    text, buttons = posting_view.posting_episode(db, RUN)
    assert "YouTube Short: not public yet: no answer" in text
    assert any(b.get("callback_data", "").startswith("ytshortask:") for row in buttons for b in row)


def test_an_it_posted_answer_releases_the_short(coord, db, service):
    coord.upload_private_shorts(NIGHT)
    db.update_run(RUN, "publish_unknown")
    coord.release_private_shorts(SLOT)
    assert service.public() == []
    coord.confirm_posted(RUN)
    coord.release_private_shorts(SLOT + timedelta(minutes=1))
    assert len(service.public()) == 1


def test_every_needs_you_heading_is_marked_and_keyed(coord, service):
    from src.layout_repost import NEEDS_MARKS
    every = list(main.PipelineCoordinator.PRIVATE_SHORT_NOTICES)
    coord.upload_private_shorts(NIGHT)
    for what in every * 2:                                             # each once
        coord._say_private_short(RUN, what)
    assert len(_needs(coord)) == len(every)
    for text, item in _needs(coord):
        assert text.startswith(NEEDS_MARKS) and item["key"].startswith("short") and item["run"] == RUN
        assert "{" not in text and "@" not in text and "  " not in text
        assert not notifications.has_open(coord.db, "none")


# --------------------------------------------------------------------------------------------------- the two jobs
def test_the_bot_starts_both_loops_and_they_end_with_it(coord):
    stop = threading.Event()
    threads = main.start_private_shorts(coord, stop)
    assert [t.name for t in threads] == ["upload_private_shorts", "release_private_shorts"]
    stop.set()
    for t in threads:
        t.join(5)
    assert not any(t.is_alive() for t in threads)


def test_the_daemon_registers_both_jobs_only_with_the_switch_on(coord, monkeypatch):
    import apscheduler.schedulers.blocking as blocking
    jobs = []

    class Scheduler:
        def __init__(self, *a, **k):
            pass

        def add_job(self, func, trigger=None, **k):
            jobs.append((getattr(func, "__name__", ""), trigger, k))
            return SimpleNamespace(next_run_time=None)

        def start(self):
            raise KeyboardInterrupt
    bot = SimpleNamespace(register_commands=lambda: None, is_configured=lambda: False, notify=lambda *a, **k: None,
                          show_dashboard=lambda *a, **k: None, warm_up=lambda: None, _api=lambda *a, **k: {},
                          send_photo=None, send_audio=None, delete_message=None, chat_id="1",
                          service_stopped=lambda: None)
    stand_in = SimpleNamespace(telegram_bot=bot, db=SimpleNamespace(), topic_engine=None, post_due=lambda: None,
                               audio_engine=SimpleNamespace(voice_quota=lambda: None), confirm_posted=None,
                               confirm_not_posted=None, simulate_publish=None,
                               upload_private_shorts=lambda: None, release_private_shorts=lambda: None)
    handler = SimpleNamespace(resume_kept_undos=lambda: 0)
    monkeypatch.setattr(blocking, "BlockingScheduler", Scheduler)
    monkeypatch.setattr(main, "PipelineCoordinator", lambda **kw: stand_in)
    monkeypatch.setattr(main, "make_command_handler", lambda *a, **k: handler)
    monkeypatch.setattr("src.control.startup_dashboard_card", lambda *a, **k: ("", []))
    monkeypatch.setattr(main, "POST_SCHEDULING", True)
    for on in (True, False):
        jobs.clear()
        monkeypatch.setattr(config, "SHORTS_PRIVATE_FIRST", on)
        assert main.main(["daemon", "--time", "07:00"]) == 0
        ours = [j for j in jobs if j[0].endswith("private_shorts")]
        assert len(ours) == (2 if on else 0)
        assert all(t == "interval" and k["minutes"] == 1 and k["max_instances"] == 1 for _, t, k in ours)


# ================================================================= the independent review of 24 Dec 2026, round 1
# ------------------------------------------------- only a fresh read of our channel's video says what is true (F1, F5)
NOT_SHOWN = (200, {"success": True, "items": [], "not_found": ["vid00000001"]})
UNREAD = (503, {"success": False, "error_code": "youtube_feature_disabled"})
WORKED = (200, {"success": True, "status": {"privacyStatus": "public", "containsSyntheticMedia": True}})


def _passes(coord, *hours, start=None):
    """Both jobs, at each of these hours from now."""
    for h in hours:
        at = (start or _now()) + timedelta(hours=h)
        coord.upload_private_shorts(at)
        coord.release_private_shorts(at)


@pytest.mark.parametrize("edit", [None, requests.ReadTimeout("no answer"), (502, {"success": False})])
def test_f1_not_shown_after_a_change_never_means_gone(coord, service, edit):
    """The change was made; the read that follows does not show the video (YouTube lags). Post Short now uploaded a
    second public Short."""
    coord.upload_private_shorts(NIGHT)

    def applied(method, url, _real=service._request, **kw):
        if url.endswith("/posts/edit"):
            service.videos[kw["json"]["post_id"]] = "public"
            service.read = NOT_SHOWN
        return _real(method, url, **kw)
    service.edit = edit
    requests.request, before = applied, requests.request
    try:
        assert _posted(coord)["status"] == "later"
        _passes(coord, 1, 2, 5, 24, 26, 50)
        assert _states(coord) == ["releasing"] and "Nothing" not in str(_needs(coord))
        said = coord.post_youtube_short(RUN)
    finally:
        requests.request = before
    assert "never goes up twice" in said and len(service.uploads) == 1 and _published(coord.db) == []
    service.read = service.edit = None
    _passes(coord, 80)
    assert _states(coord) == ["public"] and service.public() == ["vid00000001"] and len(_published(coord.db)) == 1


def test_f1_a_copy_not_shown_waits_for_your_not_there_answer(coord, db, service):
    """YouTube does not show a copy that was never changed: three reads in a row, then it needs you. No pass and no
    Post Short now uploads another; 📤 Not there, post it (one use) does."""
    coord.upload_private_shorts(NIGHT)
    service.videos.clear()
    _posted(coord)
    assert _states(coord) == ["releasing"] and _needs(coord) == []     # one answer proves nothing
    _passes(coord, 0.1, 0.3, 1, 24, 48)
    assert _states(coord) == ["missing"] and len(service.uploads) == 1
    (text, item), = _needs(coord)
    assert item["key"] == f"short:{RUN}" and "tap 🔎 Check YouTube Short" in text
    assert item["actions"][0]["callback_data"].startswith("shfind:")
    assert "tap 🔎 Check YouTube Short first" in posting_view.confirm_short(db, RUN)[0]
    coord.post_youtube_short(RUN)
    assert len(service.uploads) == 1
    from src import control
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(control, "_promotion_binding", lambda db_, run_id: {
            "run": run_id, "decision": "approved", "revision": 1, "card": 1, "fingerprint": "f"})
        handle = control.make_command_handler(db, lambda: None, lambda: "", run_actions={
            "shfind": coord.check_youtube_short, "shnot": coord.repost_youtube_short,
            "shlive": coord.youtube_short_live, "ytshort": coord.post_youtube_short})
        screen, buttons = handle("shfind", db.run_key(RUN))
        assert "YouTube does not show its private copy on the channel" in screen and len(service.uploads) == 1
        answer = next(b["callback_data"] for row in buttons for b in row
                      if b.get("callback_data", "").startswith("shnot:"))
        assert any(b.get("callback_data", "").startswith("shlive:") for row in buttons for b in row)
        said = handle("shnot", answer.partition(":")[2])[0]
        assert "YouTube Short posted" in said and len(service.uploads) == 2
        again = handle("shnot", answer.partition(":")[2])[0]   # the same button: its one use is spent
        assert "this second one did nothing" in again and len(service.uploads) == 2
    assert len(service.public()) == 1 and _states(coord) == ["set_aside", "public"]


def test_f1_a_copy_youtube_shows_again_is_used(coord, db, service):
    coord.upload_private_shorts(NIGHT)
    kept = dict(service.videos)
    service.videos.clear()
    _posted(coord)
    _passes(coord, 0.1, 0.3, 1)
    assert _states(coord) == ["missing"]
    service.videos.update(kept)
    text, _ = coord.check_youtube_short(RUN)
    assert "YouTube shows it again" in text and len(service.public()) == 1 and len(service.uploads) == 1


def test_f1_its_on_youtube_is_recorded_as_your_word(coord, db, service):
    coord.upload_private_shorts(NIGHT)
    service.videos.clear()
    _posted(coord)
    _passes(coord, 0.1, 0.3, 1)
    assert "not a YouTube link" in coord.youtube_short_live(RUN, "https://example.org/x")
    assert "Recorded: the YouTube Short is on YouTube" in coord.youtube_short_live(RUN, "https://youtu.be/abcdefghijk")
    assert _published(db)[0]["confirmed_by"] == "operator" and _states(coord) == ["set_aside"]
    _passes(coord, 24, 48)
    assert len(service.uploads) == 1


@pytest.mark.parametrize("read", [UNREAD, (429, {"success": False, "error_code": "youtube_daily_budget_exhausted"}),
                                  NOT_SHOWN])
def test_f5_an_edits_echo_records_nothing_until_youtube_is_read(coord, db, service, monkeypatch, read):
    """The seven points: only a read confirms (1); nothing is recorded or said as posted meanwhile (2); later passes
    only read (3); Posting's words (4); a notice of its own after 3 h (5); never "missing" (6); then confirmed (7)."""
    coord.upload_private_shorts(NIGHT)
    service.edit, ledger = WORKED, []
    monkeypatch.setattr("src.content_ledger.record_published", lambda *a, **k: ledger.append(a[1:4]))

    def then_unread(method, url, _real=service._request, **kw):
        if url.endswith("/posts/edit"):
            service.read = read
        return _real(method, url, **kw)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(requests, "request", then_unread)
        out = _posted(coord)
        assert out["status"] == "later" and out["error"].startswith(
            "Upload-Post says it is public; YouTube has not confirmed it yet; checked again at ")
        _passes(coord, 0.5, 1, 2)
        assert _needs(coord) == []
        _passes(coord, 3.1, 4, 9, 30, 60)
        assert _states(coord) == ["releasing"] and len(service.edits) == 1 and len(service.uploads) == 1
        assert _published(db) == [] and service.comments == [] and not any("posted" in t for t, _ in coord.notes)
        assert ledger == []
        assert short_upload._mark(db, RUN)[0] == "private"
        (text, _), = _needs(coord)
        assert "Upload-Post says it is public, but YouTube has not confirmed it. Check in YouTube Studio." in text
        assert "private" not in text
    service.read, service.videos["vid00000001"] = None, "public"
    _passes(coord, 70)
    assert len(_published(db)) == 1 and len(service.comments) == 1 and len(service.edits) == 1
    assert ledger == [(RUN, "reel", ["youtube-short"])]
    assert not [t for t, i in _needs(coord) if "AI label" in t]        # its echo had confirmed the label


def test_f5_a_read_that_shows_it_private_is_the_only_reason_to_change_it_again(coord, service):
    coord.upload_private_shorts(NIGHT)
    service.edit = WORKED                                              # it says so, and nothing changed
    assert "still shows it as private" in _posted(coord)["error"]
    service.edit = None
    _passes(coord, 0.1)
    assert len(service.edits) == 2 and len(service.public()) == 1


# --------------------------------------------------------------------- the mark, written with the slot's claim (F2, F6)
def test_f2_the_claim_of_the_slot_says_whose_short_it_is(coord, db, service, monkeypatch):
    coord.upload_private_shorts(NIGHT)
    assert short_upload._mark(db, RUN)[0] == ""
    assert db.claim_publication(RUN, **coord._claim_with(RUN, True))
    assert short_upload._mark(db, RUN)[0] == "private"                 # before the Reel's upload begins
    assert not db.claim_publication(RUN, settings={"short-flow:x": "1"}) and db.get_setting("short-flow:x") is None
    monkeypatch.setattr(config, "SHORTS_PRIVATE_FIRST", False)
    assert json.loads(short_upload.claim_mark(db, RUN)[short_upload.MARK_PREFIX + RUN])["flow"] == "public"
    assert short_upload.claim_mark(db, "run_without_a_copy") == {}     # off: a claim writes what it always wrote


def test_f2_a_reel_posted_with_the_switch_off_belongs_to_the_public_flow(coord, db, service, monkeypatch):
    """The program stopped during the public upload (no record of it exists), then the switch was turned on: Post Short
    now sent a second, under another key."""
    monkeypatch.setattr(config, "SHORTS_PRIVATE_FIRST", False)
    assert db.claim_publication(RUN, **coord._claim_with(RUN, True))
    db.update_run(RUN, "published")
    monkeypatch.setattr(config, "SHORTS_PRIVATE_FIRST", True)
    assert not short_upload.owns(db, RUN) and short_upload.state(db, RUN) is None
    assert coord._post_private_short(RUN) is None                      # the public flow's own tap, under its first key
    _passes(coord, 0, 24, start=NIGHT)
    assert service.uploads == []


@pytest.mark.parametrize("public_upload", ["never sent", "sent", "not known"])
def test_f6_a_posted_reel_with_a_copy_and_no_mark_is_settled_by_asking(coord, db, service, public_upload):
    """An earlier release claimed the slot (no mark). Only Upload-Post's "no such upload" for the public flow's key
    makes the ready copy the Short."""
    coord.upload_private_shorts(NIGHT)
    db.update_run(RUN, "published")
    key = f"{RUN}:youtube-short"
    if public_upload == "sent":
        service.status[key] = {"status": "completed", "results": [{"platform": "youtube", "success": True}]}
    elif public_upload == "not known":
        service.status[key] = {"raw": "a gateway page"}
    _passes(coord, 1, 2, 30)
    assert len(service.public()) == (1 if public_upload == "never sent" else 0)
    assert len(service.uploads) == 1


# --------------------------------------------------------------------------------- a rollback, and back again (F3)
@pytest.mark.parametrize("applied", [True, False])
def test_f3_a_copy_being_made_public_stops_when_an_earlier_release_posted_its_own(coord, db, service, applied):
    coord.upload_private_shorts(NIGHT)
    service.edit, service.read = (502, {"success": False}), UNREAD
    _posted(coord)
    assert _states(coord) == ["releasing"]
    now = _now()
    assert "a YouTube Short is being made public" in release_gate.check(str(db.db_path), now=now)   # an install waits
    assert not [r for r in release_gate.check(str(db.db_path), now=now + timedelta(hours=7)) if "Short" in r]
    if applied:
        service.videos["vid00000001"] = "public"
    envelope = coord.publisher.build_envelope(RUN, db.get_run(RUN)["master_video_path"])
    coord.publisher.publish_short(envelope)                            # the earlier release, after a rollback
    edits = len(service.edits)
    service.edit = service.read = None
    _passes(coord, 1, 3, 24)
    assert len(service.edits) == edits and _states(coord) == ["set_aside"]
    assert len(service.public()) == (2 if applied else 1)              # nothing here made the second one
    assert [("Two public" in t) for t, _ in _needs(coord)] == ([True] if applied else [])
    assert any(("second public copy" if applied else "Spare private") in x for x in short_upload.spare_lines(db, RUN))


# ------------------------------------------------------------------------------ read after the upload, and before (F4)
def test_f4_a_copy_found_public_before_its_reel_is_the_short(coord, db, service):
    """YouTube took it as public (or you made it so): it is recorded at once, you are told, and no other goes up."""
    service.upload = lambda fields: (service.take(fields), service.videos.update(vid00000001="public"),
                                     (200, {"success": True, "request_id": dict(fields)["request_id"]}))[2]
    coord.upload_private_shorts(NIGHT)
    assert _states(coord) == ["public"] and len(_published(db)) == 1
    assert any("public early" in t for t, _ in _needs(coord))
    service.upload = None
    coord.meta["caption"] = "new approved text"
    _posted(coord)
    coord.post_youtube_short(RUN)
    _passes(coord, 0, 24, start=NIGHT)
    assert len(service.uploads) == 1 and service.edits == []


def test_f4_a_ready_copy_made_public_by_hand_is_noticed_and_never_replaced(coord, db, service):
    coord.upload_private_shorts(NIGHT)
    service.videos["vid00000001"] = "public"
    coord.meta["caption"] = "new approved text"
    _passes(coord, 1, start=NIGHT)
    assert _states(coord) == ["public"] and len(service.uploads) == 1
    assert any("public early" in t for t, _ in _needs(coord))


def test_f4_a_spare_copy_you_made_public_stops_the_new_one(coord, db, service):
    coord.upload_private_shorts(NIGHT)
    coord.meta["caption"] = "new approved text"
    _passes(coord, 1, start=NIGHT)
    assert _states(coord) == ["set_aside", "private"]
    service.videos["vid00000001"] = "public"
    assert _posted(coord)["status"] == "published"
    assert service.public() == ["vid00000001"] and service.edits == [] and _states(coord) == ["public", "set_aside"]
    assert any("Earlier YouTube Short is public" in t for t, _ in _needs(coord))


@pytest.mark.parametrize("privacy", ["public", "unlisted"])
def test_f4_a_video_of_another_channel_is_never_changed_or_recorded(coord, db, service, privacy):
    def names_another(fields):
        service.take(fields)
        service.videos["OTHERvideo1"], service.owner["OTHERvideo1"] = privacy, "UCsomebodyElse0000000000"
        return 200, {"success": True, "results": [{"platform": "youtube", "success": True,
                                                   "post_url": "https://youtu.be/OTHERvideo1"}]}
    service.upload = names_another
    coord.upload_private_shorts(NIGHT)
    assert _states(coord) == ["unconfirmed"] and _copy(coord)["video_id"] is None
    _posted(coord)
    _passes(coord, 1, 2, start=NIGHT)
    assert not [e for e in service.edits if e["post_id"] == "OTHERvideo1"] and _published(db) == [] \
        or _published(db)[0]["platform_post_id"] != "OTHERvideo1"


def test_f4_a_video_whose_channel_cannot_be_told_is_not_recorded(coord, db, service, monkeypatch):
    coord.upload_private_shorts(NIGHT)
    monkeypatch.setattr(config, "YOUTUBE_CHANNEL_ID", "")
    monkeypatch.setattr(short_upload.YouTubeVideos, "channel", lambda self: None)
    assert _posted(coord)["status"] == "later" and _published(db) == []
    monkeypatch.undo()


def test_f4_an_upload_not_yet_read_is_not_changed(coord, db, service):
    service.read = UNREAD
    coord.upload_private_shorts(NIGHT)
    assert _states(coord) == ["uploaded"]
    reel = {"status": "pending", "due_at": SLOT.isoformat()}
    assert "not yet seen on YouTube" in short_upload.state(db, RUN, reel)[1]
    assert _posted(coord)["status"] == "later" and service.edits == []
    _passes(coord, 1, 2, start=NIGHT + timedelta(days=1))
    assert len(service.uploads) == 1                                   # nothing else goes up beside an unread copy
    service.read = None
    night = NIGHT + timedelta(days=2)
    coord.release_private_shorts(night)
    assert _states(coord) == ["private"] and service.public() == []    # seen at night: public at an audience hour
    coord.release_private_shorts(night + timedelta(hours=9))
    assert len(service.public()) == 1


# ------------------------------------------------------------------------------ an upload that ends in any way (F7)
@pytest.mark.parametrize("body", [[], "ok", None, 7, {"success": True}, {"success": True, "results": "x"},
                                  {"success": True, "results": ["x"]}, {"success": True, "results": {"youtube": None}}])
def test_f7_an_answer_that_cannot_be_read_ends_the_upload(coord, service, body):
    service.upload = lambda fields: (200, body)
    coord.publisher.publishers[0].poll_timeout = 0.01
    coord.upload_private_shorts(NIGHT)
    assert _states(coord) == ["unconfirmed"]
    assert not [r for r in release_gate.check(str(coord.db.db_path), now=NIGHT) if "Short" in r]


def test_f7_an_answer_that_could_not_be_kept_does_not_leave_it_sending(coord, service, monkeypatch):
    """The database is locked as the answer is written, and the program lives on: "sending" until its restart."""
    real, once = short_upload._move, [1]

    def locked(db, row, event, **kw):
        if row["state"] == "sending" and once:
            once.pop()
            raise sqlite3.OperationalError("database is locked")
        return real(db, row, event, **kw)
    monkeypatch.setattr(short_upload, "_move", locked)
    coord.upload_private_shorts(NIGHT)
    assert _states(coord) == ["sending"]
    coord.db.set_setting("scheduler_paused", "true")                   # marked even while posting is paused
    coord.release_private_shorts(NIGHT + timedelta(minutes=1))
    assert _states(coord) == ["unconfirmed"]
    coord.db.set_setting("scheduler_paused", "false")
    coord.release_private_shorts(NIGHT + timedelta(minutes=12))
    assert _states(coord) == ["private"] and len(service.uploads) == 1


# --------------------------------------------------------------------------------------------- refusals (F8)
REFUSALS = [((401, {"success": False, "message": "Invalid or expired token"}), "Invalid or expired token"),
            ((403, {"success": False, "error_code": "youtube_free_plan_limit", "error": "Free plan limit"}),
             "Free plan limit"),
            ((200, {"success": True, "results": [{"platform": "youtube", "success": False,
                                                  "error": "YouTube channel needs reconnecting"}]}),
             "YouTube channel needs reconnecting"),
            ((200, {"success": True, "results": [{"platform": "youtube", "success": True, "skipped": True,
                                                  "skip_reason": "profile_platform_not_configured"}]}),
             "profile_platform_not_configured")]


@pytest.mark.parametrize("answer, why", REFUSALS)
def test_f8_a_refusal_says_why_at_once_and_is_tried_once_a_night(coord, db, service, answer, why):
    service.upload = lambda fields: answer
    _posted(coord)
    coord.upload_private_shorts(NIGHT)
    assert _states(coord) == ["refused"] and why in _needs(coord)[0][0] and len(_needs(coord)) == 1
    assert _needs(coord)[0][1]["key"] == f"short:{RUN}"
    for day in range(1, 10):
        for hour in (0, 1, 9):
            _passes(coord, hour, start=NIGHT + timedelta(days=day))
    assert len(service.uploads) == 10 and len(_needs(coord)) == 1      # private, so harmless; its reason said once
    assert "do that (reconnect YouTube" in _needs(coord)[0][0] and "tap ▶️ Post Short now" in _needs(coord)[0][0]
    assert short_upload.spare_lines(db, RUN) == []                     # a clear refusal leaves no copy to look for
    service.upload = None
    assert "YouTube Short posted" in coord.post_youtube_short(RUN)     # your tap does not wait for the night


def test_f8_a_new_reason_is_said_too(coord, service):
    service.upload = lambda fields: REFUSALS[0][0]
    coord.db.update_scheduled_post(coord.db.list_scheduled_posts(("pending",), run_id=RUN)[0]["id"], "pending",
                                   due_at=(SLOT + timedelta(days=1)).isoformat())
    coord.upload_private_shorts(NIGHT)
    service.upload = lambda fields: REFUSALS[1][0]
    coord.upload_private_shorts(NIGHT + timedelta(days=1))
    assert ["Invalid or expired token" in _needs(coord)[0][0], "Free plan limit" in _needs(coord)[1][0]] == [True, True]


def test_a_long_reason_is_cut_on_a_status_line(coord, db, service):
    service.upload = lambda fields: (400, {"success": False, "error": "word " * 200})
    coord.upload_private_shorts(NIGHT)
    said = short_upload.state(db, RUN, {"status": "pending", "due_at": SLOT.isoformat()}, NIGHT)[1]
    assert said.startswith("Upload-Post refused it: word") and "…" in said and len(said) < 200


# -------------------------------------------------------------------------- the release gate, late and early (F9, F10)
def test_f9_every_release_check_runs_again_when_the_slot_did_not_check_in_the_same_pass(coord, db, service):
    service.upload = lambda fields: (429, {"success": False, **LIMIT})
    coord.upload_private_shorts(NIGHT)
    _posted(coord)
    service.upload = None
    coord.checks.clear()

    def refuses(run, **kw):
        coord.checks.append(kw)
        raise ValueError("rights withdrawn")
    coord._require_release = refuses
    day = NIGHT + timedelta(days=1)
    _passes(coord, *range(30), start=day)
    assert _states(coord) == ["refused", "held"] and service.public() == []
    (text, _), = _needs(coord)
    assert "not uploaded (rights withdrawn)" in text
    assert coord.checks[0] == {"recheck": True}                        # its slot is past: the fact re-check runs here
    coord._require_release = lambda run, **kw: None
    coord.upload_private_shorts(day + timedelta(days=2, hours=1))
    coord._require_release = refuses                                   # withdrawn between its upload and its release
    coord.release_private_shorts(day + timedelta(days=3))
    assert service.public() == [] and _states(coord)[-1] == "private"
    assert any("rights withdrawn" in t for t, _ in _needs(coord))


def test_f10_a_new_version_is_uploaded_before_the_slot(coord, db, service):
    coord.upload_private_shorts(NIGHT)
    coord.meta["title"] = "Another title"
    _passes(coord, 0.2, start=NIGHT)
    assert _states(coord) == ["private"]                               # compared every half hour, not every minute
    _passes(coord, 1, start=NIGHT)
    assert _states(coord) == ["set_aside", "private"] and len(service.uploads) == 2
    assert _posted(coord)["status"] == "published" and service.public() == ["vid00000002"]


def test_f11_the_first_comment_is_the_one_approved_at_the_release(coord, service):
    coord.upload_private_shorts(NIGHT)
    coord.meta["first_comment"] = "NEW approved question?"
    assert _posted(coord)["status"] == "published"                     # it is no part of the video: no new upload
    coord.release_private_shorts()
    assert [c["message"] for c in service.comments] == ["Fixture: NEW approved question?"]


@pytest.mark.parametrize("broken", ["owns", "state", "PrivateShorts.release"])
def test_f12_nothing_here_ever_raises_out_of_a_posted_reel(coord, db, service, monkeypatch, broken):
    coord.upload_private_shorts(NIGHT)
    db.update_run(RUN, "published")

    def locked(*a, **k):
        raise sqlite3.OperationalError("database is locked")
    target = short_upload.PrivateShorts if "." in broken else short_upload
    service.edit = (502, {"success": False})
    monkeypatch.setattr(target, broken.rpartition(".")[2], locked)
    out = coord._private_first(RUN, coord.publisher.build_envelope(RUN, db.get_run(RUN)["master_video_path"]), False)
    assert out["status"] == "later" and len(service.uploads) == 1


FAR = [1e18, 1e300, -5, "nan", float("nan"), float("inf"), "9999-12-31T23:59:59Z", {"a": 1}]


@pytest.mark.parametrize("value", FAR, ids=str)
def test_f13_a_time_that_cannot_be_meant_never_stops_a_screen_or_a_try(coord, db, service, value):
    coord.upload_private_shorts(NIGHT)
    service.edit = (429, {"success": False, "error_code": "youtube_quota_exhausted", "resets_at": value,
                          "retry_after": value})
    _posted(coord)
    now = _now().timestamp()
    assert _states(coord) == ["releasing"] and now < _copy(coord)["next_at"] < now + 2 * 86400 + 60
    assert "allowance for changes" in posting_view.posting_episode(db, RUN)[0]


@pytest.mark.parametrize("value", FAR, ids=str)
def test_f13_a_postponed_time_that_cannot_be_meant_is_no_postponement(coord, db, service, value):
    service.upload = lambda fields: (200, {"success": True, "results": [{**LIMIT, "retry_at": value}]})
    coord.upload_private_shorts(NIGHT)
    assert _states(coord) == ["refused"] and "daily limit" in posting_view.posting_episode(db, RUN)[0]


def test_f14_an_isolated_recovery_copy_sends_and_reads_nothing(coord, service, monkeypatch, tmp_path):
    coord.upload_private_shorts(NIGHT)
    service.calls.clear()
    monkeypatch.setattr(config, "BASE_DIR", tmp_path)
    (tmp_path / ".restore-isolated").write_text("", encoding="utf-8")
    assert _posted(coord)["status"] == "later"
    _passes(coord, 0, 24, start=NIGHT)
    assert service.calls == []


# ---------------------------------------------------------------------------------------------- the table of moves
EVENTS = sorted({event for moves in short_upload.MOVES.values() for event in moves})


@pytest.mark.parametrize("state", short_upload.STATES)
def test_every_state_and_event_of_the_table(db, state):
    """Each event in each state: the one after it as MOVES says, and nothing written for any other."""
    short_upload.ensure_schema(db)
    for n, event in enumerate(EVENTS):
        run = f"run_{state}_{n}"
        row_id = short_upload._insert(db, run, "start", f"{run}:1", {"kept": 1})
        with db._conn() as conn:
            conn.execute("UPDATE short_uploads SET state = ? WHERE id = ?", (state, row_id))
        row, stale = short_upload.copies(db, run)[0], short_upload.copies(db, run)[0]
        then = short_upload.MOVES[state].get(event)
        if then is None:
            with pytest.raises(ValueError):
                short_upload._move(db, row, event, new=1)
            assert short_upload.copies(db, run)[0] == stale
            continue
        assert short_upload._move(db, row, event, new=1) and row["state"] == then
        saved = short_upload.copies(db, run)[0]
        assert saved["state"] == then and saved["detail"] == {"kept": 1, "new": 1}
        if then != state:   # another pass that had read it before: it changes nothing
            assert not short_upload._move(db, stale, event, late=1)
            assert "late" not in short_upload.copies(db, run)[0]["detail"]


def test_the_table_has_no_state_it_cannot_reach_or_leave_open():
    reached = {""}
    while True:
        more = {then for state in reached for then in short_upload.MOVES[state].values()} | reached
        if more == reached:
            break
        reached = more
    assert reached - {""} == set(short_upload.STATES)
    assert set(short_upload.CHOSEN) <= set(short_upload.OPEN) <= set(short_upload.STATES)
    # public only by a read; made public only from the one chosen copy; "missing" only where a read did not show it
    assert {e for m in short_upload.MOVES.values() for e, then in m.items() if then == "public"} == {
        "shown_public", "commented"}
    assert {s for s, m in short_upload.MOVES.items() if "releasing" in m.values()} == {
        "private", "releasing", "missing"}
    assert {e for m in short_upload.MOVES.values() for e, then in m.items() if then == "missing"} == {
        "gone", "wait", "undone"}


def test_no_write_goes_round_the_table():
    from pathlib import Path
    source = Path(short_upload.__file__).read_text(encoding="utf-8")
    assert source.count("UPDATE short_uploads") == 2 and source.count("INSERT INTO short_uploads") == 1
    others = [p.name for p in Path(short_upload.__file__).parent.glob("*.py") if p.name != "short_upload.py"
              and "short_uploads" in p.read_text(encoding="utf-8")]
    assert others == []


# ==================================================== the second review of 24 Dec 2026, round 2: the REAL slot
def _slot(coord, run_id=RUN):
    """The slot as it runs (main.publish_run), only the Reel's own upload stood in: what it recorded of the Short."""
    coord.schedule_posts, coord.topic_engine = False, SimpleNamespace(record_status=lambda *a, **k: None)
    coord._check_cancel = coord._facebook_finishing = lambda run: None
    coord._stamp_review = lambda *a, **k: None
    coord.publisher.publish_reel = lambda envelope, dry_run=False: {
        "status": "published", "post_urls": {"instagram": "https://i/1"}}
    return coord.publish_run(run_id)["publish_result"]["youtube_short"]


@pytest.fixture
def cut_off(monkeypatch):
    """Runs a public upload that the program does not survive: the video goes up, and nothing is recorded."""
    def run(upload):
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(UploadPostPublisher, "_poll", lambda self, rid: (_ for _ in ()).throw(KeyboardInterrupt()))
            with pytest.raises(KeyboardInterrupt):
                upload()
    return run


def _public_upload(coord):
    """The public upload an earlier release's Post Short now makes."""
    return coord.publisher.publish_short(coord.publisher.build_envelope(
        RUN, coord.db.get_run(RUN)["master_video_path"]))


# ------------------------------------------------------------------------------------- beside any record (N1)
@pytest.mark.parametrize("switch", [True, False])
@pytest.mark.parametrize("how", ["made public in Studio", "It's on YouTube"])
def test_n1_a_short_public_before_its_reel_is_the_short_at_its_slot(coord, db, service, monkeypatch, how, switch):
    coord.upload_private_shorts(NIGHT)
    if how == "It's on YouTube":
        with db._conn() as conn:
            conn.execute("UPDATE short_uploads SET state = 'missing'")
        coord.youtube_short_live(RUN)
    service.videos["vid00000001"] = "public"
    _passes(coord, 1, start=NIGHT)
    assert _published(db)[0]["early"] is True
    monkeypatch.setattr(config, "SHORTS_PRIVATE_FIRST", switch)
    assert _slot(coord)["status"] == "published"
    _passes(coord, *range(0, 30, 3), start=SLOT)
    assert len(service.uploads) == 1 and service.public() == ["vid00000001"] and len(_published(db)) == 1


@pytest.mark.parametrize("switch", [True, False])
@pytest.mark.parametrize("record", ["unknown", "failed", "undone"])
def test_n1_a_record_of_any_outcome_sends_the_slot_to_your_check(coord, db, service, monkeypatch, record, switch):
    coord.upload_private_shorts(NIGHT)
    db.record_publication(db.get_run(RUN)["topic_id"], RUN, "youtube-shorts", record, {"request_id": "x"})
    monkeypatch.setattr(config, "SHORTS_PRIVATE_FIRST", switch)
    assert _slot(coord)["status"] == "unknown"
    assert len(service.uploads) == 1 and service.public() == []
    text, item = _needs(coord)[-1]
    assert item["key"] == f"short:{RUN}" and "unconfirmed" in text and "Check YouTube Short" in text


def test_n1_switched_off_the_slot_reads_the_private_copy_before_it_uploads(coord, db, service, monkeypatch):
    """You made the ready copy public in Studio after its last check, and the switch is off at the slot."""
    coord.upload_private_shorts(NIGHT)
    monkeypatch.setattr(config, "SHORTS_PRIVATE_FIRST", False)
    service.videos["vid00000001"] = "public"
    assert _slot(coord)["status"] == "published" and len(service.uploads) == 1


@pytest.mark.parametrize("read, uploads", [(None, 2), (UNREAD, 1)])
def test_n1_switched_off_a_private_copy_leaves_the_slot_its_public_upload(coord, db, service, monkeypatch, read,
                                                                          uploads):
    coord.upload_private_shorts(NIGHT)
    monkeypatch.setattr(config, "SHORTS_PRIVATE_FIRST", False)
    service.read = read
    out = _slot(coord)
    assert len(service.uploads) == uploads and len(service.public()) == uploads - 1
    assert out["status"] == ("published" if uploads == 2 else "unknown")
    service.read = None
    assert "posted" in coord.post_youtube_short(RUN) and len(service.public()) == 1   # your tap, once it can be read


# ------------------------------------------------------------- a public upload nobody recorded (N2, N5, N6)
def test_n2_a_public_upload_cut_off_while_the_switch_was_off_is_found_when_it_is_on_again(
        coord, db, service, monkeypatch, cut_off):
    service.upload = lambda fields: (429, {"success": False, **LIMIT})
    coord.upload_private_shorts(NIGHT)
    service.upload = None
    assert _slot(coord)["status"] == "later"                           # claimed private first
    coord.upload_private_shorts(NIGHT + timedelta(days=1))
    assert _states(coord) == ["refused", "private"]
    monkeypatch.setattr(config, "SHORTS_PRIVATE_FIRST", False)
    cut_off(lambda: coord.post_youtube_short(RUN))
    assert len(service.public()) == 1 and not _published(db)
    monkeypatch.setattr(config, "SHORTS_PRIVATE_FIRST", True)
    _passes(coord, *range(0, 40, 4), start=SLOT + timedelta(days=1))
    assert len(service.public()) == 1 and service.edits == []
    uploads = len(service.uploads)
    assert [r["status"] for r in coord.publisher.short_rows(RUN)] == ["unknown"]   # the pass asked, and recorded it
    assert "Check YouTube Short" in coord.post_youtube_short(RUN) and len(service.uploads) == uploads


def test_n2_post_short_now_asks_too_before_a_pass_has(coord, db, service, off, cut_off):
    """Its request id gives the same upload back for 24 hours only."""
    coord.upload_private_shorts(NIGHT)
    off()
    cut_off(lambda: _slot(coord))
    db.update_run(RUN, "published")
    uploads = len(service.uploads)
    assert "use 🔎 Check YouTube Short" in coord.post_youtube_short(RUN) and len(service.uploads) == uploads
    assert [r["status"] for r in coord.publisher.short_rows(RUN)] == ["unknown"]


@pytest.mark.parametrize("applied", [True, False])
def test_n2_a_copy_being_made_public_stops_for_a_public_upload_nobody_recorded(coord, db, service, cut_off, applied):
    """Rolled back while being made public; the earlier release's upload was cut off; upgraded again."""
    coord.upload_private_shorts(NIGHT)
    service.edit = (500, {"success": False})
    assert _slot(coord)["status"] == "later" and _states(coord) == ["releasing"]
    service.videos["vid00000001"] = "public" if applied else "private"
    service.edit = None
    cut_off(lambda: _public_upload(coord))
    before, edits = service.public(), len(service.edits)
    _passes(coord, 1, 2, 24, 48)
    assert service.public() == before and len(service.edits) == edits  # nothing here made one more
    assert bool([t for t, _ in _needs(coord) if "Look for a second" in t]) is applied


@pytest.mark.parametrize("known_by", ["its status", "its history only"])
def test_n5_n6_the_upload_nobody_recorded_becomes_an_unknown_short(coord, db, service, known_by):
    """The status can say "no such upload" for one that was made: the history is asked too. Found, it is recorded as
    any Short of unknown outcome, so Posting offers 🔎 Check YouTube Short; it read "sending now" for ever."""
    coord.upload_private_shorts(NIGHT)
    db.update_run(RUN, "published")                                    # an earlier release's slot: no mark
    key = f"{RUN}:youtube-short"
    if known_by == "its status":
        service.status[key] = {"status": "processing"}
    else:
        service.history = {key: [{"platform": "youtube", "request_id": key, "success": False}]}
    coord.release_private_shorts(SLOT)
    rows = [(p["status"], p["said"]["request_id"]) for p in coord.publisher.short_rows(RUN)]
    assert rows == [("unknown", key)] and service.edits == [] and _states(coord) == ["set_aside"]
    assert any("Tap 🔎 Check YouTube Short" in t for t, _ in _needs(coord))
    assert "check YouTube" in posting_view.posting_episode(db, RUN)[0]
    assert "sending now" not in posting_view.posting_episode(db, RUN)[0]


@pytest.mark.parametrize("silent", ["status", "history"])
def test_n2_no_answer_about_a_public_upload_changes_nothing_and_is_said(coord, db, service, monkeypatch, silent):
    coord.upload_private_shorts(NIGHT)
    db.update_run(RUN, "published")
    monkeypatch.setattr(UploadPostPublisher, "status_answer" if silent == "status" else "upload_history",
                        lambda self, rid, *a, **k: None)
    with db._conn() as conn:                                           # posted at the tests' own time
        conn.execute("UPDATE runs SET updated_at = ? WHERE run_id = ?", (_now().isoformat(), RUN))
    _passes(coord, 0, 1, 2)
    assert service.edits == [] and _needs(coord) == []
    assert "held: Upload-Post could not be asked about earlier uploads" in posting_view.posting_episode(db, RUN)[0]
    _passes(coord, *range(3, 170, 7))
    assert service.edits == [] and len(_needs(coord)) == 1 and "not public yet" in _needs(coord)[0][0]


# --------------------------------------------------------------------------------------- "two public" (N3)
@pytest.mark.parametrize("other", ["failed", "unknown"])
def test_n3_our_public_copy_is_the_short_beside_a_record_that_is_not_published(coord, db, service, other):
    coord.upload_private_shorts(NIGHT)
    service.edit = (500, {"success": False})
    _slot(coord)
    service.edit, service.videos["vid00000001"] = None, "public"       # it had been applied
    service.upload = lambda fields: (429, {"success": False, **LIMIT}) if other == "failed" else (504, {"raw": "x"})
    _public_upload(coord)                                              # the earlier release's own try
    _passes(coord, 1, 2, 24)
    assert _states(coord) == ["public"] and len(_published(db)) == 1 and len(service.public()) == 1
    assert not [t for t, _ in _needs(coord) if "Two public" in t] and short_upload.spare_lines(db, RUN) == []
    assert bool([t for t, _ in _needs(coord) if "Look for a second" in t]) is (other == "unknown")


# ------------------------------------------------------------- not public, and nothing said it (N4)
def _never_answers(fields):
    raise requests.ReadTimeout("no answer")


@pytest.mark.parametrize("keeps", ["its lease", "uploads never answered", "a gate that cannot run"])
def test_n4_a_short_not_public_three_hours_after_its_reel_needs_you_once(coord, db, service, monkeypatch, keeps):
    if keeps == "uploads never answered":
        service.upload = _never_answers
    coord.upload_private_shorts(NIGHT)
    if keeps == "its lease":
        monkeypatch.setattr(publisher, "SHORT_LEASE_SECONDS", 9e9)
        assert coord.publisher._short_lease(RUN)
    elif keeps == "a gate that cannot run":
        monkeypatch.setattr(short_upload, "content_of", lambda e: (_ for _ in ()).throw(PermissionError("in use")))
    assert _slot(coord)["status"] == "later"
    _passes(coord, 0.5, 2, 2.9)
    assert _needs(coord) == []
    _passes(coord, 3.1, *range(4, 24 * 7, 3))
    (text, item), = _needs(coord)
    assert "not public yet" in text and "posted over 3 hours ago" in text and item["key"] == f"short:{RUN}"


@pytest.mark.parametrize("answer", ["refused", "postponed"])
def test_n4_the_nightly_limit_keeps_its_three_day_rule(coord, db, service, answer):
    clock = [NIGHT]
    service.upload = lambda fields: (200, {"success": True, "results": [LIMIT if answer == "refused" else {
        **LIMIT, "retry_at": (clock[0] + timedelta(hours=23)).isoformat()}]})
    _slot(coord)
    said = {}
    for hour in range(0, 24 * 8):
        clock[0] = NIGHT + timedelta(hours=hour)
        _passes(coord, 0, start=clock[0])
        if _needs(coord):
            said.setdefault("first", hour)
    (text, _), = _needs(coord)
    assert "refused several days in a row" in text and said["first"] >= 48


def test_n4_a_short_waiting_for_its_audience_hour_is_not_late(coord, db, service):
    service.upload = lambda fields: (429, {"success": False, **LIMIT})
    coord.upload_private_shorts(NIGHT)
    _slot(coord)
    service.upload = None
    _passes(coord, 0, 1, 3, 5, start=NIGHT + timedelta(days=1))
    assert _states(coord) == ["refused", "private"] and _needs(coord) == []
    _passes(coord, 1, start=SLOT + timedelta(days=1))
    assert len(service.public()) == 1 and _needs(coord) == []


# ------------------------------------------------------------------------------------------- an Undo (N7)
def test_n7_the_undo_of_its_on_youtube_brings_the_question_back(coord, db, service):
    """Handed to the public flow, its re-check asked about the PRIVATE upload and recorded it published."""
    coord.upload_private_shorts(NIGHT)
    kept = dict(service.videos)
    service.videos.clear()
    _slot(coord)
    _passes(coord, 0.1, 0.3, 1)
    assert _states(coord) == ["missing"]
    coord.youtube_short_live(RUN)
    row = coord.publisher.short_rows(RUN)[-1]
    service.videos.update(kept)
    said = coord.undo_youtube_short(RUN, notifications.bulk_token([int(row["id"])]))
    assert "Undone" in said and coord.publisher.short_rows(RUN) == [] and _states(coord) == ["missing"]
    assert coord.recheck_shorts() == {} and _published(db) == []
    _passes(coord, 2)                                                  # YouTube shows it: the release goes on
    assert len(service.public()) == 1 and len(_published(db)) == 1 and len(service.uploads) == 1


# ----------------------------------------------------------------------------------- one run at a time (N8)
def test_n8_another_booking_of_this_topic_still_stops_the_earlier_cut(coord, db, tmp_path):
    _booked(db, tmp_path, "run_fixture_two", SLOT + timedelta(hours=7))
    assert db.get_run("run_fixture_two")["topic_id"] == db.get_run(RUN)["topic_id"]
    with pytest.raises(ValueError, match="Publication was already claimed or this run is not ready"):
        _slot(coord)
    assert db.get_run(RUN)["status"] == db.get_run("run_fixture_two")["status"] == "scheduled"


def test_n8_one_unreadable_video_stops_no_other_short(coord, db, service, tmp_path, monkeypatch):
    coord.upload_private_shorts(NIGHT)
    # These are independent stories. Two cuts of the same story have a separate booking conflict.
    other = next(t["id"] for t in db.list_all_topics() if t["id"] != db.get_run(RUN)["topic_id"])
    _booked(db, tmp_path, "run_fixture_two", SLOT + timedelta(hours=7), topic=other)
    real, tries = short_upload.content_of, []

    def unreadable(envelope):
        if envelope["run_id"] == RUN:
            tries.append(1)
            raise PermissionError("in use")
        return real(envelope)
    monkeypatch.setattr(short_upload, "content_of", unreadable)
    for minute in range(40, 60):
        coord.upload_private_shorts(NIGHT + timedelta(minutes=minute))
    assert _states(coord, "run_fixture_two") == ["private"] and len(tries) == 1
    monkeypatch.setattr(short_upload, "content_of", real)
    assert _slot(coord)["status"] == "published"


# ------------------------------------------------------------------- the Reel's booking, and its Short (point 5)
@pytest.mark.parametrize("how", ["made public in Studio", "It's on YouTube"])
def test_a_reel_whose_short_is_public_early_can_still_be_cancelled(coord, db, service, how):
    coord.upload_private_shorts(NIGHT)
    if how == "It's on YouTube":
        with db._conn() as conn:
            conn.execute("UPDATE short_uploads SET state = 'missing'")
        coord.youtube_short_live(RUN)
    service.videos["vid00000001"] = "public"
    _passes(coord, 1, start=NIGHT)
    post = db.list_scheduled_posts(("pending",), run_id=RUN)[0]
    coord.topic_engine = SimpleNamespace(record_status=lambda *a, **k: None)
    assert "Booking cancelled" in coord.cancel_post(post["id"])
    assert db.get_run(RUN)["status"] == "simulated"
    db.update_run(RUN, "approved")                                     # posted for real after all
    assert _slot(coord)["status"] == "published"
    _passes(coord, 1, 24, start=SLOT)
    assert len(service.uploads) == 1 and len(service.public()) == 1


def test_a_reel_whose_short_was_posted_with_it_still_cannot(coord, db, service):
    coord.upload_private_shorts(NIGHT)
    _slot(coord)
    assert "early" not in _published(db)[0] and db.cancel_reel_bookings(RUN) is None
    db.update_run(RUN, "scheduled")                                    # the record alone refuses it
    assert db.cancel_reel_bookings(RUN) is None


def test_the_slot_of_a_private_first_short_makes_few_calls(coord, service):
    coord.upload_private_shorts(NIGHT)
    service.calls.clear()
    assert _slot(coord)["status"] == "published"
    assert service.calls == ["youtube/videos", "posts/edit", "youtube/videos", "youtube/channel"]


# ===================================================================== the third review of 24 Dec 2026, round 3
@pytest.fixture
def off(monkeypatch):
    return lambda: monkeypatch.setattr(config, "SHORTS_PRIVATE_FIRST", False)


def _locked(*a, **k):
    raise sqlite3.OperationalError("database is locked")


@pytest.mark.parametrize("copy", ["public early", "It's on YouTube", "still private", "none"])
def test_r1_switched_off_an_error_at_the_slot_uploads_only_a_run_without_copies(
        coord, db, service, monkeypatch, off, copy):
    """Probe A: one database error in the slot's Short step fell through to a second public Short."""
    if copy != "none":
        coord.upload_private_shorts(NIGHT)
    if copy == "public early":
        service.videos["vid00000001"] = "public"
        _passes(coord, 1, start=NIGHT)
    elif copy == "It's on YouTube":
        with db._conn() as conn:
            conn.execute("UPDATE short_uploads SET state = 'missing'")
        coord.youtube_short_live(RUN)
        service.videos["vid00000001"] = "public"
    off()
    begun = len(service.uploads)
    real, once = short_upload.owns, [1]
    monkeypatch.setattr(short_upload, "owns", lambda *a: _locked() if once and once.pop() else real(*a))
    out = _slot(coord)
    assert len(service.uploads) - begun == (1 if copy == "none" else 0) and len(service.public()) <= 1
    if copy != "none":
        assert out["status"] == "unknown" and "nothing was uploaded" in out["error"]


def test_r1_no_single_database_error_of_the_slots_short_step_uploads_a_second(coord, db, service, monkeypatch, off):
    """Probe A2: a real lock, once, at each database use of that step in turn."""
    import contextlib
    coord.upload_private_shorts(NIGHT)
    service.videos["vid00000001"] = "public"
    _passes(coord, 1, start=NIGHT)
    off()
    _slot(coord)                                                       # the Reel is posted; the step is taken again
    envelope = coord.publisher.build_envelope(RUN, db.get_run(RUN)["master_video_path"])
    real, uses, answers = db._conn, [0], []
    for n in range(1, 40):
        uses[0] = 0

        @contextlib.contextmanager
        def conn(*a, _n=n, **k):
            uses[0] += 1
            if uses[0] == _n:
                raise sqlite3.OperationalError("database is locked")
            with real(*a, **k) as c:
                yield c
        monkeypatch.setattr(db, "_conn", conn)
        out = coord._private_first(RUN, envelope, False)
        monkeypatch.setattr(db, "_conn", real)
        answers.append(out and out["status"])
        if uses[0] < n:
            break
    assert len(answers) >= 8 and None not in answers and answers[-1] == "published"


@pytest.mark.parametrize("via", ["the slot", "Post Short now"])
@pytest.mark.parametrize("answers", [1, 3])
def test_r2_a_copy_youtube_does_not_show_is_not_read(coord, db, service, off, via, answers):
    """Probe J, and the fuzz's seed 38: switched off, the copy is public and YouTube answers "not found"."""
    coord.upload_private_shorts(NIGHT)
    service.videos["vid00000001"] = "public"
    off()
    service.read = NOT_SHOWN if via == "the slot" else UNREAD
    assert _slot(coord)["status"] == "unknown"
    service.read = NOT_SHOWN
    for _ in range(answers):
        assert "Check YouTube Short" in coord.post_youtube_short(RUN)
    assert len(service.uploads) == 1 and len(service.public()) == 1 and _states(coord) == ["missing"]
    service.read = None                                                # shown again: it is the Short
    assert "posted" in coord.post_youtube_short(RUN) and len(service.uploads) == 1 and len(_published(db)) == 1


@pytest.mark.parametrize("then", ["its release is refused", "it is never read"])
def test_r3_a_postponed_short_that_came_and_then_sticks_is_said(coord, db, service, then):
    """Probes B and B2: the time it was postponed to stayed on it, so it read as kept by the daily limit for days."""
    came = f"{RUN}:youtube-short:early:1"
    service.upload = lambda fields: (200, {"success": True, "results": [
        {**LIMIT, "retry_at": (NIGHT + timedelta(hours=1)).isoformat()}]})
    coord.upload_private_shorts(NIGHT)
    assert _states(coord) == ["deferred"]
    service.videos["vidPOSTPON1"], service.keys[came], service.upload = "private", "vidPOSTPON1", None
    if then == "it is never read":
        service.read = UNREAD
    else:
        service.edit = (400, {"success": False, "error": "Insufficient Permission"})
    coord.release_private_shorts(NIGHT + timedelta(hours=2))
    _slot(coord)
    _passes(coord, *range(0, 24 * 5, 3), start=SLOT)
    (text, _), = _needs(coord)
    assert ("not seen yet" if then == "it is never read" else "not public yet") in text and service.public() == []


@pytest.mark.parametrize("state", ["uploaded", "private", "releasing", "missing"])
def test_r3_no_state_is_silent_for_an_old_postponed_time(coord, db, service, state):
    """Probe I: five days after the Reel, whatever the copy's state."""
    service.read = UNREAD
    _slot(coord)
    short_upload.ensure_schema(db)
    row = short_upload._insert(db, RUN, "start", f"{RUN}:youtube-short:early:1", {
        "why": "x", "until": SLOT.timestamp() - 7200}, content="x", at=NIGHT)
    with db._conn() as conn:
        conn.execute("DELETE FROM short_uploads WHERE id != ?", (row,))
        conn.execute("UPDATE short_uploads SET state = ?, video_id = 'vidCOPY0001'", (state,))
    _passes(coord, *range(4, 24 * 5, 8), start=SLOT)
    assert len(_needs(coord)) == 1


@pytest.mark.parametrize("copy", ["private", "refused"])
@pytest.mark.parametrize("known", [True, False, None])
def test_r4_a_public_upload_cut_off_is_asked_about_once_the_switch_is_on(
        coord, db, service, monkeypatch, off, cut_off, copy, known):
    """Probe C: up on YouTube with nothing recorded; no pass asked and nothing said it, only a tap found it."""
    if copy == "refused":
        service.upload = lambda fields: (429, {"success": False, **LIMIT})
    coord.upload_private_shorts(NIGHT)
    service.upload = None
    off()
    cut_off(lambda: _slot(coord))
    assert short_upload._mark(db, RUN)[0] == "public" and len(service.public()) == 1
    db.update_run(RUN, "published")                                    # you answered It posted
    monkeypatch.setattr(config, "SHORTS_PRIVATE_FIRST", True)
    if known is False:                                                 # it never reached Upload-Post after all
        service.videos.pop(service.keys.pop(f"{RUN}:youtube-short"))
    elif known is None:
        monkeypatch.setattr(UploadPostPublisher, "status_answer", lambda self, rid, *a, **k: None)
    edits = len(service.edits)
    _passes(coord, 0.5, 2)
    assert len(service.edits) == edits and _needs(coord) == []         # an upload may still be running
    _passes(coord, 3.1, 4, 5, 24, 25)
    if known is False:
        assert (len(service.public()) == 1) is (copy == "private") and coord.publisher.short_rows(RUN)[-1:] == [] \
            or _published(db)
        return
    assert len(service.public()) == 1 and len(service.edits) == edits
    (text, item), = _needs(coord)
    assert item["key"] == f"short:{RUN}"
    if known:
        assert "Tap 🔎 Check YouTube Short" in text and coord.publisher.short_rows(RUN)[-1]["status"] == "unknown"
    else:
        assert "Look in YouTube Studio first" in text and coord.publisher.short_rows(RUN) == []


def test_r5_when_upload_post_cannot_be_asked_you_look_for_a_public_one_first(coord, db, service, monkeypatch):
    """Probe ours[True-none]: another upload is public, and the notice asked to make ours public too."""
    coord.upload_private_shorts(NIGHT)
    service.videos["pubPUBLIC01"] = "public"
    with db._conn() as conn:                                           # an earlier release's slot: no mark
        conn.execute("UPDATE runs SET status = 'published', updated_at = ? WHERE run_id = ?",
                     (_now().isoformat(), RUN))
    monkeypatch.setattr(UploadPostPublisher, "status_answer", lambda self, rid, *a, **k: None)
    _passes(coord, *range(0, 24 * 7, 7))
    (text, _), = _needs(coord)
    assert "Look in YouTube Studio first: if a public one is there, leave the private copy as it is" in text
    assert service.edits == []


@pytest.mark.parametrize("via", ["the slot", "Post Short now"])
def test_r6_switched_off_a_copy_found_public_still_asks_for_its_ai_label(coord, db, service, off, via):
    """Probe E."""
    coord.upload_private_shorts(NIGHT)
    off()
    if via == "Post Short now":
        service.read = UNREAD
        _slot(coord)
        service.read = None
    service.videos["vid00000001"] = "public"
    if via == "the slot":
        assert _slot(coord)["status"] == "published"
    else:
        coord.post_youtube_short(RUN)
    assert [i["key"] for _, i in _needs(coord) if "AI label" in _] == [f"short-ai:{RUN}"]


def test_the_early_notice_says_what_a_new_version_does(coord, service):
    coord.upload_private_shorts(NIGHT)
    service.videos["vid00000001"] = "public"
    _passes(coord, 1, start=NIGHT)
    text = next(t for t, _ in _needs(coord) if "public early" in t)
    assert "that version uploads its own Short" in text and "nothing more is uploaded" not in text


# ======================================================================= the last small round of 24 Dec 2026 (T1-T4)
def _answers(coord, db):
    """The bot's own handler, for 🔎 Check YouTube Short and the answers on its screen."""
    from src import control
    return control.make_command_handler(db, lambda: None, lambda: "", run_actions={
        "shfind": coord.check_youtube_short, "shnot": coord.repost_youtube_short,
        "shlive": coord.youtube_short_live, "ytshort": coord.post_youtube_short})


@pytest.mark.parametrize("read", ["not shown", "not readable"])
def test_t1_switched_off_a_deleted_spare_stops_nothing(coord, db, service, off, read):
    """Probe L: an old spare you deleted in Studio, as its page invites, kept the Short from ever going up."""
    coord.upload_private_shorts(NIGHT)
    coord.meta["title"] = "Another title"
    _passes(coord, 1, start=NIGHT)
    assert _states(coord) == ["set_aside", "private"]
    off()
    service.videos.pop("vid00000001")
    service.read = UNREAD if read == "not readable" else None
    out = _slot(coord)
    assert (out["status"] == "published") is (read == "not shown")     # a copy that cannot be read may be public
    assert len(service.public()) == len(service.uploads) - 2


def test_t1_switched_off_a_ready_copy_not_shown_waits_for_your_not_there(coord, db, service, off, monkeypatch):
    from src import control
    monkeypatch.setattr(control, "_promotion_binding", lambda db_, run_id: {
        "run": run_id, "decision": "approved", "revision": 1, "card": 1, "fingerprint": "f"})
    coord.upload_private_shorts(NIGHT)
    off()
    service.videos.pop("vid00000001")
    out = _slot(coord)
    assert out["status"] == "unknown" and _states(coord) == ["missing"] and len(service.uploads) == 1
    assert any("tap 🔎 Check YouTube Short" in t for t, _ in _needs(coord))
    for _ in range(3):   # "not found" alone never leads to an upload
        coord.post_youtube_short(RUN)
        _passes(coord, 1, 24)
    assert len(service.uploads) == 1
    db.update_scheduled_post(db.list_scheduled_posts(("pending",), run_id=RUN)[0]["id"], "published")
    _, page = posting_view.posting_episode(db, RUN)
    assert any(b.get("callback_data", "").startswith("shfind:") for row in page for b in row)
    handle = _answers(coord, db)
    screen, buttons = handle("shfind", db.run_key(RUN))
    assert "YouTube does not show its private copy" in screen and "It goes up on YouTube at once" in screen
    answer = next(b["callback_data"] for row in buttons for b in row if b.get("callback_data", "").startswith("shnot:"))
    said = handle("shnot", answer.partition(":")[2])[0]
    assert "YouTube Short posted" in said and len(service.uploads) == 2 and len(service.public()) == 1
    assert dict(service.uploads[1])["request_id"] == f"{RUN}:youtube-short"      # the public flow's own upload
    assert "this second one did nothing" in handle("shnot", answer.partition(":")[2])[0] and len(service.uploads) == 2


def test_t1_a_copy_shown_again_after_your_not_there_is_the_short(coord, db, service, off):
    """You answered "Not there"; by the upload YouTube shows it, public after all."""
    coord.upload_private_shorts(NIGHT)
    off()
    kept = service.videos.pop("vid00000001")
    _slot(coord)
    assert kept == "private" and _states(coord) == ["missing"]
    service.videos["vid00000001"] = "public"
    coord.repost_youtube_short(RUN)
    assert len(service.uploads) == 1 and len(service.public()) == 1 and len(_published(db)) == 1


def test_t1_not_there_before_the_reel_uploads_nothing_in_public(coord, db, service, off):
    coord.upload_private_shorts(NIGHT)
    with db._conn() as conn:
        conn.execute("UPDATE short_uploads SET state = 'missing'")
    service.videos.clear()
    off()
    assert "the Short goes up with it" in coord.repost_youtube_short(RUN) and len(service.uploads) == 1
    assert _slot(coord)["status"] == "published" and len(service.public()) == 1


def test_t2_a_public_upload_this_process_is_making_is_never_lost(coord, db, service):
    """Probe N: it streams for over 3 hours; the pass asked, was told "no such upload" and released the private copy."""
    coord.upload_private_shorts(NIGHT)
    db.update_run(RUN, "published")
    short_upload.owe(db, RUN, _now() - timedelta(hours=9), "public")

    def slow(fields):
        _passes(coord, 1, 2.9, 3.1, 9)
        service.take(fields)
        return 200, {"success": True, "request_id": dict(fields)["request_id"]}
    service.upload = slow
    assert "posted" in coord.post_youtube_short(RUN)
    assert len(service.public()) == 1 and service.edits == [] and not publisher.SENDING_HERE


ODD_BODIES = {"a list": [], "null": None, "text": "ok", "results as text": {"success": True, "results": "x"},
              "results as a list of text": {"success": True, "results": ["x"]}}


@pytest.mark.parametrize("cards", [True, False])
@pytest.mark.parametrize("body", list(ODD_BODIES.values()), ids=list(ODD_BODIES))
def test_t3_an_answer_that_is_not_the_documented_record_is_an_unknown_short(
        coord, db, service, monkeypatch, off, body, cards):
    """Switched off (as since rc89): it raised out of the slot after the Reel had posted, with no record of the Short,
    a receipt never finished, and "Reel not posted yet" said of a Reel that was up."""
    off()
    steps = []
    receipt = SimpleNamespace(update_platform=lambda *a, **k: steps.append((a, k)),
                              finalize=lambda *a, **k: steps.append("final"))
    monkeypatch.setattr(config, "TELEGRAM_CARDS_V2", cards)
    coord.telegram_bot = SimpleNamespace(create_publish_receipt=lambda *a, **k: receipt, notify=lambda *a, **k: None)
    service.upload = lambda fields: (200, body)
    assert _slot(coord)["status"] == "unknown"
    assert len(service.uploads) == 1 and db.get_run(RUN)["status"] == "published"
    rows = [(r["status"], r["said"]["request_id"]) for r in coord.publisher.short_rows(RUN)]
    assert rows == [("unknown", f"{RUN}:youtube-short")] and not publisher.SENDING_HERE
    if cards:
        assert steps[0][0][:2] == ("youtube", "unknown") and steps[-1] == "final"
    else:
        assert "YouTube Short unconfirmed" in _needs(coord)[0][0]
    service.take(service.uploads[0])                                   # it had gone up: the re-check settles it
    assert coord.recheck_shorts() == {RUN: "published"} and len(service.uploads) == 1


@pytest.mark.parametrize("copy", ["private", "refused", "set_aside", "held", "unconfirmed"])
def test_t4_upload_post_is_asked_about_a_lost_upload_every_ten_minutes_at_most(coord, db, service, monkeypatch, copy):
    """Probe M: every minute, for as long as it did not answer."""
    coord.upload_private_shorts(NIGHT)
    with db._conn() as conn:
        conn.execute("UPDATE short_uploads SET state = ?", (copy,))
    db.update_run(RUN, "published")
    short_upload.owe(db, RUN, SLOT, "public")
    asked = []
    monkeypatch.setattr(UploadPostPublisher, "status_answer", lambda self, rid, *a, **k: asked.append(rid))
    for minute in range(240, 300):
        coord.release_private_shorts(SLOT + timedelta(minutes=minute))
    assert asked and 5 <= asked.count(f"{RUN}:youtube-short") <= 6 and service.edits == []


# ============================================================================= the final check (U1, U2, U4)
@pytest.fixture
def typed(coord, db, monkeypatch):
    """Post Short now typed as a command, and its Yes: what the bot answers."""
    from src import control
    monkeypatch.setattr(control, "_promotion_binding", lambda db_, run_id: {
        "run": run_id, "decision": "approved", "revision": 1, "card": 1, "fingerprint": "f"})
    handle = _answers(coord, db)

    def ask():
        text, buttons = handle("ytshort", db.run_key(RUN))
        yes = [b["callback_data"] for row in buttons for b in row if b.get("callback_data", "").startswith("ytshort:")]
        return handle("ytshort", yes[0].partition(":")[2])[0] if yes else text
    return ask


@pytest.mark.parametrize("switch", [True, False])
@pytest.mark.parametrize("reel, says", [
    ("booked", "goes up with it: Sat 26 Dec 11:00 ABT"), ("held", "Its Reel is held"),
    ("being posted", "being posted now"), ("not known", "answer It posted or It didn't post first"),
    ("never booked", "goes up with it.")])
def test_u1_no_short_goes_up_in_public_before_its_reel(coord, db, service, monkeypatch, typed, switch, reel, says):
    monkeypatch.setattr(config, "SHORTS_PRIVATE_FIRST", switch)
    booking = db.list_scheduled_posts(("pending",), run_id=RUN)[0]["id"]
    if reel == "held":
        db.update_scheduled_post(booking, "blocked")
    elif reel == "never booked":
        with db._conn() as conn:
            conn.execute("DELETE FROM scheduled_posts")
        db.update_run(RUN, "approved")
    elif reel != "booked":
        db.update_run(RUN, {"being posted": "publishing", "not known": "publish_unknown"}[reel])
    text = typed()
    assert "Short not offered" in text and says in text.replace("&#x27;", "'")
    assert says in coord.post_youtube_short(RUN).replace("&#x27;", "'")         # and however else it is asked for
    assert service.uploads == []


@pytest.mark.parametrize("switch", [True, False])
@pytest.mark.parametrize("reel", ["failed", "posted by hand"])
def test_u1_a_reel_that_failed_or_was_posted_by_hand_leaves_its_short_to_you(
        coord, db, service, monkeypatch, typed, switch, reel):
    coord.upload_private_shorts(NIGHT)
    monkeypatch.setattr(config, "SHORTS_PRIVATE_FIRST", switch)
    booking = db.list_scheduled_posts(("pending",), run_id=RUN)[0]["id"]
    if reel == "failed":
        db.update_scheduled_post(booking, "failed")
        db.update_run(RUN, "failed")
    else:
        assert "Cancel its booking on Posting first" in typed()
        coord.topic_engine = SimpleNamespace(record_status=lambda *a, **k: None)
        coord.cancel_post(booking)
    assert "YouTube Short posted" in typed() and len(service.public()) == 1
    db.update_run(RUN, "approved")                                     # its Reel is posted here after all
    assert _slot(coord)["status"] == "published"
    _passes(coord, 1, 24, start=SLOT)
    assert len(service.public()) == 1 and len(_published(db)) == 1


def test_u1_the_same_without_a_private_copy_and_its_reel_posted_later(coord, db, service, off, typed):
    off()
    db.update_scheduled_post(db.list_scheduled_posts(("pending",), run_id=RUN)[0]["id"], "failed")
    db.update_run(RUN, "failed")
    assert "YouTube Short posted" in typed()
    assert _slot(coord)["status"] == "published" and len(service.uploads) == 1


@pytest.mark.parametrize("posted", [True, False])
def test_u2_not_there_while_another_action_runs_says_it_was_not_noted(coord, db, service, off, posted):
    coord.upload_private_shorts(NIGHT)
    with db._conn() as conn:
        conn.execute("UPDATE short_uploads SET state = 'missing'")
    service.videos.clear()
    off()
    if posted:
        db.update_run(RUN, "published")
    lease = coord.publisher._short_lease(RUN)
    said = coord.repost_youtube_short(RUN)
    assert "Not noted: another action" in said and "again" in said
    assert _states(coord) == ["missing"] and len(service.uploads) == 1
    coord.publisher._short_release(RUN, lease)
    assert ("posted" if posted else "Noted") in coord.repost_youtube_short(RUN) and _states(coord) == ["set_aside"]


@pytest.mark.parametrize("switch, posted, says", [
    (False, False, "the Short goes up with its Reel."), (False, True, "It goes up on YouTube at once."),
    (True, False, "goes public once the Reel has posted."), (True, True, "goes public once the Reel has posted.")])
def test_u4_the_check_screen_says_when_the_short_goes_up(coord, db, service, monkeypatch, switch, posted, says):
    coord.upload_private_shorts(NIGHT)
    with db._conn() as conn:
        conn.execute("UPDATE short_uploads SET state = 'missing'")
    service.videos.clear()
    monkeypatch.setattr(config, "SHORTS_PRIVATE_FIRST", switch)
    if posted:
        db.update_run(RUN, "published")
    text = coord.check_youtube_short(RUN)[0]
    assert says in text and text.count("goes up") + text.count("goes public") == 1
