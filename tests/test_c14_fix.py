"""cand14 integration review fixes (S1-S6, N1-N5): gaps between the TikTok cross-post (QF-152), the Facebook text post
and photo card (QF-151) and Telegram G2/G9 posting consent, each driven through the bot's own dispatch where a tap is
involved. Every request is stubbed; nothing reaches a network."""
import json
from datetime import UTC, timedelta
from types import SimpleNamespace


from src import control, posting_view
from tests.test_qf152_tiktok import RUN, SLOT, _booked_tiktok
from tests import test_qf152_tiktok as qf152
from tests.test_ui01b_dashboard_in_place import make_bot

review, tiktok_on = qf152.review, qf152.tiktok_on   # QF-152's fixtures, used by name below
_IDS = iter(range(1, 100_000))


def _dispatch(db, c, monkeypatch, **actions):
    """The bot on an offline Telegram, the real command handler with the coordinator's own posting methods."""
    bot, wire = make_bot(db, monkeypatch)
    names = {"cancelpost": "cancel_post", "retryreel": "retry_reel", "rebook": "rebook_followers",
             "pubok": "confirm_posted", "pubno": "confirm_not_posted", "retrypost": "retry_post",
             "carspace": "post_carousel_anyway"}
    run_actions = {n: getattr(c, m) for n, m in names.items()}
    run_actions.update(actions)
    handle = control.make_command_handler(db, lambda: None, lambda: "", run_actions=run_actions)
    wire.messages[42] = {"text": "a card"}

    def tap(data):
        before = len(wire.calls)
        bot._process_update({"callback_query": {"id": f"q{next(_IDS)}", "data": data, "from": {"id": 7},
                                                "message": {"message_id": 42, "chat": {"id": 100}}}}, handle)
        return wire.calls[before:]
    return SimpleNamespace(bot=bot, wire=wire, tap=tap, handle=handle)


def _said(calls) -> str:
    return "\n".join(str(d.get("text") or d.get("caption") or "") for _, d in calls)


def _buttons(calls) -> list[dict]:
    out = []
    for _, d in calls:
        markup = d.get("reply_markup")
        rows = (json.loads(markup) if isinstance(markup, str) else markup or {}).get("inline_keyboard", [])
        out += [b for row in rows for b in row]
    return out


def _data(calls, prefix) -> str:
    found = [b["callback_data"] for b in _buttons(calls) if b.get("callback_data", "").startswith(prefix)]
    assert found, f"no {prefix} button in {_said(calls)}"
    return found[0]


def _tiktoks(db, *statuses):
    return [p for p in db.list_scheduled_posts(statuses, run_id=RUN) if p["kind"] == "tiktok"]


# ------------------------------------------------------------------ S1: Cancel Reel, then the run posted again
def test_s1_cancel_reel_then_post_again_books_the_approved_tiktok_again(review, monkeypatch, tiktok_on):
    db, run_dir = review
    c, _, posts = _booked_tiktok(db, monkeypatch)
    c.topic_engine = SimpleNamespace(record_status=lambda *a, **k: None)
    db.update_run(RUN, "scheduled")
    reel = db.add_scheduled_post(RUN, "reel", SLOT.astimezone(UTC).isoformat(), [])
    desk = _dispatch(db, c, monkeypatch)
    asked = desk.tap(f"cancelask:{reel}")
    assert "TikTok" in _said(asked)
    desk.tap(_data(asked, "cancelpost:"))                               # ✅ Yes, cancel it
    tik = _tiktoks(db, "cancelled")
    assert [p["detail"] for p in tik] == [{"reason": "cancelled with its Reel"}]
    reel_row = next(p for p in db.list_scheduled_posts(("cancelled",), run_id=RUN) if p["kind"] == "reel")
    assert reel_row["detail"] == {"reason": "cancelled by the operator"}
    text, _ = posting_view.posting_episode(db, RUN)
    assert "you cancelled its Reel" in text
    # Post for real books its followers again (main.promote_run / schedule_run -> _book_followers): the TikTok too
    lines = c._book_followers(RUN, run_dir, SLOT + timedelta(days=1))
    assert any(x.startswith("🎵 TikTok: ") and "not booked" not in x for x in lines), lines
    assert len(_tiktoks(db, "pending")) == 1
    assert c._book_tiktok(db.get_run(RUN), SLOT + timedelta(days=1)) == []   # booked once, never twice
    assert len(_tiktoks(db, "pending")) == 1


def test_s1_a_tiktok_you_cancelled_alone_stays_cancelled_and_the_receipt_says_so(review, monkeypatch, tiktok_on):
    db, run_dir = review
    c, _, posts = _booked_tiktok(db, monkeypatch)
    desk = _dispatch(db, c, monkeypatch)
    asked = desk.tap(f"cancelask:{posts[0]['id']}")
    assert "Only this TikTok booking is cancelled" in _said(asked)
    desk.tap(_data(asked, "cancelpost:"))
    assert _tiktoks(db, "cancelled")[0]["detail"] == {"reason": "cancelled by the operator"}
    lines = c._book_followers(RUN, run_dir, SLOT + timedelta(days=1))
    assert "🎵 TikTok: not booked (you cancelled it)" in lines and not _tiktoks(db, "pending")
