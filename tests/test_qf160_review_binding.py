"""Only an acknowledged media delivery can replace the evidence checked at decision and publication."""
import os

import pytest

from src import config, telegram_bot, telegram_layout
from src.telegram_state import get
from tests import test_qf158_review_delivery
from tests.test_ui01e_review_panel import a_review, deliver
from tests.test_ui01e_review_panel import clean_chat as clean_chat

wire = test_qf158_review_delivery.wire


def replace_bytes(path):
    """Replace a file in place, including the same-size, same-timestamp case that used to reuse old IDs."""
    if not path.exists():
        path.write_bytes(b"first evidence")
    stat = path.stat()
    path.write_bytes(bytes(b ^ 1 for b in path.read_bytes()))
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))


@pytest.mark.parametrize("changed", ["master.mp4", "stories/story_01.jpg", "master.composition.json",
                                     "provenance.json", "master.srt"])
def test_worker_caption_and_refused_resend_cannot_bind_an_unseen_revision(db, tmp_path, monkeypatch, wire, changed):
    from main import PipelineCoordinator
    bot = wire.bot
    root, payload = a_review(db, tmp_path, monkeypatch, "shown")
    path = root / changed
    if not path.exists():
        path.write_bytes(b"first evidence")
    mid = deliver(bot, db, root, payload, "shown")
    old_bytes = wire.visible[mid]
    key = f"shown:{mid}"
    old_binding = get(db, "review-card", key), get(db, "review-files", key)
    action = wire.approve_button(mid)
    replace_bytes(path)
    assert wire.tap(action, mid) is None

    telegram_layout.release(db, bot.layout.owner)
    assert telegram_layout.acquire(db, "other-renderer")
    other, script = a_review(db, tmp_path, monkeypatch, "queued")
    deliver(bot, db, other, script, "queued")
    telegram_layout.release(db, "other-renderer")
    assert bot.layout.take()
    wire.sent.clear()
    assert bot.review.redraw_if_asked()
    assert ("editMessageCaption", []) in wire.sent and not any(m == "editMessageMedia" for m, _ in wire.sent)
    assert wire.visible[mid] == old_bytes
    assert get(db, "review-card", f"queued:{mid}") is None
    assert (get(db, "review-card", key), get(db, "review-files", key)) == old_binding
    assert wire.tap(wire.approve_button(mid), mid) is None

    wire.refuse["editMessageMedia"] = 429
    assert deliver(bot, db, root, payload, "shown") is None
    assert (get(db, "review-card", key), get(db, "review-files", key)) == old_binding
    assert wire.visible[mid] == old_bytes
    assert wire.tap(action, mid) is None and db.get_approval("shown")["decision"] == "pending"
    wire.refuse.clear()
    assert deliver(bot, db, root, payload, "shown") == mid
    assert (get(db, "review-card", key), get(db, "review-files", key)) != old_binding
    assert wire.visible[mid] == (root / "master.mp4").read_bytes()
    assert wire.tap(wire.approve_button(mid), mid) == "approved"
    coordinator = object.__new__(PipelineCoordinator)
    coordinator.db = db
    assert coordinator._binding_problem("shown") is None
    replace_bytes(path)
    assert coordinator._binding_problem("shown")


def test_same_path_slide_uses_its_new_bytes_and_file_id(db, tmp_path, monkeypatch, wire):
    bot = wire.bot
    root, payload = a_review(db, tmp_path, monkeypatch, "story")
    mid = deliver(bot, db, root, payload, "story")
    key = db.run_key("story")
    wire.tap(f"rvt:{key}:pic", mid)
    slide = root / "carousel" / "carousel_slide_01.jpg"
    assert wire.visible[mid] == slide.read_bytes()
    old_id = bot.review.record("story")["pictures"][0]["id"]
    replace_bytes(slide)
    deliver(bot, db, root, payload, "story")
    wire.tap(f"rvt:{key}:pic", mid)
    assert bot.review.record("story")["pictures"][0]["id"] != old_id
    assert wire.visible[mid] == slide.read_bytes()
    wire.tap(f"rvt:{key}:sum", mid)
    assert wire.tap(wire.approve_button(mid), mid) == "approved"


def test_file_rewritten_while_http_reads_still_shows_only_the_verified_bytes(db, tmp_path, monkeypatch, wire):
    root, payload = a_review(db, tmp_path, monkeypatch, "being-sent")
    video = root / "master.mp4"
    original = video.read_bytes()

    def change_during_send(url, **kwargs):
        if url.endswith("/sendVideo"):
            video.write_bytes(b"an unseen cut")
            try:
                return wire.post(url, **kwargs)
            finally:
                video.write_bytes(original)
        return wire.post(url, **kwargs)

    monkeypatch.setattr(telegram_bot, "_post", change_during_send)
    mid = deliver(wire.bot, db, root, payload, "being-sent")
    assert wire.visible[mid] == original
    assert wire.tap(wire.approve_button(mid), mid) == "approved"


def test_a_previous_proxy_cannot_authorize_a_new_master(db, tmp_path, monkeypatch, wire):
    root, payload = a_review(db, tmp_path, monkeypatch, "proxy")
    proxy, cover = root / "review_proxy.mp4", root / "thumbnail_cover.jpg"
    proxy.write_bytes(b"first preview")
    from src.telegram_state import record_proxy
    record_proxy(root / "master.mp4", proxy)
    mid = deliver(wire.bot, db, root, payload, "proxy")
    replace_bytes(root / "master.mp4")
    action = wire.approve_button(mid)
    assert wire.tap(action, mid) is None
    assert wire.bot.send_approval_request(proxy, cover, payload, "proxy") is None
    assert wire.tap(action, mid) is None and db.get_approval("proxy")["decision"] == "pending"
    proxy.write_bytes(b"replacement preview")
    from src.telegram_state import record_proxy
    record_proxy(root / "master.mp4", proxy)   # the producer's record: this preview is of the new master
    assert wire.bot.send_approval_request(proxy, cover, payload, "proxy") == mid
    assert wire.visible[mid] == proxy.read_bytes() and wire.tap(wire.approve_button(mid), mid) == "approved"


def test_a_late_resend_preserves_the_message_of_an_approved_cut(db, tmp_path, monkeypatch, wire):
    from main import PipelineCoordinator
    root, payload = a_review(db, tmp_path, monkeypatch, "decided")
    mid = deliver(wire.bot, db, root, payload, "decided")
    assert wire.tap(wire.approve_button(mid), mid) == "approved"
    replace_bytes(root / "master.mp4")
    before = db.get_approval("decided")
    assert deliver(wire.bot, db, root, payload, "decided") is None
    assert db.get_approval("decided") == before
    coordinator = object.__new__(PipelineCoordinator)
    coordinator.db = db
    assert coordinator._binding_problem("decided")
    # A previously affected Telegram row still identifies its decision source after losing the message ID.
    with db._conn() as conn:
        conn.execute("UPDATE approvals SET telegram_message_id=NULL WHERE run_id='decided'")
    assert coordinator._binding_problem("decided") and coordinator._approval_broken("decided")


def test_a_cover_only_edit_cannot_bind_media_from_a_failed_resend(db, tmp_path, monkeypatch):
    from tests.test_telegram_release_safety import _numbered_bot
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", False)
    root, payload = a_review(db, tmp_path, monkeypatch, "album")
    bot, _ = _numbered_bot(db, monkeypatch)
    card = deliver(bot, db, root, payload, "album")
    proof = get(db, "review-card", f"album:{card}")
    assert card and proof
    replace_bytes(root / "master.mp4")
    bot, _ = _numbered_bot(db, monkeypatch, fail_card=True)
    assert deliver(bot, db, root, payload, "album") is None
    replace_bytes(root / "thumbnail_cover.jpg")
    assert not bot.refresh_review_cover("album")
    assert db.get_approval("album")["telegram_message_id"] is None
    assert get(db, "review-card", f"album:{card}") == proof


@pytest.mark.parametrize("partial", ["missing", "duplicate"])
def test_an_incomplete_album_receipt_keeps_approval_pending(db, tmp_path, monkeypatch, partial):
    from tests.test_telegram_release_safety import _numbered_bot
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", False)
    root, payload = a_review(db, tmp_path, monkeypatch, "incomplete")
    bot, _ = _numbered_bot(db, monkeypatch)
    api = bot._api

    def reply(method, **kwargs):
        response = api(method, **kwargs)
        if method == "sendMediaGroup":
            return response[:-1] if partial == "missing" else [response[0]] * len(response)
        return response

    monkeypatch.setattr(bot, "_api", reply)
    assert deliver(bot, db, root, payload, "incomplete") is None
    assert get(db, "review-media", "incomplete") is None
    approval = db.get_approval("incomplete")
    assert approval["decision"] == "pending" and approval["telegram_message_id"] is None


@pytest.mark.parametrize(("clean", "v2"), [(True, False), (False, False), (False, True)])
@pytest.mark.parametrize("foreign", ["video", "cover"])
def test_all_review_layouts_require_the_selected_runs_actual_media(db, tmp_path, monkeypatch, wire, clean, v2, foreign):
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", clean)
    monkeypatch.setattr(config, "TELEGRAM_CARDS_V2", v2)
    root, payload = a_review(db, tmp_path, monkeypatch, "selected")
    other, _ = a_review(db, tmp_path, monkeypatch, "other")
    video = (other if foreign == "video" else root) / "master.mp4"
    cover = root / ("master.mp4" if foreign == "cover" else "thumbnail_cover.jpg")
    assert wire.bot.send_approval_request(video, cover, payload, "selected") is None
    assert not any(m in {"sendVideo", "sendMediaGroup", "sendPhoto"} for m, _ in wire.sent)
    assert db.get_approval("selected")["decision"] == "pending"
    assert db.get_approval("selected")["telegram_message_id"] is None
