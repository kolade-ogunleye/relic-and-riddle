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


class Service:
    """Upload-Post and the channel behind it. `videos`: {id: privacy}, every upload that YouTube took."""

    def __init__(self, monkeypatch):
        self.videos, self.keys, self.uploads, self.edits, self.comments, self.calls = {}, {}, [], [], [], []
        self.upload = None      # a callable(fields) giving (code, body) or raising, instead of taking the video
        self.edit = None        # (code, body) or an exception, instead of making the change
        self.status = {}        # request id -> the status answer, instead of what became of it
        self.read = None        # what a video read gives instead: (code, body)
        self.comment = (200, {"success": True, "id": "c1"})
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
            return self._answer(200, {"history": [], "in_progress": []})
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
        if url.endswith("/youtube/videos"):
            if self.read:
                return self._answer(*self.read)
            video = params["ids"]
            found = [{"id": video, "status": {"privacyStatus": self.videos[video]}}] if video in self.videos else []
            return self._answer(200, {"success": True, "items": found, "not_found": [] if found else [video]})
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


def _booked(db, tmp_path, run_id=RUN, due=SLOT, status="scheduled"):
    topic = db.list_all_topics()[0]["id"]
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
    """The Reel posted at its slot, and the slot's own part of the Short."""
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
    assert not coord.db.list_publications(RUN)                         # no record of a Short yet

    out = _posted(coord)
    video = next(iter(service.videos))
    assert out == {"status": "published", "post_urls": {"youtube": f"https://www.youtube.com/shorts/{video}"}}
    assert service.public() == [video] and len(service.uploads) == 1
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
    short_upload.owe(coord.db, RUN)
    coord.db.set_setting(short_upload.OWED_PREFIX + RUN, json.dumps({"since": SLOT.isoformat()}))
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
    with coord.db._conn() as conn:   # as it stood when the program stopped
        conn.execute("UPDATE short_uploads SET state = 'sending', video_id = NULL")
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


@pytest.mark.parametrize("crash", ["before the edit's answer is kept", "before the copy is marked public"])
def test_a_program_that_stops_while_releasing_goes_on_with_the_same_video(coord, service, monkeypatch, crash):
    coord.upload_private_shorts(NIGHT)
    target = (short_upload.YouTubeVideos, "privacy") if "edit" in crash else (
        coord.publisher, "_short_published")
    real = getattr(*target)

    def stops(*a, **k):
        if target[1] == "_short_published":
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
    second = short_upload._insert(coord.db, RUN, "private", f"{RUN}:youtube-short:early:2", dict(row["detail"]),
                                  content=row["content"])
    with coord.db._conn() as conn:
        conn.execute("UPDATE short_uploads SET video_id = 'vidSECOND01' WHERE id = ?", (second,))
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
    assert coord._private_first(RUN, {}, False) is None                # the slot's public flow, as it was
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


def test_three_refused_days_need_you_and_it_goes_on(coord, service):
    service.upload = lambda fields: (200, {"success": True, "results": [LIMIT]})
    coord.db.update_run(RUN, "published")
    short_upload.owe(coord.db, RUN)
    for day in range(5):
        for minute in (0, 30, 400):
            coord.upload_private_shorts(NIGHT + timedelta(days=day, minutes=minute))
        assert len(service.uploads) == day + 1                         # one try a day
        assert len(_needs(coord)) == (1 if day >= 2 else 0)
    text, item = _needs(coord)[0]
    assert item["key"] == f"short:{RUN}" and "refused 3 days in a row" in text


# ------------------------------------------------------------------------------------------------- the release
def test_a_release_that_fails_repeats_for_the_same_video_with_growing_pauses(coord, service):
    coord.upload_private_shorts(NIGHT)
    service.edit = (502, {"success": False, "error": "YouTube did not answer.", "error_code": "youtube_unreachable"})
    out = _posted(coord)
    assert out["status"] == "later" and "not public yet: YouTube did not answer" in out["error"]
    start, tries = datetime.now(UTC), []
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
    resets = datetime.now(UTC) + timedelta(hours=9)
    service.edit = (code, {**body, "resets_at": resets.isoformat()})
    out = _posted(coord)
    assert "YouTube's daily allowance for changes through Upload-Post is used up" in out["error"]
    assert _copy(coord)["next_at"] == pytest.approx(resets.timestamp())
    coord.release_private_shorts(datetime.now(UTC) + timedelta(hours=2))
    assert _needs(coord) == []
    for hours in (3.1, 4, 5):                                          # said after 3 h, though its next try is later
        coord.release_private_shorts(datetime.now(UTC) + timedelta(hours=hours))
    assert len(_needs(coord)) == 1 and len(service.edits) == 1 and "allowance for changes" in _needs(coord)[0][0]
    service.edit = None
    coord.release_private_shorts(resets + timedelta(seconds=1))
    assert len(service.public()) == 1


def test_an_edit_upload_post_calls_a_success_is_not_believed_until_it_is_read_back(coord, service):
    coord.upload_private_shorts(NIGHT)
    service.edit = (200, {"success": True, "status": {"privacyStatus": "public", "containsSyntheticMedia": True}})
    assert _posted(coord)["status"] == "later" and _published(coord.db) == []     # YouTube still shows it private
    service.read = (503, {"success": False, "error_code": "youtube_feature_disabled"})
    coord.release_private_shorts(datetime.now(UTC) + timedelta(minutes=2))        # no read at all: YouTube's echo
    assert len(_published(coord.db)) == 1


def test_one_you_made_public_in_studio_is_recorded(coord, service):
    coord.upload_private_shorts(NIGHT)
    service.videos[_copy(coord)["video_id"]] = "public"
    service.edit = (502, {"success": False, "error": "no answer"})
    assert _posted(coord)["status"] == "published" and len(_published(coord.db)) == 1


def test_a_copy_gone_from_youtube_needs_you_and_only_your_tap_uploads_another(coord, service):
    coord.upload_private_shorts(NIGHT)
    service.videos.clear()
    assert _posted(coord)["status"] == "later"
    assert _states(coord) == ["missing"]
    assert [i["key"] for _, i in _needs(coord)] == [f"short:{RUN}"] and "gone from YouTube" in _needs(coord)[0][0]
    coord.upload_private_shorts(NIGHT + timedelta(days=1))
    assert len(service.uploads) == 1
    said = coord.post_youtube_short(RUN)
    assert "YouTube Short posted" in said and len(service.public()) == 1 and len(service.uploads) == 2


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
    (requests.ReadTimeout("no answer"), 1, "unclear"), ((403, {"success": False, "error": "disabled"}), 3, "refused")])
def test_a_first_comment_with_no_clear_answer_is_never_sent_again(coord, service, answer, sent, ends):
    coord.upload_private_shorts(NIGHT)
    _posted(coord)
    service.comment = answer
    for minute in range(0, 120, 5):
        coord.release_private_shorts(datetime.now(UTC) + timedelta(minutes=minute))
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
        short_upload.owe(coord.db, RUN, NIGHT)
        seen["slot"] = _posted(coord)
        seen["gate"] = [r for r in release_gate.check(str(coord.db.db_path), now=NIGHT) if "Short" in r]
        service.take(fields)
        return 200, {"success": True, "request_id": dict(fields)["request_id"]}
    service.upload = during
    coord.upload_private_shorts(NIGHT)
    assert seen["posting lock free"] and seen["run's upload lock free"]
    assert seen["slot"] == {"status": "later", "error": "uploading as private now"}
    assert seen["gate"] == ["a YouTube Short is being uploaded"]       # ruling 6: an install waits for it
    assert not [r for r in release_gate.check(str(coord.db.db_path), now=NIGHT) if "Short" in r]
    coord.release_private_shorts(datetime.now(UTC) + timedelta(minutes=1))
    assert len(service.public()) == 1


def test_the_release_gate_reads_a_database_without_the_table_and_forgets_a_dead_upload(coord, db):
    assert not [r for r in release_gate.check(str(db.db_path), now=NIGHT) if "Short" in r]
    short_upload.ensure_schema(db)
    short_upload._insert(db, RUN, "sending", "k", {}, at=NIGHT)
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
    assert service.calls == [] and _states(coord) == ["simulated"]
    said = _copy(coord)["detail"]
    assert ["privacyStatus", "private"] in said["upload"] and said["release"]["privacyStatus"] == "public"
    assert said["first_comment"] == COMMENT and said["captions"].endswith(".srt")
    logged = [r.getMessage() for r in caplog.records if "was not sent. Its requests" in r.getMessage()]
    assert len(logged) == 1 and '"privacyStatus": "public"' in logged[0]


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
    assert "Not used yet" in short_upload.spare_lines(db, RUN)[0] and service.public() == []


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
    db.update_scheduled_post(db.list_scheduled_posts(("pending",), run_id=RUN)[0]["id"], "deleted")
    service.edit = (502, {"success": False, "error": "no answer"})
    coord.upload_private_shorts(NIGHT)
    short_upload.ensure_schema(db)
    db.update_run(RUN, "published")
    assert "YouTube Short: " not in posting_view.posting_episode(db, RUN)[0]     # posted before the switch: as before
    _posted(coord)
    text, buttons = posting_view.posting_episode(db, RUN)
    assert "YouTube Short: uploads as private" in text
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
    for what in ("releasing", "missing", "held", "refused"):           # nothing recorded: nothing said
        coord._say_private_short(RUN, what)
    assert _needs(coord) == []
    coord.upload_private_shorts(NIGHT)
    for what in ("releasing", "missing", "held", "refused"):
        coord._say_private_short(RUN, what)
    coord._private_short_public(RUN, {"post_urls": {}, "ai_unconfirmed": True}, say=False)
    assert len(_needs(coord)) == 5
    for text, item in _needs(coord):
        assert text.startswith(NEEDS_MARKS) and item["key"].startswith(("short:", "short-ai:")) and item["run"] == RUN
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
