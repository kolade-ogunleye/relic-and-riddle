"""rc86 bot fixes 1, fix round 1, R2: "Make again" at the limit refuses; no worker, no "is being made again".

`rerender_refusal` read no count: for a rejected run at the limit it returned None, the worker was launched, the
reply said the run "is being made again ... a new review card comes when it's ready", and the worker then refused
(review experiment E2). Make again on a rejected or sent-back run is a new version (`remake_args`), so it is refused
at the limit like every other: 0 workers launched, 0 "is being made again" texts, the limit sentence as the answer."""
import pytest

import main as main_module
from src import control, notifications

LIMIT = control.MAX_REGENERATIONS


@pytest.fixture
def coordinator(db, tmp_path, monkeypatch):
    c = main_module.PipelineCoordinator.__new__(main_module.PipelineCoordinator)
    c.db = db
    monkeypatch.setattr(main_module, "OUTPUT_DIR", tmp_path)
    return c


def _run(c, tmp_path, run_id, status, versions):
    c.db.create_run(run_id, "01_topic")
    (tmp_path / run_id).mkdir()
    (tmp_path / run_id / "m.mp4").write_bytes(b"0")
    c.db.update_run(run_id, status, master_video_path=tmp_path / run_id / "m.mp4")
    if versions:
        c.db.set_setting(control.REGENERATIONS_PREFIX + run_id, str(versions))


def _make_again(c, run_id):
    launched = []

    def launch(extra):
        launched.append(list(extra))
        return notifications.Outcome("started", done=True)
    return main_module.rerender_reply(c, run_id, launch), launched


@pytest.mark.parametrize("status", ["rejected", "regenerate"])
def test_make_again_at_the_limit_launches_nothing_and_says_the_limit(coordinator, tmp_path, status):
    c = coordinator
    _run(c, tmp_path, "rej", status, LIMIT)
    refusal = c.rerender_refusal("rej")
    assert refusal == ("This video has had 2 new versions, the most allowed, so no new version is made. "
                       "Render the topic again from the queue for a fresh start.")
    reply, launched = _make_again(c, "rej")
    assert launched == []                                                  # 0 workers launched
    assert "is being made again" not in str(reply)                         # 0 "is being made again" texts
    assert str(reply) == "🔁 " + refusal and reply.done is False            # the limit sentence as the answer
    assert c.db.get_run("rej")["status"] == status


def test_the_fresh_start_named_is_the_one_that_works_for_a_topic_set_aside(coordinator, tmp_path):
    c = coordinator
    _run(c, tmp_path, "rej", "rejected", LIMIT)
    c.db.record_topic_status("01_topic", "rejected", "rej")
    assert c.rerender_refusal("rej").endswith("Its topic is set aside: restore it from Queue › Restorable for a "
                                              "fresh start.")


def test_under_the_limit_make_again_starts_as_before(coordinator, tmp_path):
    c = coordinator
    _run(c, tmp_path, "rej", "rejected", LIMIT - 1)
    assert c.rerender_refusal("rej") is None
    reply, launched = _make_again(c, "rej")
    assert launched == [["--regenerate-from", "rej", "--topic-id", "01_topic"]]
    assert "is being made again" in str(reply) and reply.done is True


def test_a_failed_run_s_re_render_is_not_a_new_version_and_is_not_refused_by_the_count(coordinator, tmp_path,
                                                                                         monkeypatch):
    """Re-render resumes a failed run in place (no --regenerate-from): the limit does not apply to it."""
    c = coordinator
    _run(c, tmp_path, "bad", "failed", LIMIT)
    monkeypatch.setattr("src.resume_points.worth_resuming", lambda *a, **k: True)
    assert c.rerender_refusal("bad") is None and c.remake_args("bad") == []
