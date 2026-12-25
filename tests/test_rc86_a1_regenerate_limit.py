"""rc86 bot fixes 1, A1: Regenerate at the limit is refused before the review is decided.

A video may have MAX_REGENERATIONS new versions (its place in the chain is the settings row `regenerations:<run>`).
Nothing read that count before the decision: the review of the last version still offered Regenerate, the tap opened
the reason step, the reason decided the review ("New version started"), and the worker then refused to make one
(production, 20 Dec: run 59). Now every place that records a Regenerate refuses it at the limit, the review stays
open, and the worker's own refusal (still reachable by Make again and Make a new version) is a Needs-you item."""
import json
from types import SimpleNamespace

import pytest

import main
from src import config, control, notifications
from tests.test_ui01e_review_panel import (
    a_review,
    answers,
    caption,
    deliver,
    labels,
    make_bot,
    tap,
    typed,
)
from tests.test_ui01e_review_panel import clean_chat as clean_chat

COUNT = "regenerations:"            # the settings row main.run_cycle writes: a run's place in its chain
LIMIT = main.MAX_REGENERATIONS
FACE = ("🔄 <b>No more new versions</b>\nThis video has had 2, the most allowed.\n"
        "Approve it, edit its text, or reject it.")


def _review(db, tmp_path, monkeypatch, run_id, versions):
    bot, fake = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, run_id)
    if versions:
        db.set_setting(COUNT + run_id, str(versions))
    mid = deliver(bot, db, root, payload, run_id)
    return bot, fake, mid, db.run_key(run_id)


def _nothing_was_decided(db, bot, fake, run_id):
    """The acceptance numbers: 0 decided regenerate, 0 queued, 0 "New version started", the review still waiting."""
    with db._conn() as conn:
        decided = conn.execute("SELECT COUNT(*) FROM approvals WHERE decision='regenerate'").fetchone()[0]
    assert decided == 0
    assert control.queued_run_ids(db) == [] and db.get_setting(f"decision_reason:{run_id}") is None
    assert not any("New version started" in (a or "") for a in answers(fake))
    assert [i for i in notifications.open_items(db) if i["dedupe_key"].startswith("regen:")] == []
    assert db.get_approval(run_id)["decision"] == "pending" and run_id in bot.review.pager()
    assert db.get_run(run_id)["status"] == "pending_approval"


def test_regenerate_at_the_limit_says_so_and_goes_back_to_the_review(db, tmp_path, monkeypatch):
    bot, fake, mid, key = _review(db, tmp_path, monkeypatch, "lim", LIMIT)
    assert tap(bot, f"rvg:{key}", mid) is None
    assert caption(fake, mid).endswith(FACE), caption(fake, mid)
    assert labels(fake, mid) == [["← Back to the review"]]
    assert answers(fake)[-1] == "No more new versions"
    _nothing_was_decided(db, bot, fake, "lim")
    tap(bot, f"rvt:{key}:sum", mid)                                        # the way back
    assert labels(fake, mid)[0] == ["Approve & post · Topic 1"] and "No more new versions" not in caption(fake, mid)
    assert tap(bot, f"v2.ok:{key}", mid) == "approved"                       # and the review can still be decided


def test_the_limit_face_goes_back_by_itself_like_a_reason_step(db, tmp_path, monkeypatch):
    bot, fake, mid, key = _review(db, tmp_path, monkeypatch, "lim", LIMIT)
    clock = [bot.review.clock()]
    bot.review.clock = lambda: clock[0]
    tap(bot, f"rvg:{key}", mid)
    bot.review.tick(clock[0] + 299)
    assert "No more new versions" in caption(fake, mid)
    bot.review.tick(clock[0] + 301)
    assert labels(fake, mid)[0] == ["Approve & post · Topic 1"]


def _reason_step_from_before(bot, db, run_id, mid, key):
    """A reason step already open when the limit applies: drawn by the release before this one (its face is kept in
    the database across the restart), or its chain's count written since."""
    tap(bot, f"rvg:{key}", mid)
    assert bot.review.view()["face"] == "regen"
    db.set_setting(COUNT + run_id, str(LIMIT))


@pytest.mark.parametrize("choice", ["rvn", "rvs:hook"], ids=["redo-without-a-note", "a-reason-chip"])
def test_a_reason_step_drawn_before_the_limit_decides_nothing(db, tmp_path, monkeypatch, choice):
    bot, fake, mid, key = _review(db, tmp_path, monkeypatch, "old", 0)
    _reason_step_from_before(bot, db, "old", mid, key)
    action, _, arg = choice.partition(":")
    assert tap(bot, f"{action}:{key}" + (f":{arg}" if arg else ""), mid) is None
    assert caption(fake, mid).endswith(FACE) and labels(fake, mid) == [["← Back to the review"]]
    _nothing_was_decided(db, bot, fake, "old")


def test_in_my_words_at_the_limit_decides_nothing_tapped_or_typed(db, tmp_path, monkeypatch):
    bot, fake, mid, key = _review(db, tmp_path, monkeypatch, "words", 0)
    tap(bot, f"rvg:{key}", mid)
    tap(bot, f"rvs:{key}:other", mid)                                      # the words prompt, under the limit
    assert bot.review.view()["face"] == "words" and bot.review.armed("7")
    db.set_setting(COUNT + "words", str(LIMIT))
    typed(bot, "Shorter intro, and name the builder.", 901)
    assert 901 in fake.deleted and caption(fake, mid).endswith(FACE)
    assert not bot.review.armed("7")
    _nothing_was_decided(db, bot, fake, "words")
    # ... and the chip itself, on a reason step from before
    tap(bot, f"rvt:{key}:sum", mid)
    db.set_setting(COUNT + "words", "0")
    tap(bot, f"rvg:{key}", mid)
    db.set_setting(COUNT + "words", str(LIMIT))
    assert tap(bot, f"rvs:{key}:other", mid) is None
    assert caption(fake, mid).endswith(FACE) and not bot.review.armed("7")
    _nothing_was_decided(db, bot, fake, "words")


def test_the_limit_refuses_only_regenerate_and_only_at_the_limit(db, tmp_path, monkeypatch):
    """The controls beside the refusal: Regenerate one version below the limit, and Reject at it, are as before (a
    first render is covered by the existing tests of the reason step, unmodified)."""
    bot, fake, mid, key = _review(db, tmp_path, monkeypatch, "under", LIMIT - 1)
    tap(bot, f"rvg:{key}", mid)
    assert "🔄 <b>Make a new version?</b>" in caption(fake, mid)
    assert tap(bot, f"rvs:{key}:hook", mid) == "regenerate"
    # no note typed at the reason step: the new version waits for one, or Done (rc85; rc86 A5 starts it at once
    # only when a note was kept)
    assert answers(fake)[-1] == "New version (Hook / story): type a note or tap Done to start it"
    assert db.get_approval("under")["decision"] == "regenerate"
    assert json.loads(db.get_setting("decision_reason:under"))["reason"] == "hook"
    tap(bot, f"rvd:{key}", mid)                                            # Done: the decided review leaves
    root, payload = a_review(db, tmp_path, monkeypatch, "rej")
    db.set_setting(COUNT + "rej", str(LIMIT))
    mid = deliver(bot, db, root, payload, "rej")
    key = db.run_key("rej")
    assert tap(bot, f"rvg:{key}", mid) is None and bot.review.view()["face"] == "limit"
    tap(bot, f"rvt:{key}:sum", mid)
    tap(bot, f"rvr:{key}", mid)
    assert "❌ <b>Reject this version?</b>" in caption(fake, mid)
    assert tap(bot, f"rvs:{key}:hook", mid) == "rejected"


def test_a_legacy_card_s_regenerate_at_the_limit_is_refused_and_keeps_its_buttons(db, tmp_path, monkeypatch):
    from tests import test_ui02_receipt_and_v2_card as cards
    bot, calls, key = cards.v2_review(db, tmp_path, monkeypatch)
    db.set_setting(COUNT + "v2u", str(LIMIT))
    assert bot._handle_callback(cards.tap(f"regen:{key}")) is None
    assert cards.answers(calls) == ["No more new versions. This video has had 2, the most allowed. Approve it, edit "
                                    "its text, or reject it."]
    assert db.get_approval("v2u")["decision"] == "pending"
    assert not any(m.startswith("edit") for m, _ in calls)                 # the card is left as it was
    db.set_setting(COUNT + "v2u", "1")              # under the limit: as before
    assert bot._handle_callback(cards.tap(f"regen:{key}", qid="q2")) == "regenerate"


def test_the_command_line_refuses_a_regenerate_at_the_limit(db, monkeypatch, capsys):
    db.create_run("run_a", "01_topic")
    db.record_approval("run_a", "01_topic", 9)
    db.set_setting(COUNT + "run_a", str(LIMIT))
    monkeypatch.setattr(main, "PipelineDatabase", lambda *a, **k: db)
    monkeypatch.setattr("src.telegram_bot.TelegramApprovalBot.dismiss_approval_buttons", lambda self, r: None)
    assert main.main(["review", "regenerate", "run_a"]) == 1
    assert "has had 2 new versions, the most allowed" in capsys.readouterr().out
    assert db.get_approval("run_a")["decision"] == "pending"
    db.set_setting(COUNT + "run_a", "1")
    assert main.main(["review", "regenerate", "run_a"]) in (0, None)
    assert db.get_approval("run_a")["decision"] == "regenerate"


# ------------------------------------------------------------------ defence in depth: the makers' own refusals
def _clean_bot(db, monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)
    return make_bot(db, monkeypatch)


@pytest.mark.parametrize("topic_status, then", [
    (None, "Render the topic again from the queue for a fresh start."),
    ("rejected", "Its topic is set aside: restore it from the queue's “Can be restored” list for a fresh start.")],
    ids=["after-a-decision", "make-again-on-a-rejected-run"])
def test_the_worker_s_refusal_is_a_needs_you_item_that_rings(db, monkeypatch, topic_status, then):
    """`run --regenerate-from` at the limit (launched after a decision, by Make again on a rejected run and by Make
    a new version): nothing is made, the operator is told where it rings, and the fresh start named is the one that
    works for the topic as it stands."""
    bot, fake = _clean_bot(db, monkeypatch)
    monkeypatch.setattr("threading.Timer.start", lambda self: None)
    made = []

    class Coordinator:
        def __init__(self, **kw):
            self.db, self.telegram_bot = db, bot

        def _await_reason(self, run_id, wait_seconds=120):
            return {}

        def run_cycle(self, *a, **k):
            made.append(k)
            return {"status": "simulated"}
    monkeypatch.setattr(main, "PipelineCoordinator", Coordinator)
    topic = db.list_all_topics()[0]["id"]
    db.create_run("run_last", topic)
    if topic_status:
        db.record_topic_status(topic, topic_status, "run_last")
    db.set_setting(COUNT + "run_last", str(LIMIT))
    assert main.main(["run", "--dry-run", "--topic-id", topic, "--regenerate-from", "run_last"]) == 0
    assert made == []
    [item] = [i for i in notifications.open_items(db) if i["dedupe_key"] == "regen-limit:run_last"]
    assert item["section"] == notifications.NEEDS
    rang = [d["text"] for m, d in fake.calls if m == "sendMessage" and "reply_markup" not in d]
    assert rang == ["🔔 Regeneration limit reached · Topic 1"], rang        # it rings (an Info item sends nothing)
    assert (item["title"], item["subject"]) == ("Regeneration limit reached", "Topic 1")
    assert item["body"] == f"This video has had 2 new versions, the most allowed, so nothing new was made. {then}"
    assert item["actions"] == [{"text": "📋 Queue", "callback_data": "qrefresh:"}]   # where its fresh start is


def test_a_cycle_at_the_limit_tells_the_operator_that_its_topic_was_set_aside(db, tmp_path, monkeypatch):
    """The in-cycle path (a Regenerate decided on the cycle's own review): the topic was recorded failed and nothing
    said so. Reached only past the review's own refusal (a decision recorded by an earlier release)."""
    monkeypatch.setattr(main, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)
    coord = main.PipelineCoordinator(db)
    monkeypatch.setattr(coord.health_checker, "run_all",
                        lambda require_live=False, dry_run=False: {"all_passed": True, "details": {}})
    monkeypatch.setattr(coord, "_collect_findings", lambda *a, **k: None)
    monkeypatch.setattr(coord, "_finish_progress", lambda *a, **k: None)
    monkeypatch.setattr(coord, "_produce_and_publish", lambda topic, run_id, *a, **k: {
        "status": "regenerate", "run_id": run_id, "topic_id": topic["id"]})
    said = []
    coord._alert = lambda text, **kw: said.append((text, kw))
    result = coord.run_cycle("01_topic", auto_approve=False, dry_run=True, run_id="run_01_topic_1",
                             _regenerations=LIMIT)
    assert result["status"] == "regenerate"
    assert db.get_topic_by_id("01_topic")["status"] == "failed"            # as before: set aside
    [(text, kw)] = [(t, k) for t, k in said if k.get("key") == "regen-limit:run_01_topic_1"]
    assert kw["section"] == "needs" and kw["group"] == "needs" and kw["run"] == "run_01_topic_1"
    assert kw["actions"] == [{"text": "📋 Queue", "callback_data": "qrefresh:"}]
    assert "Regeneration limit reached" in text
    assert "Its topic is set aside: restore it from the queue's “Can be restored” list" in text   # the screen's title


def test_one_limit_is_read_by_the_review_and_by_the_makers():
    assert main.MAX_REGENERATIONS is control.MAX_REGENERATIONS == 2
    count = {}
    db = SimpleNamespace(get_setting=lambda key: count.get(key))
    assert not control.regeneration_limit_reached(db, "run_x")             # a first render
    count[COUNT + "run_x"] = str(LIMIT - 1)
    assert not control.regeneration_limit_reached(db, "run_x")
    count[COUNT + "run_x"] = str(LIMIT)
    assert control.regeneration_limit_reached(db, "run_x")
    count[COUNT + "run_x"] = "not a number"
    assert not control.regeneration_limit_reached(db, "run_x")
