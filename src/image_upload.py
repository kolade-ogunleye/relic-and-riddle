"""Durable, per-operator image upload prompts. A file is not an approved asset."""
import json
import threading
import time
from functools import wraps
from pathlib import Path
from urllib.parse import urlparse
from uuid import uuid4

from .credits import SHARE_ALIKE_REFUSED, license_allowed, names_share_alike
from .telegram_images import MAX_BYTES, add_image, topic_for, topic_ref

STEPS = ("file", "source", "licence", "licence_url", "author")
PROMPTS = {
    "file": "Send the image as a photo or image document. Documents preserve resolution.",
    "source": "Send the public source page URL for this image, or tap I took this photo if it is your own.",
    "licence": ("Choose the image's licence below. It must match the source; use Cancel if rights are uncertain. "
                "A photo marked only public domain is not used: a video needs proof it is free worldwide, so choose "
                "CC0 when the source waives its rights."),
    "licence_url": "Send the public URL that documents this image's licence.",
    "author": "Send the photographer/creator's name for attribution.",
}


# Your own photograph: you hold the copyright, so the licence you grant is documented by its deed.
OWN_WORK_LICENCES = {"CC0": "https://creativecommons.org/publicdomain/zero/1.0/",
                     "CC BY 4.0": "https://creativecommons.org/licenses/by/4.0/"}

_LOCK = threading.RLock()
OPEN_SECONDS = 1800   # rc102: an upload takes your words and pictures this long after its last step


def waits(state) -> bool:
    """Whether an upload still takes what is typed or sent. An older one keeps its picture and its answers, and "Send my
    own" goes on with it: left for days, it took a posting time as the photographer's name."""
    return bool(state) and time.time() - float(state.get("at") or 0) < OPEN_SECONDS


def serialized(method):
    @wraps(method)
    def call(*args, **kwargs):
        with _LOCK:
            return method(*args, **kwargs)
    return call


class TopicSwitch(ValueError):
    """Upload was opened for another topic while an upload is open: `state` is the open one, `topic` the new one."""

    def __init__(self, state, topic):
        super().__init__(f"An upload for {state.get('title')} is open")
        self.state, self.topic = state, topic


class ImageUpload:
    def __init__(self, db, root, assets):
        self.db, self.root, self.assets = db, Path(root), Path(assets)

    def key(self, chat, user):
        return f"guided_image:{chat}:{user}"

    def load(self, chat, user):
        try:
            state = json.loads(self.db.get_setting(self.key(chat, user)) or "null")
            if state is not None and (not isinstance(state, dict) or state.get("stage") not in STEPS + ("complete",)):
                return None
            return state
        except (ValueError, TypeError):
            return None

    def save(self, chat, user, state):
        if state is not None:
            state["at"] = time.time()
        self.db.set_setting(self.key(chat, user), json.dumps(state))

    @serialized
    def begin(self, chat, user, ref, message_id):
        """Opens (or resumes) the upload for the topic `ref`. An upload open for another topic is never resumed in
        its place: TopicSwitch carries both, so the operator chooses (QF-218: Upload on B staged B's photo in A)."""
        from .photo_directions import upload_target

        ref, line = upload_target(ref)
        state = self.load(chat, user)
        topic = topic_for(self.db, ref)
        if line and state and (state.get("topic") != topic["id"] or state.get("for_line") != line):
            raise ValueError("Finish or cancel the open upload before choosing a different sentence.")
        if state and state.get("topic") != topic["id"]:
            state["choosing"] = topic["id"]   # until you choose, nothing is staged or answered into it
            self.save(chat, user, state)
            raise TopicSwitch(state, topic)
        if state:
            state.pop("choosing", None)   # resumed: it takes files and answers again
            state["message_id"] = message_id
        else:
            state = self._new(chat, user, topic, message_id)
            if line:
                state["for_line"] = line
        self.save(chat, user, state)
        return state

    def _new(self, chat, user, topic, message_id):
        return {"chat": chat, "user": user, "id": uuid4().hex, "topic": topic["id"], "title": topic["title"],
                "stage": "file", "message_id": message_id, "rights": {}}

    @serialized
    def switch(self, chat, user, expected_prefix, ref, message_id):
        """Start the upload for `ref` in place of the open one whose id starts with `expected_prefix`: that one is
        cancelled (its staged file removed); a replayed or older Start tap leaves an upload already for `ref` as it
        is, and refuses any other (QF-218)."""
        state = self.load(chat, user)
        topic = topic_for(self.db, ref)
        if state and state.get("topic") == topic["id"]:
            state["message_id"] = message_id
        elif not state or not state["id"].startswith(expected_prefix):
            # no upload open (B was cancelled or completed since), or another one: a replayed tap does nothing
            raise ValueError("This upload button is stale; use the current prompt")
        else:
            old = self.root / (state["id"] + ".image")
            state = self._new(chat, user, topic, message_id)
            self.save(chat, user, state)
            old.unlink(missing_ok=True)
            return state
        self.save(chat, user, state)
        return state

    def _unchosen(self, state):
        """An upload waiting for Resume or Start new (QF-218) takes no file and no answer: the choice again."""
        if state and state.get("choosing"):
            raise TopicSwitch(state, topic_for(self.db, state["choosing"], check_producing=False))

    @serialized
    def file(self, chat, user, content, expected_id):
        state = self.load(chat, user)
        if not state or state["id"] != expected_id or state["stage"] != "file":
            return None  # A late download cannot resurrect a cancelled upload.
        self._unchosen(state)
        if len(content) > MAX_BYTES:
            raise ValueError("Image exceeds 20 MiB")
        from .telegram_images import opened_image
        with opened_image(content) as image:
            image.verify()
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / (state["id"] + ".image")).write_bytes(content)
        state["stage"] = "source"
        self.save(chat, user, state)
        return state

    @serialized
    def own_work(self, chat, user, expected_id):
        """The operator states they took the photo: no public source page; the licence is theirs to grant."""
        state = self.load(chat, user)
        if not state or state["id"] != expected_id or state["stage"] != "source":
            raise ValueError("This upload button is stale; use the current prompt")
        self._unchosen(state)
        state["rights"]["source"] = "Own work (photographed by the operator)"
        state["rights"]["own_work"] = True
        state["stage"] = "licence"
        self.save(chat, user, state)
        return state

    @serialized
    def answer(self, chat, user, value, expected_id=None, expected_stage=None):
        state = self.load(chat, user)
        if not state:
            raise ValueError("No upload is active; open /photos")
        self._unchosen(state)
        if (expected_id and state["id"] != expected_id) or (expected_stage and state["stage"] != expected_stage):
            raise ValueError("This upload button is stale; use the current prompt")
        stage, value = state["stage"], value.strip()
        if stage == "file":
            raise ValueError(PROMPTS[stage])
        if stage in ("source", "licence_url") and (urlparse(value).scheme not in {"http", "https"} or not urlparse(value).netloc):
            raise ValueError("Send a public HTTP(S) URL, or Cancel")
        if stage == "source":   # an excluded source is refused where it is named (QF-126); one that a licence
            # can clear (ESA under CC BY-SA 3.0 IGO) is decided with the licence, when the image is added
            from .source_policy import refuse_blocked
            refuse_blocked({"source_url": value, "license": "CC BY-SA 3.0 IGO"})
        if stage == "licence" and names_share_alike(value):   # typed, or the button of a card an older release sent
            raise ValueError(SHARE_ALIKE_REFUSED)
        if stage == "licence" and not license_allowed(value):
            raise ValueError("Supported licences are PD, CC0 and CC BY; approval still requires human review")
        if stage == "licence" and state["rights"].get("own_work"):
            if value not in OWN_WORK_LICENCES:
                raise ValueError("For your own photo choose CC0 or CC BY 4.0")
            state["rights"]["licence"], state["rights"]["licence_url"] = value, OWN_WORK_LICENCES[value]
            state["stage"] = "author"
            self.save(chat, user, state)
            return state
        if not value or len(value) > 1500:
            raise ValueError("Enter a non-empty value of at most 1,500 characters")
        state["rights"][stage] = value
        index = STEPS.index(stage)
        if index + 1 < len(STEPS):
            state["stage"] = STEPS[index + 1]
            self.save(chat, user, state)
            return state
        try:
            content = (self.root / (state["id"] + ".image")).read_bytes()
        except FileNotFoundError:
            self.save(chat, user, None)
            raise ValueError("The staged photo is missing. Check Pictures before opening a new upload.") from None
        options = {"for_line": state["for_line"], "upload_id": state["id"]} if state.get("for_line") else {}
        topic_id = add_image(self.db, self.assets, topic_ref(state["topic"]), state["rights"], content, user, **options)
        self.cancel(chat, user)
        return {"stage": "complete", "topic": topic_id, "message_id": state["message_id"]}

    @serialized
    def cancel(self, chat, user, expected_id=None):
        state = self.load(chat, user)
        if expected_id and (not state or state["id"] != expected_id):
            raise ValueError("This upload button is stale; use the current prompt")
        # If closing fails, an author retry still needs the bytes to identify the saved upload.
        self.save(chat, user, None)
        if state:
            (self.root / (state["id"] + ".image")).unlink(missing_ok=True)
