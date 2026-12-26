"""Topics get photo pools without waiting for a person; unready topics are skipped, not failed."""
import importlib
import json
from datetime import UTC, datetime
from types import SimpleNamespace

import numpy as np
from PIL import Image


def _real():
    import src.asset_pipeline as ap
    return importlib.reload(ap)  # the conftest stub replaced ensure_pool on the loaded module


def _credits(d, n, **extra):
    d.mkdir(parents=True, exist_ok=True)
    # Each photo carries a "shows the topic" verdict: readiness counts as the video counts (2026-10-28), and a
    # photo never looked at is one the video would not use.
    imgs = [{"file": f"{i:02d}_commons.jpg", "license": "CC0", "source_url": "https://commons.wikimedia.org/wiki/File:Fixture.jpg", "shot_class": ("wide", "interior", "detail")[i % 3], "vision_review": {"shows_topic": "yes", "usable": True, "safe": True, "rule": 2, "about": ""}}
            for i in range(1, n + 1)]
    for index, im in enumerate(imgs):
        pixels = np.random.default_rng(index).integers(0, 256, (48, 64, 3), dtype=np.uint8)
        Image.fromarray(pixels).save(d / im["file"])
    (d / "credits.json").write_text(json.dumps({"images": imgs, "pool_fetched_at": datetime.now(UTC).isoformat(), **extra}), encoding="utf-8")


def test_ready_pool_is_used_as_is(monkeypatch, tmp_path):
    ap = _real()
    _credits(tmp_path / "t1", 12, reviewed=True, reviewed_by="vision")
    monkeypatch.setattr(ap.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("fetched")))
    assert ap.ensure_pool({"id": "t1"}, tmp_path)


def test_operator_hold_stands(monkeypatch, tmp_path):
    ap = _real()
    _credits(tmp_path / "t1", 2, reviewed=False, reviewed_by="operator")
    monkeypatch.setattr(ap.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("fetched")))
    assert not ap.ensure_pool({"id": "t1"}, tmp_path)


def test_empty_pool_is_fetched_then_reviewed_and_unready_topics_skipped(monkeypatch, tmp_path):
    ap = _real()
    fetched = []
    _credits(tmp_path / "thin", 1)  # an exhausted short pool; the good pool starts empty

    def fake_fetch(cmd, **k):
        tid = cmd[cmd.index("--topic-id") + 1]
        fetched.append(tid)
        _credits(tmp_path / tid, 12 if tid == "good" else 1)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(ap.subprocess, "run", fake_fetch)
    import src.image_review as ir

    def review(topic, d, apply=True):
        from src.credits import load_credits, save_credits
        c = load_credits(d)
        c["reviewed"] = len(c["images"]) >= 9
        save_credits(d, c)
        return {"status": "approved" if c["reviewed"] else "held", "kept": len(c["images"])}
    monkeypatch.setattr(ir, "review_pool", review)
    chosen = ap.first_ready([{"id": "thin"}, {"id": "good"}], tmp_path)
    assert chosen == {"id": "good"} and fetched == ["thin", "good"]


def _no_model(monkeypatch, calls):
    import src.image_review as ir

    def model(*a, **k):
        calls.append("model")
        raise AssertionError("the vision model was asked")
    monkeypatch.setattr(ir.free_llm, "call", model)


def test_a_run_start_neither_fetches_nor_reviews_a_ready_vision_approved_set(monkeypatch, tmp_path):
    # Production 2026-12-17: a vision-approved set of 9-11 photos with no fetch on record (refresh_due) was searched
    # and fully re-judged at each run start, and lost the approval of the topic the run was about to make.
    ap = _real()
    _credits(tmp_path / "t1", 9, reviewed=True, reviewed_by="vision")
    record = json.loads((tmp_path / "t1" / "credits.json").read_text(encoding="utf-8"))
    record.pop("pool_fetched_at")
    (tmp_path / "t1" / "credits.json").write_text(json.dumps(record), encoding="utf-8")
    from src.credits import load_credits
    assert ap.refresh_due(load_credits(tmp_path / "t1"))
    calls = []
    monkeypatch.setattr(ap.subprocess, "run", lambda *a, **k: calls.append("fetch"))
    _no_model(monkeypatch, calls)
    import src.image_review as ir
    monkeypatch.setattr(ir, "review_pool", lambda *a, **k: calls.append("review"))
    assert ap.first_ready([{"id": "t1"}], tmp_path) == {"id": "t1"}
    assert ap.ensure_pool({"id": "t1"}, tmp_path)
    assert calls == []
    assert load_credits(tmp_path / "t1")["reviewed"] is True


def test_the_nightly_refresh_of_a_ready_set_never_removes_a_usable_photo(monkeypatch, tmp_path):
    ap = _real()
    d = tmp_path / "t1"
    _credits(d, 11, reviewed=True, reviewed_by="vision")
    record = json.loads((d / "credits.json").read_text(encoding="utf-8"))
    record.pop("pool_fetched_at")
    (d / "credits.json").write_text(json.dumps(record), encoding="utf-8")

    def fetch(cmd, **k):   # adds 2 photos and clears the approval, as the fetcher does
        data = json.loads((d / "credits.json").read_text(encoding="utf-8"))
        for i in (12, 13):
            pixels = np.random.default_rng(100 + i).integers(0, 256, (48, 64, 3), dtype=np.uint8)
            Image.fromarray(pixels).save(d / f"{i:02d}_commons.jpg")
            data["images"].append({"file": f"{i:02d}_commons.jpg", "shot_class": "wide"})
        data["reviewed"] = False
        (d / "credits.json").write_text(json.dumps(data), encoding="utf-8")
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(ap.subprocess, "run", fetch)
    import src.image_review as ir
    sent = []

    def reject_all(system, content, schema, **kwargs):
        count = sum(1 for item in content if item.get("type") == "text" and item["text"].startswith("Photo "))
        sent.append(count)
        return ir.PoolReview(verdicts=[ir.PhotoVerdict(index=i, shows_topic="no", usable=True, safe=True, quality=3,
                                                       depiction="original", reason="r") for i in range(1, count + 1)])
    monkeypatch.setattr(ir.free_llm, "call", reject_all)
    assert ap.ensure_pool({"id": "t1"}, tmp_path, refresh=True)
    from src.credits import load_credits
    after = load_credits(d)
    assert sent == [2] and after["reviewed"] is True and after["pool_fetch_added"] == 2
    assert ir.readiness(after["images"])["usable"] == 11


def test_a_fetch_that_adds_nothing_is_not_reviewed_and_not_repeated_within_a_day(monkeypatch, tmp_path):
    from datetime import timedelta

    from src.credits import load_credits, save_credits
    ap = _real()
    d = tmp_path / "t1"
    _credits(d, 5)                                        # judged, short of 9: not ready
    record = json.loads((d / "credits.json").read_text(encoding="utf-8"))
    record.pop("pool_fetched_at")
    (d / "credits.json").write_text(json.dumps(record), encoding="utf-8")
    calls = []
    monkeypatch.setattr(ap.subprocess, "run", lambda *a, **k: calls.append("fetch") or SimpleNamespace(returncode=0))
    _no_model(monkeypatch, calls)
    assert not ap.ensure_pool({"id": "t1"}, tmp_path)
    assert calls == ["fetch"]                             # one pass (not 3), and no vision call
    assert load_credits(d)["pool_fetch_added"] == 0
    assert not ap.ensure_pool({"id": "t1"}, tmp_path)    # within 24 h: not searched again
    assert calls == ["fetch"]
    record = load_credits(d)
    record["pool_fetched_at"] = (datetime.now(UTC) - timedelta(hours=24, minutes=1)).isoformat()
    save_credits(d, record)
    assert not ap.ensure_pool({"id": "t1"}, tmp_path)    # a day later: searched again
    assert calls == ["fetch", "fetch"]


def test_an_empty_search_is_retried_each_night_and_a_future_stamp_holds_nothing():
    from datetime import timedelta
    ap = _real()
    now = datetime(2026, 12, 19, 3, 0, tzinfo=UTC)

    def record(ago):
        return {"pool_fetch_added": 0, "pool_fetched_at": (now - ago).isoformat()}
    assert ap.searched_empty_recently(record(timedelta(hours=3)), now)               # the 06:00 run after 03:00
    # The 03:00 pass reached the topic at 03:40 last night and its fetch ended at 04:10: 22 h 50 min ago.
    assert not ap.searched_empty_recently(record(timedelta(hours=22, minutes=50)), now)
    assert not ap.searched_empty_recently(record(-timedelta(hours=2)), now)          # clock skew: not recent
    assert not ap.searched_empty_recently({**record(timedelta(hours=1)), "pool_fetch_added": 3}, now)
