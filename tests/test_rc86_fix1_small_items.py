"""rc86 bot fixes 1, fix round 1, the small items (13 a-d).

(a) regenerate_from (a Regenerate on a resumed or re-rendered run's review) started the new version as the chain's
    first again, so each resume bought one more version than the limit allows: it keeps the chain's count, and at the
    limit makes nothing and says so, as run_cycle does after its own review.
(b) "Queue › Restorable" named a list the Queue screen calls "Can be restored": the words are the screen's.
(c) The limit item had no kind word, so its list line read "· regeneration": it reads "· no new version".
(d) main.py wrote and read the chain's count under a string of its own: it uses control's REGENERATIONS_PREFIX."""
import inspect
from types import SimpleNamespace

import pytest

import main
from src import control
from src import notifications as n
from tests.test_ui01e_review_panel import a_review, caption, deliver, make_bot, tap
from tests.test_ui01e_review_panel import clean_chat as clean_chat

LIMIT = control.MAX_REGENERATIONS


# ------------------------------------------------------------------ (a) the chain's count is kept
class _Coordinator:
    """What regenerate_from uses of the coordinator: the database, the reason wait, the run it starts."""

    def __init__(self, db):
        self.db, self.started, self.said, self.set_aside = db, [], [], []
        self.topic_engine = SimpleNamespace(record_status=lambda tid, status, run_id=None: self.set_aside.append(
            (tid, status, run_id)))

    def _await_reason(self, run_id):
        return {}

    def _alert(self, text, **kw):
        self.said.append((text, kw))

    def run_cycle(self, *args, **kwargs):
        self.started.append(args)
        return {"status": "pending", "run_id": "new"}


def _sent_back(db, count):
    tid = db.list_all_topics()[0]["id"]
    db.create_run("run_old", tid)
    if count:
        db.set_setting(control.REGENERATIONS_PREFIX + "run_old", str(count))
    return tid


@pytest.mark.parametrize("count", list(range(LIMIT)))
def test_a_new_version_from_a_resumed_run_s_review_is_the_next_of_its_chain(db, count):
    tid = _sent_back(db, count)
    c = _Coordinator(db)
    assert main.PipelineCoordinator.regenerate_from(c, "run_old")["status"] == "pending"
    [args] = c.started
    assert args[0] == tid and args[-1] == count + 1                   # the tip: 1, whatever came before
    assert not c.said and not c.set_aside


def test_at_the_limit_it_makes_nothing_and_says_so(db):
    tid = _sent_back(db, LIMIT)
    c = _Coordinator(db)
    result = main.PipelineCoordinator.regenerate_from(c, "run_old")
    assert c.started == []                                            # the tip: a third new version was started
    assert result == {"status": "regenerate", "run_id": "run_old"}
    assert c.set_aside == [(tid, "failed", "run_old")]                # as run_cycle does at the limit
    [(text, kw)] = c.said
    assert "Regeneration limit reached" in text and kw["key"] == "regen-limit:run_old"
    assert kw["section"] == "needs" and kw["group"] == "needs" and kw["run"] == "run_old"
    assert db.get_setting(control.REGEN_STARTING_PREFIX + "run_old") is None   # no start record for what never starts


# ------------------------------------------------------------------ (b) the list's name is the screen's
def test_the_set_aside_list_is_named_as_the_queue_screen_names_it(db, tmp_path, monkeypatch):
    tid = _sent_back(db, LIMIT)
    db.record_topic_status(tid, "rejected", "run_old")
    words = main._fresh_start_words(db, "run_old")
    assert words == "Its topic is set aside: restore it from the queue's “Can be restored” list for a fresh start."
    assert "<b>Can be restored</b>" in inspect.getsource(control)     # the Queue screen's own title for that list
    bot, fake = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, "rej")
    mid = deliver(bot, db, root, payload, "rej")
    tap(bot, f"rvr:{db.run_key('rej')}", mid)
    face = caption(fake, mid)
    assert "❌ <b>Reject this version?</b>" in face
    assert "(restore it from the queue's “Can be restored” list)" in face and "Restorable" not in face


# ------------------------------------------------------------------ (c) the limit item's kind word
def test_the_limit_item_s_list_line_says_what_happened(db):
    _sent_back(db, LIMIT)
    _emoji, title, _subject, _body = n.parse(main.regeneration_limit_notice(db, "run_old"))
    assert title == "Regeneration limit reached"
    word = n.kind_word({"title": title})
    assert word == "no new version" and n.tg_len(word) <= 14          # the tip: "regeneration"
    line = n.member_line(2, {"title": title, "emoji": "🔁", "run_id": None, "due_at": None}, 0.0)
    assert n.tg_len(n.plain(line)) <= n.LIST_LINE


# ------------------------------------------------------------------ (d) one name for the count's row
def test_main_reads_and_writes_the_count_under_control_s_prefix():
    assert main.REGENERATIONS_PREFIX is control.REGENERATIONS_PREFIX  # the tip: main has no such name
    assert '"regenerations:"' not in inspect.getsource(main)          # the tip: two (written, read)
