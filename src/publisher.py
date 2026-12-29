"""
src/publisher.py
================
Reel publishing with safe failover.

  1. Upload-Post.com  (Facebook + Instagram)   docs.upload-post.com/api/upload-video/
  2. Instagram Graph API direct (Instagram only; resumable upload of the local file)

Every outcome is explicit:
  published  - the platform(s) confirmed the post
  simulated  - dry run; nothing was sent
  failed     - nothing was published (safe to retry)
  unknown    - the request may have been accepted (timeout / server error mid-publish,
               or partial success). Failover stops here, because trying the next
               publisher could post the same Reel twice. A human must check.
Only "published" counts toward a topic's publish history.
"""

import contextlib
import json
import logging
import os
import re
import time
from datetime import UTC, datetime, timezone
from pathlib import Path
from collections.abc import Callable, Iterator
from contextvars import ContextVar
from typing import Dict, Any, List, Optional, Tuple

import requests

from . import config
from .config import is_configured
from .db import PipelineDatabase

log = logging.getLogger(__name__)


# One timeout for a request that sends a file: with a (connect, read) pair, urllib3 keeps the short connect value
# while the body is sent, so a write that stalls 15 s on a slow uplink aborted the upload ("The write operation timed
# out": the YouTube Short, production, 2026-10-26; the Telegram review videos had the same, telegram_bot._post).
UPLOAD_TIMEOUT = 900


def _assert_recovery_unlocked():
    if (config.BASE_DIR / ".restore-isolated").exists():
        raise PublishFailed("Publishing is disabled in this isolated recovery copy")


class NotConfigured(Exception):
    pass


class PublishFailed(Exception):
    """Definitely not published; safe to try the next publisher."""

    def __init__(self, message: str = "", status: Optional[int] = None, code: Optional[int] = None,
                 subcode: Optional[int] = None):
        super().__init__(message)
        self.status = status
        self.code, self.subcode = code, subcode  # Graph's error code and error_subcode, when it gave them


class PublishUnknown(Exception):
    """May or may not have been published; do not fail over. `request_id` and `last_status`: the key Upload-Post's
    status endpoint knows the upload by and its last answer, when the poll ran out of time (a later re-check asks
    the same key: MetaPublisher.recheck_short)."""
    request_id: str | None = None
    last_status: str | None = None


SHORT_CHANNEL = "youtube-shorts"
RECHECK_BY = "status-recheck"   # confirmed_by of a Short row the status re-check wrote (MetaPublisher.recheck_short)
# Operator ruling 2026-12-19, a Short whose newest row is "unknown" or "failed" (MetaPublisher.find_short,
# settle_short, repost_short): the history lookup, Upload-Post's own retry record, and your answer
HISTORY_BY = "history"            # Upload-Post's upload history lists it on YouTube with its link
RETRIED_BY = "status-retried-in"  # the status answer's retried_in names a retry that published it
OPERATOR_BY = "operator"          # you said it is on YouTube
UNSETTLED = ("unknown", "failed")
UNDONE = "undone"                 # a Short row "It's on YouTube" wrote, undone within its Undo time (main)
# A lookup asked on a tap (🔎 Check YouTube Short): Telegram's own short connect time and a short read, so a slow
# Upload-Post never holds the bot's tap threads for minutes; LOOKUP_BUDGET bounds one check's reads in all.
LOOKUP_TIMEOUT = (6, 10)
LOOKUP_BUDGET = 30.0
SHORT_LEASE_PREFIX = "short-lease:"    # one Short action at a time per run (find, settle, undo, repost)
UPLOAD_POLL_TIMEOUT = 900.0            # Upload-Post's wait for an upload's outcome (UploadPostPublisher.poll_timeout)
STATUS_GET_TIMEOUT = 30.0              # the poll's last status read may start just before that wait ends
# The longest Short action is Not there's fresh upload: its lookup, the upload, its poll and that poll's last read,
# with a margin. The lease outlasts it (review round 2, L-b), and a lease a dead process left ends by itself.
SHORT_LEASE_SECONDS = max(2100.0, LOOKUP_BUDGET + UPLOAD_TIMEOUT + UPLOAD_POLL_TIMEOUT + STATUS_GET_TIMEOUT + 240.0)
# The row written before a POST ("upload being sent", "retry being sent") names the process sending it (its pid, its
# creation identity and host). While that process is alive, the upload may still be going, whatever its age or the
# lease; once it is gone, the row is an attempt of unknown outcome (review round 5: an exact bound, not a timer).
# Only when that cannot be told (no sender recorded, another host, an unreadable process) does age decide: the
# upload's own worst case from that row, its POST, its poll and that poll's last read, with a margin of one more
# UPLOAD_TIMEOUT, since that timeout bounds each read, not a slow but steady upload (review round 3, R3-2).
SHORT_SENDING = ("upload being sent", "retry being sent")
SHORT_SENDING_SECONDS = UPLOAD_TIMEOUT + UPLOAD_POLL_TIMEOUT + STATUS_GET_TIMEOUT + UPLOAD_TIMEOUT + 240.0
SHORT_LEASE_RENEW_SECONDS = 60.0       # the action's process renews its lease this often while it runs
SENDING_HERE: set[str] = set()          # the Shorts this process is uploading now, by their request ids
_SENDER: list[dict[str, Any]] = []     # this process's own identity (process_state.identity), read once
RUNNING = ("pending", "queued", "processing", "in_progress", "scheduled")
YOUTUBE_HOSTS = ("youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be")


def _youtube_url(url: Any) -> bool:
    """Whether a link Upload-Post gave is a YouTube address (https or http, a YouTube host)."""
    from urllib.parse import urlparse
    try:
        parts = urlparse(str(url or ""))
    except ValueError:
        return False
    return parts.scheme in ("https", "http") and (parts.hostname or "").lower() in YOUTUBE_HOSTS


def short_request_id(run_id: str, attempt: int = 1) -> str:
    """The Short's request key, sent as request_id and Idempotency-Key (its own: the Reel's would return the Reel's
    upload). A fresh upload after you said the Short is not on YouTube takes a new key, one per attempt
    (run_id:youtube-short:2, :3 ...): the same key would get the old job back from Upload-Post. Audience metrics
    look the Short up by the key its published row records (audience.targets)."""
    return run_id + ":youtube-short" + (f":{attempt}" if attempt > 1 else "")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# rc100: whether a request that can post anything went out of the publish_reel that is running: main tells by it an
# upload that broke before anything was sent (a missing file) from one whose answer is not known.
_WENT_OUT: ContextVar[dict[str, bool] | None] = ContextVar("publisher_went_out", default=None)


@contextlib.contextmanager
def watched_send() -> Iterator[dict[str, bool]]:
    """{"known": MetaPublisher watched its publishers, "went": one of them sent what may post}, as it stands."""
    seen = {"known": False, "went": False}
    token = _WENT_OUT.set(seen)
    try:
        yield seen
    finally:
        _WENT_OUT.reset(token)


def _goes_out() -> None:
    """Called right before a request that can post."""
    if (seen := _WENT_OUT.get()) is not None:
        seen["went"] = True


class UploadPostPublisher:
    says_when_sent = True   # it calls _goes_out
    name = "upload-post"
    platforms = ("facebook", "instagram", "youtube")

    def __init__(self, api_key: str = None, user: str = None, base_url: str = None, facebook_page_id: str = None,
                 poll_interval: float = 10.0, poll_timeout: float = UPLOAD_POLL_TIMEOUT):
        self.api_key = api_key if api_key is not None else config.UPLOAD_POST_API_KEY
        self.user = user if user is not None else config.UPLOAD_POST_USER
        self.base_url = (base_url or config.UPLOAD_POST_BASE_URL).rstrip("/")
        self.facebook_page_id = facebook_page_id if facebook_page_id is not None else config.UPLOAD_POST_FACEBOOK_PAGE_ID
        self.poll_interval = poll_interval
        self.poll_timeout = poll_timeout

    def configured(self) -> bool:
        return is_configured(self.api_key) and is_configured(self.user)

    def _headers(self, idempotency_key: Optional[str] = None) -> Dict[str, str]:
        h = {"Authorization": f"Apikey {self.api_key}"}
        if idempotency_key:
            h["Idempotency-Key"] = idempotency_key
        return h

    def publish(self, envelope: Dict[str, Any]) -> Dict[str, Any]:
        _assert_recovery_unlocked()
        if not self.configured():
            raise NotConfigured("UPLOAD_POST_API_KEY / UPLOAD_POST_USER not set")
        meta, media = envelope["metadata"], envelope["media"]
        if envelope["platforms"] == ["youtube"]:
            return self._publish_youtube(envelope)
        data: List[Tuple[str, str]] = [
            ("user", self.user),
            *[("platform[]", p) for p in envelope["platforms"]],
            # docs.upload-post.com/api/upload-video: Instagram's caption is instagram_title (falls back
            # to title); Facebook's Reel title is facebook_title (falls back to title; max 255 chars,
            # docs .../resources/character-limits) and its text is facebook_description.
            ("title", reel_fields(meta)["title"]),
            ("instagram_title", reel_fields(meta)["caption"]),
            ("facebook_title", reel_fields(meta)["title"]),
            ("facebook_description", reel_fields(meta)["facebook_caption"]),   # its own text (platform_copy)
            ("first_comment", reel_fields(meta)["first_comment"]),
            ("media_type", "REELS"),
            ("share_to_feed", "true"),
            ("facebook_media_type", "REELS"),
            # The AI label needs the Instagram and the Facebook flag: on for the synthetic narration (the setting) and
            # whenever the Reel shows AI media or media whose origin cannot be traced (ai_label.assess_video, QF-65a).
            ("is_ai_generated", "true" if meta["is_ai_generated"] else "false"),
            ("facebook_is_ai_generated", "true" if meta["is_ai_generated"] else "false"),
            ("async_upload", "true"),
            ("request_id", envelope.get("request_id") or envelope["run_id"]),  # a retry names its own key
        ]
        if self.facebook_page_id:
            data.append(("facebook_page_id", self.facebook_page_id))

        def send() -> requests.Response:
            with open(media["video_path"], "rb") as vf, open(media["thumbnail_path"], "rb") as tf:
                _goes_out()
                return requests.post(
                    f"{self.base_url}/upload",
                    headers=self._headers(envelope.get("request_id") or envelope["run_id"]),
                    data=data,
                    files={"video": (Path(media["video_path"]).name, vf, "video/mp4"),
                           "cover_image": (Path(media["thumbnail_path"]).name, tf, "image/jpeg")},
                    timeout=UPLOAD_TIMEOUT,
                )
        # rc100: a connection that broke on the way counted as "failed", and the direct publishers posted it again
        response = self._send_once(send, "Reel")
        body = self._json(response)
        if response.status_code >= 500:
            raise PublishUnknown(f"Upload-Post server error {response.status_code}: {body}")
        if response.status_code >= 400 or not body.get("success"):
            raise PublishFailed(f"Upload-Post rejected the upload ({response.status_code}): {body.get('message') or body}")

        if "results" in body:  # synchronous response
            return self._summarize(body["results"], body)
        request_id = body.get("request_id") or envelope["run_id"]
        return self._poll(request_id)

    def _publish_youtube(self, envelope: Dict[str, Any]) -> Dict[str, Any]:
        """The 16:9 documentary to YouTube (docs.upload-post.com/api/upload-video, YouTube fields): the
        YouTube title (100 characters), description, tags, Education category, the AI-content disclosure,
        not made for kids, and the 16:9 thumbnail as a file (2 MB maximum; needs a verified channel)."""
        meta, media = envelope["metadata"], envelope["media"]
        yt = youtube_fields(meta)
        data: List[Tuple[str, str]] = [
            ("user", self.user), ("platform[]", "youtube"),
            ("title", yt["title"]),
            ("youtube_title", yt["title"]),
            ("youtube_description", yt["description"]),
            *[("tags[]", tag) for tag in yt["tags"]],
            ("categoryId", "27"),  # Education
            ("privacyStatus", config.YOUTUBE_PRIVACY),
            ("selfDeclaredMadeForKids", "false"),
            ("containsSyntheticMedia", "true" if meta["is_ai_generated"] else "false"),
            ("defaultLanguage", "en"), ("defaultAudioLanguage", "en"),
            ("async_upload", "true"), ("request_id", envelope["run_id"]),
        ]
        files = {}
        handles = []
        try:
            video = open(media["video_path"], "rb")
            handles.append(video)
            _goes_out()
            files["video"] = (Path(media["video_path"]).name, video, "video/mp4")
            thumb = Path(media["thumbnail_path"])
            if thumb.is_file() and thumb.stat().st_size <= 2 * 1024 * 1024:
                handle = open(thumb, "rb")
                handles.append(handle)
                files["thumbnail"] = (thumb.name, handle, "image/jpeg")
            else:
                log.warning("YouTube thumbnail missing or over 2 MB (%s); YouTube will pick a frame.", thumb.name)
            response = requests.post(f"{self.base_url}/upload", headers=self._headers(envelope["run_id"]),
                                     data=data, files=files, timeout=1800)
        except requests.RequestException as e:
            if _never_sent(e):
                raise PublishFailed(f"Could not connect to Upload-Post: {e}") from e
            raise PublishUnknown(f"Upload-Post gave no answer after the YouTube upload was sent: {e}") from e
        finally:
            for handle in handles:
                handle.close()
        body = self._json(response)
        if response.status_code >= 500:
            raise PublishUnknown(f"Upload-Post server error {response.status_code}: {body}")
        if response.status_code >= 400 or not body.get("success"):
            raise PublishFailed(f"Upload-Post rejected the YouTube upload ({response.status_code}): {body.get('message') or body}")
        if "results" in body:
            return self._summarize(body["results"], body)
        return self._poll(body.get("request_id") or envelope["run_id"])

    def short_request(self, envelope: dict[str, Any]) -> tuple[list[tuple[str, str]], Path]:
        """(the form fields of the Short's upload, its caption file's path, sent when it exists). An envelope marked
        "short_private" (private first, src/short_upload.py) is uploaded as private, whatever the setting, and without
        its first comment: YouTube takes no comment on a private video."""
        meta, media = envelope["metadata"], envelope["media"]
        key = envelope.get("short_request_id") or short_request_id(envelope["run_id"])
        private = bool(envelope.get("short_private"))
        short = youtube_short_fields(meta)
        data: List[Tuple[str, str]] = [
            ("user", self.user), ("platform[]", "youtube"),
            ("title", short["title"]), ("youtube_title", short["title"]),
            ("youtube_description", short["description"]),
            *[("tags[]", t) for t in short["tags"]],
            ("categoryId", "27"),  # Education
            ("privacyStatus", "private" if private else config.YOUTUBE_SHORTS_PRIVACY),
            ("selfDeclaredMadeForKids", "false"),
            ("containsSyntheticMedia", "true" if meta["is_ai_generated"] else "false"),
            ("defaultLanguage", "en"), ("defaultAudioLanguage", "en"),
            ("async_upload", "true"), ("request_id", key),
        ]
        if short["first_comment"] and not private:   # its own (platform_copy.platform_first_comments)
            data.append(("youtube_first_comment", short["first_comment"]))
        # Our own captions, word for word (YouTube's automatic ones misspell names): Upload-Post attaches the file
        # through the YouTube Captions API once the video is processed (docs.upload-post.com/api/upload-video,
        # youtube_subtitle_file; operator, 2026-10-27).
        srt = Path(media["video_path"]).with_suffix(".srt")
        if srt.is_file():
            data += [("youtube_subtitle_language", "en"), ("youtube_subtitle_name", "English")]
        return data, srt

    def publish_short(self, envelope: Dict[str, Any]) -> Dict[str, Any]:
        """The approved 9:16 Reel to YouTube. YouTube makes a vertical video of 3 minutes or less a Short
        by itself (no flag exists); its cover follows once it is processed (src/short_cover.py). Its own
        idempotency key: reusing the Reel's would return the Reel's upload instead of making this one."""
        _assert_recovery_unlocked()
        if not self.configured():
            raise NotConfigured("UPLOAD_POST_API_KEY / UPLOAD_POST_USER not set")
        media = envelope["media"]
        key = envelope.get("short_request_id") or short_request_id(envelope["run_id"])   # a fresh upload: its own key
        data, srt = self.short_request(envelope)
        try:
            with open(media["video_path"], "rb") as vf, (open(srt, "rb") if srt.is_file() else contextlib.nullcontext()) as sf:
                files = {"video": (Path(media["video_path"]).name, vf, "video/mp4")}
                if sf is not None:
                    files["youtube_subtitle_file"] = (srt.name, sf, "text/plain")
                response = requests.post(f"{self.base_url}/upload", headers=self._headers(key), data=data,
                                         files=files, timeout=UPLOAD_TIMEOUT)
        except requests.ConnectionError as e:
            raise PublishFailed(f"Could not connect to Upload-Post: {e}") from e
        except requests.Timeout as e:
            raise PublishUnknown(f"Upload-Post timed out after the Short's upload started: {e}") from e
        body = self._json(response)
        if response.status_code >= 500:
            unknown = PublishUnknown(f"Upload-Post server error {response.status_code}: {body}")
            unknown.said = (f"Upload-Post server error {response.status_code}: "  # type: ignore[attr-defined]
                            f"{upload_post_said(body)}")
            raise unknown
        if response.status_code >= 400 or not body.get("success"):
            error = PublishFailed(f"Upload-Post rejected the Short ({response.status_code}): "
                                  f"{body.get('message') or body}")
            error.said = upload_post_said(body)  # type: ignore[attr-defined]
            error.answer = body  # type: ignore[attr-defined]
            raise error
        if "results" in body:
            return self._summarize(body["results"], body)
        return self._poll(body.get("request_id") or key)

    def set_youtube_thumbnail(self, video_id: str, image: Path) -> Dict[str, Any]:
        """A custom thumbnail for a published YouTube video or Short (Upload-Post's youtube/thumbnail endpoint:
        JPG/PNG at most 2 MB, 1080x1920 recommended for a Short, verified channel required). Best-effort:
        returns {"set": bool, "error": str|None, "status": the HTTP status}, and "pending" when YouTube still processes
        the video (HTTP 202: Upload-Post sets the cover then, so it is not set yet); never raises (operator, 2026-10-24: the first Short had none). Since 3
        November 2026 YouTube shows a Short's on the Shorts tab too. A bigger file is sent as a smaller copy
        (_thumbnail_file)."""
        image = Path(image)
        if not image.is_file():
            return {"set": False, "error": "thumbnail file missing"}
        try:
            with _thumbnail_file(image) as sent, open(sent, "rb") as handle:
                response = requests.post(f"{self.base_url}/uploadposts/youtube/thumbnail", headers=self._headers(),
                                         data=[("user", self.user), ("video_id", video_id)],
                                         files={"thumbnail": (image.name, handle, "image/jpeg")}, timeout=300)
        except requests.RequestException as e:
            return {"set": False, "error": f"could not reach Upload-Post: {e}"}
        except (OSError, ValueError) as e:   # it cannot be read as a picture, or no quality fits
            return {"set": False, "error": f"thumbnail over 2 MB, and no smaller copy could be made: {e}"[:300]}
        body, status = self._json(response), response.status_code
        if status < 400 and (status == 202 or body.get("pending")):
            return {"set": False, "pending": True, "error": None, "status": status}
        if status < 400 and body.get("success"):
            return {"set": True, "error": None, "thumbnails": body.get("thumbnails")}
        return {"set": False, "status": status,
                "error": f"HTTP {status}: {body.get('error') or body.get('message') or body}"[:300]}

    def publish_photos(self, kind: str, photos: List[str], caption: str, platforms: List[str], key: str,
                       alt_texts: Optional[List[str]] = None, first_comment: str = "",
                       ai_generated: bool = False) -> Dict[str, Any]:
        _assert_recovery_unlocked()
        """A carousel (several photos, one post) or a photo card (kind="fb_photo", one photo).
        Docs: docs.upload-post.com/api/upload-photo/.
        A carousel's `alt_texts` (one per photo, in order) go as instagram_alt_text / facebook_alt_text, each a
        JSON list (the documented per-photo form; at most 1,000 characters an item). Its
        `first_comment` goes as each platform's own <platform>_first_comment (a failed first comment never
        fails the post, Upload-Post reports it under `warnings`). `ai_generated`: Instagram's AI label
        (is_ai_generated, documented for photos and carousels, the whole post; QF-65a). Facebook photo posts take no
        AI label (Upload-Post's AI-labelling guide: a no-op there), so MetaPublisher.publish_photos sends them no
        AI media."""
        if not self.configured():
            raise NotConfigured("UPLOAD_POST_API_KEY / UPLOAD_POST_USER not set")
        data: List[Tuple[str, str]] = [("user", self.user), *[("platform[]", p) for p in platforms],
                                       ("async_upload", "true"), ("request_id", key)]
        if ai_generated:
            data.append(("is_ai_generated", "true"))
        # On Facebook a carousel is a multi-photo post (Pages have no organic swipe carousel). It is not sent
        # facebook_no_story: Upload-Post documents it only as "do not publish a story from this post", and the
        # Graph field it mirrors (no_story) suppresses the post's feed and timeline story, which would keep the
        # carousel out of followers' feeds (operator review, 2026-10-25).
        data += [("title", caption), ("description", caption)]
        alts = [str(a or "").strip()[:1000] for a in (alt_texts or [])]
        if len(alts) == len(photos) and all(alts):
            data += [(f"{p}_alt_text", json.dumps(alts, ensure_ascii=False)) for p in platforms
                     if p in ("instagram", "facebook")]
        if first_comment.strip():
            data += [(f"{p}_first_comment", first_comment.strip()) for p in platforms]
        if self.facebook_page_id:
            data.append(("facebook_page_id", self.facebook_page_id))

        def send() -> requests.Response:
            handles = [open(p, "rb") for p in photos]
            try:
                return requests.post(
                    f"{self.base_url}/upload_photos", headers=self._headers(key), data=data,
                    files=[("photos[]", (Path(p).name, h, "image/jpeg")) for p, h in zip(photos, handles, strict=True)],
                    timeout=UPLOAD_TIMEOUT)
            finally:
                for h in handles:
                    h.close()
        if kind in ("fb_photo", "fb_gallery"):   # held to TikTok's rule: never sent twice (cand14 review S3)
            what = "photo card" if kind == "fb_photo" else "gallery"
            body = self._answer_once(self._send_once(send, what), what)
            if "results" in body:
                return self._summarize(body["results"], body)
            return self._poll(body.get("request_id") or key)
        # Carousels keep their rule for now (a follow-up row): the same key sent again after a timeout
        response = None
        for attempt in (1, 2):  # same Idempotency-Key on retry, as for Reels
            handles = [open(p, "rb") for p in photos]
            try:
                response = requests.post(
                    f"{self.base_url}/upload_photos", headers=self._headers(key), data=data,
                    files=[("photos[]", (Path(p).name, h, "image/jpeg")) for p, h in zip(photos, handles)],
                    timeout=UPLOAD_TIMEOUT)
                break
            except requests.ConnectionError as e:
                if attempt == 2:
                    raise PublishFailed(f"Could not connect to Upload-Post: {e}") from e
            except requests.Timeout as e:
                if attempt == 2:
                    raise PublishUnknown(f"Upload-Post timed out after upload started: {e}") from e
            finally:
                for h in handles:
                    h.close()
            log.warning("Upload-Post photo request failed (attempt %d); retrying with the same idempotency key.", attempt)

        body = self._json(response)
        if response.status_code >= 500:
            raise PublishUnknown(f"Upload-Post server error {response.status_code}: {body}")
        if response.status_code >= 400 or not body.get("success"):
            raise PublishFailed(f"Upload-Post rejected the {kind} ({response.status_code}): {body.get('message') or body}")
        if "results" in body:
            return self._summarize(body["results"], body)
        return self._poll(body.get("request_id") or key)

    def publish_text(self, text: str, key: str) -> dict[str, Any]:
        """A text post on the Facebook Page (QF-151): Upload-Post's upload_text, facebook_page_id required (the
        verified vendor facts of FIRST-RELEASE-2026-12-05). The text goes as "title", the field upload_text posts;
        no link, no image, no AI flag (text takes none). Same outcome rules and idempotency key as the photo posts."""
        _assert_recovery_unlocked()
        if not self.configured():
            raise NotConfigured("UPLOAD_POST_API_KEY / UPLOAD_POST_USER not set")
        if not self.facebook_page_id:
            raise NotConfigured("UPLOAD_POST_FACEBOOK_PAGE_ID not set (a Facebook text post needs the Page)")
        data = text_request(self.user, self.facebook_page_id, text, key)
        response = self._send_once(lambda: requests.post(f"{self.base_url}/upload_text", headers=self._headers(key),
                                                         data=data, timeout=120), "text post")
        body = self._answer_once(response, "text post")
        if "results" in body:
            return self._summarize(body["results"], body)
        return self._poll(body.get("request_id") or key)

    @staticmethod
    def _send_once(send: Callable[[], requests.Response], what: str) -> requests.Response:
        """One request that is never sent twice (review QF-152 B2/B3; cand14 review S3 for the text post and photo
        card): only a connection that was never made (nothing sent: _never_sent) is tried once more, and fails after
        two; a timeout, a dropped or reset connection, anything else once the request may have gone out, is unknown at
        once (you check the platform and say whether it posted)."""
        for attempt in (1, 2):
            try:
                return send()
            except requests.RequestException as e:
                if not _never_sent(e):
                    raise PublishUnknown(f"Upload-Post gave no answer after the {what} upload was sent: {e}") from e
                if attempt == 2:
                    raise PublishFailed(f"Could not connect to Upload-Post: {e}") from e
            log.warning("Upload-Post %s connection failed before sending (attempt %d); trying once more.", what,
                        attempt)
        raise PublishFailed("Could not connect to Upload-Post")   # not reached: the loop returns or raises

    def _answer_once(self, response: requests.Response, what: str) -> dict[str, Any]:
        """The answer to a _send_once request: a server error, or an answer that does not say (no success flag, a
        gateway page), may have posted: unknown. Only an explicit rejection (a 4xx, or success false with a reason)
        is failed."""
        body = self._json(response)
        if response.status_code >= 500:
            raise PublishUnknown(f"Upload-Post server error {response.status_code}: {body}")
        if response.status_code >= 400 or (body.get("success") is False and (body.get("message") or body.get("error"))):
            why = body.get("message") or body.get("error") or body
            raise PublishFailed(f"Upload-Post rejected the {what} ({response.status_code}): {why}")
        if not body.get("success"):   # an answer that does not say: it may have posted
            raise PublishUnknown(f"Upload-Post's answer to the {what} upload could not be read "
                                 f"({response.status_code})")
        return body

    def publish_tiktok(self, video_path: str, fields: list[tuple[str, str]], key: str) -> dict[str, Any]:
        """The approved Reel to TikTok (QF-152): Upload-Post's upload endpoint with the fields of tiktok_request (the
        TikTok caption, privacy_level, post_mode, is_aigc). Never sent twice (review QF-152 B2, B3): only a connection
        that was never made (nothing sent) is tried once more; a timeout, a dropped or reset connection, a server error
        or an answer that cannot be read, once the request may have gone out, is unknown at once (you check TikTok and
        say whether it posted). Only an explicit rejection (a 4xx, or an answer saying success false with a reason, e.g.
        tiktok_privacy_unavailable) is failed."""
        _assert_recovery_unlocked()
        if not self.configured():
            raise NotConfigured("UPLOAD_POST_API_KEY / UPLOAD_POST_USER not set")
        data = [("user", self.user), *fields]

        def send() -> requests.Response:
            with open(video_path, "rb") as vf:
                return requests.post(f"{self.base_url}/upload", headers=self._headers(key), data=data,
                                     files={"video": (Path(video_path).name, vf, "video/mp4")}, timeout=UPLOAD_TIMEOUT)
        body = self._answer_once(self._send_once(send, "TikTok"), "TikTok")
        if "results" in body:
            return self._summarize(body["results"], body)
        return self._poll(body.get("request_id") or key)

    def tiktok_privacy_options(self) -> list[str]:
        """The privacy levels the connected TikTok account offers (GET uploadposts/tiktok/settings,
        privacy_level_options). Raises PublishFailed when they cannot be read: nothing is posted on a guess. Fails
        closed (review QF-152 S2): an answer that says success false or carries an error; several different option
        lists unless exactly one belongs to our user; values that are not TikTok's level names (they are dropped, and
        none left is a failure). "Offered" is the creator's own list: it does not promise that an unaudited client may
        post at that level (TikTok then rejects the upload, which is failed with its reason)."""
        if not self.configured():
            raise NotConfigured("UPLOAD_POST_API_KEY / UPLOAD_POST_USER not set")
        try:
            response = requests.get(f"{self.base_url}/uploadposts/tiktok/settings", headers=self._headers(),
                                    params={"user": self.user}, timeout=30)
        except requests.RequestException as e:
            raise PublishFailed(f"could not reach Upload-Post: {e}") from e
        body = self._json(response)
        if not isinstance(body, dict):   # a list, a string, an unreadable body (review round 4, F1a)
            raise PublishFailed(f"Upload-Post's TikTok settings answer is not a record (HTTP {response.status_code})")
        error = _find_error(body)
        if response.status_code >= 400 or body.get("success") is False or error:   # an error anywhere (F1b)
            raise PublishFailed(f"Upload-Post did not give the account's TikTok settings (HTTP "
                                f"{response.status_code}: {error or body.get('message') or 'no answer'})")
        found, several = _option_lists(body, self.user)
        if len(found) != 1:
            raise PublishFailed("Upload-Post's TikTok settings name several accounts' privacy_level_options and none "
                                "for this account alone" if several else
                                "Upload-Post's TikTok settings name no privacy_level_options for this account")
        levels = [x if isinstance(x, str) else x.get("value") if isinstance(x, dict) else None for x in found[0]]
        levels = [x for x in levels if x in config.TIKTOK_PRIVACY_LEVELS]
        if not levels:
            raise PublishFailed("Upload-Post's TikTok settings name no privacy level TikTok defines")
        return levels

    @staticmethod
    def _json(resp: requests.Response) -> Dict[str, Any]:
        try:
            return resp.json()
        except ValueError:
            return {"raw": resp.text[:500]}

    def _status(self, request_id: str, timeout: Any = 30) -> dict[str, Any]:
        """One GET of Upload-Post's status endpoint for an upload (it sends nothing); raises RequestException."""
        body = self._json(requests.get(f"{self.base_url}/uploadposts/status", headers=self._headers(),
                                       params={"request_id": request_id}, timeout=timeout))
        return body if isinstance(body, dict) else {}

    def _poll(self, request_id: str) -> Dict[str, Any]:
        deadline = time.monotonic() + self.poll_timeout
        last: Dict[str, Any] = {}
        while time.monotonic() < deadline:
            time.sleep(self.poll_interval)
            try:
                last = self._status(request_id)
            except requests.RequestException as e:
                log.warning("Upload-Post status poll failed: %s", e)
                continue
            status = last.get("status")
            log.info("Upload-Post status: %s (%s/%s)", status, last.get("completed"), last.get("total"))
            if status in ("completed", "failed"):
                return self._summarize(last.get("results", []), last)
        error = PublishUnknown(f"Upload-Post did not finish within {self.poll_timeout:.0f}s "
                               f"(last: {last.get('status')})")
        error.request_id, error.last_status = request_id, last.get("status")
        raise error

    def upload_status(self, request_id: str) -> dict[str, Any] | None:
        """A later read of an upload's outcome (stability row D): the one status GET _poll makes, never an upload.
        Its answer is read as _poll reads it: "completed" or "failed" gives the outcome (_summarize: published, or
        PublishFailed with Upload-Post's own reason); any other status, an answer whose results cannot be read (no
        platform, not records) or no answer gives None (still unknown)."""
        if not self.configured():
            raise NotConfigured("UPLOAD_POST_API_KEY / UPLOAD_POST_USER not set")
        try:
            body = self._status(request_id)
        except requests.RequestException as e:
            log.warning("Upload-Post status re-check of %s failed: %s", request_id, e)
            return None
        log.info("Upload-Post status re-check of %s: %s", request_id, body.get("status"))
        if body.get("status") not in ("completed", "failed"):
            return None
        try:
            return self._summarize(body.get("results") or [], body)
        except PublishFailed as e:   # its words and a daily limit's reset kept (review round 1, R1)
            again = PublishFailed(f"Upload-Post says the upload failed: {_status_reason(body)}")
            again.said = getattr(e, "said", None) or _status_reason(body)  # type: ignore[attr-defined]
            again.retry_after = getattr(e, "retry_after", None) or daily_limit_until(body)  # type: ignore[attr-defined]
            raise again from e
        except (KeyError, TypeError, AttributeError, ValueError) as e:   # a malformed answer is no answer
            log.warning("Upload-Post status re-check of %s: its answer could not be read (%r)", request_id, e)
            return None

    def status_answer(self, request_id: str, timeout: Any = LOOKUP_TIMEOUT) -> dict[str, Any] | None:
        """The status endpoint's answer for an upload, as it is (its results with any retried_in, its retries), or
        None when it could not be read. Read only (docs.upload-post.com/api/upload-status). A short timeout: it is
        asked on a tap. Review round 2 (N1): only a documented answer is one. The documented "no such upload" (HTTP
        404 with status "not_found") gives {"status": "not_found"}; any other HTTP error (a gateway page, a 429, a
        5xx), an answer that is not JSON, or one with no status gives None: it says nothing about the upload."""
        if not self.configured():
            raise NotConfigured("UPLOAD_POST_API_KEY / UPLOAD_POST_USER not set")
        try:
            response = requests.get(f"{self.base_url}/uploadposts/status", headers=self._headers(),
                                    params={"request_id": request_id}, timeout=timeout)
        except requests.RequestException as e:
            log.warning("Upload-Post status of %s could not be read: %s", request_id, e)
            return None
        code = getattr(response, "status_code", 200)
        body = self._json(response)
        status = str(body.get("status") or "").lower() if isinstance(body, dict) else ""
        if code == 404 and status == "not_found":
            return {"status": "not_found"}
        if code >= 400 or not status or "raw" in body:
            log.warning("Upload-Post status of %s: no usable answer (HTTP %s)", request_id, code)
            return None
        return body

    def upload_history(self, request_id: str, around: datetime | None = None,
                       timeout: Any = LOOKUP_TIMEOUT) -> dict[str, list] | None:
        """Upload-Post's upload history for one request (GET uploadposts/history?request_id=,
        docs.upload-post.com/api/upload-history): {"history": [...], "in_progress": [...]}, each item a record with
        platform, success, post_url, platform_post_id, request_id. `around`: when the upload was sent; the window asked
        is that day less one through 59 days later (the endpoint takes at most 2 months). None when it could not be
        read (no answer, an error, an answer that is not the documented record). Read only: it never uploads."""
        if not self.configured():
            raise NotConfigured("UPLOAD_POST_API_KEY / UPLOAD_POST_USER not set")
        params: dict[str, Any] = {"request_id": request_id, "limit": 50}
        if around is not None:
            from datetime import timedelta
            start = (around.astimezone(UTC) - timedelta(days=1)).date()
            params.update(start=start.isoformat(), end=(start + timedelta(days=59)).isoformat())
        try:
            response = requests.get(f"{self.base_url}/uploadposts/history", headers=self._headers(), params=params,
                                    timeout=timeout)
        except requests.RequestException as e:
            log.warning("Upload-Post history of %s could not be read: %s", request_id, e)
            return None
        body = self._json(response)
        if getattr(response, "status_code", 200) >= 400 or not isinstance(body, dict) \
                or not isinstance(body.get("history"), list):
            log.warning("Upload-Post history of %s: no usable answer (HTTP %s)", request_id,
                        getattr(response, "status_code", "?"))
            return None
        return {key: [item for item in (body.get(key) or []) if isinstance(item, dict)]
                for key in ("history", "in_progress")}

    def retry_request(self, request_id: str) -> dict[str, Any]:
        """Upload-Post's Retry for an upload (POST uploadposts/posts/retry, docs.upload-post.com/api/retry-post): it
        re-sends only the platforms that failed, under a new request_id. Sent once (_send_once). Returns
        {"outcome": "retrying", "request_id": <new>}, {"outcome": "nothing_to_retry", "published_in": {...}} (409: no
        platform failed, or an earlier retry published them; its platform keys lower-cased), {"outcome":
        "not_finished"} (409 job_not_finished), {"outcome": "not_found", "error": ...} (a documented 404: no upload
        for that id, or retry_media_expired) or {"outcome": "unexplained_404"} (any other 404). Another refusal raises
        PublishFailed (nothing was re-sent); a server error or an answer that cannot be read raises PublishUnknown (a
        retry may have started)."""
        _assert_recovery_unlocked()
        if not self.configured():
            raise NotConfigured("UPLOAD_POST_API_KEY / UPLOAD_POST_USER not set")
        response = self._send_once(lambda: requests.post(
            f"{self.base_url}/uploadposts/posts/retry", headers=self._headers(), json={"request_id": request_id},
            timeout=60), "Short retry")
        body = self._json(response)
        body = body if isinstance(body, dict) else {}
        code, status = body.get("error_code"), response.status_code
        if status == 409 and code == "nothing_to_retry":
            published = body.get("published_in")
            return {"outcome": "nothing_to_retry",   # platform names as Upload-Post wrote them, keys lower-cased
                    "published_in": {str(k).lower(): str(v) for k, v in published.items() if v}
                    if isinstance(published, dict) else {}}
        if status == 409 and code == "job_not_finished":
            return {"outcome": "not_finished", "error": str(body.get("error") or code)[:300]}
        if status == 404:
            said = str(body.get("error") or body.get("message") or "")
            # Documented: error_code retry_media_expired, or "no upload found for the given identifier". Any other
            # 404 (a gateway page, another code) says nothing about the upload: never a reason to upload again.
            documented = code == "retry_media_expired" or (
                not code and body.get("success") is False and "no upload found" in said.lower())
            return {"outcome": "not_found" if documented else "unexplained_404",
                    "error": str(code or said or body.get("raw") or "no such upload")[:300]}
        if status >= 500:
            unknown = PublishUnknown(f"Upload-Post server error {status} on the retry: {_status_reason(body)}")
            unknown.said = f"Upload-Post server error {status}: {upload_post_said(body)}"  # type: ignore[attr-defined]
            raise unknown
        if status >= 400 or body.get("success") is False:
            refused = PublishFailed(f"Upload-Post refused the retry ({status}): {code or upload_post_said(body)}"[:400])
            refused.said = f"{status}: {code or upload_post_said(body)}"[:300]  # type: ignore[attr-defined]
            raise refused
        if not body.get("success") or not body.get("request_id"):
            raise PublishUnknown(f"Upload-Post's answer to the retry could not be read ({status})")
        return {"outcome": "retrying", "request_id": str(body["request_id"])}

    def poll(self, request_id: str) -> dict[str, Any]:
        """Waits for an upload's outcome as an upload does (_poll): published, or PublishFailed / PublishUnknown."""
        return self._poll(request_id)

    @staticmethod
    def _summarize(results: Any, raw: Dict[str, Any]) -> Dict[str, Any]:
        if isinstance(results, dict):  # sync form: {"instagram": {...}, ...}
            results = [{"platform": k, **v} for k, v in results.items()]
        live = [r for r in results if r.get("success") and not r.get("skipped")]
        skipped = [r for r in results if r.get("skipped")]
        failed = [r for r in results if not r.get("success") and not r.get("skipped")]
        if live and not failed:
            return {"status": "published", "post_urls": {r["platform"]: r.get("post_url") or r.get("url") for r in live},
                    "skipped": [r["platform"] for r in skipped], "raw": raw}
        if live and failed:
            # The failed platform's own reason travels with the outcome (2026-10-24: only
            # "failed=['instagram']" was kept and the cause was lost), and the record lets a retry target it.
            reasons = {r["platform"]: platform_words(r) or "no reason given" for r in failed}
            why = "; ".join(f"{p}: {reason}" for p, reason in reasons.items())
            error = PublishUnknown(f"Partial publish: ok={[r['platform'] for r in live]} failed={list(reasons)} ({why})")
            error.failed = reasons  # type: ignore[attr-defined]
            error.ok = {r["platform"]: r.get("post_url") or r.get("url") for r in live}  # type: ignore[attr-defined]
            raise error
        # Its own words, never its record (rc88: the record names the account's e-mail address)
        error = PublishFailed(f"Upload-Post reported no successful platform: {upload_post_said(raw)}")
        error.said = upload_post_said(raw)  # type: ignore[attr-defined]
        error.retry_after = daily_limit_until(raw)  # type: ignore[attr-defined]
        error.answer = raw  # type: ignore[attr-defined]
        raise error


def _results(body: Any) -> list[dict[str, Any]]:
    results = body.get("results") or [] if isinstance(body, dict) else []
    if isinstance(results, dict):
        results = [{"platform": k, **v} for k, v in results.items() if isinstance(v, dict)]
    return [r for r in results if isinstance(r, dict)] if isinstance(results, list) else []


_ADDRESS = re.compile(r"(?:https?://|www\.)[^\s)\]>]*[^\s)\]>.,;:!?]|[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# What a removed link or address leaves: "(see )", "; see .", "()"
_LEFT_OVER = re.compile(r"\s*\((?:\s*(?:see|at|visit|via|from|to)\b)?\W*\)|[;,]?\s*\b(?:see|visit|via)\s*(?=[.;,)]|$)|"
                        r"\s+(?=[.,;:])", re.IGNORECASE)


def platform_words(record: Any) -> str:
    """A record's own reason (its error_message, message, error or detail) in plain words: its first two sentences
    (the cause is often the second: "Media upload failed. The aspect ratio is not supported."), with no link or
    e-mail address (the account's is in the same record), at most 300 characters."""
    from .telegram_pages import SENTENCE_END
    if not isinstance(record, dict):
        return ""
    text = next((str(record[k]) for k in ("error_message", "message", "error", "detail")
                 if isinstance(record.get(k), str) and record[k].strip()), "")
    text = " ".join(_LEFT_OVER.sub("", _ADDRESS.sub("", text)).split())
    # a sentence that was only its link ("Visit www.x.com/help.") leaves its point behind: dropped (round 2)
    text = re.sub(r"(^|[.!?])(?:\s*[.!?,;:])+", r"\1", text).strip()
    ends = [m.end() for m in SENTENCE_END.finditer(text + " ")]
    return (text[:ends[1]] if len(ends) > 2 else text).strip()[:300]


def upload_post_said(body: Any) -> str:
    """Upload-Post's own words for an answer, as plain text (review round 3, R3-3): each failed platform's reason
    (rc88: its error_message, where YouTube's refusal is said), else its message or error field, else each platform's,
    else its status. Never a dump of the record."""
    if not isinstance(body, dict):
        return "no reason given"
    results = _results(body)
    failed = [f"{r.get('platform') or '?'}: {platform_words(r)}" for r in results
              if r.get("success") is False and platform_words(r)]
    each = [f"{r.get('platform') or '?'}: {platform_words(r)}" for r in results if platform_words(r)]
    status = body.get("status")
    said = "; ".join(failed) or platform_words(body) or "; ".join(each) or (
        f"status {status}" if isinstance(status, str) and status.strip() else "no reason given")
    return said[:300]


DAILY_LIMIT_CODE = "youtube_project_daily_upload"   # Upload-Post's Google Cloud project is out of YouTube uploads


def _named_reset(text: Any) -> float | None:
    """The UTC time a daily-limit text of Upload-Post names ("resets at midnight Pacific Time (2026-12-23 08:00
    UTC)"), or None."""
    named = re.search(r"(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2})\s*UTC", str(text or ""))
    try:
        return datetime.fromisoformat(f"{named[1]}T{named[2]}+00:00").timestamp() if named else None
    except ValueError:
        return None


def with_reset(said: dict[str, Any]) -> dict[str, Any]:
    """A Short row's payload with the limit's reset (retry_after). A row from before rc88 has it only in the text of
    Upload-Post's answer, kept in "error" (rc89)."""
    error = str(said.get("error") or "")
    if said.get("retry_after") or DAILY_LIMIT_CODE not in error:
        return said
    until = _named_reset(error)
    return dict(said, retry_after=until) if until else said


def daily_limit_until(body: Any, now: float | None = None) -> float | None:
    """When a YouTube refusal for the daily upload limit of Upload-Post's project ends (rc88, production 22 Dec: a
    retry before then fails again): the UTC time its error_message names, else the first midnight Pacific Time after
    the refusal (its upload_timestamp when the answer carries one, else `now`), the reset it documents. None for any
    other answer."""
    from datetime import time as clock
    from datetime import timedelta
    from zoneinfo import ZoneInfo
    for r in _results(body):
        if not str(r.get("error_code") or "").startswith(DAILY_LIMIT_CODE):
            continue
        if named := _named_reset(r.get("error_message")):
            return named
        pacific = ZoneInfo("America/Los_Angeles")
        refused = _when(r.get("upload_timestamp") or (body.get("upload_timestamp") if isinstance(body, dict) else None))
        today = datetime.fromtimestamp(refused or (time.time() if now is None else now), pacific).date()
        return datetime.combine(today + timedelta(days=1), clock(0), tzinfo=pacific).timestamp()
    return None


def _when(value: Any) -> float | None:
    """Epoch seconds of a stored time (epoch seconds, or ISO text; naive is UTC), or None when it cannot be read."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value) / (1000 if value > 1e12 else 1)
    try:
        at = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return (at if at.tzinfo else at.replace(tzinfo=UTC)).timestamp()


def short_retry_after(payloads: list[dict[str, Any]], now: float | None = None) -> float | None:
    """The time before which a retry of the Short fails again (a daily-limit refusal its rows recorded), while it is
    still ahead; else None."""
    until = max((float(p.get("retry_after") or 0) for p in payloads if isinstance(p, dict)), default=0.0)
    return until if until > (time.time() if now is None else now) else None


def _refusal(e: Exception) -> dict[str, Any]:
    """What a Short row keeps of a refusal besides its error: Upload-Post's words and its retry time."""
    return {k: v for k, v in (("said", getattr(e, "said", None)), ("retry_after", getattr(e, "retry_after", None)))
            if v}


def short_sender() -> dict[str, Any]:
    """This process, as a row written before a POST names it: its pid, its creation identity (process_state, so a
    reused pid is another process) and its host."""
    if not _SENDER:
        import socket

        from .process_state import identity
        _SENDER.append({"pid": os.getpid(), "pid_started": str(identity(os.getpid()) or ""),
                        "host": socket.gethostname()})
    return dict(_SENDER[0])


def _sender_alive(said: dict[str, Any]) -> bool | None:
    """Whether the process a row names is still running: True when its pid has the creation identity recorded, False
    when that pid is gone or is another process now, None when it cannot be told (no sender recorded, another host,
    an unreadable process)."""
    import socket

    from .process_state import identity
    pid, started = said.get("pid"), str(said.get("pid_started") or "")
    if not isinstance(pid, int) or isinstance(pid, bool) or not started or started == "unknown" \
            or said.get("host") != socket.gethostname():
        return None
    now = identity(pid)
    if now is None:
        return False
    return None if now == "unknown" else str(now) == started


def short_still_sending(status: Any, said: Any, created_at: Any, now: float | None = None) -> bool:
    """Whether a Short row is one written before a POST (SHORT_SENDING) whose upload may still be going: while the
    process sending it is alive, whatever its age or the lease (review round 5), and not once that process is gone
    or the action that wrote it ended unanswered ("ended").
    Only when that cannot be told, while it is younger than SHORT_SENDING_SECONDS (review round 3, R3-2); an
    unreadable time then counts as young: it fails toward sending nothing."""
    if status != "unknown" or not isinstance(said, dict) or said.get("last_status") not in SHORT_SENDING \
            or said.get("ended"):
        return False
    alive = _sender_alive(said)
    if alive is not None:
        return alive
    try:
        at = datetime.fromisoformat(str(created_at))
        at = at if at.tzinfo else at.replace(tzinfo=UTC)
    except (TypeError, ValueError):
        return True
    return (time.time() if now is None else now) - at.timestamp() < SHORT_SENDING_SECONDS


def short_sending_since(rows: list[dict[str, Any]]) -> tuple[str, bool] | None:
    """(when it was written, whether only its age decides) for the newest Short row written before a POST that may
    still be going (short_rows' rows), or None."""
    return next(((str(r.get("created_at") or "unknown"), _sender_alive(r.get("said") or {}) is None)
                 for r in reversed(rows)
                 if short_still_sending(r.get("status"), r.get("said"), r.get("created_at"))), None)


def _status_reason(body: dict[str, Any]) -> str:
    """Upload-Post's own words for a failed upload: each platform's error, else the answer's message."""
    said = [f"{r.get('platform', '?')}: {platform_words(r)}" for r in _results(body) if platform_words(r)]
    return ("; ".join(said) or platform_words(body) or "no reason given")[:300]


def _bearer(token: str) -> dict[str, str]:
    """A read's token goes in a header, never in the address (token_mask.bearer says why). The posts below keep it
    in their form body as Meta's publishing pages show it: a body is in no address and in no error of the HTTP
    library, and the upload steps carry their own "OAuth" header."""
    from .token_mask import bearer
    return bearer(token)


def _graph_failed(method: str, url: str, status: int, body: Any) -> PublishFailed:
    """A Graph refusal by its numbers alone: Meta's own words may repeat the token (src/token_mask.py)."""
    from .token_mask import meta_tokens, refusal
    error = body.get("error") if isinstance(body, dict) and isinstance(body.get("error"), dict) else {}
    return PublishFailed(f"Graph {method} {meta_tokens(url.split('?')[0])}: {refusal(status, error)}", status=status,
                         code=error.get("code"), subcode=error.get("error_subcode"))


class InstagramGraphPublisher:
    """Instagram Reels via Content Publishing API resumable upload (Facebook Login for Business token)."""

    says_when_sent = True
    name = "instagram-graph"
    platforms = ("instagram",)

    def __init__(self, token: str = None, ig_user_id: str = None, version: str = None,
                 poll_interval: float = 15.0, poll_timeout: float = 600.0):
        self.token = token if token is not None else config.META_ACCESS_TOKEN
        self.ig_user_id = ig_user_id if ig_user_id is not None else config.META_IG_ACCOUNT_ID
        self.version = version or config.META_GRAPH_VERSION
        self.graph = f"https://graph.facebook.com/{self.version}"
        self.poll_interval = poll_interval
        self.poll_timeout = poll_timeout

    def configured(self) -> bool:
        return is_configured(self.token) and is_configured(self.ig_user_id)

    def _call(self, method: str, url: str, timeout: float = 60, **kwargs) -> Dict[str, Any]:
        resp = requests.request(method, url, timeout=timeout, **kwargs)
        try:
            body = resp.json()
        except ValueError:
            body = {"error": {}} if resp.ok else {}      # no JSON: nothing of it is kept
        if not resp.ok or "error" in body:
            raise _graph_failed(method, url, resp.status_code, body)
        return body

    def publish(self, envelope: Dict[str, Any]) -> Dict[str, Any]:
        if not self.configured():
            raise NotConfigured("META_ACCESS_TOKEN / META_IG_ACCOUNT_ID not set")
        _assert_recovery_unlocked()
        if "instagram" not in envelope["platforms"]:
            raise NotConfigured("Instagram not among requested platforms")
        meta, media = envelope["metadata"], envelope["media"]
        video_path = Path(media["video_path"])

        # Steps 1-3 can fail without anything being posted.
        try:
            container = self._call("POST", f"{self.graph}/{self.ig_user_id}/media", data={
                "media_type": "REELS", "upload_type": "resumable", "caption": meta["caption"],
                "share_to_feed": "true", "access_token": self.token,
                # The AI label (Content Publishing API, is_ai_generated on the container; QF-65a)
                "is_ai_generated": "true" if meta.get("is_ai_generated", True) else "false",
            })
            container_id = container["id"]
            upload_uri = container.get("uri") or f"https://rupload.facebook.com/ig-api-upload/{self.version}/{container_id}"
            with open(video_path, "rb") as vf:
                self._call("POST", upload_uri, timeout=600, data=vf, headers={
                    "Authorization": f"OAuth {self.token}", "offset": "0", "file_size": str(os.path.getsize(video_path)),
                })
            self._wait_until_ready(container_id)
        except requests.RequestException as e:
            raise PublishFailed(f"Instagram container/upload failed: {e}") from e

        # Step 4 is the point of no return.
        _goes_out()
        try:
            published = self._call("POST", f"{self.graph}/{self.ig_user_id}/media_publish",
                                   data={"creation_id": container_id, "access_token": self.token})
        except (requests.Timeout, requests.ConnectionError) as e:
            raise PublishUnknown(f"media_publish outcome unknown: {e}") from e
        except PublishFailed as e:
            if e.status is not None and e.status >= 500:  # a server error here may still have posted
                raise PublishUnknown(f"media_publish outcome unknown (server error): {e}") from e
            raise
        media_id = published["id"]

        comment_status = "skipped"
        if meta.get("first_comment"):
            try:
                self._call("POST", f"{self.graph}/{media_id}/comments",
                           data={"message": meta["first_comment"], "access_token": self.token})
                comment_status = "posted"
            except Exception as e:
                comment_status = f"failed: {e}"
                log.warning("Reel published but first comment failed: %s", e)

        return {"status": "published", "post_ids": {"instagram": media_id}, "first_comment": comment_status,
                "note": "Facebook not covered by this publisher; cover image uses Instagram's default frame."}

    def _wait_until_ready(self, container_id: str):
        deadline = time.monotonic() + self.poll_timeout
        while time.monotonic() < deadline:
            status = self._call("GET", f"{self.graph}/{container_id}",
                                params={"fields": "status_code,status"}, headers=_bearer(self.token))
            code = status.get("status_code")
            if code == "FINISHED":
                return
            if code in ("ERROR", "EXPIRED"):
                raise PublishFailed(f"Instagram processing {code}")
            time.sleep(self.poll_interval)
        raise PublishFailed("Instagram container not ready in time; it expires unpublished after 24h.")


class FacebookPageReelsPublisher:
    """Facebook Page Reels via the Graph API (developers.facebook.com/docs/video-api/guides/reels-publishing).
    Needs a Page access token with pages_show_list, pages_read_engagement and pages_manage_posts."""

    says_when_sent = True
    name = "facebook-page"
    platforms = ("facebook",)

    def __init__(self, token: str = None, page_id: str = None, version: str = None,
                 poll_interval: float = 10.0, poll_timeout: float = 600.0):
        self._token = token     # None: the Page's own, had from the one token when a call needs it (src/meta_token.py)
        self.page_id = page_id if page_id is not None else config.META_PAGE_ID
        self.version = version or config.META_GRAPH_VERSION
        self.graph = f"https://graph.facebook.com/{self.version}"
        self.poll_interval = poll_interval
        self.poll_timeout = poll_timeout

    @property
    def token(self) -> str:
        from . import meta_token
        return self._token if self._token is not None else meta_token.page_token()

    def configured(self) -> bool:
        """Nothing is asked: whether a Page call can be tried."""
        from . import meta_token
        ready = is_configured(self._token) if self._token is not None else meta_token.available()
        return ready and is_configured(self.page_id)

    def _page_call(self, kind: str, call: Callable[[str], dict[str, Any]]) -> dict[str, Any]:
        """A captions or cover call with the token that may make it (src/meta_token.py with_page_token), and in its
        result whose token that was."""
        from . import meta_token
        if self._token is not None:
            return call(self._token)
        try:
            return {**meta_token.with_page_token(call, kind), "token": meta_token.used(kind)}
        except (meta_token.Refused, meta_token.NoAnswer) as e:
            raise PublishFailed(f"No token for the Facebook Page: {e}", status=getattr(e, "status", None),
                                code=getattr(e, "code", None), subcode=getattr(e, "subcode", None)) from e

    def _call(self, method: str, url: str, timeout: float = 60, **kwargs) -> Dict[str, Any]:
        resp = requests.request(method, url, timeout=timeout, **kwargs)
        try:
            body = resp.json()
        except ValueError:
            body = {"error": {}} if resp.ok else {}      # no JSON: nothing of it is kept
        if not resp.ok or "error" in body:
            raise _graph_failed(method, url, resp.status_code, body)
        return body

    CAPTION_LOCALE = "en_US"

    def upload_captions(self, video_id: str, srt_path: Path, locale: str = CAPTION_LOCALE) -> Dict[str, Any]:
        """Closed captions for a posted Facebook video: POST /{video-id}/captions with an SRT named
        name.<locale>.srt (Graph reference: video/captions). Upload-Post sends caption files to YouTube and
        LinkedIn only, so a Reel on Facebook had none (operator, 2026-10-25). Meta documents the endpoint for
        videos; a Reel is a Page video, so this is tried on one. A locale already on the video is replaced."""
        if not self.configured():
            raise NotConfigured("META_PAGE_ID / page access token not set")
        srt_path = Path(srt_path)
        if not srt_path.is_file():
            raise PublishFailed(f"No caption file at {srt_path.name}")
        url = f"{self.graph}/{video_id}/captions"

        def send(token: str) -> dict[str, Any]:
            with open(srt_path, "rb") as fh:
                return self._call("POST", url, timeout=120, data={"access_token": token, "default_locale": locale},
                                  files={"captions_file": (f"captions.{locale}.srt", fh, "text/plain")})  # Graph refuses application/x-subrip (400 #100, 2026-10-27)
        def put(token: str) -> dict[str, Any]:
            done = {"status": "published", "video_id": str(video_id), "locale": locale}
            try:
                return {**done, "result": send(token)}
            except PublishFailed as e:
                if 482 not in (e.code, e.subcode):  # anything but "this locale is already on the video"
                    raise
            self._call("POST", url, timeout=60, data={"access_token": token, "locales_to_delete": json.dumps([locale])})
            return {**done, "replaced": True, "result": send(token)}
        return self._page_call("captions", put)

    def set_cover(self, video_id: str, image_path: Path) -> Dict[str, Any]:
        """The cover of a posted Facebook video: POST /{video-id}/thumbnails with the image as `source` and
        is_preferred=true (Graph reference: video/thumbnails; a video on a Page, at most 10 MB, the video's aspect
        ratio). Meta documents it for Page videos; a Reel is one, so it is tried on one (operator, 2026-10-26)."""
        if not self.configured():
            raise NotConfigured("META_PAGE_ID / page access token not set")
        image_path = Path(image_path)
        if not image_path.is_file():
            raise PublishFailed(f"No cover image at {image_path.name}")
        if image_path.stat().st_size > 10 * 1024 * 1024:
            raise PublishFailed(f"The cover is {image_path.stat().st_size // 1048576} MB; Facebook takes at most 10 MB")

        def put(token: str) -> dict[str, Any]:
            with open(image_path, "rb") as fh:
                result = self._call("POST", f"{self.graph}/{video_id}/thumbnails", timeout=120,
                                    data={"access_token": token, "is_preferred": "true"},
                                    files={"source": (image_path.name, fh, "image/jpeg")})
            return {"status": "published", "video_id": str(video_id), "result": result}
        return self._page_call("cover", put)

    def publish(self, envelope: Dict[str, Any]) -> Dict[str, Any]:
        if not self.configured():
            raise NotConfigured("META_PAGE_ID / page access token not set")
        _assert_recovery_unlocked()
        meta, video_path = envelope["metadata"], Path(envelope["media"]["video_path"])
        reels = f"{self.graph}/{self.page_id}/video_reels"

        # Start, upload and processing can fail without anything being posted.
        try:
            session = self._call("POST", reels, data={"upload_phase": "start", "access_token": self.token})
            video_id = session["video_id"]
            upload_url = session.get("upload_url") or f"https://rupload.facebook.com/video-upload/{self.version}/{video_id}"
            with open(video_path, "rb") as vf:
                self._call("POST", upload_url, timeout=600, data=vf, headers={
                    "Authorization": f"OAuth {self.token}", "offset": "0",
                    "file_size": str(os.path.getsize(video_path)),
                })
            self._wait_until_ready(video_id)
        except requests.RequestException as e:
            raise PublishFailed(f"Facebook Reel upload failed: {e}") from e

        # Finishing with PUBLISHED is the point of no return.
        _goes_out()
        try:
            self._call("POST", reels, data={
                "upload_phase": "finish", "video_id": video_id, "video_state": "PUBLISHED",
                "description": facebook_text(meta), "access_token": self.token,
                # The AI label (Reels publishing guide, is_ai_generated on the finish call; QF-65a)
                "is_ai_generated": "true" if meta.get("is_ai_generated", True) else "false",
            })
        except (requests.Timeout, requests.ConnectionError) as e:
            raise PublishUnknown(f"Facebook Reel finish outcome unknown: {e}") from e
        except PublishFailed as e:
            if e.status is not None and e.status >= 500:  # a server error here may still have posted
                raise PublishUnknown(f"Facebook Reel finish outcome unknown (server error): {e}") from e
            raise
        return {"status": "published", "post_ids": {"facebook": video_id},
                "note": "First comment is not posted by this publisher."}

    def _wait_until_ready(self, video_id: str):
        deadline = time.monotonic() + self.poll_timeout
        while time.monotonic() < deadline:
            status = self._call("GET", f"{self.graph}/{video_id}",
                                params={"fields": "status"}, headers=_bearer(self.token)).get("status", {})
            processed = (status.get("uploading_phase", {}).get("status") == "complete"
                         and status.get("processing_phase", {}).get("status") == "complete")
            if status.get("video_status") == "ready" or processed:
                return
            if status.get("video_status") == "error" or status.get("processing_phase", {}).get("status") == "error":
                raise PublishFailed(f"Facebook processing failed: {status}")
            time.sleep(self.poll_interval)
        raise PublishFailed("Facebook video not ready in time; nothing was published.")


def text_request(user: str, facebook_page_id: str, text: str, key: str) -> list[tuple[str, str]]:
    """The fields of a Facebook text post's upload_text request, as sent and as a dry run records them."""
    return [("user", user), ("platform[]", "facebook"), ("title", text), ("facebook_page_id", facebook_page_id),
            ("async_upload", "true"), ("request_id", key)]


# TikTok through Upload-Post (QF-152; decisions FIRST-RELEASE-2026-12-05, the vendor's documented TikTok video fields):
# privacy_level must be set explicitly (an unaudited client may post only SELF_ONLY); post_mode DIRECT_POST publishes
# (MEDIA_UPLOAD would leave it in the TikTok inbox as a draft); is_aigc is TikTok's "Creator labeled as AI-generated".
TIKTOK_CHANNEL = "upload-post:tiktok"
TIKTOK_POST_MODE = "DIRECT_POST"
TIKTOK_DAY_LIMIT = 15      # vendor-stated: 15 TikTok posts a day per account
TIKTOK_MINUTE_LIMIT = 6    # vendor-stated: 6 a minute
TIKTOK_CAPTION_MAX = 2200  # vendor-stated: a TikTok video caption's limit
TIKTOK_OPTIONS_KEY = "tiktok_privacy_options"   # settings: {"day": UTC date, "options": [...]}, read once a day


def tiktok_request(text: str, privacy_level: str, is_aigc: bool, key: str) -> list[tuple[str, str]]:
    """The fields of the TikTok cross-post's upload request (the account's "user" is added when it is sent), as sent and
    as a dry run records them: TikTok alone, its own caption as tiktok_title (Upload-Post's TikTok caption field; the
    generic title carries the same text, the field the upload endpoint asks of every request), the explicit privacy
    level and post mode (DIRECT_POST: the caption is delivered only with it), and the AI label from the Reel's own
    assessment (ai_label, QF-65), never a guess. Verified fields: docs.upload-post.com/api/upload-video, TikTok."""
    return [("platform[]", "tiktok"), ("title", text), ("tiktok_title", text), ("privacy_level", privacy_level),
            ("post_mode", TIKTOK_POST_MODE), ("is_aigc", "true" if is_aigc else "false"),
            ("async_upload", "true"), ("request_id", key)]


def _never_sent(error: Exception) -> bool:
    """Whether a request failed before any of it reached the server: a connect timeout, or a connection that was
    never established (NewConnectionError, a name that does not resolve). Anything else may have been sent."""
    if isinstance(error, requests.ConnectTimeout):
        return True
    if not isinstance(error, requests.ConnectionError) or isinstance(error, requests.Timeout):
        return False
    text = repr(error)
    return any(m in text for m in ("NewConnectionError", "Failed to establish a new connection",
                                   "NameResolutionError", "getaddrinfo failed", "Name or service not known"))


_ACCOUNT_KEYS = ("user", "username", "profile", "profile_username")


def _find_error(value: Any) -> str:
    """The first non-empty "error" anywhere in a JSON answer (nested under success: true too), or ""."""
    if isinstance(value, dict):
        if value.get("error"):
            return str(value["error"])[:200]
        value = list(value.values())
    if isinstance(value, list):
        for item in value:
            found = _find_error(item)
            if found:
                return found
    return ""


def _option_lists(body: Any, user: str) -> tuple[list[list[Any]], bool]:
    """(the distinct privacy_level_options lists in a settings answer that may be ours, whether it held several
    different ones; it may nest them). A list inside an entry naming another account is never ours (review round 4,
    F1c); one under an entry naming `user` is; one under no named entry counts only when none names `user`."""
    found: list[tuple[list[Any], str | None]] = []   # (options, the account its nearest named entry names)

    def walk(value: Any, owner: str | None) -> None:
        if isinstance(value, dict):
            named = [str(value[k]) for k in _ACCOUNT_KEYS if isinstance(value.get(k), str)]
            here = (user if user in named else named[0]) if named else owner
            if isinstance(value.get("privacy_level_options"), list) and value["privacy_level_options"]:
                found.append((value["privacy_level_options"], here))
            for k, v in value.items():
                if k != "privacy_level_options":
                    walk(v, here)
        elif isinstance(value, list):
            for item in value:
                walk(item, owner)
    walk(body, None)
    ours = [o for o, who in found if who == user]
    candidates = ours or [o for o, who in found if who is None]   # another account's list is never a candidate
    distinct: list[list[Any]] = []
    for options in candidates:
        if options not in distinct:
            distinct.append(options)
    several = len({json.dumps(o, sort_keys=True, default=str) for o, _ in found}) > 1
    return distinct, several


def tiktok_key(run_id: str, booking_id: int | str, text: str) -> str:
    """The TikTok cross-post's idempotency key: its run, its booking and the text it sends (a changed text is a new
    request; the same booking sent again is the same one)."""
    import hashlib
    return f"{run_id}-tiktok-b{booking_id}-{hashlib.sha256(text.encode('utf-8')).hexdigest()[:8]}"


def _approved_text(meta: dict[str, Any], label: str) -> str | None:
    """The string the approved review card showed for `label` (publishable.APPROVED_COPY, which build_envelope sets
    for an approved run), None when there is none: an approved post sends exactly what was approved, never a rebuild
    by a later release's builders (lander ruling r5, 2026-12-19: the Gol Gumbaz Reel was blocked because rc82 orders
    Facebook's text differently)."""
    from .publishable import APPROVED_COPY
    approved = meta.get(APPROVED_COPY)
    text = approved.get(label) if isinstance(approved, dict) else None
    return text if isinstance(text, str) else None


def _approved_tags(meta: dict[str, Any], label: str) -> list[str] | None:
    """A tag list as the approved card showed it (", "-joined, publishable.card_copy), None when there is none."""
    text = _approved_text(meta, label)
    return None if text is None else [t for t in text.split(", ") if t]


def reel_fields(meta: dict[str, Any]) -> dict[str, str]:
    """The Reel's text as it is sent (Facebook's title at most 255 characters; the caption is Instagram's, and
    Facebook's text is its own, derived from it by platform_copy: no two platforms receive identical text). The
    review card shows these strings (publishable.card_copy); an approved run's are the card's (_approved_text)."""
    fields = {"title": meta["title"][:255], "caption": meta["caption"], "first_comment": meta.get("first_comment", "")}
    for key in fields:
        approved = _approved_text(meta, f"reel.{key}")
        fields[key] = fields[key] if approved is None else approved
    return {**fields, "facebook_caption": facebook_text(meta)}


def facebook_text(meta: dict[str, Any]) -> str:
    """The Reel's Facebook text: its own, derived from the reviewed caption (platform_copy); an approved run's is the
    approved card's (_approved_text)."""
    approved = _approved_text(meta, "reel.facebook_caption")
    if approved is not None:
        return approved
    from .platform_copy import FACEBOOK, platform_captions
    return platform_captions(meta["caption"], meta.get("title", ""))[FACEBOOK]


def youtube_fields(meta: dict[str, Any]) -> dict[str, Any]:
    """The documentary's YouTube title (100 characters), description (5,000) and tags (30); an approved run's are the
    approved card's (_approved_text)."""
    title, description = _approved_text(meta, "youtube.title"), _approved_text(meta, "youtube.description")
    tags = _approved_tags(meta, "youtube.tags")
    return {"title": title if title is not None else (meta.get("youtube_title") or meta["title"])[:100],
            "description": description if description is not None else (
                meta.get("description") or meta["caption"])[:5000],
            "tags": tags if tags is not None else list((meta.get("tags") or [])[:30])}


def youtube_short_fields(meta: dict[str, Any]) -> dict[str, Any]:
    """The Short's title, description (the caption in the Short's own order, platform_copy, with the hashtags when
    it does not carry them) and tags; an approved run's are the approved card's (_approved_text)."""
    from .platform_copy import YOUTUBE_SHORT, platform_captions
    tags = " ".join(meta.get("hashtags") or [])
    text = platform_captions(meta["caption"], meta.get("title", ""))[YOUTUBE_SHORT]
    built = {"title": meta["title"][:100],
             "description": (text + ("\n\n" + tags if tags and tags not in text else ""))[:5000],
             "tags": [t.lstrip("#") for t in (meta.get("hashtags") or [])[:30]],
             "first_comment": _first_comments(meta)[YOUTUBE_SHORT]}
    for key in ("title", "description", "first_comment"):
        approved = _approved_text(meta, f"short.{key}")
        built[key] = built[key] if approved is None else approved
    approved_tags = _approved_tags(meta, "short.tags")
    return {**built, "tags": built["tags"] if approved_tags is None else approved_tags}


def _first_comments(meta: dict[str, Any]) -> dict[str, str]:
    """Each platform's first comment (platform_copy.platform_first_comments)."""
    from .platform_copy import platform_first_comments
    return platform_first_comments(meta.get("first_comment", ""), meta.get("caption", ""), meta.get("title", ""))


def tiktok_fields(meta: dict[str, Any]) -> dict[str, str]:
    """The Reel's TikTok cross-post text (QF-152 posts it): its own caption, derived from the reviewed one
    (platform_copy: the genuine question first), within the caption limit."""
    from .platform_copy import TIKTOK, platform_captions
    approved = _approved_text(meta, "tiktok.caption")
    return {"caption": approved if approved is not None else platform_captions(meta["caption"],
                                                                                meta.get("title", ""))[TIKTOK],
            "first_comment": _first_comments(meta)[TIKTOK]}


class ApprovedCaptions(str):
    """A carousel caption whose platforms each post the approved card's own text, its credit lines added (lander ruling
    r5: main._carousel_request): `by_platform` {platform: the exact text}. The str is Instagram's, so every reader of
    the caption as a string (lengths, the credit checks, a log) reads one of them."""

    by_platform: dict[str, str]

    def __new__(cls, text: str, by_platform: dict[str, str]) -> "ApprovedCaptions":
        caption = super().__new__(cls, text)
        caption.by_platform = dict(by_platform)
        return caption


# The most a custom thumbnail is sent with. Upload-Post's page says "max 50 MB" (read 28 December 2026); 2 MB is what
# YouTube has always taken, and no Short's cover shows a difference above it.
THUMBNAIL_LIMIT = 2 * 1024 * 1024
SHORT_COVER = (1080, 1920)


@contextlib.contextmanager
def _thumbnail_file(image: Path) -> Iterator[Path]:
    """The file to send as a Short's thumbnail: the run's own cover, or, when it is over THUMBNAIL_LIMIT, a temporary
    JPEG of it at SHORT_COVER in the highest quality that fits, without chroma subsampling as every cover
    (visual_engine.COVER_SUBSAMPLING). The run's file is only read."""
    if image.stat().st_size <= THUMBNAIL_LIMIT:
        yield image
        return
    import io
    import tempfile

    from PIL import Image, ImageOps
    with Image.open(image) as source:
        profile = source.info.get("icc_profile")
        cover = source.convert("RGB")
    if cover.size != SHORT_COVER:
        cover = ImageOps.fit(cover, SHORT_COVER, Image.Resampling.LANCZOS)

    def made(quality: int) -> bytes | None:
        out = io.BytesIO()
        try:
            cover.save(out, "JPEG", quality=quality, subsampling=0, optimize=True,
                       **({"icc_profile": profile} if profile else {}))
        except OSError:     # Pillow's buffer for an optimized JPEG ends at 2 bytes a pixel, twice the limit
            return None
        return out.getvalue()
    low, high, best = 50, 100, b""       # a cover is never sent under quality 50 (visual_engine.COVER_QUALITIES)
    while low <= high:
        quality = (low + high) // 2
        data = made(quality)
        if data is not None and len(data) <= THUMBNAIL_LIMIT:
            best, low = data, quality + 1
        else:
            high = quality - 1
    if not best:
        raise ValueError("it does not fit at quality 50")
    with tempfile.TemporaryDirectory(prefix="short-cover-") as folder:
        smaller = Path(folder) / "cover.jpg"
        smaller.write_bytes(best)
        yield smaller


def facebook_slides(photos: list[str]) -> list[str]:
    """The pictures of a carousel's Facebook post, from its slides: its own copies when the run made them
    (carousel_fb/), at most FACEBOOK_PHOTOS of them (multi_format.facebook_pick)."""
    from .multi_format import facebook_pick
    slides = photos[:10]
    copies = [Path(p).parent.parent / "carousel_fb" / Path(p).name for p in slides]
    return facebook_pick([str(f) for f in copies] if all(f.is_file() for f in copies) else slides)


def _batch_caption(kind: str, caption: str, platforms: list[str]) -> str:
    """The caption one request carries: the approved text of its platform when the caption carries them
    (ApprovedCaptions; Facebook's own request, or Instagram's), else _caption_for."""
    approved = getattr(caption, "by_platform", None) or {}
    name = "facebook" if platforms == ["facebook"] else "instagram"
    return approved[name] if kind == "carousel" and name in approved else _caption_for(kind, caption, platforms)


def _caption_for(kind: str, caption: str, platforms: List[str]) -> str:
    """The caption a carousel request carries (operator, 2026-10-28: a posted Facebook carousel's pointing hand
    pointed right while its caption sat above the photos). No request carries a direction cue (neutral_cues:
    the script stage removes them, and an operator's edit is held to the same rule). Facebook's own request,
    a multi-photo post shown as a grid, also says nothing about swiping (facebook_photo_caption)."""
    if kind == "fb_photo" or not caption:
        # a photo card's caption (QF-151 P1) is Facebook's own, reviewed and approved word for word: sent as it is
        return caption
    from .script_engine import facebook_photo_caption, neutral_cues
    if platforms != ["facebook"]:
        return _cleaned(caption, neutral_cues)
    out = _cleaned(caption, facebook_photo_caption)
    if out.strip() == _cleaned(caption, neutral_cues).strip():
        # Release addition (2026-12-05): Facebook's grid never receives Instagram's carousel text word for word
        # (duplicates are demoted on every platform): the same sentences in Facebook's own order (platform_copy)
        from .platform_copy import facebook_grid_caption
        out = facebook_grid_caption(out)
    return out


def _cleaned(caption: str, clean) -> str:
    """`caption` through `clean` (a direction-cue clean-up), its credit lines kept as they are."""
    from .credits import is_attribution_line
    # Credit lines go as they are: a photo's own title is quoted in its credit, whatever words it has.
    lines = caption.splitlines()
    credits = [ln for ln in lines if is_attribution_line(ln)]
    if not credits:
        return clean(caption)
    body = "\n".join(ln for ln in lines if not is_attribution_line(ln)).rstrip()
    if clean(body) == body:
        return caption
    return (clean(body).rstrip() + "\n\n" + "\n".join(credits)).strip()


ILLUSTRATION_DISCLOSURE = "Contains AI-generated illustrations where no photograph exists."


def used_illustrations(script_payload: dict[str, Any]) -> bool:
    """Whether the run put a generated illustration on screen (the picture check's record, payload["picture_fit"])."""
    fit = script_payload.get("picture_fit") or {}
    return bool(isinstance(fit, dict) and fit.get("generated"))


def with_disclosure(text: str, script_payload: dict[str, Any]) -> str:
    """`text` with ILLUSTRATION_DISCLOSURE appended when the run used an illustration (once; unchanged otherwise)."""
    text = text or ""
    if not used_illustrations(script_payload) or ILLUSTRATION_DISCLOSURE in text:
        return text
    return (text.rstrip() + "\n\n" + ILLUSTRATION_DISCLOSURE) if text.strip() else ILLUSTRATION_DISCLOSURE


def own_publishers() -> list[Any]:
    """Who posts a Reel: Upload-Post, and after it, only with META_DIRECT_FALLBACK, Meta's own API with the one token.
    Off by default: Upload-Post has said "failed" of posts that were up, and the fallback would post them twice."""
    direct = [InstagramGraphPublisher(), FacebookPageReelsPublisher()] if config.META_DIRECT_FALLBACK else []
    return [UploadPostPublisher(), *direct]


def attempted_platforms(publishers: list | None = None, documentary: bool = False) -> list[str]:
    """What a live post of a run attempts, as MetaPublisher would: "facebook" and "instagram" where a configured
    publisher covers them, "youtube-short" when YOUTUBE_SHORTS is on and Upload-Post (the only Shorts uploader) is
    configured; a documentary goes to "youtube" alone. A platform no configured publisher covers is not attempted."""
    pubs = publishers if publishers is not None else own_publishers()
    ready = [p for p in pubs if not hasattr(p, "configured") or p.configured()]
    covered = {x for p in ready for x in getattr(p, "platforms", ())}
    if documentary:
        return ["youtube"] if "youtube" in covered else []
    out = [x for x in ("facebook", "instagram") if x in covered]
    if out and config.YOUTUBE_SHORTS and any(hasattr(p, "publish_short") for p in ready):
        out.append("youtube-short")
    return out


class MetaPublisher:
    def __init__(self, db: Optional[PipelineDatabase] = None, publishers: Optional[list] = None):
        self.db = db or PipelineDatabase()
        self.publishers = publishers if publishers is not None else own_publishers()

    def build_envelope(self, run_id: str, video_path: Path, thumbnail_916_path: Path, thumbnail_1x1_path: Path,
                       script_payload: Dict[str, Any], platforms: Optional[List[str]] = None) -> Dict[str, Any]:
        """The Reel's (or the documentary's) request. Its text comes from the allowlisted fields only
        (publishable.ENVELOPE_FIELDS) and must be what the run's review card showed word for word: a field
        outside the allowlist, or a string the card did not show, raises ValueError (QF-43)."""
        from . import ai_label, publishable
        # The AI label from what the post shows (QF-65a): the master's scenes, the illustrated beats, the cover; and
        # on whenever the review card said it would be (the card's promise is kept even if a record changed since).
        label = ai_label.assess_video(video_path, script_payload, cover=thumbnail_916_path)
        record = publishable.load_record(self.db, run_id)
        shown = (record or {}).get("ai_label") if isinstance(record, dict) else None
        if isinstance(shown, dict) and shown.get("on") and not label["on"]:
            label = dict(label, on=True, reasons=list(label["reasons"]) + ["the review card showed the AI label on"])
        metadata = publishable.envelope_metadata(script_payload,
                                                 publishable.topic_for(self.db, script_payload["topic_id"]),
                                                 ai_label=label)
        approved = publishable.approved_card_copy(self.db, run_id)
        ledger = Path(video_path).parent / "provenance.json"
        short = publishable.ShortNow()
        if approved is not None:   # lander ruling r5: exactly what was approved, whatever this release would write
            if (platforms or []) != ["youtube"]:   # rc91: its short captions, while the page they name stands
                short = publishable.short_copy_now(record, run_id, ledger.parent)
            approved = short.copy or approved
            metadata[publishable.APPROVED_COPY] = approved
            # the readers of the plain fields (Instagram's own Reel request, its first comment, the ledger) too
            metadata.update({key: approved[f"reel.{key}"] for key in ("caption", "first_comment")
                             if isinstance(approved.get(f"reel.{key}"), str)})
        publishable.check_envelope(metadata, record, youtube=(platforms or []) == ["youtube"], payload=script_payload)
        # QF-126: the strings as they are sent must carry every credit the run's licences ask for, whole; a post
        # whose credits do not fit is not sent (the release gate reads the same before the hashtags are final).
        if ledger.is_file():
            from .credits import ledger_credit_problems
            documentary = (platforms or []) == ["youtube"]
            unmet = ledger_credit_problems(ledger, *publishable.credit_texts(metadata, documentary),
                                           reviewed=publishable.payload_credit_texts(script_payload, documentary)[0],
                                           on_page=short.on_page)
            if unmet:   # no retry changes it: a blocked booking with the reason, not one tried again each pass
                from .release import ReleaseBlocked
                raise ReleaseBlocked("Not posted: a licence credit is missing from the text to be posted. "
                                     + " ".join(unmet))
        forms: dict[str, Any] = {}
        if isinstance((record or {}).get(publishable.SHORT_COPY), dict) and publishable.APPROVED_COPY in metadata:
            if short.why:
                log.info("%s is posted with its full credits: %s.", run_id, short.why)
            # which of the two approved forms this is, and the other one (a private Short may have gone up in it)
            shown = record["copy"]
            other = shown if short.copy else {**shown, **(record[publishable.SHORT_COPY].get("copy") or {})}
            forms = {"credits": {"form": "short" if short.copy else "full", "why": short.why,
                                 "address": record[publishable.SHORT_COPY].get("address") if short.copy else "",
                                 "page": short.on_page.page.section if short.copy else None,
                                 "our_edit": short.on_page.credit.our_edit if short.copy else ""},
                     "other_form": {**metadata, publishable.APPROVED_COPY: other}}
        return {
            **forms,
            "run_id": run_id,
            "topic_id": script_payload["topic_id"],
            "platforms": platforms or ["facebook", "instagram"],
            "media": {
                "video_path": str(video_path.resolve()),
                "thumbnail_path": str(thumbnail_916_path.resolve()),
                "thumbnail_1x1_path": str(thumbnail_1x1_path.resolve()),
                "video_size_mb": round(os.path.getsize(video_path) / (1024 * 1024), 2),
            },
            "metadata": metadata,
            "ai_label": label,
            "created_at": _now(),
        }

    def voice_gate(self, run_id: str, what: str = "Reel") -> dict[str, Any]:
        """The voice licence gate of a real upload (QF-127), one function for every path that sends a master's
        audio to a platform: publish_reel (Facebook, Instagram, the documentary's YouTube video, a retry) and
        publish_short (the YouTube Short, with the Reel or by its own action). The run's voice.json is read
        against the licence table (voice_licence.record_licence): what the record claims never decides alone, and
        a missing or unreadable record is not licensed.

        Returns {"licensed", "blocked", "provider", "basis", "error", "note", "why"}. A licensed voice passes. An
        unlicensed one is blocked while VOICE_REQUIRE_LICENSED is on (audit event publish_blocked_unlicensed_voice,
        "error" says why). With the switch off the upload goes on as before, with the result it always had, and
        that is on the record as what it is at this moment: audit event publish_unlicensed_voice_gate_off
        ("allowed"), its text "<what> upload allowed with ...". Nothing here says "posted": the upload has not
        happened yet and may fail. voice_posted records the post, and keeps the receipt's note, once the upload
        returned published; an earlier note of this run and kind is dropped here."""
        from . import voice_licence
        notes = self.__dict__.setdefault("voice_notes", {})
        notes.get(run_id, {}).pop(what, None)
        record, unreadable = voice_licence.run_record(config.OUTPUT_DIR / run_id)
        is_licensed, basis = voice_licence.record_licence(record)
        provider = record.get("provider", "unknown")
        out = {"licensed": is_licensed, "blocked": False, "provider": provider, "basis": unreadable or basis,
               "error": "", "note": "", "why": ""}
        if is_licensed:
            return out
        from .provider_watch import voice_name
        why = unreadable or basis   # the basis names the voice as the operator knows it (voice_licence.licence)
        if voice_licence.gate_on():
            if what != "Reel":
                out["error"] = f"not posted: {voice_licence.NOT_LICENSED} ({why})"
            elif unreadable:
                out["error"] = ("Commercial Voice License Required: the licence of this Reel's voice cannot be "
                                f"confirmed: {unreadable}. Re-voice or resend the run.")
            else:
                out["error"] = (
                    f"Commercial Voice License Required: This Reel was voiced using {voice_name(provider)} (unlicensed: "
                    f"{basis}). "
                    f"{voice_licence.vendor_sentence(provider)} Voice it again with ElevenLabs on a paid plan, "
                    "or execute a simulated publish.")
            out["blocked"] = True
            log.warning("Publishing BLOCKED for %s (%s): %s", run_id, what, out["error"])
            action, status, reason = voice_licence.AUDIT_BLOCKED, "blocked", out["error"]
        else:
            out["why"] = why
            out["note"] = (f"{what} upload allowed with a {voice_licence.NOT_LICENSED} ({why}): "
                           f"{voice_licence.GATE_OFF}")
            log.warning("Upload of %s allowed with an unlicensed voice: %s", run_id, out["note"])
            action, status, reason = voice_licence.AUDIT_GATE_OFF, "allowed", out["note"]
        self._audit_voice(action, status, run_id, provider, what, reason)
        return out

    def _audit_voice(self, action: str, status: str, run_id: str, provider: Any, what: str, reason: str,
                     **more: Any) -> None:
        try:
            self.db.record_audit_event(
                user_id="system", action=action, status=status,
                payload=json.dumps({"run_id": run_id, "provider": provider, "what": what, "reason": reason, **more}),
                username="publisher_gate")
        except Exception as e:  # auditing must not change the publish outcome, but say so
            log.warning("Could not record the voice gate's finding in the audit log: %s", e)

    def voice_posted(self, run_id: str, what: str, gate: dict[str, Any], **more: Any) -> str:
        """Called only once an upload the gate allowed has returned published (QF-127): for a voice the licence
        table does not license (the switch is off) the post is recorded (audit event
        published_unlicensed_voice_gate_off, status "published") and the note "<what> posted with ..." is kept in
        self.voice_notes ({run: {what: note}}) for the receipt (main._voice_gate_off_line). A licensed voice: "",
        nothing recorded. An upload that failed, was skipped or whose outcome is unknown never reaches this."""
        from . import voice_licence
        if not gate.get("why"):
            return ""
        note = f"{what} posted with a {voice_licence.NOT_LICENSED} ({gate['why']}): {voice_licence.GATE_OFF}"
        self.__dict__.setdefault("voice_notes", {}).setdefault(run_id, {})[what] = note
        log.warning("%s of %s went out with an unlicensed voice: %s", what, run_id, note)
        self._audit_voice(voice_licence.AUDIT_POSTED_GATE_OFF, "published", run_id, gate.get("provider"), what, note,
                          **more)
        return note

    def voice_posted_confirmed(self, run_id: str, what: str = "Reel", by: str = "operator") -> str:
        """The operator (or the status re-check: `by`) confirmed that an upload of unknown outcome did go up
        (main.confirm_posted, recheck_short). When the
        run's voice is not licensed and the switch is off (the only way such an upload was allowed), the post is
        recorded and noted as voice_posted does; else "". The record is read again: the gate's own finding was
        made in a process that may have ended since."""
        from . import voice_licence
        if voice_licence.gate_on():
            return ""
        record, unreadable = voice_licence.run_record(config.OUTPUT_DIR / run_id)
        is_licensed, basis = voice_licence.record_licence(record)
        if is_licensed:
            return ""
        provider = record.get("provider", "unknown")
        return self.voice_posted(run_id, what, {"why": unreadable or basis, "provider": provider},
                                 confirmed_by=by)

    def publish_reel(self, envelope: Dict[str, Any], dry_run: bool = False) -> Dict[str, Any]:
        if not dry_run:
            _assert_recovery_unlocked()
        if (seen := _WENT_OUT.get()) is not None:
            seen["known"] = all(getattr(p, "says_when_sent", False) for p in self.publishers)
        tid, run_id = envelope["topic_id"], envelope["run_id"]

        if dry_run:
            res = {"status": "simulated", "channel": "dry-run", "at": _now()}
            self.db.record_publication(tid, run_id, "dry-run", "simulated", {"envelope": envelope})
            log.info("Dry run: nothing was published.")
            return res

        # Zero-Trust Commercial Voice License Gate: the one gate of every upload of a master's audio (QF-127)
        gate = self.voice_gate(run_id, "Reel")
        if gate["blocked"]:
            return {"status": "blocked_unlicensed", "error": gate["error"], "provider": gate["provider"]}

        # Each requested platform is posted at most once: a publisher only handles the
        # platforms still remaining that it supports (Upload-Post: both; direct APIs: one each).
        remaining = set(envelope["platforms"])
        errors, done = [], []
        failures: dict[str, str] = {}   # each platform's latest failure, for the receipt's own line (UI-02)
        for pub in self.publishers:
            covers = remaining & set(getattr(pub, "platforms", envelope["platforms"]))
            if not covers:
                continue
            try:
                from .rehearsal import under_way
                log.info("%s %s via %s...", "Rehearsing" if under_way() else "Publishing", "+".join(sorted(covers)),
                         pub.name)
                meta = envelope.get("metadata") or {}   # its text is worked out before anything is sent, never after
                text = facebook_text(meta) if "facebook" in covers and meta.get("caption") else ""
                res = pub.publish(dict(envelope, platforms=sorted(covers)))
                res["channel"] = pub.name
                if text:
                    res["facebook_text"] = text   # what fb_caption_check compares with
                self.db.record_publication(tid, run_id, pub.name, "published", res)
                log.info("Published via %s.", pub.name)
                remaining -= covers
                done.append(res)
            except NotConfigured as e:
                log.info("%s skipped: %s", pub.name, e)
            except PublishFailed as e:
                log.warning("%s failed (nothing published): %s", pub.name, e)
                if seen is not None:   # refused: nothing of this one is out, so only an earlier one's post counts
                    seen["went"] = bool(done)
                errors.append(f"{pub.name}: {e}")
                failures.update({p: str(e) for p in covers})
                self.db.record_publication(tid, run_id, pub.name, "failed", {"error": str(e),
                                                                             "platforms": sorted(covers)})
            except PublishUnknown as e:
                log.error("%s outcome UNKNOWN; not failing over to avoid a duplicate post: %s", pub.name, e)
                failed, ok = getattr(e, "failed", {}) or {}, getattr(e, "ok", {}) or {}  # a partial names its sides
                self.db.record_publication(tid, run_id, pub.name, "unknown", {"error": str(e), "failed": failed, "ok": ok,
                                                                               "platforms": sorted(covers)})
                if done:   # an earlier publisher did post it: that much is known (QF-127)
                    self.voice_posted(run_id, "Reel", gate, channel="+".join(r["channel"] for r in done))
                return {"status": "unknown", "channel": pub.name, "error": str(e), "published": done, "failed": failed, "ok": ok}
            if not remaining:
                break

        if done:
            merged = {"status": "published", "channel": "+".join(r["channel"] for r in done),
                      "post_urls": {}, "post_ids": {}, "results": done}
            self.voice_posted(run_id, "Reel", gate, channel=merged["channel"])   # QF-127: only now is it "posted"
            from . import content_ledger   # REL-LEDGER: what it said and showed, on the platforms it went to
            content_ledger.record_published(self.db, run_id, "reel",
                                            [p for p in envelope["platforms"] if p not in remaining],
                                            caption=(envelope.get("metadata") or {}).get("caption"))
            for r in done:
                merged["post_urls"].update(r.get("post_urls") or {})
                merged["post_ids"].update(r.get("post_ids") or {})
            if remaining:
                merged["missing_platforms"] = sorted(remaining)
                merged["error"] = "; ".join(errors) or "no publisher configured for " + ", ".join(sorted(remaining))
                merged["platform_errors"] = {p: failures.get(p) or "no account is set up for it" for p in sorted(remaining)}
            return merged
        msg = "; ".join(errors) if errors else "no publisher is configured"
        return {"status": "failed", "error": msg}

    def publish_short(self, envelope: Dict[str, Any], dry_run: bool = False) -> Dict[str, Any]:
        """The Reel as a YouTube Short, after Facebook and Instagram. Its outcome is its own: recorded as
        channel "youtube-shorts" and never changing the Reel's status. Only Upload-Post can do it."""
        tid, run_id = envelope["topic_id"], envelope["run_id"]
        if dry_run:
            self.db.record_publication(tid, run_id, "youtube-shorts", "simulated", {"privacy": config.YOUTUBE_SHORTS_PRIVACY})
            log.info("Dry run: the YouTube Short was not uploaded.")
            return {"status": "simulated"}
        # The same gate as the Reel's (QF-127): the Short is the same master, so the same voice. The YouTube
        # Short action reaches this without publish_reel (main.post_youtube_short).
        gate = self.voice_gate(run_id, "YouTube Short")
        if gate["blocked"]:
            return {"status": "blocked_unlicensed", "error": gate["error"], "provider": gate["provider"]}
        uploader = next((p for p in self.publishers if hasattr(p, "publish_short")), None)
        key = envelope.get("short_request_id") or short_request_id(run_id)   # each upload's own key, recorded
        try:
            if uploader is None:
                raise NotConfigured("no publisher can upload YouTube Shorts")
            SENDING_HERE.add(key)
            try:
                res = uploader.publish_short(envelope)
            except (AttributeError, KeyError, TypeError, ValueError) as e:   # JSON that is not the documented record:
                # it may have gone up; raised, it left the Reel's receipt unfinished and the Short unrecorded
                raise PublishUnknown(f"Upload-Post's answer to the Short could not be read ({type(e).__name__})") from e
            finally:
                SENDING_HERE.discard(key)
        except NotConfigured as e:
            log.info("YouTube Short skipped: %s", e)
            return {"status": "skipped", "error": str(e)}
        except PublishFailed as e:
            self.db.record_publication(tid, run_id, "youtube-shorts", "failed",
                                       {"error": str(e), "request_id": key, **_refusal(e)})
            return {"status": "failed", "error": str(e), "reason": getattr(e, "said", None),
                    "retry_after": getattr(e, "retry_after", None)}
        except PublishUnknown as e:
            # The key its status is asked by later (recheck_short), its last status and what it said (the ledger's
            # caption once it is confirmed)
            meta = envelope.get("metadata")
            try:
                caption = (youtube_short_fields(meta)["description"]
                           if isinstance(meta, dict) and meta.get("caption") else None)
            except Exception:   # noqa: BLE001 - the unknown outcome is recorded whatever its caption
                caption = None
            self.db.record_publication(tid, run_id, SHORT_CHANNEL, "unknown", {
                "error": str(e), "request_id": e.request_id or key, "last_status": e.last_status,
                "caption": caption})
            return {"status": "unknown", "error": str(e), "reason": getattr(e, "said", None)}
        # No cover is sent here: YouTube takes one only once the video is processed, so the recurring worker does it
        # (src/short_cover.py), and the button on Posting (main.set_youtube_thumbnail).
        # QF-127: only now is it "posted". Recorded once (L7): a lookup that recorded it meanwhile keeps its record.
        meta = envelope.get("metadata")
        self._short_published(run_id, self.short_rows(run_id), dict(res, request_id=key), None, gate=gate, topic=tid,
                              caption=youtube_short_fields(meta)["description"]
                              if isinstance(meta, dict) and meta.get("caption") else None)
        return {"status": "published", "post_urls": res.get("post_urls") or {}}

    def unconfirmed_shorts(self) -> list[dict[str, Any]]:
        """The Short rows a re-check is for: each run's newest Short row when it is "unknown" and no Short of the run
        is published, oldest first."""
        with self.db._conn() as conn:
            rows = conn.execute(
                "SELECT p.* FROM publications p WHERE p.channel = ? AND p.status = 'unknown' "
                "AND p.id = (SELECT MAX(q.id) FROM publications q WHERE q.run_id = p.run_id AND q.channel = p.channel) "
                "AND NOT EXISTS (SELECT 1 FROM publications r WHERE r.run_id = p.run_id AND r.channel = p.channel "
                "AND r.status = 'published') ORDER BY p.id", (SHORT_CHANNEL,)).fetchall()
        return [dict(r) for r in rows]

    def recheck_short(self, run_id: str) -> dict[str, Any]:
        """Asks Upload-Post again how a Short of unknown outcome ended (stability row D: the 17 Dec Short went live
        after the poll had given up). One status GET, never an upload; only while the run's newest Short row is
        "unknown" and none is published. Its answer "completed" adds a "published" row (its link, confirmed_by
        "status-recheck"), recorded as the upload's own success is; "failed" adds a "failed" row with Upload-Post's
        reason; anything else changes nothing ({"status": "unknown"}). A row written before request ids were kept is
        asked by short_request_id(run_id), the key every Short upload sends."""
        rows = [p for p in self.db.list_publications(run_id) if p.get("channel") == SHORT_CHANNEL]
        if not rows or rows[-1].get("status") != "unknown" or any(p.get("status") == "published" for p in rows):
            return {"status": "settled"}
        if (config.BASE_DIR / ".restore-isolated").exists():
            return {"status": "unknown", "asked": False, "error": "isolated recovery copy: nothing is asked"}
        asker = next((p for p in self.publishers if hasattr(p, "upload_status")), None)
        if asker is None or not asker.configured():
            return {"status": "unknown", "asked": False, "error": "Upload-Post is not configured"}
        row = rows[-1]
        try:
            said = json.loads(row.get("response_payload_json") or "{}")
        except ValueError:
            said = {}
        said = said if isinstance(said, dict) else {}
        request_id = said.get("request_id") or short_request_id(run_id)
        try:
            res = asker.upload_status(request_id)
        except PublishFailed as e:
            self.db.record_publication(row["topic_id"], run_id, SHORT_CHANNEL, "failed",
                                       {"error": str(e), "request_id": request_id, "confirmed_by": RECHECK_BY,
                                        **_refusal(e)})
            return {"status": "failed", "error": str(e), "reason": getattr(e, "said", None),
                    "retry_after": getattr(e, "retry_after", None)}
        except PublishUnknown as e:   # a partial answer (one platform: not expected): left for the operator
            return {"status": "unknown", "error": str(e)}
        if res is None:
            return {"status": "unknown"}
        # Only a YouTube address is kept as the Short's link; anything else is dropped and said (link_note)
        urls = {k: v for k, v in (res.get("post_urls") or {}).items() if _youtube_url(v)}
        given = [v for v in (res.get("post_urls") or {}).values() if v]
        note = "" if urls else ("Upload-Post gave a link that is not a YouTube address; it was not kept" if given
                                else "Upload-Post gave no link")
        # The row, then its voice note (QF-127, as on its upload) and the ledger, each best-effort and once only (L7:
        # a lookup or an answer that recorded it meanwhile keeps its own record; a later pass settles the notices)
        if self._short_published(run_id, [dict(row, said=said)],
                                 dict(res, post_urls=urls, request_id=request_id,
                                      **({"link_note": note} if note else {})), RECHECK_BY) is None:
            return {"status": "settled"}
        return {"status": "published", "post_urls": urls, "link_note": note}

    def rechecked_shorts(self) -> list[str]:
        """The runs whose newest Short row is a "published" row the status re-check wrote: their notices are settled
        again until they are (main.PipelineCoordinator.recheck_shorts)."""
        with self.db._conn() as conn:
            rows = conn.execute(
                "SELECT p.run_id, p.response_payload_json FROM publications p WHERE p.channel = ? "
                "AND p.status = 'published' AND p.response_payload_json LIKE ? "
                "AND p.id = (SELECT MAX(q.id) FROM publications q WHERE q.run_id = p.run_id AND q.channel = p.channel) "
                "ORDER BY p.id", (SHORT_CHANNEL, f"%{RECHECK_BY}%")).fetchall()
        out = []
        for run_id, payload in rows:
            try:
                if json.loads(payload or "{}").get("confirmed_by") == RECHECK_BY:
                    out.append(run_id)
            except (ValueError, AttributeError):
                continue
        return out

    # ------------------------------------------------------------------ a Short of unknown or failed outcome
    # Operator ruling 2026-12-19: first Upload-Post's own record (its upload history, and its status answer's
    # retried_in), then your check in YouTube Studio ("It's on YouTube" / "Not there, post it"); only after "Not
    # there": the Retry endpoint for the original upload, and ONE fresh upload under a new key only when Upload-Post
    # holds no platform result for it or answers a documented 404. Never on Upload-Post's word alone and never
    # automatically (Upload-Post's "failed" is not YouTube refusing the video; the 17 Dec Short said "retryable" and
    # was live). Review round 1: nothing_to_retry is never a reason to upload (H1); a lease keeps one action per run
    # at a time, and a row is written before each POST (M2); a retry in flight is waited for and only the original
    # request is retried (M3).

    def short_rows(self, run_id: str) -> list[dict[str, Any]]:
        """The run's Short rows, oldest first, each with its payload read ("said")."""
        rows = []
        for pub in self.db.list_publications(run_id):
            if pub.get("channel") != SHORT_CHANNEL:
                continue
            try:
                said = json.loads(pub.get("response_payload_json") or "{}")
            except ValueError:
                said = {}
            rows.append(dict(pub, said=with_reset(said) if isinstance(said, dict) else {}))
        return rows

    def short_unsettled(self, run_id: str) -> bool:
        """Whether the run's Short waits for this flow: its newest row is "unknown" or "failed" and none is published
        or simulated (a row "It's on YouTube" wrote and you undid is "undone")."""
        rows = self.short_rows(run_id)
        return bool(rows) and rows[-1].get("status") in UNSETTLED and not any(
            r.get("status") in ("published", "simulated") for r in rows)

    def short_request_ids(self, run_id: str) -> list[str]:
        """Every request the run's Short was sent (or retried) under, newest first: each row's request_id, and the key
        of the first upload (a row written before request ids were kept was sent under it)."""
        ids: list[str] = []
        for row in reversed(self.short_rows(run_id)):
            for rid in (row["said"].get("request_id"), row["said"].get("retry_of")):
                if rid and str(rid) not in ids:
                    ids.append(str(rid))
        first = short_request_id(run_id)
        return ids + ([first] if first not in ids else [])

    def short_root(self, run_id: str) -> str:
        """The original upload a retry is for: the newest upload's own request_id (a retry row's retry_of; the
        Retry endpoint takes "the request_id returned by the original async upload", never a retry's own id).
        Review round 2 (N3): a retry's id is followed back to its original through any row that names it with its
        retry_of, so a row that carries the id alone (an answer, an Undo, a re-check) never makes a retry the root."""
        rows = self.short_rows(run_id)
        origin = {str(r["said"]["request_id"]): str(r["said"]["retry_of"]) for r in rows
                  if r["said"].get("request_id") and r["said"].get("retry_of")}
        for row in reversed(rows):
            said = row["said"]
            rid = said.get("retry_of") or said.get("request_id")
            if rid:
                rid, hops = str(rid), 0
                while rid in origin and origin[rid] != rid and hops < 20:
                    rid, hops = origin[rid], hops + 1
                return rid
        return short_request_id(run_id)

    def next_short_key(self, run_id: str) -> str:
        """A key no upload of this Short has used: run_id:youtube-short:2, :3 ..."""
        used = set(self.short_request_ids(run_id))
        attempt = 2
        while short_request_id(run_id, attempt) in used:
            attempt += 1
        return short_request_id(run_id, attempt)

    def _short_uploader(self):
        return next((p for p in self.publishers if hasattr(p, "upload_history")), None)

    def _short_caption(self, rows: list[dict[str, Any]]) -> str | None:
        return next((r["said"].get("caption") for r in reversed(rows) if r["said"].get("caption")), None)

    # -- one action per run at a time (M2)
    def _short_lease(self, run_id: str) -> str | None:
        """Takes the run's Short lease (one statement under a write lock, so two taps or two processes never both
        hold it), or None while another action holds it. A lease a process that ended left expires by itself."""
        import secrets
        owner, now = secrets.token_hex(8), time.time()
        with self.db._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (SHORT_LEASE_PREFIX + run_id,)).fetchone()
            try:
                held = json.loads(row[0]) if row and row[0] else {}
            except ValueError:
                held = {}
            if isinstance(held, dict) and float(held.get("until") or 0) > now:
                return None
            conn.execute("INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?) ON CONFLICT(key) DO UPDATE "
                         "SET value = excluded.value, updated_at = excluded.updated_at",
                         (SHORT_LEASE_PREFIX + run_id, json.dumps({"owner": owner, "started": now,
                                                                   "until": now + SHORT_LEASE_SECONDS}), _now()))
        return owner

    def _busy(self, run_id: str) -> dict[str, Any]:
        """The answer while another Short action of the run holds the lease: when it started and when its lease ends
        (posting_view.short_busy says both: its holder may have died, L-b)."""
        try:
            held = json.loads(self.db.get_setting(SHORT_LEASE_PREFIX + run_id) or "{}")
        except ValueError:
            held = {}
        held = held if isinstance(held, dict) else {}
        return {"status": "busy", "started": held.get("started"), "until": held.get("until")}

    def _short_release(self, run_id: str, owner: str) -> None:
        with self.db._conn() as conn:
            conn.execute("DELETE FROM settings WHERE key = ? AND value LIKE ?",
                         (SHORT_LEASE_PREFIX + run_id, f'%"owner": "{owner}"%'))

    def _short_renew(self, run_id: str, owner: str) -> None:
        """The holder's lease runs SHORT_LEASE_SECONDS from now again (its start kept), while it is still the
        holder's (review round 5: an upload streaming past the lease keeps it)."""
        with self.db._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (SHORT_LEASE_PREFIX + run_id,)).fetchone()
            try:
                held = json.loads(row[0]) if row and row[0] else {}
            except ValueError:
                return
            if not isinstance(held, dict) or held.get("owner") != owner:
                return
            conn.execute("UPDATE settings SET value = ?, updated_at = ? WHERE key = ?",
                         (json.dumps(dict(held, until=time.time() + SHORT_LEASE_SECONDS)), _now(),
                          SHORT_LEASE_PREFIX + run_id))

    @contextlib.contextmanager
    def short_action(self, run_id: str):
        """`with publisher.short_action(run) as held:` held is False while another Short action of the run runs. The
        holder renews its lease every SHORT_LEASE_RENEW_SECONDS while it runs, so a slow upload or retry never
        outlives it; a process that ended stops renewing and its lease ends by itself."""
        import threading
        owner = self._short_lease(run_id)
        stop = threading.Event()
        renewer = None
        if owner is not None:
            def renew():
                while not stop.wait(SHORT_LEASE_RENEW_SECONDS):
                    try:
                        self._short_renew(run_id, owner)
                    except Exception as e:  # noqa: BLE001 - the lease then ends on its own time
                        log.warning("The Short lease of %s could not be renewed: %s", run_id, e)
            renewer = threading.Thread(target=renew, name=f"short-lease-{run_id}", daemon=True)
            renewer.start()
        try:
            yield owner is not None
        finally:
            if owner is not None:
                stop.set()
                renewer.join(10)
                self._short_release(run_id, owner)

    # -- a row before each POST (M2): a process that ends mid-call leaves the attempt for the next check
    def _short_sending(self, tid: str, run_id: str, payload: dict[str, Any]) -> int:
        with self.db._conn() as conn:
            return int(conn.execute(
                "INSERT INTO publications (topic_id, run_id, channel, status, response_payload_json, created_at) "
                "VALUES (?, ?, 'youtube-shorts', 'unknown', ?, ?)",
                (tid, run_id, json.dumps(dict(payload, **short_sender()), default=str), _now())).lastrowid)

    def _short_ended(self, row: int) -> None:
        """The action that wrote the row before its POST ended with no answer recorded (it raised): the row stays as
        an attempt of unknown outcome, no longer one still being sent, though its process lives on (review round 5).
        Best-effort: unmarked, the row is still told by its process and its age."""
        try:
            with self.db._conn() as conn:
                found = conn.execute("SELECT response_payload_json FROM publications WHERE id = ? AND status = "
                                     "'unknown'", (int(row),)).fetchone()
                said = json.loads(found[0]) if found and found[0] else None
                if isinstance(said, dict):
                    conn.execute("UPDATE publications SET response_payload_json = ? WHERE id = ?",
                                 (json.dumps(dict(said, ended=True), default=str), int(row)))
        except Exception as e:  # noqa: BLE001 - the raising action's own error is the one that matters
            log.warning("The Short row %s could not be marked ended: %s", row, e)

    @contextlib.contextmanager
    def _until_answered(self, row: int):
        """Around a POST and the bookkeeping after its answer (review rounds 5 and 6, R6-1): any error there, the
        database's included, marks the row written before the POST "ended" (an attempt of unknown outcome at once,
        never one still being sent while its process lives on), logs it and raises it."""
        try:
            yield
        except BaseException as e:
            log.warning("A Short action raised (%s: %s); the row %s written before its POST, if still there, stays as "
                        "an attempt of unknown outcome.", type(e).__name__, e, row)
            self._short_ended(row)
            raise

    def _short_answered(self, row: int) -> None:
        """The POST answered: its outcome is recorded in its own words (or nothing was sent), so the row written
        before it goes."""
        with self.db._conn() as conn:
            conn.execute("DELETE FROM publications WHERE id = ? AND status = 'unknown'", (int(row),))

    # -- recording it published, once (L7)
    def _short_published(self, run_id: str, rows: list[dict[str, Any]], payload: dict[str, Any], by: str | None,
                         gate: dict[str, Any] | None = None, caption: str | None = None,
                         topic: str | None = None) -> int | None:
        """Records the Short published (its own row, `by` in confirmed_by) and then its voice note (QF-127) and the
        ledger, each best-effort, only when no Short row of the run is published yet: the row is written in the same
        write transaction that checks, so a re-check and a repost finishing together record it once. Returns the new
        row's id, or None when it was published already."""
        topic = topic or (rows[-1]["topic_id"] if rows else (self.db.get_run(run_id) or {}).get("topic_id"))
        with self.db._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute("SELECT 1 FROM publications WHERE run_id = ? AND channel = ? AND status = 'published'",
                            (run_id, SHORT_CHANNEL)).fetchone():
                return None
            row_id = conn.execute(
                "INSERT INTO publications (topic_id, run_id, channel, status, response_payload_json, created_at) "
                "VALUES (?, ?, ?, 'published', ?, ?)",
                (topic, run_id, SHORT_CHANNEL, json.dumps(dict(payload, **({"confirmed_by": by} if by else {})),
                                                          default=str), _now())).lastrowid
        try:
            if gate is not None:
                self.voice_posted(run_id, "YouTube Short", gate)
            else:
                self.voice_posted_confirmed(run_id, "YouTube Short", by=by)
        except Exception as e:  # noqa: BLE001
            log.warning("The confirmed Short of %s: its voice note could not be recorded: %s", run_id, e)
        from . import content_ledger   # never raises (it logs)
        content_ledger.record_published(self.db, run_id, "reel", ["youtube-short"],
                                        caption=caption or self._short_caption(rows))
        return row_id

    # -- the lookup
    def _short_evidence(self, run_id: str, rows: list[dict[str, Any]], asker: Any) -> dict[str, Any]:
        """Upload-Post's record of every request of the Short (newest first), and of each retry its status answers
        name (retried_in), within LOOKUP_BUDGET. Returns {"found": payload or None, "by", "asked", "running",
        "probable", "notes", "complete", "root_empty"}: "probable" when Upload-Post says YouTube took it but gives no
        YouTube link; "running" while an upload or a retry has no final outcome; "root_empty" when the original
        upload's status holds no platform result at all (or Upload-Post has no such upload)."""
        try:
            around = datetime.fromisoformat(str(rows[0].get("created_at")))
            around = around if around.tzinfo else around.replace(tzinfo=UTC)
        except (TypeError, ValueError, IndexError):
            around = None
        root = self.short_root(run_id)
        ids = self.short_request_ids(run_id)
        retries: dict[str, str] = {}   # a retry's id -> the request whose result names it
        ev: dict[str, Any] = {"found": None, "by": None, "asked": False, "running": False, "probable": False,
                              "notes": [], "complete": True, "root_empty": False}
        deadline = time.monotonic() + LOOKUP_BUDGET
        seen: list[str] = []
        unread = 0
        while ids:
            rid = ids.pop(0)
            if rid in seen:
                continue
            seen.append(rid)
            if time.monotonic() > deadline:
                ev["complete"] = False
                ev["notes"].append("Upload-Post answered too slowly to ask about every upload")
                break
            history = asker.upload_history(rid, around)
            if history is not None:
                ev["asked"] = True
                for item in history["history"]:
                    if str(item.get("platform") or "").lower() != "youtube" or item.get("success") is not True:
                        continue
                    named = str(item.get("request_id") or "")
                    if named and named != rid:   # L5: another request's item is no evidence about this one
                        continue
                    if not named or not _youtube_url(item.get("post_url")):   # it may be up: never proof, never "gone"
                        ev["probable"] = True
                        ev["notes"].append("Upload-Post's history says YouTube took it but gives no YouTube link"
                                           if named else "Upload-Post's history lists a YouTube post it does not tie "
                                                         "to this upload")
                        continue
                    ev["found"] = {"status": "published", "post_urls": {"youtube": str(item["post_url"])},
                                   "request_id": rid, "platform_post_id": item.get("platform_post_id")}
                    ev["by"] = HISTORY_BY
                    return ev
                if any(str(item.get("platform") or "youtube").lower() == "youtube"
                       and str(item.get("request_id") or rid) == rid for item in history["in_progress"]):
                    ev["running"] = True
            answer = asker.status_answer(rid)
            if answer is None:   # N1/N2: unread is not "nothing there": Not there waits for a full read
                unread += 1
                if rid in retries:   # a retry nobody could ask about is not known to have ended
                    ev["running"] = True
                continue
            ev["asked"] = True
            status = str(answer.get("status") or "").lower()
            if status in RUNNING:
                ev["running"] = True
            elif rid in retries and status not in ("completed", "failed"):
                ev["running"] = True   # a retry with no final status (not_found: not started yet) is in flight
            results = answer.get("results") or []
            if isinstance(results, dict):
                results = [{"platform": k, **v} for k, v in results.items() if isinstance(v, dict)]
            if rid == root and (status == "not_found" or (status in ("completed", "failed") and not results)):
                ev["root_empty"] = True   # N1: Upload-Post's own word that no platform has a result
            for result in results:
                if not isinstance(result, dict) or str(result.get("platform") or "").lower() != "youtube":
                    continue
                again = result.get("retried_in") if isinstance(result.get("retried_in"), dict) else {}
                if again.get("success") is True and _youtube_url(again.get("post_url")):
                    ev["found"] = {"status": "published", "post_urls": {"youtube": str(again["post_url"])},
                                   "request_id": str(again.get("request_id") or rid), "retry_of": rid}
                    ev["by"] = RETRIED_BY
                    return ev
                if again.get("success") is True:
                    ev["probable"] = True
                    ev["notes"].append("Upload-Post says a retry put it on YouTube but gives no YouTube link")
                elif again:   # M3: a retry that has not succeeded (yet): asked about in its own right
                    again_id = str(again.get("request_id") or "")
                    if again_id:
                        retries.setdefault(again_id, rid)
                        if again_id not in seen and again_id not in ids:
                            ids.append(again_id)
                    else:
                        ev["running"] = True
                if result.get("success") is True and not result.get("skipped"):
                    if _youtube_url(result.get("post_url")):
                        ev["found"] = {"status": "published", "post_urls": {"youtube": str(result["post_url"])},
                                       "request_id": rid}
                        ev["by"] = HISTORY_BY
                        return ev
                    ev["probable"] = True
                    ev["notes"].append("Upload-Post's status says YouTube took it but gives no YouTube link")
        sending = short_sending_since(rows)
        if sending:   # R3-2: an upload may still be streaming past the lease; Upload-Post may not know it yet
            ev["running"], (ev["sending"], ev["sending_timed"]) = True, sending
        if not ev["asked"]:
            ev["notes"].append("Upload-Post could not be asked")
            ev["complete"] = False
        elif unread:
            ev["notes"].append(f"Upload-Post could not be asked about {unread} of the {len(seen)} uploads")
            ev["complete"] = False
        return ev

    def _short_lookup(self, run_id: str) -> dict[str, Any]:
        rows = self.short_rows(run_id)
        if not self.short_unsettled(run_id):
            return {"status": "settled"}
        if (config.BASE_DIR / ".restore-isolated").exists():
            return {"status": "not_found", "asked": False, "running": False, "probable": False, "complete": False,
                    "note": "this is an isolated recovery copy, so Upload-Post was not asked"}
        asker = self._short_uploader()
        if asker is None or not asker.configured():
            return {"status": "not_found", "asked": False, "running": False, "probable": False, "complete": False,
                    "note": "Upload-Post is not set up"}
        ev = self._short_evidence(run_id, rows, asker)
        if ev["found"]:
            self._short_published(run_id, rows, ev["found"], ev["by"])
            return {"status": "published", "post_urls": ev["found"]["post_urls"], "by": ev["by"]}
        return {"status": "not_found", "asked": ev["asked"], "running": ev["running"], "probable": ev["probable"],
                "complete": ev["complete"] and ev["asked"], "root_empty": ev["root_empty"],
                "sending": ev.get("sending"), "sending_timed": ev.get("sending_timed", True),
                "note": "; ".join(dict.fromkeys(ev["notes"]))}

    def find_short(self, run_id: str) -> dict[str, Any]:
        """The automatic lookup before you are asked (🔎 Check YouTube Short): Upload-Post's upload history and status
        answer for each request of the Short, and each retry they name. A YouTube item that succeeded with a YouTube
        link records the Short published (confirmed_by "history", or "status-retried-in"). Read only: nothing is
        uploaded or retried. Returns {"status": "published", "post_urls"}, {"status": "not_found", "asked",
        "running", "probable", "complete", "note"}, {"status": "settled"} or {"status": "busy"} (another Short action
        of the run is in progress)."""
        with self.short_action(run_id) as held:
            if not held:
                return self._busy(run_id)
            return self._short_lookup(run_id)

    # -- your answer "It's on YouTube", and its Undo (M1)
    def settle_short(self, run_id: str, link: str | None = None) -> dict[str, Any]:
        """Your answer "It's on YouTube": the Short is recorded published (confirmed_by "operator"), with the link you
        gave when it is a YouTube address. A link that is not one is refused and nothing is recorded. Once only: a
        Short already settled is left as it is. Returns {"status": "published", "row", ...}, {"status": "refused"},
        {"status": "settled"} or {"status": "busy"}."""
        link = (link or "").strip() or None
        if link is not None and (len(link) > 300 or not _youtube_url(link)):
            return {"status": "refused", "error": "that is not a YouTube link (youtube.com or youtu.be)"}
        from .short_cover import link_problem
        if why := link_problem(self.db, run_id, link):
            return {"status": "refused", "error": why}
        with self.short_action(run_id) as held:
            if not held:
                return self._busy(run_id)
            if not self.short_unsettled(run_id):
                return {"status": "settled"}
            rid = self.short_request_ids(run_id)[0]
            payload = {"status": "published", "post_urls": {"youtube": link} if link else {}, "request_id": rid}
            if self.short_root(run_id) != rid:   # N3: the answer keeps the original a retry was for
                payload["retry_of"] = self.short_root(run_id)
            if not link:
                payload["link_note"] = "You said it is on YouTube; no link was given"
            row = self._short_published(run_id, self.short_rows(run_id), payload, OPERATOR_BY)
            if row is None:
                return {"status": "settled"}
            return {"status": "published", "post_urls": payload["post_urls"], "row": row}

    def unsettle_short(self, run_id: str, row: int) -> dict[str, Any]:
        """Undo of "It's on YouTube" (main.undo_youtube_short checks its time and token): the row it wrote becomes
        "undone" and an "unknown" row follows it, so the Short waits for 🔎 Check again; the Short's ledger entry it
        added is removed. Only while that row is still the run's newest Short row and yours. Returns {"status":
        "undone" | "gone" | "busy"}."""
        with self.short_action(run_id) as held:
            if not held:
                return self._busy(run_id)
            rows = self.short_rows(run_id)
            last = rows[-1] if rows else None
            if not last or int(last["id"]) != int(row) or last.get("status") != "published" \
                    or last["said"].get("confirmed_by") != OPERATOR_BY:
                return {"status": "gone"}
            with self.db._conn() as conn:
                conn.execute("UPDATE publications SET status = ? WHERE id = ?", (UNDONE, int(row)))
                conn.execute("DELETE FROM content_ledger WHERE run_id = ? AND platform = 'youtube-short'", (run_id,))
            self.db.record_publication(last["topic_id"], run_id, SHORT_CHANNEL, "unknown", {
                "error": "You undid “It's on YouTube”", "request_id": last["said"].get("request_id"),
                **({"retry_of": last["said"]["retry_of"]} if last["said"].get("retry_of") else {}),
                "undid": int(row), "caption": self._short_caption(rows)})
            return {"status": "undone"}

    # -- after your answer "Not there, post it"
    def repost_short(self, envelope: dict[str, Any]) -> dict[str, Any]:
        """After your answer "Not there, post it" (and only then: main.repost_youtube_short takes its one-use
        confirmation). Under the run's lease (a second tap answers {"status": "busy"}). Upload-Post is asked again
        first: found, it is recorded and nothing is sent; still uploading, or saying YouTube took it without a link,
        nothing is sent ({"status": "look_again"}). Then the Retry endpoint for the ORIGINAL upload (short_root): its
        new request is recorded and waited for. Only when Upload-Post holds no platform result for the original, or
        the retry answers a documented 404 (no such upload, or its media expired), ONE fresh upload under a new key
        (next_short_key). nothing_to_retry, job_not_finished or an unexplained 404 sends nothing ("look_again"). A row
        is written before each POST. Behind the voice licence gate, as every upload."""
        tid, run_id = envelope["topic_id"], envelope["run_id"]
        with self.short_action(run_id) as held:
            if not held:
                return self._busy(run_id)
            if not self.short_unsettled(run_id):
                return {"status": "settled"}
            until = short_retry_after([r["said"] for r in self.short_rows(run_id)])
            if until:   # rc88: YouTube refused it for the daily limit; a retry before its reset fails again
                return {"status": "look_again", "how": "limit", "retry_after": until}
            _assert_recovery_unlocked()
            gate = self.voice_gate(run_id, "YouTube Short")
            if gate["blocked"]:
                return {"status": "blocked_unlicensed", "error": gate["error"], "provider": gate["provider"]}
            uploader = self._short_uploader()
            if uploader is None or not uploader.configured():
                return {"status": "skipped", "error": "no publisher can upload YouTube Shorts"}
            found = self._short_lookup(run_id)
            if found["status"] != "not_found":
                return dict(found, how="found")
            if found["running"] or found["probable"] or not found["complete"]:
                return dict(found, status="look_again", how="lookup")
            rows = self.short_rows(run_id)
            caption = self._short_caption(rows)
            original = self.short_root(run_id)
            if not found["root_empty"]:
                sending = self._short_sending(tid, run_id, {
                    "error": "retry being sent", "request_id": original, "last_status": "retry being sent",
                    "caption": caption})
                with self._until_answered(sending):   # the POST and its bookkeeping (review round 6, R6-1)
                    try:
                        retry = uploader.retry_request(original)
                    except PublishFailed as e:   # refused: nothing was re-sent
                        self._short_answered(sending)
                        return {"status": "failed", "error": str(e), "reason": getattr(e, "said", None),
                                "how": "retry", "request_id": original, "refused": True}
                    except PublishUnknown as e:   # a retry may have started: its outcome is asked by the original
                        self.db.record_publication(tid, run_id, SHORT_CHANNEL, "unknown", {
                            "error": str(e), "request_id": original, "retry_unanswered": True, "caption": caption})
                        self._short_answered(sending)
                        return {"status": "unknown", "error": str(e), "reason": getattr(e, "said", None),
                                "how": "retry", "request_id": original}
                    if retry["outcome"] == "retrying":   # its own row first, then the one written before the POST
                        return self._short_wait(envelope, uploader, retry["request_id"], original, caption, gate,
                                                sending)
                    self._short_answered(sending)   # nothing was re-sent; nothing more is recorded (H1)
                if retry["outcome"] != "not_found":   # H1: Upload-Post holds a result for it: look again
                    named = (retry.get("published_in") or {}).get("youtube")
                    why = {"nothing_to_retry": "Upload-Post says nothing failed to retry"
                                               + (f" (a retry, {named}, published YouTube)" if named else
                                                  ": YouTube did not fail there"),
                           "not_finished": "Upload-Post says the upload has not run yet",
                           "unexplained_404": "Upload-Post answered the retry with a 404 that does not say the "
                                              "upload is gone"}[retry["outcome"]]
                    return {"status": "look_again", "how": "retry", "request_id": original, "note": why,
                            "published_in": retry.get("published_in") or {}}
            key = self.next_short_key(run_id)
            sending = self._short_sending(tid, run_id, {
                "error": "upload being sent", "request_id": key, "last_status": "upload being sent",
                "caption": caption})
            with self._until_answered(sending):   # raising, the row stays as an attempt of unknown outcome
                out = self.publish_short(dict(envelope, short_request_id=key))
                self._short_answered(sending)   # publish_short recorded its outcome under the key, or sent nothing
            return dict(out, how="fresh", request_id=key)

    def _short_wait(self, envelope: dict[str, Any], uploader: Any, new: str, original: str, caption: str | None,
                    gate: dict[str, Any], sending: int) -> dict[str, Any]:
        tid, run_id = envelope["topic_id"], envelope["run_id"]
        self.db.record_publication(tid, run_id, SHORT_CHANNEL, "unknown", {
            "error": "retry sent; its outcome not yet known", "request_id": new, "retry_of": original,
            "last_status": "retry scheduled", "caption": caption})
        self._short_answered(sending)
        try:
            res = uploader.poll(new)
        except PublishFailed as e:
            self.db.record_publication(tid, run_id, SHORT_CHANNEL, "failed",
                                       {"error": str(e), "request_id": new, "retry_of": original, **_refusal(e)})
            return {"status": "failed", "error": str(e), "reason": getattr(e, "said", None), "how": "retry",
                    "retry_after": getattr(e, "retry_after", None),
                    "request_id": new}
        except PublishUnknown as e:
            return {"status": "unknown", "error": str(e), "how": "retry", "request_id": new}
        urls = {k: v for k, v in (res.get("post_urls") or {}).items() if _youtube_url(v)}
        self._short_published(run_id, self.short_rows(run_id), dict(res, post_urls=urls, request_id=new,
                                                                    retry_of=original), "retry", gate=gate)
        return {"status": "published", "post_urls": urls, "how": "retry", "request_id": new}

    def publish_text(self, run_id: str, topic_id: str, text: str, key: str, dry_run: bool = False) -> dict[str, Any]:
        """A Facebook text post (QF-151, src/fb_text_post.py) via Upload-Post's upload_text, recorded as channel
        "upload-post:fb_text" (its receipt). A dry run records the request as it would be sent ("simulated") and sends
        nothing. The text is posted as reviewed and approved, word for word."""
        channel = "upload-post:fb_text"
        up = next((p for p in self.publishers if isinstance(p, UploadPostPublisher)), None)
        page = getattr(up, "facebook_page_id", "") or ""
        fields = [list(f) for f in text_request("", page, text, key) if f[0] != "user"]
        envelope = {"endpoint": "upload_text", "platforms": ["facebook"], "request_id": key, "text": text,
                    "fields": fields}
        if dry_run:
            self.db.record_publication(topic_id, run_id, channel, "simulated", {"envelope": envelope})
            log.info("Dry run: the Facebook text post %s was not sent.", key)
            return {"status": "simulated", "envelope": envelope}
        _assert_recovery_unlocked()
        if up is None:
            return {"status": "failed", "error": "Upload-Post is not configured (needed for Facebook text posts)"}
        try:
            res = up.publish_text(text, key)
        except NotConfigured as e:
            self.db.record_publication(topic_id, run_id, channel, "failed", {"error": str(e), "request_id": key})
            return {"status": "failed", "error": str(e)}
        except PublishFailed as e:
            self.db.record_publication(topic_id, run_id, channel, "failed", {"error": str(e), "request_id": key})
            return {"status": "failed", "error": str(e)}
        except PublishUnknown as e:
            self.db.record_publication(topic_id, run_id, channel, "unknown",
                                       {"error": str(e), "request_id": key, "platforms": ["facebook"]})
            return {"status": "unknown", "error": str(e)}
        self.db.record_publication(topic_id, run_id, channel, "published",
                                   dict(res, request_id=key, platforms=["facebook"], text=text))
        return {"status": "published", "post_urls": res.get("post_urls") or {}}

    def tiktok_room(self, now: datetime | None = None) -> str:
        """Why no TikTok may be sent now, or "": the vendor's limits (TIKTOK_DAY_LIMIT in 24 hours, TIKTOK_MINUTE_LIMIT
        in a minute), counting every TikTok request that may have gone out (published or of unknown outcome)."""
        from datetime import timedelta
        now = now or datetime.now(UTC)
        with self.db._conn() as conn:
            rows = [r[0] for r in conn.execute(
                "SELECT created_at FROM publications WHERE channel = ? AND status IN ('published', 'unknown')",
                (TIKTOK_CHANNEL,))]
        times = []
        for at in rows:
            try:
                moment = datetime.fromisoformat(at)
            except (TypeError, ValueError):
                continue
            times.append(moment if moment.tzinfo else moment.replace(tzinfo=UTC))
        if sum(now - timedelta(days=1) < t <= now for t in times) >= TIKTOK_DAY_LIMIT:
            return f"TikTok takes at most {TIKTOK_DAY_LIMIT} posts a day from one account, and that many went out"
        if sum(now - timedelta(minutes=1) < t <= now for t in times) >= TIKTOK_MINUTE_LIMIT:
            return f"TikTok takes at most {TIKTOK_MINUTE_LIMIT} posts a minute from one account"
        return ""

    def _tiktok_offered(self, up: "UploadPostPublisher", now: datetime | None = None) -> list[str] | str:
        """The privacy levels the TikTok account offers, read at most once a (UTC) day and kept in the settings; or why
        they could not be read (a failed read is not kept: the next pass reads again)."""
        day = (now or datetime.now(UTC)).astimezone(UTC).date().isoformat()
        try:
            cached = json.loads(self.db.get_setting(TIKTOK_OPTIONS_KEY) or "{}")
        except ValueError:
            cached = {}
        if isinstance(cached, dict) and cached.get("day") == day and cached.get("options"):
            return [str(x) for x in cached["options"]]
        try:
            options = up.tiktok_privacy_options()
        except Exception as e:   # noqa: BLE001 - any failure to read them holds the TikTok, nothing is sent (F1a)
            return f"TikTok's allowed privacy levels could not be read ({e}); it is tried again at the next pass"
        self.db.set_setting(TIKTOK_OPTIONS_KEY, json.dumps({"day": day, "options": options}))
        return options

    def publish_tiktok(self, envelope: dict[str, Any], booking_id: int | str, dry_run: bool = False,
                       now: datetime | None = None) -> dict[str, Any]:
        """The approved Reel cross-posted to TikTok (QF-152), recorded as channel TIKTOK_CHANNEL. `envelope` is the
        Reel's own (build_envelope: its copy checked against the review card). The TikTok caption is the Reel's own
        TikTok text (platform_copy) and must be what the review card listed for TikTok, word for word, with no bait
        and differing from every other platform's (publishable.tiktok_caption raises ReleaseBlocked otherwise); its
        credits must be whole (QF-126). is_aigc is the Reel's AI label (ai_label.assess_video, QF-65): the same video.
        A dry run records the request as it would be sent ("simulated") and sends nothing. Behind the voice licence
        gate (QF-127) and the vendor's limits (tiktok_room)."""
        from . import publishable
        run_id, topic_id = envelope["run_id"], envelope["topic_id"]
        meta = envelope["metadata"]
        text = publishable.tiktok_caption(self.db, run_id, meta)
        ledger = Path(envelope["media"]["video_path"]).parent / "provenance.json"
        if ledger.is_file():
            from .credits import CAPTION_MAX, ledger_credit_problems
            unmet = ledger_credit_problems(ledger, {"TikTok caption": text}, {"TikTok caption": CAPTION_MAX},
                                           on_page=publishable.on_page_of(envelope, ledger.parent))
            if unmet:
                from .release import ReleaseBlocked
                raise ReleaseBlocked("Not posted: a licence credit is missing from the TikTok caption. "
                                     + " ".join(unmet))
        is_aigc = bool((envelope.get("ai_label") or {}).get("on", meta.get("is_ai_generated", True)))
        key = tiktok_key(run_id, booking_id, text)
        # The level the approved card recorded binds (lander ruling, review B1): it is the one sent; a setting changed
        # since the approval holds the TikTok (never posted at either level)
        privacy = publishable.tiktok_card_privacy(self.db, run_id)
        if privacy != config.TIKTOK_PRIVACY_LEVEL:
            return {"status": "held", "error": (
                f"the TikTok privacy level changed since you approved it (the card said {privacy}, "
                f"TIKTOK_PRIVACY_LEVEL is now {config.TIKTOK_PRIVACY_LEVEL}): approve again, or set it back")}
        fields = tiktok_request(text, privacy, is_aigc, key)
        request = {"endpoint": "upload", "platforms": ["tiktok"], "request_id": key, "text": text,
                   "privacy_level": privacy, "is_aigc": is_aigc, "fields": [list(f) for f in fields],
                   "video": Path(envelope["media"]["video_path"]).name}
        if dry_run:
            self.db.record_publication(topic_id, run_id, TIKTOK_CHANNEL, "simulated", {"envelope": request})
            log.info("Dry run: the TikTok cross-post %s was not sent.", key)
            return {"status": "simulated", "envelope": request}
        _assert_recovery_unlocked()
        busy = self.tiktok_room(now)
        if busy:   # nothing sent; the booking stays and is tried again
            return {"status": "held", "error": busy}
        up = next((p for p in self.publishers if isinstance(p, UploadPostPublisher)), None)
        if up is None:
            return {"status": "failed", "error": "Upload-Post is not configured (needed for TikTok)"}
        offered = self._tiktok_offered(up, now)
        if isinstance(offered, str):   # the account's levels could not be read: nothing is posted on a guess
            return {"status": "held", "error": offered}
        if privacy not in offered:
            return {"status": "held", "error": (
                f"the TikTok account does not offer the privacy level {privacy} (it offers "
                f"{', '.join(offered)}): set TIKTOK_PRIVACY_LEVEL to one of them, or cancel the TikTok")}
        gate = self.voice_gate(run_id, "TikTok")   # the same master, so the same voice (QF-127)
        if gate["blocked"]:
            return {"status": "blocked_unlicensed", "error": gate["error"], "provider": gate["provider"]}
        base = {"request_id": key, "platforms": ["tiktok"], "privacy_level": privacy, "is_aigc": is_aigc}
        try:
            res = up.publish_tiktok(envelope["media"]["video_path"], fields, key)
        except (NotConfigured, PublishFailed) as e:
            self.db.record_publication(topic_id, run_id, TIKTOK_CHANNEL, "failed", dict(base, error=str(e)))
            return {"status": "failed", "error": str(e)}
        except PublishUnknown as e:
            self.db.record_publication(topic_id, run_id, TIKTOK_CHANNEL, "unknown", dict(base, error=str(e), text=text))
            return {"status": "unknown", "error": str(e), "request_id": key, "text": text}
        self.db.record_publication(topic_id, run_id, TIKTOK_CHANNEL, "published", dict(res, **base, text=text))
        self.voice_posted(run_id, "TikTok", gate)
        from . import content_ledger   # REL-LEDGER: the Reel's cross-post, with its own caption, on TikTok
        content_ledger.record_published(self.db, run_id, "reel", ["tiktok"], caption=text)
        return {"status": "published", "post_urls": res.get("post_urls") or {}, "request_id": key}

    def publish_photos(self, run_id: str, topic_id: str, kind: str, photos: List[str], caption: str = "",
                       platforms: Optional[List[str]] = None, dry_run: bool = False, retry_tag: str = "",
                       first_comment: str = "", once: bool = False) -> Dict[str, Any]:
        """A carousel, or a Facebook photo card, via Upload-Post only (the direct
        Graph publishers here handle Reels only). Same outcome rules as Reels: an unknown outcome
        stops there so nothing is posted twice. `retry_tag` names a deliberate re-send of a failed
        platform (operator, 2026-10-24) so its idempotency keys differ from the first attempt's. `once`: the request
        is never sent a second time, not even under its own key (a carousel's Facebook gallery: src/fb_gallery.py).
        A carousel's slides carry alt text built from what each shows (multi_format.slide_alt_text);
        `first_comment` (the credits, when they do not fit the caption) is posted under it on each platform."""
        platforms = platforms or ["facebook", "instagram"]
        if not dry_run:
            _assert_recovery_unlocked()
        channel = f"upload-post:{kind}"
        tag = f"-{retry_tag}" if retry_tag else ""
        # (photos, platforms, key) per request. A carousel goes as
        # one post per platform group; Facebook gets its own request, from its copy when the run made one
        # (carousel_fb/: no "swipe" in its text), with at most FACEBOOK_PHOTOS (5): its collage put "+3" over the
        # fourth of seven, hiding the closing slide (multi_format.facebook_pick; audit 2026-10-28; 4 until 2026-11-03).
        # Upload-Post puts a Facebook multi-photo post's caption on its first photo, which is the cover.
        slides = photos[:10]  # Instagram carousels: max 10
        fb_slides = facebook_slides(photos)
        others = [x for x in platforms if x != "facebook"]
        if "facebook" in platforms and others:
            batches = [(slides, others, f"{run_id}-{kind}-1{tag}"),
                       (fb_slides, ["facebook"], f"{run_id}-{kind}-facebook-1{tag}")]
        elif "facebook" in platforms:
            batches = [(fb_slides, ["facebook"], f"{run_id}-{kind}-1{tag}")]
        else:
            batches = [(slides, platforms, f"{run_id}-{kind}-1{tag}")]
        parts = list(range(1, len(batches) + 1))
        # The AI label (QF-65a): a request whose stills show AI media, or media whose origin cannot be traced
        # (ai_label.assess_photos, fails closed), carries Instagram's flag. Facebook has none for photo posts, so a
        # request showing AI media is not sent there (held_platforms says why). Nor is one with a still that has no
        # record (a run made before still records) unless its run's video traces wholly to real media (QF-65b;
        # operator decision 2026-11-12: fail closed; ai_label.assess_photos' facebook_hold), its clips that are gone
        # verified against the run's provenance.json by sha256 (QF-65d; no lookup elsewhere). Each rights decision
        # that verification makes (ai_label.ledger_rights, QF-65e) is logged and kept with the publication record.
        from . import ai_label
        held: dict[str, str] = {}
        flagged: dict[str, bool] = {}
        kept = []
        decisions: list[dict[str, str]] = []
        for i, (batch, batch_platforms, key) in zip(parts, batches):
            label = ai_label.assess_photos(batch)
            for decision in label.get("rights_decisions") or []:
                if decision not in decisions:
                    decisions.append(decision)
                    log.info("Rights decision (%s, %s): %s: %s", run_id, kind, decision["decision"], decision["reason"])
            flagged[key] = bool(label["on"])
            if label["facebook_hold"] and "facebook" in batch_platforms:
                held["facebook"] = ("not posted to Facebook, which has no AI label for photo posts: "
                                    + "; ".join(label["facebook_reasons"][:3]))
                batch_platforms = [x for x in batch_platforms if x != "facebook"]
            if batch_platforms:
                kept.append((i, (batch, batch_platforms, key)))
        parts, batches = [i for i, _ in kept], [b for _, b in kept]
        rights = {"rights_decisions": decisions} if decisions else {}
        if not batches:
            if not dry_run:
                self.db.record_publication(topic_id, run_id, channel, "failed",
                                           {"error": held["facebook"], "held": held, **rights})
            return {"status": "failed", "error": held["facebook"], "posted_parts": 0, "held_platforms": held, **rights}
        from .multi_format import slide_alt_text
        alt_texts = {key: [slide_alt_text(Path(p)) for p in batch] for batch, _, key in batches}
        # r5 review F6: an approved card's alt texts, when it showed one for every slide of the request
        from . import publishable
        approved = (publishable.approved_card_copy(self.db, run_id) or {}) if kind == "carousel" else {}
        for batch, batch_platforms, key in batches:
            name = "facebook" if batch_platforms == ["facebook"] else "instagram"
            shown = [approved.get(f"alt.{name}.{n}") for n in range(1, len(batch) + 1)]
            if batch and all(isinstance(a, str) and a for a in shown) and not approved.get(
                    f"alt.{name}.{len(batch) + 1}"):
                alt_texts[key] = shown
        if dry_run:  # the real plan, each request recorded as it would be sent, nothing sent
            for i, (batch, batch_platforms, key) in zip(parts, batches):
                self.db.record_publication(topic_id, run_id, channel, "simulated",
                                           {"part": i, "platforms": batch_platforms, "request_id": key, "photos": batch,
                                            "caption": _batch_caption(kind, caption, batch_platforms),
                                            "is_ai_generated": flagged.get(key, False),
                                            "alt_text": alt_texts.get(key), "first_comment": first_comment,
                                            **({"held": held} if held else {}), **rights})
            log.info("Dry run: %s not posted (%d request(s) planned).", kind, len(batches))
            return {"status": "simulated", "posted_parts": 0, "planned_parts": len(batches),
                    **({"held_platforms": held} if held else {}), **rights}
        up = next((p for p in self.publishers if isinstance(p, UploadPostPublisher)), None)
        if up is None or not up.configured():
            return {"status": "failed", "error": "Upload-Post is not configured (needed for carousels)"}
        done = []
        for i, (batch, batch_platforms, key) in zip(parts, batches):
            try:
                text = _batch_caption(kind, caption, batch_platforms)
                res = up.publish_photos("fb_gallery" if once else kind, batch, text, batch_platforms, key,
                                        alt_texts=alt_texts.get(key),
                                        first_comment=first_comment,
                                        **({"ai_generated": True} if flagged.get(key) else {}))
            except PublishFailed as e:
                self.db.record_publication(topic_id, run_id, channel, "failed",
                                           {"error": str(e), "part": i, "platforms": batch_platforms})
                status = "unknown" if done else "failed"  # an earlier request already went out
                return {"status": status, "error": str(e), "posted_parts": len(done),
                        **({"failed": {p: str(e) for p in batch_platforms}} if done else {})}   # rc102: Retry's
            except PublishUnknown as e:
                failed, ok = getattr(e, "failed", {}) or {}, getattr(e, "ok", {}) or {}
                self.db.record_publication(topic_id, run_id, channel, "unknown",
                                           {"error": str(e), "part": i, "failed": failed, "ok": ok, "platforms": batch_platforms})
                return {"status": "unknown", "error": str(e), "posted_parts": len(done), "part": i, "failed": failed, "ok": ok}
            # The request id and platforms are kept: audience metrics are fetched by them later.
            self.db.record_publication(topic_id, run_id, channel, "published",
                                       dict(res, part=i, request_id=key, platforms=batch_platforms, **rights))
            done.append(res)
        urls: Dict[str, Any] = {}
        for r in done:
            urls.update(r.get("post_urls") or {})
        from . import content_ledger   # REL-LEDGER
        if kind in content_ledger.FAMILY_KINDS:   # a photo card records its own plan (src/fb_photo_card.publish_post)
            content_ledger.record_published(self.db, run_id, kind, sorted({x for _, ps, _ in batches for x in ps}),
                                            caption=caption)
        return {"status": "published", "post_urls": urls, "posted_parts": len(done),
                **({"held_platforms": held} if held else {}), **rights}
