"""The stock beside the real review (rc98, review B1): a review recorded anew that no longer passes the release's checks
cannot be approved, so it is no video ahead, and it rings."""
import json

from test_ui01e_review_panel import a_review, approve_of, clean_chat, deliver, make_bot

from src import autopilot, notifications, release, stock

clean_chat = clean_chat   # its fixture


def test_a_renewal_that_blocks_ends_the_rest_of_production_and_rings(db, tmp_path, monkeypatch, clean_chat):
    db.set_setting(autopilot.LIVE, "1")
    bot, chat = make_bot(db, monkeypatch)
    for i in range(3):
        root, payload = a_review(db, tmp_path, monkeypatch, f"r{i}")
        deliver(bot, db, root, payload, f"r{i}", open_=False)
    assert stock.full(db)
    stock.say_blocked(db, bot.notify)
    reports = release._ui01e_reports
    for i in range(3):
        root = tmp_path / f"r{i}"
        bad = json.loads(json.dumps(reports[str(root)]))
        bad["status"] = "fail"
        next(c for c in bad["checks"] if c["name"] == "facts").update(status="fail", detail="made under earlier rules")
        reports[str(root)] = bad
        assert bot.send_approval_request(root / "master.mp4", root / "thumbnail_cover.jpg",
                                         db.get_run(f"r{i}")["script_payload"], f"r{i}")
    bot.review.open("r0")
    assert approve_of(chat, bot.review.board()) is None
    assert stock.count(db) == 0 and stock.wanted(db)
    stock.say_blocked(db, bot.notify)
    items = {i["dedupe_key"]: i for i in notifications.open_items(db)}
    assert {f"review-blocked:r{i}" for i in range(3)} <= set(items)
    assert all(items[f"review-blocked:r{i}"]["section"] == notifications.NEEDS for i in range(3))
