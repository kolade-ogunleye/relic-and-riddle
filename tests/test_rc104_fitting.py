"""rc104, item 6: ready means nine pictures that fit. Calibrated on nine sets of production (28 December 2026) as their
contact sheets showed them; the answers to the six new questions are those a person gave looking at the sheets, in the
place of the model's. No network, no model."""
from datetime import UTC, datetime, timedelta

import pytest
from test_r3_fixes_b import _photo_set

from src import (
    asset_pipeline as ap,
    config,
    credits,
    day_worker,
    fitting,
    image_review,
    picture_set,
    topic_intake as ti,
)
from src.credits import load_credits, save_credits

FIT_LOOKS = True   # conftest.verdicts_of_before_stand
OPENS, PLAIN = "o", "."   # counts and can open the video; counts
FLAGS = {"x": "extremist", "n": "nudity", "g": "gore", "m": "made_today", "u": "unclear"}
# (pictures rated "topic", "context", never looked at), one letter each in the sheet's order; "-": something else,
# "p"/"P": a portrait (P can open), "c": the setting, "=": the same print as another
SETS = {
    "t_rex": (".mmmm..o", "", "ooo"),
    "baiae": (".uu....", "..", "uuuu."),
    "cleopatra": ("nnPnnon.opnnnnnnunpp", "", "nn.="),
    "pearl": ("ooo.oo", "..-", "uuuu"),
    "enigma": ("ooooooxo.o.o", "", ".oo-ccc"),
    "mummies": ("", "", ".o-oooo..ooo"),
    "nebra": ("..oooooo", ".................", ""),
    "iron_pillar": ("oooooooo.oo.ooo", "......", ""),
    "mary": ("P.oPP.PPPPPPo", ".....", ".c"),
}
MUST = {"nebra": True, "iron_pillar": True, "mummies": True, "enigma": True,
        "t_rex": False, "baiae": False, "cleopatra": False, "pearl": False}


def verdict(shows, mark, **more):
    v = {"shows_topic": shows, "usable": True, "safe": True, "duplicate_of": None, "quality": 4,
         "depiction": "original", "reason": "Seen.", "portrait": mark in "pP",
         "subject_kind": "person" if mark in "pPn" else "thing",
         **dict.fromkeys(fitting.FIELDS, False), "can_open": mark in "oP", **more}
    if mark in "-c":
        v["shows_topic"] = "no" if mark == "-" else "partly"
    if mark == "=":
        v["duplicate_of"] = 1
    if mark in FLAGS:
        v[FLAGS[mark]] = True
        v["depiction"] = more.get("depiction", "drawing")
    return v


def a_set(folder, name, looked=True, by="operator"):
    topic, context, unseen = SETS[name]
    _photo_set(folder, len(topic + context + unseen), by=by)
    data = load_credits(folder)
    marks = [*(("yes", m) for m in topic), *(("partly", m) for m in context),
             *(("yes" if looked else None, m) for m in unseen)]
    for row, (shows, mark) in zip(data["images"], marks, strict=True):
        if shows is None:
            row.pop("vision_review", None)
        else:
            row["vision_review"] = verdict(shows, mark)
    save_credits(folder, data)
    return data["images"]


@pytest.fixture
def assets(tmp_path, monkeypatch):
    for module in (ap, config):
        monkeypatch.setattr(module, "ASSETS_DIR", tmp_path)
    return tmp_path


@pytest.mark.parametrize("name", MUST)
def test_the_nine_sets_as_a_person_judges_them(assets, name):
    a_set(assets / name, name)
    assert ti.pictures(name).pictures_ready is MUST[name], ti.pictures(name)


@pytest.mark.parametrize("name", ["t_rex", "pearl", "mummies"])
def test_pictures_nobody_looked_at_do_not_make_a_topic_ready(assets, name):
    # T. rex: 8 rated and 3 not; the pearl: 8 and 4 black tiles; the mummies: 12 and none rated. All three were ready
    a_set(assets / name, name, looked=False)
    seen = ti.pictures(name)
    assert not seen.pictures_ready and (seen.pending or seen.kind == ti.SHORT)


def test_an_extremist_symbol_is_never_used_whoever_kept_it(assets):
    images = a_set(assets / "enigma", "enigma")
    flag = next(im for im in images if im["vision_review"]["extremist"])
    assert image_review.tier({**flag, "operator_keep": True}) == "weak"
    data = load_credits(assets / "enigma")
    row = next(im for im in data["images"] if im["file"] == flag["file"])
    with pytest.raises(ValueError, match="extremist symbol"):
        picture_set.switch(assets / "enigma", picture_set.token(assets / "enigma", row), True)


def test_you_may_keep_a_cartoon_and_the_work_itself_may_be_a_nude(assets):
    cartoon = {"vision_review": verdict("yes", "m")}
    assert image_review.tier(cartoon) == "weak" and image_review.tier({**cartoon, "operator_keep": True}) == "kept"
    famous_nude = {"vision_review": verdict("yes", "n", depiction="original", subject_kind="thing")}
    a_print_of_her = {"vision_review": verdict("yes", "n", depiction="original", subject_kind="person")}
    assert image_review.tier(famous_nude) == "topic" and image_review.tier(a_print_of_her) == "weak"


def test_nine_pictures_of_which_none_can_open_the_video_are_not_ready(assets):
    _photo_set(assets / "t", 12)
    data = load_credits(assets / "t")
    for row in data["images"]:
        row["vision_review"] = verdict("yes", PLAIN)
    save_credits(assets / "t", data)
    assert ti.pictures("t").why == fitting.UNOPENED and not ti.pictures("t").ready
    data["images"][0]["vision_review"]["can_open"] = True
    save_credits(assets / "t", data)
    assert ti.pictures("t").ready


def before(folder, name):
    """The set as it was judged before rc104: rated, without the six answers."""
    images = a_set(folder, name)
    unasked(folder)
    return images


def unasked(folder):
    data = load_credits(folder)
    for row in data["images"]:
        for f in fitting.FIELDS:
            row["vision_review"].pop(f)
    save_credits(folder, data)


def answers(images, seen, monkeypatch, limit=99):
    by_file = {im["file"]: im["vision_review"] for im in images}

    def call(system, content, schema, **kw):
        assert kw["task_class"] == "light"
        n = sum(c["type"] == "image" for c in content)
        if len(seen) >= limit:
            raise image_review.LLMError("no answer")
        seen.append(n)
        files = asked[sum(seen[:-1]):sum(seen)]
        return fitting.Fits(pictures=[{"index": i, **{f: by_file[file][f] for f in fitting.FIELDS}}
                                      for i, file in enumerate(files, 1)])
    asked = []
    real = fitting.due
    monkeypatch.setattr(fitting, "due", lambda ims: (asked.__setitem__(slice(None), [r["file"] for r in real(ims)]),
                                                     real(ims))[1])
    monkeypatch.setattr(fitting.free_llm, "call", call)


def test_a_set_judged_before_gets_one_small_look_and_the_answer_is_kept(assets, monkeypatch):
    images, seen = before(assets / "t_rex", "t_rex"), []
    assert ti.pictures("t_rex").ready   # counts as before until it is looked at ...
    assert fitting.holds(load_credits(assets / "t_rex")) == fitting.NOT_LOOKED   # ... but no run chooses it
    assert [t["id"] for t in ti.to_look_at([{"id": "t_rex", "title": "T"}])[1]] == ["t_rex"]
    answers(images, seen, monkeypatch)
    topic = {"id": "t_rex", "title": "T. rex"}
    assert fitting.look(topic, assets / "t_rex") == 11 and seen == [11]
    assert fitting.look(topic, assets / "t_rex") == 0 and seen == [11]   # never asked again
    data = load_credits(assets / "t_rex")
    assert ti.pictures("t_rex").kind == ti.SHORT and data["reviewed"] is True   # your approval is not touched
    # the search before the look counted the cartoons: the month's rest does not hold the next one back
    assert ti.search_from(ti.pictures("t_rex"), data) == ti.LONG_AGO
    data[ti.SEARCH_COMPLETE] = (datetime.now(UTC) + timedelta(minutes=1)).isoformat()
    assert ti.search_from(ti.pictures("t_rex"), data) != ti.LONG_AGO


@pytest.mark.parametrize("changed", [0, 1])
def test_replacing_either_picture_during_a_comparison_discards_the_pair(assets, monkeypatch, changed):
    folder = assets / "nebra"
    before(folder, "nebra")
    files = [r["file"] for r in fitting.due(load_credits(folder)["images"])]
    swapped = False

    def call(system, content, schema, **kw):
        nonlocal swapped
        first = not swapped
        if first:
            swapped = True
            (folder / files[changed]).write_bytes((folder / files[2]).read_bytes())
            data = load_credits(folder)
            next(r for r in data["images"] if r["file"] == files[changed]).pop("vision_review")
            save_credits(folder, data)
        n = sum(c["type"] == "image" for c in content)
        return fitting.Fits(pictures=[{
            "index": i, **dict.fromkeys(fitting.FIELDS, False), "can_open": True,
            "copy_of": 1 if first and i == 2 else None} for i in range(1, n + 1)])

    monkeypatch.setattr(fitting.free_llm, "call", call)
    assert fitting.look({"id": "nebra", "title": "Disc"}, folder) == len(files) - 1
    rows = {r["file"]: r for r in load_credits(folder)["images"]}
    assert not rows[files[1]].get("vision_review", {}).get("copy_of")
    assert "vision_review" not in rows[files[changed]]


def test_copies_of_one_painting_count_once(assets, monkeypatch):
    before(assets / "nebra", "nebra")
    files = [r["file"] for r in fitting.due(load_credits(assets / "nebra")["images"])]

    def call(system, content, schema, **kw):
        n, first = sum(c["type"] == "image" for c in content), not said
        said.append(n)
        # 2 is a copy of 1, 3 of itself (nonsense), 4 of one nobody can read, which stands for nothing
        return fitting.Fits(pictures=[{
            "index": i, **dict.fromkeys(fitting.FIELDS, False), "can_open": True, "unclear": first and i == 5,
            "copy_of": {2: 1, 3: 3, 4: 5}.get(i) if first else None} for i in range(1, n + 1)])
    said = []
    monkeypatch.setattr(fitting.free_llm, "call", call)
    assert fitting.look({"id": "nebra", "title": "Disc"}, assets / "nebra") == len(files)
    rows = {r["file"]: r for r in load_credits(assets / "nebra")["images"]}
    assert [f for f in files if fitting.reason(rows[f]) == fitting.COPY] == [files[1]]
    assert image_review.tier(rows[files[1]]) == "weak" and image_review.tier(rows[files[0]]) != "weak"
    assert image_review.tier({**rows[files[1]], "operator_keep": True}) == "kept"


def test_a_look_that_fails_keeps_nothing_and_a_long_set_is_asked_in_parts(assets, monkeypatch):
    images, seen = before(assets / "nebra", "nebra"), []
    answers(images, seen, monkeypatch, limit=1)
    assert fitting.look({"id": "nebra", "title": "Disc"}, assets / "nebra") == fitting.LOOK_BATCH   # the second failed
    assert fitting.holds(load_credits(assets / "nebra")) == fitting.NOT_LOOKED


def test_a_run_that_chooses_does_not_take_a_set_that_could_not_be_looked_at(assets, monkeypatch):
    from src import photo_views
    looked = []
    monkeypatch.setattr(photo_views, "look", lambda topic, folder: looked.append((topic["id"], folder)))
    for tid in ("old", "good"):
        _photo_set(assets / tid, 12)
    unasked(assets / "old")
    monkeypatch.setattr(ap, "ensure_pool", lambda t, d=None: True)
    skipped = []
    with ap.choosing():
        assert ap.first_ready([{"id": "old"}, {"id": "good"}], skipped=skipped)["id"] == "good"
    assert skipped == [({"id": "old"}, fitting.NOT_LOOKED)]
    assert ap.first_ready([{"id": "old"}, {"id": "good"}])["id"] == "old"   # one asked for by name is made
    assert looked == [("good", assets / "good")]   # inspect views only after automatic selection permits the set


@pytest.mark.parametrize("edit", ["opener", "approval", "request"])
def test_automatic_choice_checks_again_after_views_change_during_lookup(assets, monkeypatch, edit):
    from src import asked_pictures, photo_views
    first, backup = {"id": "first"}, {"id": "backup"}
    for topic in (first, backup):
        folder = assets / topic["id"]
        _photo_set(folder, 10)
        pool = load_credits(folder)
        for i, image in enumerate(pool["images"]):
            image["vision_review"] = verdict("yes", "o" if i == 0 else ".")
        save_credits(folder, pool)
        assert ap.pool_ready(topic["id"], assets)

    def during_lookup(topic, folder):
        if topic == first:
            pool = load_credits(folder)
            if edit == "opener":
                picture_set.switch(folder, picture_set.token(folder, pool["images"][0]), False)
                assert ap.pool_ready("first", assets) and fitting.holds(load_credits(folder))
            else:
                if edit == "approval":
                    pool["reviewed"] = False
                else:
                    pool.update(reviewed_by="vision")
                    pool[asked_pictures.MISSED] = True
                    pool[asked_pictures.NOTE] = "The requested picture is missing."
                save_credits(folder, pool)
        return 0

    monkeypatch.setattr(ap, "ensure_pool", lambda topic, folder: True)
    monkeypatch.setattr(photo_views, "short", during_lookup)
    skipped = []
    with ap.choosing():
        assert ap.first_ready([first, backup], assets, skipped) is backup
    assert len(skipped) == 1 and skipped[0][0] == first and skipped[0][1]


def test_the_page_says_why_each_picture_does_not_count(assets):
    a_set(assets / "t_rex", "t_rex")
    a_set(assets / "cleopatra", "cleopatra")
    why = [p.why for name in ("t_rex", "cleopatra") for p in picture_set.pictures(assets / name) if p.state == "spare"]
    assert why.count(fitting.WHY["made_today"]) == 4 and fitting.WHY["nudity"] in why
    assert "nearly the same as another picture here" in why


def test_the_day_worker_looks_at_a_ready_set_first(assets, monkeypatch, db):
    ids = [t["id"] for t in db.ranked_topics()][:3]
    _photo_set(assets / ids[2], 12)   # ready, judged before the six questions
    unasked(assets / ids[2])
    _photo_set(assets / ids[0], 4, reviewed=False, unchecked=4)
    assert day_worker._to_judge(db, {"looked": []})["id"] == ids[2]
    assert (day_worker._to_judge(db, {"looked": [ids[2]]}) or {}).get("id") != ids[2]


def test_the_review_itself_asks_the_six_questions(assets):
    schema = image_review.PhotoVerdict.model_json_schema()
    assert set(fitting.FIELDS) <= set(schema["required"]) and fitting.RULES in image_review.SYSTEM
    assert not image_review._accepted(image_review.PhotoVerdict(index=1, **{k: v for k, v in verdict("yes", "m").items()
                                                                            if k != "subject_kind"}))
    assert credits   # imported for its record functions
