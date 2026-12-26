"""rc95: the photo review judges a picture against what its topic is about (the person, thing, place or event its record
names), counts a few portraits of one person and not nine, and judges a short set once more under the new rule."""
import json
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest
from PIL import Image

from src import asset_pipeline as ap
from src import image_review as ir
from src import main_subjects as ms
from src import topic_intake as ti
from src.credits import load_credits
from src.llm import LLMError

QUEEN = {"id": "queen", "title": "Queen Ada: The Lost Letters", "hook": "How did Queen Ada's letters stay lost?",
         "location": {"name": "National Library", "country": "France"},
         "key_facts": ["The library kept them in a folder about Italy.", "George Hill broke the code.",
                       "They were written at Fort Grey."]}
SUBJECTS = ms.TopicSubjects(subjects=[ms.MainSubject(name="Queen Ada", kind="person"),
                                      ms.MainSubject(name="Letters of Queen Ada", kind="thing")])
OLD = {"usable": True, "safe": True, "duplicate_of": None, "quality": 4, "depiction": "original", "reason": "r"}


@pytest.fixture(autouse=True)
def _no_page(monkeypatch, tmp_path):
    monkeypatch.setattr(ms.config, "TOPICS_DIR", tmp_path / "topics")


def _picture(folder, name, seed):
    folder.mkdir(parents=True, exist_ok=True)
    Image.fromarray(np.random.default_rng(seed).integers(0, 256, (48, 64, 3), dtype=np.uint8)).save(folder / name)


def _row(folder, n, shows, **verdict):
    name = f"{n:02d}_commons.jpg"
    _picture(folder, name, n)
    return {"file": name, "title": f"File:Ada {n}.jpg", "license": "CC0", "artist": f"Painter {n}",
            "source_url": f"https://commons.wikimedia.org/wiki/File:Ada_{n}.jpg",
            **({"vision_review": {**OLD, "shows_topic": shows, **verdict}} if shows else {})}


def _set(folder, images, rejected=(), **extra):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "credits.json").write_text(json.dumps(
        {"reviewed": False, "images": images, "rejected_by_review": list(rejected), **extra}), encoding="utf-8")


def _model(monkeypatch, verdict, subjects=SUBJECTS):
    """A stand-in for the light model: `subjects` for the text call, `verdict(title)` for each picture."""
    calls = {"subjects": 0, "sent": [], "prompt": ""}

    def call(system, content, schema, **k):
        if schema is ms.TopicSubjects:
            calls["subjects"] += 1
            if isinstance(subjects, Exception):
                raise subjects
            return subjects
        texts = [c["text"] for c in content if c.get("type") == "text"]
        calls["prompt"] = texts[0]
        photos = [t for t in texts if t.startswith("Photo ")]
        calls["sent"] += [t.split("Ada ")[1].split("<")[0].split('"')[0] for t in photos]
        return ir.PoolReview(verdicts=[ir.PhotoVerdict(index=i, **{
            "usable": True, "safe": True, "quality": 4, "depiction": "original", "reason": "r",
            **verdict(calls["sent"][len(calls["sent"]) - len(photos) + i - 1])}) for i in range(1, len(photos) + 1)])
    monkeypatch.setattr(ir.free_llm, "call", call)
    return calls


def _shows(shows="yes", subject=1, **more):
    return lambda title: {"shows_topic": shows, "main_subject": subject, **more}


# ------------------------------------------------------------------ what the topic is about

def test_the_subjects_are_asked_once_and_kept_with_the_set(monkeypatch, tmp_path):
    _set(tmp_path, [_row(tmp_path, n, None) for n in range(1, 14)])
    calls = _model(monkeypatch, _shows())
    ir.review_pool(QUEEN, tmp_path)
    assert calls["subjects"] == 1 and len(calls["sent"]) == 13          # two batches, one decision
    assert "Main subjects:\n1. Queen Ada (person)\n2. Letters of Queen Ada (thing)" in calls["prompt"]
    kept = load_credits(tmp_path)
    assert [s["name"] for s in kept[ms.KEY]["subjects"]] == ["Queen Ada", "Letters of Queen Ada"]
    assert ms.of(QUEEN, kept) == kept[ms.KEY] and calls["subjects"] == 1
    ms.of({**QUEEN, "hook": "Another question about Queen Ada?"}, kept)  # its record changed: decided again
    assert calls["subjects"] == 2


def test_a_topic_named_after_its_own_place_asks_no_model(monkeypatch):
    calls = _model(monkeypatch, _shows())
    for title, place in (("Borobudur", "Borobudur"), ("The Winchester House", "Winchester Mystery House")):
        monkeypatch.setattr(ms, "_page", lambda topic, p=place: p)
        got = ms.of({"id": "x", "title": title, "hook": "Why?", "key_facts": ["a"], "location": {"name": place}})
        assert got["by"] == "record" and got["subjects"] == [{"name": place, "kind": "place"}]
    assert calls["subjects"] == 0


def test_names_the_record_does_not_say_and_the_keeping_place_are_left_out(monkeypatch):
    _model(monkeypatch, _shows(), ms.TopicSubjects(subjects=[
        ms.MainSubject(name="Queen Ada", kind="person"), ms.MainSubject(name="Julius Caesar", kind="person"),
        ms.MainSubject(name="National Library", kind="place"), ms.MainSubject(name="Fort Grey", kind="place")]))
    assert [s["name"] for s in ms.of(QUEEN)["subjects"]] == ["Queen Ada"]


def test_with_no_answer_the_title_stands_in_and_is_not_kept(monkeypatch, tmp_path):
    _set(tmp_path, [_row(tmp_path, 1, None)])
    _model(monkeypatch, _shows(), LLMError("quota"))
    ir.review_pool(QUEEN, tmp_path)
    assert ms.KEY not in load_credits(tmp_path)
    assert ms.of(QUEEN)["subjects"] == [{"name": "Queen Ada", "kind": ""}]


# ------------------------------------------------------------------ the verdict

def test_a_yes_that_names_no_main_subject_is_context(monkeypatch, tmp_path):
    rows = [_row(tmp_path, n, None) for n in (1, 2, 3)]
    _model(monkeypatch, lambda title: {"shows_topic": "yes", "main_subject": {"1": 1, "2": None, "3": 7}[title]})
    got = ir._verdicts(QUEEN, tmp_path, rows)
    assert [got[i].shows_topic for i in (1, 2, 3)] == ["yes", "partly", "partly"]
    assert got[1].subject == "Queen Ada" and got[1].subject_kind == "person"


def test_the_rule_keeps_its_bar():
    for words in ("namesake", "falsely said", "re-enactment", "generic picture of the period", "washed-out",
                  "scrapbook", "could be taken for the main subject", "the same pose and the same dress",
                  "a wrong picture is worse than no picture"):
        assert words in ir.SYSTEM


def _judged(folder, n, portrait, kind="person", **extra):
    return {**_row(folder, n, "yes", portrait=portrait, subject="Queen Ada", subject_kind=kind, rule=ir.RULE), **extra}


def test_nine_portraits_of_one_person_are_not_nine_usable_pictures(tmp_path):
    nine = [_judged(tmp_path, n, True) for n in range(1, 10)]
    r = ir.readiness(nine)
    assert (r["usable"], r["ready"], r["topic"]) == (4, False, 9)
    assert "at most 4 portraits count" in ir.readiness_text(nine)
    assert len(ir.reserve_photos(nine)) == 5 and not {i["file"] for i in ir.reserve_photos(nine)} & {
        i["file"] for i in ir.usable_photos(nine)}
    pair = [_judged(tmp_path, n, True) for n in range(1, 9)]
    for row in pair[4:]:   # two persons do not make it eight
        row["vision_review"]["subject"] = "King Otto"
    assert ir.readiness(pair)["usable"] == 4
    scenes = [_judged(tmp_path, n, False) for n in range(10, 15)]
    assert ir.readiness(nine + scenes)["ready"]
    # the famous portrait or coins a topic is about, and those you kept, are counted as before
    assert ir.readiness([_judged(tmp_path, n, True, "thing") for n in range(1, 10)])["usable"] == 9
    assert ir.readiness([_judged(tmp_path, n, True, operator_keep=True) for n in range(1, 10)])["usable"] == 9


# ------------------------------------------------------------------ once more, under the new rule

def _short(folder, **extra):
    """A set the old rule left short: 2 context pictures in it, 9 rejected ones on disk, and some that stay out."""
    images = [_row(folder, n, "partly") for n in (1, 2)]
    out = [_row(folder, n, "no") for n in range(3, 12)]
    out += [_row(folder, 12, "no", usable=False), _row(folder, 13, "no", duplicate_of=3),
            {**_row(folder, 14, "no"), "operator_drop": "x", "vision_review": {"reason": "dropped by the operator"}},
            _row(folder, 15, "no")]
    (folder / "15_commons.jpg").unlink()
    _set(folder, images, out, pool_fetched_at=datetime.now(UTC).isoformat(),
         pool_search_complete_at=datetime.now(UTC).isoformat(), pool_fetch_added=0, review_note="held", **extra)


def test_a_short_set_is_judged_once_more_with_its_rejected_pictures(monkeypatch, tmp_path):
    _short(tmp_path)
    calls = _model(monkeypatch, _shows())
    assert ir.review_pool(QUEEN, tmp_path)["status"].startswith("held") and calls["sent"] == []   # a plain review: none
    assert ir.rating_due(load_credits(tmp_path), tmp_path)
    assert ir.review_pool(QUEEN, tmp_path, again=True)["status"] == "approved"
    assert sorted(map(int, calls["sent"])) == list(range(1, 12))
    after = load_credits(tmp_path)
    assert len(after["images"]) == 11 and after["reviewed"] is True and after["reviewed_by"] == "vision"
    assert [r["file"][:2] for r in after["rejected_by_review"]] == ["12", "13", "14", "15"]   # these stay out


def test_a_set_still_short_is_not_judged_a_third_time(monkeypatch, tmp_path):
    _short(tmp_path)
    calls = _model(monkeypatch, _shows("no", None))
    ir.review_pool(QUEEN, tmp_path, again=True)
    after = load_credits(tmp_path)
    assert after["images"] == [] and len(after["rejected_by_review"]) == 15 and len(calls["sent"]) == 11
    assert not ir.rating_due(after, tmp_path)
    ir.review_pool(QUEEN, tmp_path, again=True)
    assert len(calls["sent"]) == 11


def test_no_model_leaves_the_set_as_it_was_and_due(monkeypatch, tmp_path):
    _short(tmp_path)
    before = (tmp_path / "credits.json").read_bytes()
    monkeypatch.setattr(ir.free_llm, "call", lambda *a, **k: (_ for _ in ()).throw(LLMError("quota")))
    assert ir.review_pool(QUEEN, tmp_path, again=True)["status"] == "review unavailable"
    assert (tmp_path / "credits.json").read_bytes() == before and ir.rating_due(load_credits(tmp_path), tmp_path)


def test_your_decision_a_ready_set_and_a_replaced_file_are_not_judged_again(tmp_path):
    _short(tmp_path / "yours", reviewed_by="operator")
    assert not ir.rating_due(load_credits(tmp_path / "yours"), tmp_path / "yours")
    ready = tmp_path / "ready"
    _set(ready, [_row(ready, n, "yes") for n in range(1, 10)], [_row(ready, 10, "no")])
    assert not ir.rating_due(load_credits(ready), ready)
    thin = tmp_path / "thin"   # short, but nothing in it could gain
    _set(thin, [_row(thin, n, "yes") for n in range(1, 6)])
    assert not ir.rating_due(load_credits(thin), thin)
    other = tmp_path / "other"   # another picture under a rejected one's name is never judged by its credit
    _set(other, [], [{**_row(other, 1, "no"), "source_sha256": "0" * 64}])
    assert not ir.rating_due(load_credits(other), other)


@pytest.fixture
def host(monkeypatch, tmp_path):
    for module in (ap, ti.__dict__.get("config", ap)):
        monkeypatch.setattr(module, "ASSETS_DIR", tmp_path, raising=False)
    monkeypatch.setattr(ap, "_fetch", lambda *a, **k: pytest.fail("a rating again downloads nothing"))
    monkeypatch.setattr(ap, "documentary_step_fits", lambda seconds, now=None: True)
    monkeypatch.setattr(ap, "rate_limit_hold", lambda now=None: None)
    monkeypatch.setattr(ap, "search_rests", lambda: None)
    return tmp_path


def test_the_night_judges_it_again_whatever_the_marks_say(monkeypatch, host):
    _short(host / "queen")
    calls = _model(monkeypatch, _shows())
    assert ti.pictures("queen", host).kind == ti.SHORT and ti.due_for_search([QUEEN], host) == []
    assert ti.look_for_pictures([QUEEN], host) == ["queen"] and len(calls["sent"]) == 11
    assert ti.pictures("queen", host).ready


def test_a_run_judges_it_again_before_any_download(monkeypatch, host):
    _short(host / "queen")
    calls = _model(monkeypatch, _shows())
    assert ap._ensure_pool(QUEEN, host) and len(calls["sent"]) == 11


def test_a_run_choosing_its_topic_judges_none_again_past_its_listing_time(monkeypatch, host):
    _short(host / "queen")
    calls = _model(monkeypatch, _shows())
    with ap.choosing():
        monkeypatch.setattr(ap, "_listing_left", lambda: timedelta(0))
        assert not ap._ensure_pool(QUEEN, host)
    assert calls["sent"] == []
