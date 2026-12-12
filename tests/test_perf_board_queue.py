"""Stream perf P2 (queue/RCA-evidence-2026-12-01, option B): the board's one queue.

Surfaces jobs and compose draws are items of one queue, longest first, `workers` slots in all; the board process
draws in a slot of its own and gives it back while it waits for a draw.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

BOARD = Path(__file__).resolve().parents[1] / "docs" / "reviews" / "freeze-system-2026-11-15"


@pytest.fixture()
def board(monkeypatch):
    monkeypatch.syspath_prepend(str(BOARD))
    import board
    return board


def test_items_run_longest_first_within_the_slots(board):
    q = board.OneQueue(2, lambda: None)
    live, peak, lock = [0], [0], threading.Lock()

    def job(s):
        with lock:
            live[0] += 1
            peak[0] = max(peak[0], live[0])
        time.sleep(s)
        with lock:
            live[0] -= 1
        return s
    fs = {name: q.put(name, est, job, 0.05) for name, est in [("short", 1), ("long", 9), ("mid", 5), ("tiny", 0.5)]}
    q.start()
    assert [fs[n].result() for n in fs] == [0.05] * 4
    q.close()
    assert q.order[:2] == ["long", "mid"] and q.order[-1] == "tiny"
    assert peak[0] <= 2 and set(q.seconds) == set(fs)


def test_surfaces_jobs_go_before_compose_draws(board):
    """The rows from 3 on wait for every surfaces job; the compose draws then fill the slots beside the board."""
    q = board.OneQueue(1, lambda: None)
    q.submit_draw = lambda label, est, fn, *a: q.put(label, est, fn, *a, rank=1)   # no pool: run in the thread
    draw = q.submit_draw("row 2 end screen", 900, lambda: "d")
    jobs = [q.put(f"surfaces {n}", s, lambda: "s") for n, s in (("a", 30), ("b", 600))]
    q.start()
    assert draw.result() == "d" and [j.result() for j in jobs] == ["s", "s"]
    q.close()
    assert q.order == ["surfaces b", "surfaces a", "row 2 end screen"]


def test_the_board_holds_a_slot_and_gives_it_back_to_wait(board):
    q = board.OneQueue(1, lambda: None)   # one slot: the item can only run while the board waits
    q.board_enter()
    f = q.put("draw", 1, lambda: "drawn")
    q.start()
    assert f.result(timeout=10) == "drawn"   # would deadlock if the board kept its slot while waiting
    assert q.board_holds()
    q.close()
    assert not q.board_holds()


def test_an_error_is_raised_where_the_board_takes_the_result(board):
    q = board.OneQueue(2, lambda: None)

    def fail():
        raise ValueError("refused")
    f = q.put("bad", 1, fail)
    q.start()
    with pytest.raises(ValueError, match="refused"):
        f.result()
    q.close()


def test_compose_estimates_follow_the_previous_board(board, tmp_path):
    import json
    (tmp_path / "surfaces.json").write_text("{}", encoding="utf-8")
    (tmp_path / "board.json").write_text(json.dumps({"workers": {"queue": {"seconds": {
        "row 2 dark wieliczka end screen 1920": 212.0, "surfaces cards": 800}}}}), encoding="utf-8")
    prior = board.compose_prior(tmp_path / "surfaces.json")
    assert prior == {"row 2 dark wieliczka end screen 1920": 212.0}
    assert board.compose_estimate("row 2 dark wieliczka end screen 1920", prior) == 212.0
    assert board.compose_estimate("row 2 busy amber end card 9:16", prior) == board.COMPOSE_SECONDS["row 2 end card"]
    assert board.compose_estimate("end sequence x (t)", {}) == board.COMPOSE_SECONDS["end sequence"]


def test_main_uses_one_queue_with_workers_and_the_record(board):
    src = (BOARD / "board.py").read_text(encoding="utf-8")
    main = src[src.index("def main("):]
    assert "one_queue = a.workers > 1 and not a.no_deps and not a.reuse" in main
    assert main.index("prefetch_compose(queue,") < main.index("surfaces_thread.start()")
    assert main.index("manifest[\"rows\"][\"2\"] = row2_masthead") < main.index("surfaces_thread.join()")


class _DonePool:
    """A stand-in compose pool: every draw is done at once (the order of the queue is what is tested)."""

    def submit(self, fn, *a, **k):
        import concurrent.futures
        f = concurrent.futures.Future()
        f.set_result(("drawn", [], {}))
        return f

    def shutdown(self, wait=True, cancel_futures=False):
        pass


def test_row_2_reveal_draws_are_taken_before_the_surfaces_jobs(board, monkeypatch, tmp_path):
    """perf2 F3: row 2's reveal draws, put by prefetch_compose as the board puts them, are taken before every
    surfaces job (at rank 1 row 2 waited for the last surfaces job to be taken); the other compose draws after."""
    dev = tmp_path / "dev"
    for rel in board.ROW2_GROUNDS.values():
        (dev / "assets" / rel).parent.mkdir(parents=True, exist_ok=True)
        (dev / "assets" / rel).write_bytes(b"")
    monkeypatch.setattr(board, "PREFETCH", {})
    q = board.OneQueue(1, _DonePool)
    done = board.prefetch_compose(q, {2}, dev, tmp_path / "work", tmp_path / "clips")
    assert len(done) == 2 * len(board.ROW2_GROUNDS)
    other = q.submit_draw("end sequence x (t)", 800, lambda: None)   # a rank 1 draw
    jobs = [q.put(f"surfaces {n}", s, lambda: "s") for n, s in (("social", 1321), ("endcard", 820), ("cover", 8))]
    q.start()
    assert [j.result() for j in jobs] == ["s"] * 3 and other.result()[0] == "drawn"
    for k in list(board.PREFETCH):
        board.PREFETCH.pop(k).result()
    q.close()
    row2 = [x for x in q.order if x.startswith("row 2 ")]
    assert q.order[:len(row2)] == row2 and len(row2) == len(done)
    assert q.order[len(row2):] == ["surfaces social", "surfaces endcard", "surfaces cover", "end sequence x (t)"]


def test_the_board_holds_its_slot_before_any_surfaces_job_starts(board):
    """perf2 F3, the order main() keeps: the board takes its slot before the surfaces thread starts the queue, so
    with every slot but its own busy it still draws rows 1 and 2 at once (it waited for a whole surfaces job)."""
    src = (BOARD / "board.py").read_text(encoding="utf-8")
    main = src[src.index("def main("):]
    assert main.index("queue.board_enter()") < main.index("surfaces_thread.start()")
    assert main.index("queue.board_enter()") < main.index("queue.start()")
    q = board.OneQueue(2, lambda: None)
    live, release = [], threading.Event()

    def surfaces_job(n):
        live.append(n)
        release.wait(10)
        return n
    jobs = [q.put(f"surfaces {n}", 100, surfaces_job, n) for n in "ab"]
    q.board_enter()   # as main() now does, before the surfaces thread starts the queue: it never waits for a job
    q.start()
    deadline = time.monotonic() + 30   # the first job starts at once; a loaded machine is given time to start it
    while not live and time.monotonic() < deadline:
        time.sleep(0.01)
    time.sleep(0.5)                    # and a second job, were the board's slot not held, would have started by now
    assert q.board_holds() and live == ["a"]   # the board draws in its slot, one job in the other
    q.board_leave()   # the board waits for the surfaces (main: before surfaces_thread.join())
    release.set()
    assert [j.result() for j in jobs] == ["a", "b"]
    q.close()
