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
ABOUT = ms.about({"by": "model", "subjects": [s.model_dump() for s in SUBJECTS.subjects]})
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
    return {"file": name, "title": f"File:Queen Ada {n}.jpg", "license": "CC0", "artist": f"Painter {n}",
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
        assert got["by"] == "record" and got["subjects"] == [{"name": place, "kind": "place", "likeness": False}]
    assert calls["subjects"] == 0


def test_names_the_record_does_not_say_and_the_keeping_place_are_left_out(monkeypatch):
    _model(monkeypatch, _shows(), ms.TopicSubjects(subjects=[
        ms.MainSubject(name="Queen Ada", kind="person"), ms.MainSubject(name="Julius Caesar", kind="person"),
        ms.MainSubject(name="National Library", kind="thing"), ms.MainSubject(name="Fort Grey", kind="place"),
        ms.MainSubject(name="George Hill", kind="person"), ms.MainSubject(name="Queen Victoria", kind="person"),
        ms.MainSubject(name="Letters of Queen Victoria", kind="thing")]))
    assert [s["name"] for s in ms.of(QUEEN)["subjects"]] == ["Queen Ada"]


NEMO = {"id": "map", "title": "The Nemo Map of 1513", "hook": "How does it keep a Columbus map nobody has found?",
        "location": {"name": "Topkapi Palace"},
        "key_facts": ["Columbus is named on it.", "Hunters looked for it in the State Archives.",
                      "Sarah Winchester built.", "It lay in the Library of Topkapi.", "It hung in Topkapi Palace."]}


@pytest.mark.parametrize("name, kind, hook, stands", [
    ("Nemo", "person", None, False), ("Captain Nemo", "person", None, False),       # a word the record never says
    ("Columbus", "person", None, False), ("Columbus", "person", "Did Columbus draw it?", True),
    ("Sarah Winchester", "person", "Did Sarah Winchester keep building?", True),
    ("Sarah Winchester", "person", "Why did the ghosts leave Sarah Winchester?", False),
    ("State Archives", "thing", "What did the State Archives hide?", False),
    ("Library of Topkapi", "event", "Was it the Library of Topkapi?", False),
    ("Topkapi Palace", "thing", None, False), ("Topkapi Palace", "place", "Was it in Topkapi Palace?", True),
    ("Nemo Map (1513)", "thing", None, True), ("of the", "thing", None, False)])
def test_who_and_what_the_record_bears_out(monkeypatch, name, kind, hook, stands):
    topic = {**NEMO, "hook": hook or NEMO["hook"]}
    _model(monkeypatch, _shows(), ms.TopicSubjects(subjects=[ms.MainSubject(name=name, kind=kind)]))
    got = ms.of(topic)
    assert got["by"] == "model" and [s["name"] for s in got["subjects"]] == [name if stands else "The Nemo Map of 1513"]


def test_a_person_the_page_names_and_the_surname_in_the_title_stand(monkeypatch):
    monkeypatch.setattr(ms, "_spec", lambda topic: {"wikidata_title": "Benjamin Franklin House"})
    topic = {"id": "f", "title": "Lincoln's Pockets", "hook": "Why?", "key_facts": ["Abraham Lincoln carried a knife."]}
    _model(monkeypatch, _shows(), ms.TopicSubjects(subjects=[
        ms.MainSubject(name="Abraham Lincoln", kind="person"),
        ms.MainSubject(name="Benjamin Franklin", kind="person")]))
    assert [s["name"] for s in ms.of(topic)["subjects"]] == ["Abraham Lincoln", "Benjamin Franklin"]


def test_at_most_four_subjects_are_kept(monkeypatch):
    topic = {**QUEEN, "key_facts": [" ".join(f"Alpha{c}" for c in "bcdefg")]}
    _model(monkeypatch, _shows(), ms.TopicSubjects(subjects=[
        ms.MainSubject(name=f"Alpha{c}", kind="thing") for c in "bcdefg"]))
    assert len(ms.of(topic)["subjects"]) == ms.MOST == 4


def test_a_topic_whose_place_is_only_part_of_its_name_is_asked(monkeypatch):
    calls = _model(monkeypatch, _shows())
    for title, place in (("Borobudur", "Borobudur Museum of Java"), ("The Theft of Borobudur", "Borobudur")):
        ms.of({"id": "x", "title": title, "hook": "Why?", "location": {"name": place}})
    assert calls["subjects"] == 2


def test_with_no_answer_the_title_stands_in_and_is_not_kept(monkeypatch, tmp_path):
    _set(tmp_path, [_row(tmp_path, 1, None)])
    _model(monkeypatch, _shows(), LLMError("quota"))
    ir.review_pool(QUEEN, tmp_path)
    assert ms.KEY not in load_credits(tmp_path)
    assert ms.of(QUEEN)["subjects"] == [{"name": "Queen Ada", "kind": "", "likeness": False}]


# ------------------------------------------------------------------ the verdict

def test_a_yes_that_names_no_main_subject_is_context(monkeypatch, tmp_path):
    rows = [_row(tmp_path, n, None) for n in (1, 2, 3)]
    _model(monkeypatch, lambda title: {"shows_topic": "yes", **{
        "1": {"main_subject": 1}, "2": {}, "3": {"main_subject": 7}}[title]})   # 2: the field is left out
    got = ir._verdicts(QUEEN, tmp_path, rows)
    assert [got[i].shows_topic for i in (1, 2, 3)] == ["yes", "partly", "partly"]
    assert got[1].subject == "Queen Ada" and got[1].subject_kind == "person"


def test_a_replica_is_context_at_most(monkeypatch, tmp_path):
    _model(monkeypatch, _shows(subject=2, depiction="replica"))
    assert ir._verdicts(QUEEN, tmp_path, [_row(tmp_path, 1, None)])[1].shows_topic == "partly"


@pytest.mark.parametrize("title, description, lettered, tier", [
    ("Queen Ada, NGA 1", "", "", "topic"), ("Print 7", "Portrait of Ada, the Queen", "QUEEN ADA", "topic"),
    ("Ada Byron", "", "", "topic"),                                  # another name of hers in the topic's searches
    ("Queen Victoria", "", "", "context"),                           # a search of the topic's too, of another queen
    ("Portrait of a lady", "", "", "context"), ("Ada", "", "", "context"),
    ("Queen Ada, NGA 1", "", "ADA.", "topic"), ("Queen Ada, NGA 1", "", "QUEEN.", "context"),
    ("Portrait of a lady, said to be Queen Ada", "", "", "context"), ("Queen Ada (?)", "", "", "context"),
    ("Queen Ada", "The sitter is possibly her sister, or Queen Ada.", "", "context"),
    ("Queen Ada", "Formerly identified as Queen Ada", "", "context"),
    ("Queen Ada", "Unidentified woman", "", "context"),
    ("Queen Ada", "Engraving, possibly by Hill, of Queen Ada", "", "topic"),
    ("Queen Ada", "Made possibly in 1560. Queen Ada stands", "", "topic")])
def test_a_person_is_the_topic_only_where_the_pictures_record_names_them(monkeypatch, tmp_path, title, description,
                                                                         lettered, tier):
    monkeypatch.setattr(ms, "_spec", lambda topic: {"keywords": ["ada byron", "queen victoria", "italy"]})
    row = {**_row(tmp_path, 1, None), "title": f"File:{title}.jpg", "description": description}
    monkeypatch.setattr(ir.free_llm, "call", lambda system, content, schema, **k: ir.PoolReview(verdicts=[
        ir.PhotoVerdict(index=1, shows_topic="yes", main_subject=1, usable=True, safe=True, quality=4,
                        depiction="original", lettered_name=lettered,
                        reason="Queen Ada writing a letter with a quill.")])
        if schema is ir.PoolReview else ir.Letterings(pictures=[ir.Lettering(index=1, name="")]))
    subjects = {"of": "x", "by": "model", "subjects": [s.model_dump() for s in SUBJECTS.subjects]}
    v = ir._verdicts(QUEEN, tmp_path, [row], subjects=subjects)[1]
    assert ir.tier({"vision_review": v.model_dump()}) == tier
    assert "letter" not in v.reason and v.seen == "Queen Ada writing a letter with a quill."   # its guess of the act


def _prints(monkeypatch, letters, depiction="drawing", subject=1):
    asked = []

    def call(system, content, schema, **k):
        if schema is ir.PoolReview:
            return ir.PoolReview(verdicts=[ir.PhotoVerdict(
                index=i, shows_topic="yes", main_subject=subject, usable=i != 3, safe=True, quality=4,
                depiction=depiction, lettered_name="QUEEN ADA" if i == 2 else "", reason="r") for i in (1, 2, 3)])
        asked.append(sum(c["type"] == "image" for c in content))
        if isinstance(letters, Exception):
            raise letters
        return letters
    monkeypatch.setattr(ir.free_llm, "call", call)
    return asked


def test_the_name_under_an_old_print_is_read_up_close(monkeypatch, tmp_path):
    """The review saw no lettering at its size: a lady lettered "MARY." passed for Mary, Queen of Scots."""
    rows = [_row(tmp_path, n, None) for n in (1, 2, 3)]
    subjects = {"of": "x", "by": "model", "subjects": [s.model_dump() for s in SUBJECTS.subjects]}

    def tiers():
        got = ir._verdicts(QUEEN, tmp_path, rows, subjects=subjects)
        return got and [ir.tier({"vision_review": got[i].model_dump()}) for i in (1, 2, 3)]

    def read(name, index=1):
        return ir.Letterings(pictures=[ir.Lettering(index=index, name=name)])
    def both(first, second="QUEEN ADA", other=False):
        return ir.Letterings(pictures=[ir.Lettering(index=1, name=first, another_person=other),
                                       ir.Lettering(index=2, name=second)])
    asked = _prints(monkeypatch, both("QUEEN."))
    assert tiers() == ["context", "topic", "weak"] and asked == [2]   # one call, and never for a weak picture
    _prints(monkeypatch, both(""))
    assert tiers() == ["topic", "topic", "weak"]
    _prints(monkeypatch, both("LADY JANE GREY", other=True))          # it names somebody else
    assert tiers() == ["context", "topic", "weak"]
    for other in ({"depiction": "original"}, {"subject": 2}):         # a medal is asked for what was read on it only
        asked = _prints(monkeypatch, read("LADY JANE GREY"), **other)
        got = ir._verdicts(QUEEN, tmp_path, rows, subjects=subjects)
        assert ir.tier({"vision_review": got[1].model_dump()}) == "topic"
        assert asked == ([1] if "depiction" in other else [])


@pytest.mark.parametrize("damaged", [False, True])
def test_a_failed_close_look_costs_only_the_unread_prints(monkeypatch, tmp_path, damaged):
    _set(tmp_path, [_row(tmp_path, n, None) for n in (1, 2, 3)])
    subjects = {"by": "model", "subjects": [s.model_dump() for s in SUBJECTS.subjects]}

    def call(system, content, schema, **k):
        if schema is ms.TopicSubjects:
            return SUBJECTS
        if schema is ir.Letterings:
            raise LLMError("quota")
        if damaged:
            (tmp_path / "01_commons.jpg").write_bytes(b"x")           # it breaks between the two looks
        return ir.PoolReview(verdicts=[ir.PhotoVerdict(
            index=i, shows_topic="yes", main_subject=1, usable=True, safe=True, quality=4,
            depiction="drawing" if i == 1 else "original", reason="r") for i in (1, 2, 3)])
    monkeypatch.setattr(ir.free_llm, "call", call)
    got = ir._verdicts(QUEEN, tmp_path, load_credits(tmp_path)["images"], subjects=subjects)
    assert [got[i].shows_topic for i in (1, 2, 3)] == ["partly", "yes", "yes"] and got[1].unread
    if damaged:
        return
    ir.review_pool(QUEEN, tmp_path)
    rows = {im["file"][:2]: im["vision_review"] for im in load_credits(tmp_path)["images"]}
    assert rows["01"]["due_again"] is True and "rule" not in rows["01"] and rows["02"]["rule"] == ir.RULE
    own, _ = ir._to_rate_again(load_credits(tmp_path), tmp_path, ABOUT)
    assert [im["file"][:2] for im in own] == ["01"]                   # the others are not paid for again


def test_the_rule_keeps_its_bar():
    for words in ("namesake", "falsely said", "re-enactment", "generic picture of the period", "washed-out",
                  "scrapbook", "could be taken for the main subject", "the same pose and the same dress",
                  "a wrong picture is worse than no picture"):
        assert words in ir.SYSTEM


def _judged(folder, n, portrait, kind="person", likeness=False, **extra):
    return {**_row(folder, n, "yes", portrait=portrait, subject="Queen Ada", subject_kind=kind, rule=ir.RULE,
                   about=ABOUT, subject_likeness=likeness), **extra}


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
    assert ir.readiness([_judged(tmp_path, n, True, "thing", True) for n in range(1, 10)])["usable"] == 9
    for kind in ("event", "place", ""):
        assert ir.readiness([_judged(tmp_path, n, True, kind) for n in range(1, 10)])["usable"] == 4
    assert ir.readiness([_judged(tmp_path, n, True, operator_keep=True) for n in range(1, 10)])["usable"] == 9


def test_heads_of_a_thing_are_pictures_of_it_and_a_person_in_them_is_not(monkeypatch, tmp_path):
    """Terracotta soldiers fell under the cap; Queen Ada's portrait taken for her letters does."""
    army = [_judged(tmp_path, n, True, "thing") for n in range(1, 10)]
    assert ir.readiness(army)["usable"] == 9 and not ir.portraits_full(army)
    hers = [_judged(tmp_path, n, True, "thing") for n in range(1, 10)]
    for row in hers:
        row["vision_review"]["names_person"] = True
    assert ir.readiness(hers)["usable"] == 4 and ir.portraits_full(hers)
    _model(monkeypatch, _shows(subject=2, portrait=True))
    named, other = _row(tmp_path, 1, None), {**_row(tmp_path, 2, None), "title": "File:Soldier 2.jpg"}
    monkeypatch.setattr(ir, "_with_lettering", lambda t, d, i, verdicts, s: verdicts)
    monkeypatch.setattr(ir.free_llm, "call", lambda *a, **k: ir.PoolReview(verdicts=[ir.PhotoVerdict(
        index=i, shows_topic="yes", main_subject=2, portrait=True, usable=True, safe=True, quality=4,
        depiction="original", reason="r") for i in (1, 2)]))
    got = ir._verdicts(QUEEN, tmp_path, [named, other],
                       subjects={"by": "model", "subjects": [s.model_dump() for s in SUBJECTS.subjects]})
    assert (got[1].names_person, got[2].names_person) == (True, False)


def test_a_famous_bust_is_the_thing_and_not_the_person(monkeypatch, tmp_path):
    bust = {"by": "model", "of": "x", "subjects": [{"name": "Queen Ada", "kind": "person", "likeness": False},
                                                   {"name": "Queen Ada Bust", "kind": "thing", "likeness": True}]}
    rows = [{**_row(tmp_path, 1, None), "title": "File:The Bust of Queen Ada.jpg"}, _row(tmp_path, 2, None)]
    monkeypatch.setattr(ir.free_llm, "call", lambda *a, **k: ir.PoolReview(verdicts=[ir.PhotoVerdict(
        index=i, shows_topic="yes", main_subject=1, portrait=True, usable=True, safe=True, quality=4,
        depiction="original", reason="r") for i in (1, 2)]))
    got = ir._verdicts(QUEEN, tmp_path, rows, subjects=bust)
    assert [got[i].subject for i in (1, 2)] == ["Queen Ada Bust", "Queen Ada"]
    _model(monkeypatch, _shows(), ms.TopicSubjects(subjects=[   # a bust is a likeness though the model forgot to say
        ms.MainSubject(name="Queen Ada Bust", kind="thing"),
        ms.MainSubject(name="Queen Ada", kind="person", likeness=True)]))
    asked = ms._asked({**QUEEN, "key_facts": ["The bust of Queen Ada."]}, "")
    assert [(s["kind"], s["likeness"]) for s in asked] == [("thing", True), ("person", False)]
    credits = {ms.KEY: bust}
    assert not ir.says_portrait(rows[0], credits) and ir.says_portrait({"title": "File:Bust of a man.jpg"}, credits)


# ------------------------------------------------------------------ once more, under the new rule

def _short(folder, **extra):
    """A set the old rule left short: 2 context pictures in it, 9 rejected ones on disk, and some that stay out."""
    images = [_row(folder, n, "partly") for n in (1, 2)] + [_row(folder, 16, "no", safe=False)]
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
    assert [r["file"][:2] for r in after["rejected_by_review"]] == ["12", "13", "14", "15", "16"]   # these stay out


def test_a_set_still_short_is_not_judged_a_third_time(monkeypatch, tmp_path):
    _short(tmp_path)
    calls = _model(monkeypatch, _shows("no", None))
    ir.review_pool(QUEEN, tmp_path, again=True)
    after = load_credits(tmp_path)
    assert after["images"] == [] and len(after["rejected_by_review"]) == 16 and len(calls["sent"]) == 11
    assert not ir.rating_due(after, tmp_path)
    ir.review_pool(QUEEN, tmp_path, again=True)
    assert len(calls["sent"]) == 11


def test_no_model_leaves_the_set_as_it_was_and_due(monkeypatch, tmp_path):
    _short(tmp_path)
    before = (tmp_path / "credits.json").read_bytes()
    monkeypatch.setattr(ir.free_llm, "call", lambda *a, **k: (_ for _ in ()).throw(LLMError("quota")))
    assert ir.review_pool(QUEEN, tmp_path, again=True)["status"] == "review unavailable"
    assert (tmp_path / "credits.json").read_bytes() == before and ir.rating_due(load_credits(tmp_path), tmp_path)

    def no_look(system, content, schema, **k):   # the subjects are named, and then no model looks at the pictures
        if schema is ms.TopicSubjects:
            return SUBJECTS
        raise LLMError("quota")
    monkeypatch.setattr(ir.free_llm, "call", no_look)
    assert ir.review_pool(QUEEN, tmp_path, again=True)["status"] == "review unavailable"
    assert (tmp_path / "credits.json").read_bytes() == before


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


def test_a_stand_in_neither_judges_again_nor_uses_the_one_time_up(monkeypatch, tmp_path):
    _short(tmp_path)
    before = (tmp_path / "credits.json").read_bytes()
    calls = _model(monkeypatch, _shows(), LLMError("quota"))
    ir.review_pool(QUEEN, tmp_path, again=True)
    assert calls["sent"] == [] and calls["subjects"] == 1 and (tmp_path / "credits.json").read_bytes() == before
    assert ir.rating_due(load_credits(tmp_path), tmp_path, QUEEN)
    new = tmp_path / "new"                                    # new pictures are judged, and are due again later
    _set(new, [_row(new, n, None) for n in (1, 2)])
    ir.review_pool(QUEEN, new)
    stored = [im["vision_review"] for im in load_credits(new)["images"]]
    assert len(stored) == 2 and not any("rule" in v or "about" in v for v in stored)


def test_a_set_made_ready_with_no_subjects_named_gets_its_look(monkeypatch, host):
    folder = host / "queen"
    _set(folder, [_row(folder, n, None) for n in range(1, 11)])
    _model(monkeypatch, _shows(), LLMError("quota"))
    assert ir.review_pool(QUEEN, folder)["status"] == "approved"
    calls = _model(monkeypatch, _shows(), LLMError("quota"))
    assert ap._ensure_pool(QUEEN, host) and calls["sent"] == []   # still no model: it is used as it stands
    calls = _model(monkeypatch, _shows())
    assert ti.look_for_pictures([QUEEN], host) == ["queen"] and len(calls["sent"]) == 10
    assert ap._ensure_pool(QUEEN, host) and len(calls["sent"]) == 10
    assert all(im["vision_review"]["rule"] == ir.RULE for im in load_credits(folder)["images"])


def test_what_you_kept_or_may_not_be_used_is_not_sent_again(tmp_path):
    rows = [_row(tmp_path, 1, "partly"), {**_row(tmp_path, 2, "no"), "operator_keep": True},
            {**_row(tmp_path, 3, "no"), "license": "CC BY-SA 4.0"}, _row(tmp_path, 4, "no", safe=False)]
    _set(tmp_path, rows)
    own, out = ir._to_rate_again(load_credits(tmp_path), tmp_path, ABOUT)
    assert [im["file"][:2] for im in own] == ["01"] and out == []
    for mark, again in (({"rule": ir.RULE}, []), ({"rule": ir.RULE - 1}, ["01"])):   # an older rule, the same subjects
        _set(tmp_path, [_row(tmp_path, 1, "partly", about=ABOUT, **mark)])
        assert [im["file"][:2] for im in ir._to_rate_again(load_credits(tmp_path), tmp_path, ABOUT)[0]] == again
    _set(tmp_path, [_row(tmp_path, 1, "yes", due_again=True)])   # nor is one given with no subject named
    assert ir._to_rate_again(load_credits(tmp_path), tmp_path, ABOUT)[0]
    _set(tmp_path, [_row(tmp_path, 1, "yes", about="others", rule=ir.RULE)])   # a yes to another subject is none
    assert ir._to_rate_again(load_credits(tmp_path), tmp_path, ABOUT)[0]


def test_a_dropped_picture_and_a_name_two_rows_share_never_come_back(tmp_path):
    first = _row(tmp_path, 1, "no")
    gone = {"operator_drop": "x", "vision_review": {"reason": "dropped by the operator"}}
    for rows in ([first, {**first, **gone}], [first, {**first, "file": "09_commons.jpg", **gone}],
                 [first, {**first, "title": "File:Another.jpg"}]):
        _set(tmp_path, [], rows)
        assert not ir.rating_due(load_credits(tmp_path), tmp_path)
    digest = ir.photo_identity(tmp_path, [first])[0][1]       # its own hash says which of the two it is
    _set(tmp_path, [], [{**first, "source_sha256": digest}, {**first, "source_sha256": "0" * 64}])
    assert len(ir._to_rate_again(load_credits(tmp_path), tmp_path, ABOUT)[1]) == 1


def test_other_subjects_make_the_verdicts_due_again_and_the_same_ones_do_not(monkeypatch, tmp_path):
    _short(tmp_path)
    calls = _model(monkeypatch, _shows("partly"))
    ir.review_pool(QUEEN, tmp_path, again=True)
    n = len(calls["sent"])
    asked = {**QUEEN, "hook": "Where did Queen Ada's letters go?"}
    assert not ir.rating_due(load_credits(tmp_path), tmp_path, QUEEN)
    assert ir.rating_due(load_credits(tmp_path), tmp_path, asked)
    ir.review_pool(asked, tmp_path, again=True)               # the same subjects: nothing is judged, and it is settled
    assert len(calls["sent"]) == n and not ir.rating_due(load_credits(tmp_path), tmp_path, asked)

    def busy(*a, **k):
        raise ir.PoolBusy("a fetch holds it")
    with monkeypatch.context() as held:                       # a set in use is no error: asked again the next time
        held.setattr(ir, "pool_lock", busy)
        assert ir.review_pool(QUEEN, tmp_path, again=True)["status"].startswith("held")
    calls = _model(monkeypatch, _shows("yes"), ms.TopicSubjects(subjects=SUBJECTS.subjects[:1]))
    assert ir.review_pool(QUEEN, tmp_path, again=True)["status"] == "approved" and len(calls["sent"]) == 11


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


# ------------------------------------------------------------------ the next fetch reads on

def test_a_fetch_reads_on_past_the_further_portraits_of_a_short_set(monkeypatch, tmp_path):
    """8 of 9: 12 portraits, of which 4 count, and 4 scenes filled the places of a target of 16."""
    folder = tmp_path / "t"
    full = [_judged(folder, n, True) for n in range(1, 13)] + [_judged(folder, n, False) for n in range(13, 17)]
    assert ir.readiness(full)["usable"] == 8 and len(ir.taking_place(full)) == 8
    fifth = [_judged(folder, 17, False)]                      # ready: every picture takes its place, as before
    assert len(ir.taking_place(full + fifth)) == 17
    unseen = {**_row(folder, 18, None)}
    assert len(ir.taking_place([*full, unseen, {**unseen, "file": "x.jpg", "license": "CC BY-SA 4.0"}])) == 9


def test_no_portrait_is_downloaded_once_as_many_as_count_are_there():
    assert ir.says_portrait({"title": "File:Ada.jpg", "categories": ["Portraits of Queen Ada"]}, {})
    assert ir.says_portrait({"title": "File:Medal of Ada.jpg"}, {})
    assert not ir.says_portrait({"title": "File:Fort Grey.jpg"}, {})
    seen = {**OLD, "shows_topic": "yes", "portrait": True}
    four = [{"vision_review": seen, "file": f"{n}.jpg"} for n in range(4)]
    assert ir.portraits_full(four) and not ir.portraits_full(four[:3])


def test_a_set_that_stays_short_holds_forty_at_most(monkeypatch, host):
    """It held 56, 74, 92, 110: a night's fetch each time, as nothing that does not count left it."""
    folder, made = host / "queen", [0]
    _set(folder, [])
    _model(monkeypatch, _shows("partly", None))

    def fetch(tid, assets, target=None, **k):
        credits = load_credits(folder)
        for _ in range(max(0, (target or ap.TARGET_POOL) - len(ir.taking_place(credits["images"])))):
            made[0] += 1
            credits["images"].append(_row(folder, made[0], None))
            assert len(credits["images"]) <= ir.HELD_MAX
        ap.save_credits(folder, credits)
        return True
    monkeypatch.setattr(ap, "_fetch", fetch)
    for _ in range(3):
        ap._ensure_pool(QUEEN, host, refresh=True)
    after = load_credits(folder)
    gone = [r for r in after["rejected_by_review"] if r.get("surplus")]
    assert made[0] > ir.HELD_MAX and len(after["images"]) == ir.SURPLUS_MAX + 2
    assert len(gone) == made[0] - len(after["images"]) and all(r["title"] for r in gone)
    assert len(list(folder.glob("*_commons.jpg"))) == len(after["images"])
    assert not ir.rating_due(after, folder, QUEEN)


def test_what_you_kept_and_what_only_waits_for_its_rights_never_leaves_as_surplus(tmp_path):
    many = [_row(tmp_path, n, "partly") for n in range(1, 31)]
    many[0]["operator_keep"], many[1]["presentation"], many[2]["license"] = True, "full_image", "CC BY-SA 4.0"
    for row in many[:3]:
        row["vision_review"]["quality"] = 1   # the first to go, were they not what they are
    names = {im["file"] for im in ir._surplus(many)}
    assert len(names) == 30 - 3 - 2 - ir.SURPLUS_MAX and not names & {im["file"] for im in many[:3]}
    assert ir._surplus(many + [_judged(tmp_path, n, False) for n in range(40, 50)]) == []   # a ready set gives none up
    assert not ir.full(many) and ir.full(many + [_row(tmp_path, n, "partly") for n in range(60, 71)])


@pytest.mark.parametrize("name, kind, title, page, hook, facts, keywords, stands", [
    ("Sappho", "person", "The Woman Who Is Not Sappho", "", "Is it Sappho?", "Sappho wrote.", [], False),
    ("Mary", "person", "Mary, Queen of Scots", "Mary, Queen of Scots", "Why?", "", [], False),
    ("Betsy", "person", "Betsy Ross: The Flag", "", "Why?", "", [], False),
    ("Lincoln", "person", "Lincoln's Pockets", "", "Why?", "", [], True),
    ("Nefertiti", "person", "Nefertiti's Bust", "Nefertiti Bust", "Why?", "", [], True),
    ("Michelangelo", "person", "The Moses of Michelangelo", "Moses (Michelangelo)", "Why?", "", [], False),
    ("Martha Washington", "person", "Stuart's Washington", "", "Why?",
     "George Washington sat. George Washington left. Martha Washington asked.", [], False),
    ("George Washington", "person", "Stuart's Washington", "", "Why?",
     "George Washington sat. George Washington left. Martha Washington asked.", [], True),
    ("Alexandria", "place", "The Alexandria Library: How It Ended", "Library of Alexandria", "Why?", "", [], False),
    ("Library of Alexandria", "place", "The Alexandria Library", "Library of Alexandria", "Why?", "", [], True),
    ("Kailasa Temple", "place", "The Carved Temple", "Kailasa Temple, Ellora", "Why?", "", [], True),
    ("Ramesses II", "person", "Abu Simbel", "Abu Simbel", "Is it Ramesses' birthday?", "", [], True),
    ("Ramesses III", "person", "Abu Simbel", "", "Is it Ramesses' birthday?", "Ramesses II built it.", [], False),
    ("Cleopatra VII", "person", "Cleopatra's Coins", "Cleopatra", "Why?", "", [], True),
    ("Mary Stuart", "person", "The Letters", "Mary, Queen of Scots", "Why?", "", ["mary stuart"], True),
    ("Mary Stuart", "person", "The Letters", "Mary, Queen of Scots", "Why?", "Mary Stuart wept.", [], False),
    ("Pope Pius IX", "person", "The Pope's Stone", "", "Why?", "Pope Pius IX gave it.", [], True),
    ("Queen Elizabeth", "person", "Mary, Queen of Scots", "", "Why?", "Queen Elizabeth waited.", [], False)])
def test_the_forms_of_a_name(monkeypatch, name, kind, title, page, hook, facts, keywords, stands):
    monkeypatch.setattr(ms, "_spec", lambda topic: {"wikidata_title": page, "keywords": keywords})
    _model(monkeypatch, _shows(), ms.TopicSubjects(subjects=[ms.MainSubject(name=name, kind=kind)]))
    assert bool(ms._asked({"id": "x", "title": title, "hook": hook, "key_facts": [facts]}, page)) is stands


def test_a_ruler_of_another_number_is_another_person(monkeypatch):
    monkeypatch.setattr(ms, "_spec", lambda topic: {})
    for title, named in (("Ramesses II", True), ("Ramesses", True), ("Ramesses III", False)):
        assert ms.person_named({}, "Ramesses II", {"title": f"File:{title}.jpg"}) is named


def _surplus_set(folder, monkeypatch):
    _set(folder, [_row(folder, n, None) for n in range(1, 36)])
    _model(monkeypatch, _shows("partly", None))
    ir.review_pool(QUEEN, folder)
    return [r for r in load_credits(folder)["rejected_by_review"] if r.get("surplus")]


def test_pictures_held_for_their_rights_do_not_shut_a_short_set(tmp_path):
    held = [{**_row(tmp_path, n, "partly"), "license": "CC BY-SA 4.0"} for n in range(1, 17)]
    six = [_judged(tmp_path, n, False) for n in range(20, 26)]
    rows = held + six + [_row(tmp_path, n, "partly") for n in range(30, 60)]
    gone = {im["file"] for im in ir._surplus(rows)}
    left = [im for im in rows if im["file"] not in gone]
    assert (len(ir.usable_photos(left)), len(left), len(gone)) == (8, 40, 12)
    assert not ir.full(left) and not gone & {im["file"] for im in held}


def test_a_surplus_title_comes_back_only_for_other_subjects(monkeypatch, tmp_path):
    gone = _surplus_set(tmp_path, monkeypatch)
    titles = {r["title"] for r in gone}
    assert len(gone) == 17 and titles <= ir.not_again(load_credits(tmp_path), QUEEN)
    asked = {**QUEEN, "hook": "Did Queen Ada write?"}
    assert titles <= ir.not_again(load_credits(tmp_path), asked)       # not decided yet for the changed record
    _model(monkeypatch, _shows("partly", None), ms.TopicSubjects(subjects=SUBJECTS.subjects[:1]))
    ir.review_pool(asked, tmp_path, again=True)
    credits = load_credits(tmp_path)
    assert not titles & ir.not_again(credits, asked)
    credits["rejected_by_review"][0].update(surplus=True, operator_drop="x")   # what you dropped never does
    assert credits["rejected_by_review"][0]["title"] in ir.not_again(credits, asked)


@pytest.mark.parametrize("status", ["producing", "pending_approval", "published", "booked", "unknown"])
def test_surplus_files_wait_for_an_unfinished_episode(monkeypatch, host, db, status):
    from src import db as database
    folder = host / "queen"
    with db._conn() as conn:
        conn.execute("PRAGMA foreign_keys = OFF")
        for run, topic, state in (("r1", "queen", "published" if status == "booked" else status),
                                  ("r2", "another", "producing")):
            conn.execute("INSERT INTO runs (run_id, topic_id, status, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                         (run, topic, state, "2026-12-26", "2026-12-26"))
    if status == "booked":
        db.add_scheduled_post("r1", "carousel", "2026-12-30T12:00:00+00:00", [])
    monkeypatch.setattr(database, "DB_PATH", db.db_path)
    if status == "unknown":                                            # it cannot be asked: nothing is deleted
        monkeypatch.setattr(ap, "_hold_database", lambda: (_ for _ in ()).throw(OSError("locked")))
    gone = _surplus_set(folder, monkeypatch)
    there = [r["file"] for r in gone if (folder / r["file"]).is_file()]
    assert len(gone) == 17 and len(there) == (0 if status == "published" else 17)
    if status != "producing":
        return
    ti.look_for_pictures([QUEEN], host)
    assert all((folder / r["file"]).is_file() for r in gone)
    (folder / gone[0]["file"]).write_bytes(b"another picture")         # never one whose bytes are not the ones judged
    with db._conn() as conn:
        conn.execute("UPDATE runs SET status = 'published' WHERE run_id = 'r1'")
    monkeypatch.setattr(ti, "due_for_search", lambda *a, **k: [])
    ti.look_for_pictures([QUEEN], host)                                # finished: the next night takes them
    assert [r["file"] for r in gone if (folder / r["file"]).is_file()] == [gone[0]["file"]]
    assert len(load_credits(folder)["images"]) == 18


def test_a_surplus_file_still_here_is_judged_again_and_then_stays(monkeypatch, tmp_path):
    monkeypatch.setattr(ir, "_episode_in_hand", lambda topic_id: True)
    _surplus_set(tmp_path, monkeypatch)
    calls = _model(monkeypatch, _shows(), ms.TopicSubjects(subjects=SUBJECTS.subjects[:1]))
    ir.review_pool({**QUEEN, "hook": "Did Queen Ada write?"}, tmp_path, again=True)
    credits = load_credits(tmp_path)
    assert len(calls["sent"]) == 35 == len(credits["images"]) and not any("surplus" in im for im in credits["images"])
