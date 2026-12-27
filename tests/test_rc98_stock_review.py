"""The stock beside the real review (rc98, review B1): a review recorded anew that no longer passes the release's checks
cannot be approved, so it is no video ahead, and it rings."""
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from test_ui01e_review_panel import a_review, approve_of, clean_chat, deliver, make_bot

from src import autopilot, notifications, publishable, release, stock

clean_chat = clean_chat   # its fixture


def _three(db, tmp_path, monkeypatch):
    db.set_setting(autopilot.LIVE, "1")
    bot, chat = make_bot(db, monkeypatch)
    made = []
    for i in range(3):
        root, payload = a_review(db, tmp_path, monkeypatch, f"r{i}")
        deliver(bot, db, root, payload, f"r{i}", open_=False)
        made.append((root, payload))
    stock.say_blocked(db, bot.notify)
    return bot, chat, made


def _blocked(db):
    return [i["dedupe_key"] for i in notifications.open_items(db) if i["dedupe_key"].startswith("review-blocked:")]


def test_while_a_review_is_recorded_anew_it_keeps_its_last_answer(db, tmp_path, monkeypatch, clean_chat):
    # round 3, 3a: for a moment its page says "Release checks unavailable": production started a run, and it rang
    bot, _, made = _three(db, tmp_path, monkeypatch)
    real, card, seen = release.write_release_report, publishable.card_record, []

    def write(run, dry_run=False):
        report = {**real(run, dry_run), "checked_at": str(len(seen))}
        (Path(run["master_video_path"]).parent / "release_report.json").write_text(json.dumps(report), encoding="utf-8")
        return report

    def midway(*a, **k):
        if k.get("run_id"):
            stock.say_blocked(db, bot.notify)
            seen.append((bool(stock.hold(db, k["run_id"])), stock.count(db)))
        return card(*a, **k)
    monkeypatch.setattr(release, "write_release_report", write)
    monkeypatch.setattr(publishable, "card_record", midway)
    for i, (root, payload) in enumerate(made):
        assert bot.send_approval_request(root / "master.mp4", root / "thumbnail_cover.jpg", payload, f"r{i}")
    assert seen and (True, 3) in seen and {n for _, n in seen} == {3}
    assert stock.count(db) == 3 and _blocked(db) == []


def test_no_answer_for_longer_than_half_an_hour_is_a_block(db, tmp_path, monkeypatch, clean_chat):
    bot, _, _ = _three(db, tmp_path, monkeypatch)
    now = datetime.now(UTC)
    monkeypatch.setattr(stock, "hold", lambda db, run: "Release checks unavailable for this version")
    stock.say_blocked(db, bot.notify, now - timedelta(minutes=31))
    assert _blocked(db) == []
    stock.say_blocked(db, bot.notify, now - timedelta(minutes=5))
    assert _blocked(db) == []
    assert stock.count(db) == 0   # 31 minutes by now
    stock.say_blocked(db, bot.notify, now)
    assert len(_blocked(db)) == 3
    monkeypatch.setattr(stock, "hold", lambda db, run: "")
    stock.say_blocked(db, bot.notify, now)
    assert stock.count(db) == 3 and _blocked(db) == []


def test_the_queue_s_order_reads_no_review_s_files(db, tmp_path, monkeypatch, clean_chat):
    # round 3, 3b: ranked_topics is asked every few seconds
    _three(db, tmp_path, monkeypatch)
    monkeypatch.setattr(stock, "hold", lambda *a: 1 / 0)
    regions, themes, _ = stock.worst(db)
    assert isinstance(regions, set) and isinstance(themes, set)


def test_a_renewal_that_did_not_succeed_is_asked_for_again(db, tmp_path, monkeypatch, clean_chat):
    from src.review_evidence import MADE_BEFORE_HOLD
    _three(db, tmp_path, monkeypatch)
    monkeypatch.setattr(stock, "hold", lambda *a: MADE_BEFORE_HOLD)
    assert stock.to_renew(db) == stock.to_renew(db) != [] and stock.count(db) == 3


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
        (root / "release_report.json").write_text(json.dumps(bad), encoding="utf-8")
        assert bot.send_approval_request(root / "master.mp4", root / "thumbnail_cover.jpg",
                                         db.get_run(f"r{i}")["script_payload"], f"r{i}")
    bot.review.open("r0")
    assert approve_of(chat, bot.review.board()) is None
    assert stock.count(db) == 0 and stock.wanted(db)
    stock.say_blocked(db, bot.notify)
    items = {i["dedupe_key"]: i for i in notifications.open_items(db)}
    assert {f"review-blocked:r{i}" for i in range(3)} <= set(items)
    assert all(items[f"review-blocked:r{i}"]["section"] == notifications.NEEDS for i in range(3))
