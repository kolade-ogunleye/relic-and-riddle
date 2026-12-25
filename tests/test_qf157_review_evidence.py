"""QF-157. An acknowledged video still needs a current gate and the exact posting copy."""
import json

import pytest

from src import config, publishable, release, telegram_bot
from src.telegram_state import put
from tests import test_ui01e_review_panel as panel
from tests.test_telegram_cards_v2 import offline_v2_bot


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
    approved = button(fake, mid, "Approve & post · Topic 1")
    damage(db, root, fault)

    assert bot._handle_callback(callback(approved, mid, "stale", 7, 100)) is None
    assert db.get_approval(root.name)["decision"] == "pending"
    bot.review.draw()
    assert "Approve & post · Topic 1" not in [b["text"] for row in panel.rows(fake, mid) for b in row]
    copy_held = fault in ("copy-error", "changed-copy", "corrupt-record", "missing-carousel",
                          "changed-mode", "malformed-hashtags")
    why = "Posting held · post text needs attention" if copy_held else "Release checks unavailable"
    assert why in panel.caption(fake, mid)
    if not copy_held:
        assert button(fake, mid, "Recheck release gate") == f"resend:{db.run_key(root.name)}"
    posts = button(fake, mid, "Open Posts" if copy_held else "Posts")
    bot._handle_callback(callback(posts, mid, "posts", 7, 100))
    assert why in panel.caption(fake, mid)
    if copy_held:
        assert button(fake, mid, "Resend for review") == f"resend:{db.run_key(root.name)}"
    if fault == "copy-error":
        assert "The post text could not be determined." in panel.caption(fake, mid)


@pytest.mark.parametrize("fault,tab", [("missing", "Checks"), ("corrupt-record", "Posts")])
def test_clean_approval_checks_evidence_after_verifying_media(db, tmp_path, monkeypatch, fault, tab):
    from src import telegram_state
    bot, fake, root, _, mid = clean_review(db, tmp_path, monkeypatch)
    approved = button(fake, mid, "Approve & post · Topic 1")
    gate = root / "release_report.json"
    report, posted = gate.read_bytes(), publishable.load_record(db, root.name)
    matches = telegram_state.card_matches

    def verify_then_damage(*args):
        assert matches(*args)
        damage(db, root, fault)
        return True

    with monkeypatch.context() as patch:
        patch.setattr(telegram_state, "card_matches", verify_then_damage)
        assert bot._handle_callback(callback(approved, mid, "during-hash", 7, 100)) is None
    assert db.get_approval(root.name)["decision"] == "pending"
    assert f"Open {tab} for details." in panel.answers(fake)[-1]

    gate.write_bytes(report)
    put(db, publishable.REVIEW_COPY, root.name, posted)
    assert bot._handle_callback(callback(approved, mid, "restored", 7, 100)) == "approved"


def test_failed_recheck_holds_old_pass_and_resend_recovers_missing_gate(db, tmp_path, monkeypatch):
    bot, fake, root, payload, _ = clean_review(db, tmp_path, monkeypatch)
    path = root / "release_report.json"
    passing = path.read_text(encoding="utf-8")

    def unavailable(*args, **kwargs):
        raise OSError("Gate check unavailable")

    monkeypatch.setattr(release, "write_release_report", unavailable)
    mid = panel.deliver(bot, db, root, payload, root.name)
    assert path.read_text(encoding="utf-8") == passing
    retry = button(fake, mid, "Recheck release gate")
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
    data = button(fake, mid, "Approve & post · Topic 1")
    assert bot._handle_callback(callback(data, mid, "current", 7, 100)) == "approved"
    assert db.get_approval(root.name)["decision"] == "approved"


def wire_actions(calls):
    return [b["callback_data"] for _, request in calls
            if (markup := (request.get("data") or {}).get("reply_markup"))
            for row in json.loads(markup)["inline_keyboard"] for b in row if "callback_data" in b]


@pytest.mark.parametrize("v2", [False, True], ids=["legacy", "v2"])
@pytest.mark.parametrize("fault", ["missing", "malformed", "empty", "copy-error", "passing"])
def test_review_cards_check_the_same_evidence_on_send_and_tap(db, tmp_path, monkeypatch, v2, fault):
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", False)
    monkeypatch.setattr(config, "TELEGRAM_CARDS_V2", v2)
    bot, calls = offline_v2_bot(db, monkeypatch)
    monkeypatch.setattr(telegram_bot, "scene_strip", lambda *args: None)
    monkeypatch.setattr(bot, "_queue_navigation", lambda work: True)
    root, payload = panel.a_review(db, tmp_path, monkeypatch, "episode")
    mid = panel.deliver(bot, db, root, payload, root.name)
    initial = wire_actions(calls)
    data = next(d for d in initial if d.startswith("approve:"))
    assert any(method == "sendRichMessage" for method, _ in calls) == v2
    if fault == "passing":
        assert bot._handle_callback(callback(data, mid, "current", 555, 555)) == "approved"
        assert db.get_approval(root.name)["decision"] == "approved"
        return

    damage(db, root, fault)
    assert bot._handle_callback(callback(data, mid, "stale", 555, 555)) is None
    assert db.get_approval(root.name)["decision"] == "pending"
    if v2:
        calls.clear()
        reject = next(d for d in initial if d.startswith("reject:"))
        bot._handle_callback(callback(reject, mid, "reject", 555, 555))
        keep = next(d for d in wire_actions(calls) if d.startswith("keepit:"))
        calls.clear()
        bot._handle_callback(callback(keep, mid, "keep", 555, 555))
        restored = wire_actions(calls)
        assert any(d.startswith("reject:") for d in restored)
        assert not any(d.startswith("approve:") for d in restored)
        if fault != "copy-error":
            assert f"resend:{db.run_key(root.name)}" in restored

    if fault == "copy-error":
        def unavailable(*args, **kwargs):
            raise ValueError("No current posting copy")
        monkeypatch.setattr(publishable, "card_record", unavailable)
    else:
        monkeypatch.setattr(release, "write_release_report", lambda *args, **kwargs: None)
    calls.clear()
    assert panel.deliver(bot, db, root, payload, root.name)
    offered = wire_actions(calls)
    assert any(d.startswith("reject:") for d in offered)
    assert not any(d.startswith("approve:") for d in offered)
    if fault != "copy-error":
        assert f"resend:{db.run_key(root.name)}" in offered
    assert db.get_approval(root.name)["decision"] == "pending"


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
        data = button(fake, mid, "Approve & post · Topic 1")
        assert bot._handle_callback(callback(data, mid, "dry", 7, 100)) == "approved"
    else:
        assert button(fake, mid, "⛔ Why it's blocked")   # rc-blockline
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


def test_legacy_sender_rechecks_evidence_after_the_media_upload(db, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", False)
    monkeypatch.setattr(config, "TELEGRAM_CARDS_V2", False)
    bot, calls = offline_v2_bot(db, monkeypatch)
    root, payload = panel.a_review(db, tmp_path, monkeypatch, "episode")
    gate_file = root / "release_report.json"
    api = bot._api

    def finish_upload(method, **kwargs):
        sent = api(method, **kwargs)
        if method == "sendMediaGroup":
            gate_file.unlink(missing_ok=True)
        return sent

    monkeypatch.setattr(bot, "_api", finish_upload)
    monkeypatch.setattr(telegram_bot, "scene_strip", lambda *args: None)
    assert panel.deliver(bot, db, root, payload, root.name)
    assert not any(d.startswith("approve:") for d in wire_actions(calls))
    assert f"resend:{db.run_key(root.name)}" in wire_actions(calls)


@pytest.mark.parametrize("upload", ["sendVideo", "sendRichMessage"])
def test_rich_sender_withdraws_a_pair_whose_gate_disappears_during_upload(db, tmp_path, monkeypatch, upload):
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", False)
    monkeypatch.setattr(config, "TELEGRAM_CARDS_V2", True)
    bot, calls = offline_v2_bot(db, monkeypatch)
    monkeypatch.setattr(bot, "_queue_navigation", lambda work: True)
    root, payload = panel.a_review(db, tmp_path, monkeypatch, "episode")
    gate = root / "release_report.json"
    passing = gate.read_bytes()
    api, receipts = bot._api, {}

    def finish_upload(method, **kwargs):
        sent = api(method, **kwargs)
        if method in ("sendVideo", "sendRichMessage"):
            receipts[method] = sent["message_id"]
        if method == upload:
            gate.unlink()
        return sent

    with monkeypatch.context() as patch:
        patch.setattr(bot, "_api", finish_upload)
        mid = panel.deliver(bot, db, root, payload, root.name)
    assert upload in receipts
    video = receipts["sendVideo"]
    assert mid and mid != video and mid == db.get_approval(root.name)["telegram_message_id"]
    assert db.get_telegram_card("review:" + root.name) is None
    if rich := receipts.get("sendRichMessage"):
        assert any(rich in json.loads(kw["data"]["message_ids"]) for m, kw in calls if m == "deleteMessages")
    assert any(kw["data"]["message_id"] == video and json.loads(kw["data"]["reply_markup"]) == {"inline_keyboard": []}
               for m, kw in calls if m == "editMessageReplyMarkup")
    card = [(m, kw) for m, kw in calls if m == "sendMessage" and kw["data"].get("reply_markup")]
    assert len(card) == 1 and "unavailable" in card[0][1]["data"]["text"]
    assert f"resend:{db.run_key(root.name)}" in wire_actions(card)
    assert not any(d.startswith("approve:") for d in wire_actions(card))
    stale = next(d for d in wire_actions(calls) if d.startswith("approve:"))
    assert bot._handle_callback(callback(stale, video, "stale-rich", 555, 555)) is None
    assert db.get_approval(root.name)["decision"] == "pending"

    gate.write_bytes(passing)
    calls.clear()
    recovered = panel.deliver(bot, db, root, payload, root.name)
    assert db.get_telegram_card("review:" + root.name)["message_id"] == recovered
    methods = [m for m, _ in calls]
    assert methods.count("sendVideo") == methods.count("sendRichMessage") == 1
    data = next(d for d in wire_actions(calls) if d.startswith("approve:"))
    assert bot._handle_callback(callback(data, recovered, "rechecked-rich", 555, 555)) == "approved"


@pytest.mark.parametrize("layout", ["clean", "legacy", "rich"])
def test_replacement_during_gate_cannot_inherit_the_previous_cuts_pass(db, tmp_path, monkeypatch, layout):
    if layout == "clean":
        panel.clean_chat.__wrapped__(monkeypatch)
        bot, _ = panel.make_bot(db, monkeypatch)
    else:
        monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", False)
        monkeypatch.setattr(config, "TELEGRAM_CARDS_V2", layout == "rich")
        bot, _ = offline_v2_bot(db, monkeypatch)
        monkeypatch.setattr(telegram_bot, "scene_strip", lambda *args: None)
    root, payload = panel.a_review(db, tmp_path, monkeypatch, "episode")
    gate = json.loads((root / "release_report.json").read_text(encoding="utf-8"))

    def after_check(run, dry_run):
        (root / "master.mp4").write_bytes(b"A different cut after the release check")
        return gate

    monkeypatch.setattr(release, "write_release_report", after_check)
    assert panel.deliver(bot, db, root, payload, root.name) is None
    approval = db.get_approval(root.name)
    assert approval["decision"] == "pending" and approval["telegram_message_id"] is None
