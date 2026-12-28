"""TG-G2 review round 2 probes, kept as tests (round 3). Every tap goes through the bot's own dispatch
(tests.test_tg_g2_posting_consent's desk and live fixtures); each asserts the persisted state and the uploads made.
Adapted to round 3: a retry's It posted / It didn't post names its retry (rpok:<key>:<n>, R2-2) and a retry claim is
dead only when its upload lock is free (R2-4), so answers are read off the screen that shows them."""
import json
import threading

import pytest

from src import config, control, notice_conditions
from tests import test_tg_g2_posting_consent as g2
from tests.test_tg_g2_posting_consent import (
    _approved, _cbs, _failed_reel, _item_actions, _not_posted, _said, _topic_status, _unknown_upload, _yes, _yes_in)

desk, live, chat = g2.desk, g2.live, g2.chat   # the round-1/2 fixtures, by name


def _texts(calls):
    return [str(d.get("text") or "") for _, d in calls if d.get("text")]


def _unknown_retry(desk, monkeypatch):
    run_id, topic, key, _ = _not_posted(desk, monkeypatch, outcome="unknown")
    desk.tap(_yes_in(desk.tap(f"retryreelask:{key}"), "retryreel"))
    assert desk.db.not_posted_choice(run_id) == "retrying"
    return run_id, topic, key


@pytest.mark.parametrize("seed", range(4))
def test_probe_f1_rpok_and_rpno_tapped_together_settle_once(desk, monkeypatch, seed):
    run_id, topic, key = _unknown_retry(desk, monkeypatch)
    _, actions = _item_actions(desk, run_id)
    ok, no = actions[:2]
    b = threading.Barrier(2)
    order = [ok, no] if seed % 2 else [no, ok]

    def go(data):
        b.wait()
        desk.tap(data)
    ts = [threading.Thread(target=go, args=(v,)) for v in order]
    [t.start() for t in ts]
    [t.join() for t in ts]
    ch = desk.db.not_posted_choice(run_id)
    t = next(x for x in desk.db.list_all_topics() if x["id"] == topic)
    assert ch in ("posted", "open")
    assert (t["status"], t["times_published"]) == (("published", 1) if ch == "posted" else ("failed", 0))
    assert len(desk.co.publisher.calls) == 1
    assert len([p for p in desk.db.list_publications(run_id) if p["channel"] == "reel-retry"]) == 1


def test_probe_f1_screens_name_only_their_buttons(desk, monkeypatch):
    from src.telegram_images import topic_ref
    run_id, topic, key = _unknown_retry(desk, monkeypatch)
    for data in (f"retryreelask:{key}", f"npqueueask:{key}"):
        assert "not offered" in _said(desk.tap(data))
    refusal = desk.tap(f"requeue:{topic_ref(topic)}")
    assert f"rpok:{key}:1" in _cbs(refusal) and "Back to queue closes" not in _said(refusal)
    item, actions = _item_actions(desk, run_id)
    assert actions == [f"rpok:{key}:1", f"rpno:{key}:1", f"chist:{key}"] and "retry 1" in item["body"]
    calls = desk.tap(actions[1])
    assert any(c.startswith("retryreelask:") for c in _cbs(calls)) and any(c.startswith("npqueueask:")
                                                                          for c in _cbs(calls))


def test_probe_f1_old_rpok_replay_after_a_second_retry_is_refused(desk, monkeypatch):
    run_id, topic, key = _unknown_retry(desk, monkeypatch)
    _, actions = _item_actions(desk, run_id)
    desk.tap(actions[1])                                                  # retry 1 did not post
    desk.tap(_yes_in(desk.tap(f"retryreelask:{key}"), "retryreel"))  # retry 2: unknown too
    assert desk.db.not_posted_choice(run_id) == "retrying" and len(desk.co.publisher.calls) == 2
    said = _said(desk.tap(actions[0]))                                    # retry 1's older It posted
    assert "Nothing was changed" in said and desk.db.not_posted_choice(run_id) == "retrying"
    assert desk.db.get_run(run_id)["status"] == "failed" and _topic_status(desk, topic) == "failed"


def test_probe_f1_dead_claim_and_reopen_keeps_count(desk, monkeypatch):
    from src.publication_lock import publication_lock
    run_id, topic, key, _ = _not_posted(desk, monkeypatch)
    with publication_lock(desk.db.db_path, run_id):                     # under way: its lock held
        assert desk.db.choose_not_posted(run_id, "retrying") is None
        said = _said(desk.tap(f"rpok:{key}:1"))
        assert "Nothing was changed" in said and desk.db.not_posted_choice(run_id) == "retrying"
    _, actions = _item_actions(desk, run_id)                              # its process ended: answerable
    assert actions[:2] == [f"rpok:{key}:1", f"rpno:{key}:1"]
    desk.tap(actions[1])
    assert desk.db.not_posted_choice(run_id) == "open"
    assert "(retry 2 of 2)" in _said(desk.tap(f"retryreelask:{key}"))   # the dead retry counts (R2-3)


def test_probe_f1_no_expiry(desk, monkeypatch):
    run_id, topic, key = _unknown_retry(desk, monkeypatch)
    later = control.clock.time() + 86400 * 30
    monkeypatch.setattr(control.clock, "time", lambda: later)
    notice_conditions.sync(desk.db, now=later)
    item = notice_conditions.current(desk.db)
    actions = next(c for c in item if c["key"] == notice_conditions.PREFIX + "notposted:" + run_id)["actions"]
    assert actions[0]["callback_data"] == f"rpok:{key}:1"
    desk.tap(actions[0]["callback_data"])
    assert desk.db.not_posted_choice(run_id) == "posted"


def test_probe_f2_accounts_gone_between_question_and_yes(desk, monkeypatch):
    from src import publisher
    run_id, topic, key, _ = _not_posted(desk, monkeypatch)
    yes = _yes_in(desk.tap(f"retryreelask:{key}"), "retryreel")
    monkeypatch.setattr(publisher.UploadPostPublisher, "configured", lambda self: False)
    desk.tap(yes)
    asked = _said(desk.tap(f"retryreelask:{key}"))
    assert desk.co.publisher.calls == [] and "not offered" in asked
    _, actions = _item_actions(desk, run_id)
    assert not any(a.startswith("retryreelask") for a in actions)


def test_probe_f2_documentary_typed_bare_and_direct(desk, monkeypatch):
    from src import publisher
    run_id, topic, reel, story = _unknown_upload(desk)
    desk.db.update_run(run_id, "publish_unknown", content_format="deep_dive",
                       script_payload={"title": "T", "topic_id": topic, "delivery_profile": "deep_dive_16x9"})
    monkeypatch.setattr(publisher.UploadPostPublisher, "configured", lambda self: True)
    monkeypatch.setattr(desk.co, "_require_release", lambda *a, **k: None)
    key = desk.db.run_key(run_id)
    desk.tap(f"pubno:{key}")
    for data in (f"retryreel:{key}", f"retryreelask:{key}"):
        desk.tap(data)
    assert "documentary" in desk.co.retry_reel(run_id)
    assert desk.co.publisher.calls == []


def test_probe_f3_published_once(desk, monkeypatch):
    from src.posting_view import posting_episode
    run_id, topic, key, _ = _not_posted(desk, monkeypatch)
    yes = _yes_in(desk.tap(f"retryreelask:{key}"), "retryreel")
    desk.tap(yes)
    desk.tap(yes)
    t = next(x for x in desk.db.list_all_topics() if x["id"] == topic)
    assert t["times_published"] == 1 and len(desk.co.publisher.calls) == 1
    text, rows = posting_episode(desk.db, run_id)
    assert "· posted" in text and "rebookask:" in json.dumps(rows)
    assert any(c.startswith("rebook:") for c in _cbs(desk.tap(f"rebookask:{key}")))


@pytest.mark.parametrize("what", ["followers", "targets", "shorts_off"])
def test_probe_f4_a_change_between_question_and_yes_sends_nothing(live, monkeypatch, what):
    from src import publisher
    _failed_reel(live, monkeypatch)
    monkeypatch.setattr(config, "YOUTUBE_SHORTS", what == "shorts_off", raising=False)
    key = live.db.run_key("rev_a")
    _, buttons = live.tap(f"retryreelask:{key}")
    if what == "followers":
        monkeypatch.setattr(config, "POST_SCHEDULING", not config.POST_SCHEDULING, raising=False)
    elif what == "targets":
        monkeypatch.setattr(publisher.config, "META_DIRECT_FALLBACK", True)     # rc99: off unless set
        monkeypatch.setattr(publisher.InstagramGraphPublisher, "configured", lambda self: True)
        monkeypatch.setattr(publisher.UploadPostPublisher, "configured", lambda self: False)
    else:
        monkeypatch.setattr(config, "YOUTUBE_SHORTS", False, raising=False)
    again, rows = live.tap(_yes(buttons, "retryreel"))
    assert live.co.publisher.calls == [] and "Nothing was done" in again


def test_probe_n2_a_taken_slot_is_named(live, monkeypatch):
    _approved(live.chat)
    live.db.update_run("rev_a", "simulated")
    key = live.db.run_key("rev_a")
    _, buttons = live.tap(f"postreal:{key}")
    topic2 = live.db.list_all_topics()[-1]["id"]
    live.db.create_run("other", topic2)
    live.db.update_run("other", "scheduled")
    from src import publishable
    slot = publishable.schedule(live.db, posting="slot", topic_id=live.db.get_run("rev_a")["topic_id"],
                                run_id="rev_a")["slot"]
    live.db.add_scheduled_post("other", "reel", slot, [])
    said, _ = live.tap(_yes(buttons, "promote"))
    assert "Its slot is now" in said and live.calls == []


@pytest.mark.parametrize("accounts", ["facebook_only", "none"])
def test_probe_f2_receipt_platforms_follow_the_accounts(desk, monkeypatch, accounts):
    from src import publisher
    run_id, topic, key, _ = _not_posted(desk, monkeypatch)
    monkeypatch.setattr(publisher.UploadPostPublisher, "configured", lambda self: False)
    monkeypatch.setattr(publisher.config, "META_DIRECT_FALLBACK", True)     # rc99: off unless set
    monkeypatch.setattr(publisher.FacebookPageReelsPublisher, "configured", lambda self: accounts == "facebook_only")
    asked = desk.tap(f"retryreelask:{key}")
    if accounts == "none":
        assert "not offered" in _said(asked) and "Instagram" not in _said(asked)
        assert not any(c.startswith("retryreel:") for c in _cbs(asked))
        assert desk.co.publisher.calls == []
        return
    assert "to Facebook (retry 1 of 2)" in _said(asked) and "Instagram" not in _said(asked).split("⚠️")[0]
    desk.tap(_yes_in(asked, "retryreel"))
    assert desk.co.publisher.calls == [("reel", ["facebook"], False)]
