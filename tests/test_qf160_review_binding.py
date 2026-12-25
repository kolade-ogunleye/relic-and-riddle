"""Only an acknowledged media delivery can replace the evidence checked at decision and publication."""
import os

import pytest

from src import config, telegram_bot
from src.telegram_state import get
from tests.test_ui01e_review_panel import a_review, approve_of, deliver, make_bot, tap
from tests.test_ui01e_review_panel import clean_chat as clean_chat


def film(chat, mid):
    """The bytes of the video a message shows."""
    return chat.files[chat.messages[mid]["video"]]


def binding(db, run_id, mid):
    return get(db, "review-card", f"{run_id}:{mid}"), get(db, "review-files", f"{run_id}:{mid}")


def replace_bytes(path):
    """Replace a file in place, including the same-size, same-timestamp case that used to reuse old IDs."""
    if not path.exists():
        path.write_bytes(b"first evidence")
    stat = path.stat()
    path.write_bytes(bytes(b ^ 1 for b in path.read_bytes()))
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))


@pytest.mark.parametrize("changed", ["master.mp4", "carousel/carousel_slide_01.jpg", "master.composition.json",
                                     "provenance.json", "master.srt"])
def test_only_a_review_shown_again_can_bind_changed_files(db, tmp_path, monkeypatch, changed):
    from main import PipelineCoordinator
    bot, chat = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, "shown")
    path = root / changed
    if not path.exists():
        path.write_bytes(b"first evidence")
    mid = deliver(bot, db, root, payload, "shown")
    action, first = approve_of(chat, mid), binding(db, "shown", mid)
    replace_bytes(path)
    assert tap(bot, action, mid) is None and not approve_of(chat, bot.review.board())

    chat.says.update(sendVideo="down", editMessageMedia="down", editMessageCaption="down", editMessageText="down",
                     sendRichMessage="down")                             # recorded anew, but not shown: nothing is bound
    deliver(bot, db, root, payload, "shown")
    assert tap(bot, action, mid) is None and db.get_approval("shown")["decision"] == "pending"
    chat.says.clear()
    bot.review.open("shown")
    new = bot.review.board()
    assert binding(db, "shown", new) != first and film(chat, new) == (root / "master.mp4").read_bytes()
    assert tap(bot, action, mid) is None
    assert tap(bot, approve_of(chat, new), new) == "approved"
    coordinator = object.__new__(PipelineCoordinator)
    coordinator.db = db
    assert coordinator._binding_problem("shown") is None
    replace_bytes(path)
    assert coordinator._binding_problem("shown")


def test_a_slide_drawn_again_under_its_name_is_shown_anew(db, tmp_path, monkeypatch):
    bot, chat = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, "slides")
    deliver(bot, db, root, payload, "slides")
    slide = root / "carousel" / "carousel_slide_01.jpg"
    old = bot.review.record("slides")["pictures"][0]["id"]
    replace_bytes(slide)
    deliver(bot, db, root, payload, "slides")
    bot.review.open("slides")
    new = bot.review.record("slides")["pictures"][0]["id"]
    assert new != old and chat.files[new] == slide.read_bytes()
    assert new in chat.messages[bot.review.message()]["rich_message"]


def test_file_rewritten_while_http_reads_still_shows_only_the_verified_bytes(db, tmp_path, monkeypatch):
    bot, chat = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, "being-sent")
    video = root / "master.mp4"
    original = video.read_bytes()

    def change_during_send(url, **kwargs):
        if url.endswith("/sendVideo"):
            video.write_bytes(b"an unseen cut")
            try:
                return chat.post(url, **kwargs)
            finally:
                video.write_bytes(original)
        return chat.post(url, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(telegram_bot, "_post", change_during_send)
        mid = deliver(bot, db, root, payload, "being-sent")
    assert film(chat, mid) == original
    assert tap(bot, approve_of(chat, mid), mid) == "approved"


def test_a_previous_proxy_cannot_authorize_a_new_master(db, tmp_path, monkeypatch):
    bot, chat = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, "proxy")
    proxy, cover = root / "review_proxy.mp4", root / "thumbnail_cover.jpg"
    proxy.write_bytes(b"first preview")
    from src.telegram_state import record_proxy
    record_proxy(root / "master.mp4", proxy)
    mid = deliver(bot, db, root, payload, "proxy")
    replace_bytes(root / "master.mp4")
    action = approve_of(chat, mid)
    assert tap(bot, action, mid) is None
    assert bot.send_approval_request(proxy, cover, payload, "proxy") is None
    assert tap(bot, action, mid) is None and db.get_approval("proxy")["decision"] == "pending"
    proxy.write_bytes(b"replacement preview")
    from src.telegram_state import record_proxy
    record_proxy(root / "master.mp4", proxy)   # the producer's record: this preview is of the new master
    assert bot.send_approval_request(proxy, cover, payload, "proxy")
    mid = bot.review.board()
    assert film(chat, mid) == proxy.read_bytes() and tap(bot, approve_of(chat, mid), mid) == "approved"


def test_a_late_resend_preserves_the_message_of_an_approved_cut(db, tmp_path, monkeypatch):
    from main import PipelineCoordinator
    bot, chat = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, "decided")
    mid = deliver(bot, db, root, payload, "decided")
    assert tap(bot, approve_of(chat, mid), mid) == "approved"
    replace_bytes(root / "master.mp4")
    before = db.get_approval("decided")
    assert deliver(bot, db, root, payload, "decided") is None
    assert db.get_approval("decided") == before
    coordinator = object.__new__(PipelineCoordinator)
    coordinator.db = db
    assert coordinator._binding_problem("decided")
    # A previously affected Telegram row still identifies its decision source after losing the message ID.
    with db._conn() as conn:
        conn.execute("UPDATE approvals SET telegram_message_id=NULL WHERE run_id='decided'")
    assert coordinator._binding_problem("decided") and coordinator._approval_broken("decided")


@pytest.mark.parametrize("clean", [True, False])
@pytest.mark.parametrize("foreign", ["video", "cover"])
def test_a_review_requires_the_selected_runs_actual_media(db, tmp_path, monkeypatch, clean, foreign):
    bot, chat = make_bot(db, monkeypatch)
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", clean)
    root, payload = a_review(db, tmp_path, monkeypatch, "selected")
    other, _ = a_review(db, tmp_path, monkeypatch, "other")
    video = (other if foreign == "video" else root) / "master.mp4"
    cover = root / ("master.mp4" if foreign == "cover" else "thumbnail_cover.jpg")
    assert bot.send_approval_request(video, cover, payload, "selected") is None
    assert not any(m in {"sendVideo", "sendMediaGroup", "sendPhoto"} for m, _ in chat.calls)
    assert db.get_approval("selected")["decision"] == "pending"
    assert db.get_approval("selected")["telegram_message_id"] is None
