"""QF-157. An acknowledged video still needs a current gate and the exact posting copy."""
import json

import pytest

from src import publishable, release
from src.telegram_state import put
from tests import test_ui01e_review_panel as panel


def callback(data, mid, qid, who, chat):
    return {"id": qid, "data": data, "from": {"id": who}, "message": {"message_id": mid, "chat": {"id": chat}}}


def damage(db, root, fault):
    gate = root / "release_report.json"
    if fault == "missing":
        gate.unlink()
    elif fault == "corrupt-record":
        with db._conn() as conn:
            conn.execute("UPDATE telegram_transport SET value=? WHERE namespace=? AND key=?",
                         ("{", publishable.REVIEW_COPY, root.name))
    elif fault == "changed-mode":
        db.set_setting("run_mode:" + root.name, "dry_run")
    elif fault in ("copy-error", "changed-copy", "missing-carousel", "malformed-hashtags"):
        posted = publishable.load_record(db, root.name)
        if fault == "copy-error":
            posted["error"] = "The post text could not be determined."
        elif fault == "missing-carousel":
            assert "carousel.instagram" in posted["copy"]
            posted["copy"] = {k: v for k, v in posted["copy"].items() if not k.startswith("carousel.")}
        elif fault == "malformed-hashtags":
            posted["hashtags"] = [{}]
            put(db, publishable.REVIEW_COPY, root.name, posted)
            return
        else:
            posted["copy"]["reel.caption"] = "A different caption"
        publishable.save_record(db, root.name, posted, release=json.loads(gate.read_text(encoding="utf-8")))
    else:
        gate.write_text({
            "malformed": "{",
            "empty": '{"checks":[]}',
            "invalid-shape": '{"checks":[{}]}',
            "unknown-status": '{"checks":[{"name":"duration","status":"unknown"}]}',
            "changed-report": '{"checks":[{"name":"other","status":"pass"}]}',
        }[fault], encoding="utf-8")


def clean_review(db, tmp_path, monkeypatch):
    panel.clean_chat.__wrapped__(monkeypatch)
    bot, fake = panel.make_bot(db, monkeypatch)
    root, payload = panel.a_review(db, tmp_path, monkeypatch, "episode")
    mid = panel.deliver(bot, db, root, payload, root.name)
    return bot, fake, root, payload, mid


def button(fake, mid, label):
    return next(b["callback_data"] for row in panel.rows(fake, mid) for b in row if b["text"] == label)


@pytest.mark.parametrize("fault", [
    "missing", "malformed", "empty", "copy-error", "changed-copy", "corrupt-record",
    "invalid-shape", "unknown-status", "changed-report", "missing-carousel", "changed-mode", "malformed-hashtags",
])
def test_panel_offer_posts_and_stale_tap_agree(db, tmp_path, monkeypatch, fault):
    bot, fake, root, _, mid = clean_review(db, tmp_path, monkeypatch)
    approved = panel.approve_of(fake, mid)
    damage(db, root, fault)

    assert bot.review.tap(callback(approved, mid, "stale", 7, 100)) is None
    assert db.get_approval(root.name)["decision"] == "pending"
    bot.review.draw()
    assert not panel.approve_of(fake, mid)
    copy_held = fault in ("copy-error", "changed-copy", "corrupt-record", "missing-carousel",
                          "changed-mode", "malformed-hashtags")
    why = "Why: Posting held · post text needs attention" if copy_held else "Why: the checks did not finish"
    assert why in panel.card(bot)
    fix = "🎬 Open it again" if copy_held else "🔍 Run the checks again"
    assert button(fake, mid, fix) == f"resend:{db.run_key(root.name)}"
    if fault == "copy-error":
        assert "The post text could not be determined." in panel.card(bot)


@pytest.mark.parametrize("fault", ["missing", "corrupt-record"])
def test_clean_approval_checks_evidence_after_verifying_media(db, tmp_path, monkeypatch, fault):
    from src import telegram_state
    bot, fake, root, _, mid = clean_review(db, tmp_path, monkeypatch)
    approved = panel.approve_of(fake, mid)
    gate = root / "release_report.json"
    report, posted = gate.read_bytes(), publishable.load_record(db, root.name)
    matches = telegram_state.card_matches

    def verify_then_damage(*args):
        assert matches(*args)
        damage(db, root, fault)
        return True

    with monkeypatch.context() as patch:
        patch.setattr(telegram_state, "card_matches", verify_then_damage)
        assert bot.review.tap(callback(approved, mid, "during-hash", 7, 100)) is None
    assert db.get_approval(root.name)["decision"] == "pending"
    assert panel.answers(fake)[-1].startswith("Not approved.")

    gate.write_bytes(report)
    put(db, publishable.REVIEW_COPY, root.name, posted)
    assert bot.review.tap(callback(approved, mid, "restored", 7, 100)) == "approved"


def test_failed_recheck_holds_old_pass_and_resend_recovers_missing_gate(db, tmp_path, monkeypatch):
    bot, fake, root, payload, _ = clean_review(db, tmp_path, monkeypatch)
    path = root / "release_report.json"
    passing = path.read_text(encoding="utf-8")

    def unavailable(*args, **kwargs):
        raise OSError("Gate check unavailable")

    monkeypatch.setattr(release, "write_release_report", unavailable)
    mid = panel.deliver(bot, db, root, payload, root.name)
    assert path.read_text(encoding="utf-8") == passing
    retry = button(fake, mid, "🔍 Run the checks again")
    pending = []
    before = panel.rows(fake, mid)
    bot._process_update({"callback_query": callback(retry, mid, "recheck", 7, 100)},
                        lambda command, target: pending.append((command, db.resolve_run(target))))
    assert pending == [("resend", root.name)]
    assert panel.rows(fake, mid) == before
    path.unlink()

    def recheck(run, dry_run):
        path.write_text(passing, encoding="utf-8")
        return json.loads(passing)

    monkeypatch.setattr(release, "write_release_report", recheck)
    mid = panel.deliver(bot, db, root, payload, root.name)
    data = panel.approve_of(fake, mid)
    assert bot.review.tap(callback(data, mid, "current", 7, 100)) == "approved"
    assert db.get_approval(root.name)["decision"] == "approved"


@pytest.mark.parametrize("mode", ["dry_run", "live"])
def test_open_gate_uses_actual_posting_mode(db, tmp_path, monkeypatch, mode):
    panel.clean_chat.__wrapped__(monkeypatch)
    bot, fake = panel.make_bot(db, monkeypatch)
    root, payload = panel.a_review(db, tmp_path, monkeypatch, "episode")
    path = root / "release_report.json"
    report = json.loads(path.read_text(encoding="utf-8"))
    report.update(status="needs_review", dry_run=True)
    report["checks"][0]["status"] = "needs_review"
    path.write_text(json.dumps(report), encoding="utf-8")
    monkeypatch.setattr(release, "write_release_report", lambda *args, **kwargs: report)
    db.set_setting("run_mode:" + root.name, mode)
    mid = panel.deliver(bot, db, root, payload, root.name)
    if mode == "dry_run":
        data = panel.approve_of(fake, mid)
        assert bot.review.tap(callback(data, mid, "dry", 7, 100)) == "approved"
    else:
        assert not panel.approve_of(fake, mid) and "Cannot be approved yet" in panel.caption(fake, mid)
        assert db.get_approval(root.name)["decision"] == "pending"


def test_errored_record_holds_the_envelope_and_carousel_even_with_matching_text(db):
    from src.telegram_state import initialize
    initialize(db)
    payload = {"title": "Current title", "caption": "Current caption", "carousel_caption": "Current slides"}
    meta = publishable.envelope_metadata(payload, None)
    record = publishable.card_record(payload, db)
    record["error"] = "Post text could not be verified."
    publishable.save_record(db, "episode", record)
    with pytest.raises(ValueError, match="Post text could not be verified"):
        publishable.check_envelope(meta, record, youtube=False)
    with pytest.raises(ValueError, match="Post text could not be verified"):
        publishable.carousel_post_base(payload, db, "episode")


def test_replacement_during_gate_cannot_inherit_the_previous_cuts_pass(db, tmp_path, monkeypatch):
    panel.clean_chat.__wrapped__(monkeypatch)
    bot, fake = panel.make_bot(db, monkeypatch)
    root, payload = panel.a_review(db, tmp_path, monkeypatch, "episode")
    gate = json.loads((root / "release_report.json").read_text(encoding="utf-8"))

    def after_check(run, dry_run):
        (root / "master.mp4").write_bytes(b"A different cut after the release check")
        return gate

    monkeypatch.setattr(release, "write_release_report", after_check)
    mid = panel.deliver(bot, db, root, payload, root.name)
    assert not panel.approve_of(fake, mid) and button(fake, mid, "🎬 Open it again")
    approval = db.get_approval(root.name)
    assert approval["decision"] == "pending" and approval["telegram_message_id"] is None
