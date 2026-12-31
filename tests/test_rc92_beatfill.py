"""rc92 beatfill (2026-12-25): a line no photo shows gets a checked picture, and the repair rounds converge.

Dev dry run Colossi of Memnon: the line "verses carved onto the statue recorded multiple visits with Emperor Hadrian."
was planned "abstract", so its beat took a detail crop chosen by detail alone, unseen, in each of three rounds: a
scan's colour chart (flagged), a crop of the 19th-century photo (passed), then empty ground and a tree (flagged, run
blocked), because a crop is no candidate and was never pinned. No model and no network: every look is a fake that
answers what the recorded run's looks answered.
"""
import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from src import beat_images, config, scene_planner
from src import picture_coverage as pc
from src import prevoice_lines as pl

LINE = "In November 130 AD, verses carved onto the statue recorded multiple visits with Emperor Hadrian."
BEAT7 = "verses carved onto the statue recorded multiple visits with Emperor Hadrian."
# The run's photo descriptions (picture_lines.json "photos"), as the check before the voice read them.
PHOTOS = [
    {"file": "01_commons.jpg", "text": "Colossi of Memnon R01 - The southern Colossus of Memnon (Luxor, Egypt)"},
    {"file": "07_commons.jpg", "text": "Theban region, Colossi of Memnon, 19th century pictures, 1870-1888"},
    {"file": "09_commons.jpg", "text": "Statues of Memnon at Thebes, during the inundation - David Roberts, R.A."},
    {"file": "08_commons.jpg",
     "text": "Colosse restauré d' Aménophis III, à Thèbes (Statue vocale ou Colosse de Memnon)"},
]
# The run's other sentences, every one answered "abstract" too: none of them names a made mark.
OTHERS = [
    "Why did Roman emperors travel to a cracked colossus in Egypt?",
    "At Luxor, an earthquake in 27 BC shattered the northern figure, collapsing it from the waist up and cracking "
    "its lower half.",
    "Following the earthquake, the ruptured lower half was reputed to emit sounds right at dawn.",
    "Greek geographer Strabo heard the statue make a sound in 20 BC, recording the earliest account.",
    "Local tradition attributes the reconstruction to Emperor Septimius Severus around 199.",
    "They gathered at dawn to hear the singing colossus.",
    "Today, morning light greets the monument in complete silence.",
]


# ------------------------------------------------------------------ A. a made mark on a part of the topic
def test_the_colossi_line_names_a_made_mark_on_the_statue():
    assert pl.made_mark(LINE, PHOTOS) == "verses carved onto the statue recorded"
    assert [s for s in OTHERS if pl.made_mark(s, PHOTOS)] == []


@pytest.mark.parametrize("sentence", [
    "How did ancient builders carve vast figures without seeing them from above?",          # a question
    "Seen from orbit, the structure looks like a target painted on the desert.",             # a likeness
    "It was carved in the eighth century under one dynasty.",                                 # a time, not a part
    "The find overturned long-held assumptions built on the writings of Vitruvius.",         # not a made mark
    "Verses carved onto the obelisk recorded a visit.",                                        # no photo names it
])
def test_numbers_dates_comparisons_and_questions_stay_abstract(sentence):
    photos = PHOTOS + [{"file": "x.jpg", "text": "the desert plateau, eighth century carvings, the writings"}]
    assert pl.made_mark(sentence, photos) == ""


def test_an_abstract_verdict_naming_a_made_mark_is_planned_as_a_named_subject():
    v = {"sentence": LINE, "kind": "abstract", "visual": pc.ABSTRACT}
    got = pl.planned_visual(v, PHOTOS)
    assert got["visual"] == pc.NAMED_SUBJECT and got["visual_was"] == pc.ABSTRACT
    assert got["visual_subject"].startswith("verses carved onto the statue") and got["kind"] == "abstract"
    assert v["visual"] == pc.ABSTRACT                                  # the record itself is not rewritten
    # An earthquake shattering a statue is a visible event but does not name an inscription.
    event = {"sentence": OTHERS[1], "kind": "abstract", "visual": pc.ABSTRACT}
    assert pl.planned_visual(event, PHOTOS) == {**event, "visual": pc.NAMED_SUBJECT}
    assert event["visual"] == pc.ABSTRACT
    other = {"sentence": "The reason remains a mystery.", "kind": "abstract", "visual": pc.ABSTRACT}
    assert pl.planned_visual(other, PHOTOS) is other
    shown = {"sentence": LINE, "kind": "shown", "visual": pc.KIND_OF_THING}
    assert pl.planned_visual(shown, PHOTOS) is shown                  # only an abstract class is overridden


def _record(run: Path, sentences=None, photos=PHOTOS) -> None:
    run.mkdir(parents=True, exist_ok=True)
    verdicts = [{"sentence": s, "kind": "abstract", "visual": pc.ABSTRACT} for s in (sentences or [*OTHERS[:4], LINE])]
    (run / pl.RECORD_FILE).write_text(json.dumps({"verdicts": verdicts, "photos": photos}), encoding="utf-8")


def test_the_render_plans_beat_7_on_its_made_mark(tmp_path):
    """Before: nothing to locate on beat 7; after: the verses carved onto the statue, on the run's record."""
    _record(tmp_path)
    beats = [{"text": OTHERS[3]}, {"text": "recording the earliest account. In November 130 AD,"}, {"text": BEAT7}]
    assert pc.beat_verdicts(tmp_path, beats)[2]["visual_subject"] == "verses carved onto the statue recorded"
    _record(tmp_path, photos=[])                                       # no photo names the statue: nothing found
    assert "visual_subject" not in pc.beat_verdicts(tmp_path, beats)[2]
    # every photo refused (a share-alike licence, rc92 licence lane): the topic's own title still names the part
    assert pc.beat_verdicts(tmp_path, beats, subject="The singing statue of Memnon")[2]["visual"] == pc.NAMED_SUBJECT


# ------------------------------------------------------------------ the world: big approved photos, recorded looks
@pytest.fixture(autouse=True, params=["reel", "documentary"])
def world(request, tmp_path, monkeypatch):
    """Every test of the cascade runs as a Reel (9:16, where its plan gates apply) and as a documentary (16:9)."""
    monkeypatch.setattr(beat_images, "FIT_CACHE_FILE", tmp_path / "cache" / "picture_fit.json")
    monkeypatch.setattr(config, "PICTURE_VISION_CHECK", True)
    monkeypatch.setattr(config, "GENERATIVE_GAP_FILLING", False, raising=False)
    w, h = (1080, 1920) if request.param == "reel" else (1920, 1080)
    monkeypatch.setattr(config, "VIDEO_WIDTH", w)
    monkeypatch.setattr(config, "VIDEO_HEIGHT", h)
    monkeypatch.setattr(scene_planner, "_show_reference", lambda *a, **k: None)   # no reference search (network)
    scene_planner._folder_credits.cache_clear()
    yield request.param
    scene_planner._folder_credits.cache_clear()


def _topic(folder: Path, names) -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    out, images = [], []
    for i, name in enumerate(names):
        pixels = np.random.default_rng(i).integers(0, 256, (2400, 3000, 3), dtype=np.uint8)
        Image.fromarray(pixels).save(folder / name, "JPEG")
        out.append(folder / name)
        images.append({"file": name, "title": f"File:{name}", "license": "CC0",
                       "source_url": f"https://example.org/{name}",
                       "vision_review": {"shows_topic": "yes", "usable": True, "safe": True, "reason": "the colossi"}})
    (folder / "credits.json").write_text(json.dumps({"reviewed": True, "images": images}), encoding="utf-8")
    scene_planner._folder_credits.cache_clear()
    return out


def _source(p: Path) -> str:
    """The photo a crop was cut from (its lineage record), else the picture's own name."""
    from src.lineage import sidecar
    try:
        return Path(json.loads(sidecar(Path(p)).read_text(encoding="utf-8"))["sources"][0]["path"]).name
    except (OSError, ValueError, KeyError, IndexError):
        return Path(p).name


# The recorded run: the pre-render look refused photo 07 for beat 7's line; the crops of 12 (a colour chart) and 06
# (empty ground and a tree) were flagged by the video check, the crop of 07 (the statue's base) passed it. The crop
# tier's own question ("a recognisable part of the topic?") is faked to answer as those pictures show.
CROP_LOOK = {"12_commons.jpg": False, "06_commons.jpg": False, "07_commons.jpg": True}
UNSHOWN = {BEAT7, LINE, BEAT7.replace("verses", "names"), LINE.replace("verses", "names")}


def _looks(monkeypatch, calls: list, crop=None, fail=()):
    crop = CROP_LOOK if crop is None else crop

    def look(path, query, size=512, ask=None, **_k):
        is_crop = pc.DETAIL_DIR in Path(path).parts
        name = ("crop:" if is_crop else "") + _source(Path(path))
        calls.append(name)
        if is_crop and _source(Path(path)) in fail:
            return {"checked": False, "shows": False, "burned_in_text": False, "reason": "unavailable"}
        if is_crop and ask and "close-up" in ask:
            ok = crop.get(_source(Path(path)), True)
        else:
            ok = is_crop if query.strip() in UNSHOWN else True   # no whole photo shows it (rc96 asks all of them)
        return {"checked": True, "shows": ok, "burned_in_text": False, "reason": "shows it" if ok else "not that",
                "something_to_see": ok, "intruder": "none", "line": "fits" if ok else "against", "cut_off": False}
    monkeypatch.setattr(beat_images, "picture_look", look)


def _beats():
    lines = ["Why did Roman emperors travel to a cracked colossus in Egypt?", OTHERS[3], BEAT7,
             "Today, morning light greets the monument in complete silence."]
    return [{"start": 4.0 * i, "end": 4.0 * (i + 1), "text": t} for i, t in enumerate(lines)]


def _plan(tmp_path, extra=()):
    """Pool order puts the scan (12) first, then the ground (06), then 07, as the run's crop order did."""
    pool = _topic(tmp_path / "topic", ["12_commons.jpg", "06_commons.jpg", "07_commons.jpg", "01_commons.jpg",
                                       "10_commons.jpg", "04_commons.jpg", *extra])
    by = {p.name: p for p in pool}
    plan = [by["01_commons.jpg"], by["10_commons.jpg"], by["07_commons.jpg"], by["04_commons.jpg"]]
    return pool, plan


def _crops(run: Path) -> list[str]:
    return sorted(_source(p) for p in (run / pc.DETAIL_DIR).rglob("*.png"))


# ------------------------------------------------------------------ B. the crop tier's own look ranks the crops
def test_the_crop_look_passes_a_part_of_the_topic_over_a_chart_and_bare_ground(tmp_path, monkeypatch):
    """Before: the colour-chart crop of 12 was planned unseen (round 1). After: it and the empty ground are refused by
    the crop's own question and removed; the crop of 07 (a part of the statue) is planned. Three looks, all counted."""
    calls: list = []
    _looks(monkeypatch, calls)
    pool, plan = _plan(tmp_path)
    run = tmp_path / "run"
    out, report = scene_planner.fit_to_lines(_beats(), list(plan), pool, "Colossi of Memnon", work_dir=run)
    assert pc.is_detail_crop(out[2]) and _source(out[2]) == "07_commons.jpg"
    assert report["tiers"] == [{"beat": 3, "tier": pc.DETAIL_CROP, "to": out[2].name, "cascade": True}]
    assert [c for c in calls if c.startswith("crop:")] == ["crop:12_commons.jpg", "crop:06_commons.jpg",
                                                           "crop:07_commons.jpg"]
    assert _crops(run) == ["07_commons.jpg"] and pc._crop_looks(run) == 3 == report["crop_looks"]
    assert report["stopped"] == ""
    assert [r["answer"] for r in report["crop_check"]] == ["no", "no", "yes"]       # the run's own record of the looks
    assert {k: report["crop_summary"][k] for k in ("new_looks", "yes", "no", "no answer", "cap_used")} == {
        "new_looks": 3, "yes": 1, "no": 2, "no answer": 0, "cap_used": 3}
    assert report["crop_summary"]["beats"] == [{"beat": 3, "crop": out[2].name, "looked": 3, "passed": True}]


def test_a_crop_with_words_in_the_photo_itself_does_not_pass(tmp_path, monkeypatch):
    """A satellite picture with its caption burned in passed the look (last review of rc92-beatfill)."""
    from src import beat_images
    crop = tmp_path / "crop.png"
    Image.new("RGB", (60, 80)).save(crop)
    monkeypatch.setattr(beat_images, "picture_look", lambda *a, **k: {
        "checked": True, "shows": True, "burned_in_text": True, "reason": "a caption", "intruder": "none",
        "line": "fits",
        "cut_off": False, "something_to_see": True})
    cache: dict = {}
    assert pc.crop_look(crop, "The crater", cache, tmp_path)["fits"] is False
    assert [v["fits"] for v in cache.values()] == [False]


def test_with_no_look_today_s_crop_stands_and_a_refused_one_never_does(tmp_path, monkeypatch):
    """A run that finishes today never stops for want of a look: when the model cannot look, the checks stopped or the
    run's cap is spent, the first crop by detail (today's) is planned, as before. rc93: a crop that WAS looked at and
    refused is never planned; with every crop refused this tier fills nothing (a dev run showed the refused one)."""
    calls: list = []
    _looks(monkeypatch, calls, crop={})
    pool, plan = _plan(tmp_path)
    base = dict(out=list(plan), pool=pool, durations=[4.0] * 4, crop_regions={}, only=(pc.DETAIL_CROP,))

    def fill(run, stopped="", look=None):
        return scene_planner._cascade_fill(2, BEAT7, base["out"], pool, base["durations"], {}, run, stopped,
                                           only=(pc.DETAIL_CROP,), look=look)
    def refused(c):
        return {"fits": False, "reason": "bare ground", "cached": False}
    assert fill(tmp_path / "refused", "", refused) is None and _crops(tmp_path / "refused") == []
    for i, (stopped, look) in enumerate([("", None), ("stopped", lambda c: None), ("", lambda c: None),
                                         ("", lambda c: {"failed": True})]):
        got = fill(tmp_path / f"run{i}", stopped, look)
        assert got is not None and got[0] == pc.DETAIL_CROP and _source(got[1]) == "12_commons.jpg"
        assert _crops(tmp_path / f"run{i}") == ["12_commons.jpg"]          # the others tried are removed


def test_a_failed_crop_look_skips_the_crop_never_the_check(tmp_path, monkeypatch):
    calls: list = []
    _looks(monkeypatch, calls, fail={"12_commons.jpg"})
    pool, plan = _plan(tmp_path)
    beats = _beats() + [{"start": 16.0, "end": 20.0, "text": BEAT7.replace("verses", "names")}]
    out, report = scene_planner.fit_to_lines(beats, list(plan) + [plan[2]], pool, "Colossi of Memnon",
                                             work_dir=tmp_path / "run")
    assert report["stopped"] == "" and pc.is_detail_crop(out[2])
    assert len(report["tiers"]) == 2                                      # the later beat was judged and filled too
    assert report["crop_check"][0]["answer"] == "no answer" and report["crop_summary"]["no answer"] >= 1


def test_the_cap_counts_new_looks_only_and_a_cached_yes_survives_it(tmp_path, monkeypatch):
    calls: list = []
    _looks(monkeypatch, calls)
    pool, plan = _plan(tmp_path)
    run = tmp_path / "run"
    first, _ = scene_planner.fit_to_lines(_beats(), list(plan), pool, "Colossi of Memnon", work_dir=run)
    (run / pc.DETAIL_DIR / pc.CROP_LOOKS_FILE).write_text('{"looks": 6}', encoding="utf-8")   # the cap is spent
    calls.clear()
    again, report = scene_planner.fit_to_lines(_beats(), list(plan), pool, "Colossi of Memnon", work_dir=run)
    assert _source(again[2]) == "07_commons.jpg" and not [c for c in calls if c.startswith("crop:")]
    assert pc._crop_looks(run) == 6 and not report.get("crop_looks")
    seen: list = []
    def never(c):
        seen.append(c)
        return {"fits": False, "reason": "a margin", "cached": False}
    scene_planner._cascade_fill(2, BEAT7, list(plan), pool, [4.0] * 4, {}, tmp_path / "r2", "",
                                only=(pc.DETAIL_CROP,), look=never)
    assert len(seen) == scene_planner.DETAIL_LOOKS                         # the beat's own cap


def test_the_named_beat_takes_a_crop_located_on_the_made_mark_within_the_cap(tmp_path, monkeypatch):
    """With A, beat 7 first tries a crop located on "verses carved onto the statue" and confirmed, its calls counted in
    the run's cap of crop looks; none found, the cascade goes on as for its own class (the crop the look ranks)."""
    calls: list = []
    _looks(monkeypatch, calls)
    pool, plan = _plan(tmp_path)
    run = tmp_path / "run"
    _record(run, sentences=[_beats()[0]["text"], OTHERS[3], LINE, _beats()[3]["text"]])
    asked: list = []
    monkeypatch.setattr(pc, "locate_feature", lambda photo, subject, line="": asked.append(subject) or None)
    out, report = scene_planner.fit_to_lines(_beats(), list(plan), pool, "Colossi of Memnon", work_dir=run)
    assert asked and set(asked) == {"verses carved onto the statue recorded"}
    assert len(asked) == scene_planner.LOCATE_TRIES and pc._crop_looks(run) == len(asked) + 3
    assert pc.is_detail_crop(out[2]) and _source(out[2]) == "07_commons.jpg"


# ------------------------------------------------------------------ C/D/E. the repair rounds
def _round(beats, pictures, flagged, report):
    return pc.repair_round(beats, pictures, flagged, report)


def test_a_passed_crop_is_kept_reserved_and_declared_and_a_reworded_line_is_not(tmp_path, monkeypatch):
    calls: list = []
    _looks(monkeypatch, calls)
    pool, plan = _plan(tmp_path)
    beats = _beats()
    run = tmp_path / "run"
    out, report = scene_planner.fit_to_lines(beats, list(plan), pool, "Colossi of Memnon", work_dir=run)
    kept = pc.kept_fallbacks([_round(beats, out, set(), report)])
    assert kept == {BEAT7: {"picture": out[2], "tier": pc.DETAIL_CROP}}
    calls.clear()
    again, report2 = scene_planner.fit_to_lines(beats, list(plan), pool, "Colossi of Memnon", work_dir=run, kept=kept)
    assert again[2] == out[2] and not [c for c in calls if "07_commons" in c]
    assert report2["kept_fallback"] == [{"beat": 3, "picture": out[2].name, "tier": pc.DETAIL_CROP}]
    assert pc.coverage(beats, again, report2)[2]["tier"] == pc.DETAIL_CROP
    assert pc.kept_fallbacks([_round(beats, out, {3}, report)]) == {}            # flagged: not kept
    reworded = [dict(b, text="Visitors carved verses onto the statue.") if i == 2 else b for i, b in enumerate(beats)]
    fresh, _ = scene_planner.fit_to_lines(reworded, list(plan), pool, "Colossi of Memnon", work_dir=run, kept=kept)
    assert fresh[2] != out[2]


def test_a_kept_crop_is_dropped_when_its_photo_is_withdrawn_or_shown_beside_it(tmp_path, monkeypatch, world):
    calls: list = []
    _looks(monkeypatch, calls)
    pool, plan = _plan(tmp_path)
    beats = _beats()
    run = tmp_path / "run"
    out, report = scene_planner.fit_to_lines(beats, list(plan), pool, "Colossi of Memnon", work_dir=run)
    kept = pc.kept_fallbacks([_round(beats, out, set(), report)])
    withdrawn = [p for p in pool if p.name != "07_commons.jpg"]
    plan2 = [p if p.name != "07_commons.jpg" else withdrawn[1] for p in plan]
    got, _ = scene_planner.fit_to_lines(beats, plan2, withdrawn, "Colossi of Memnon", work_dir=run, kept=kept)
    assert got[2] != out[2]                                               # its photograph is no longer offered
    by = {p.name: p for p in pool}
    beside = [plan[0], plan[1], plan[2], by["07_commons.jpg"]]            # the re-plan shows its photo on beat 4
    got, rep = scene_planner.fit_to_lines(beats, beside, pool, "Colossi of Memnon", work_dir=run, kept=kept)
    assert got[2] != out[2] and not rep.get("kept_fallback")             # never two beats of one photograph


def test_a_kept_same_kind_photo_keeps_its_declaration(tmp_path, monkeypatch):
    pool, plan = _plan(tmp_path)
    beats = _beats()
    rows = [{"beat": 3, "line": pc.line_key(BEAT7), "picture": str(pool[0]), "tier": pc.SAME_KIND, "flagged": False}]
    calls: list = []
    _looks(monkeypatch, calls)
    out, report = scene_planner.fit_to_lines(beats, list(plan), pool, "Colossi of Memnon", work_dir=tmp_path / "run",
                                             kept=pc.kept_fallbacks([rows]))
    assert out[2] == pool[0] and report["related"] == [{"beat": 3, "from": plan[2].name, "to": pool[0].name}]
    assert pc.coverage(beats, out, report)[2]["tier"] == pc.SAME_KIND
    for tier in (pc.STAND_IN, pc.RECONSTRUCTION, pc.GRAPHIC):            # their declarations are their own rules'
        assert pc.kept_fallbacks([[{**rows[0], "tier": tier}]]) == {}


def test_tiers_are_read_per_beat_never_by_a_crop_s_shared_name(tmp_path, monkeypatch):
    """A crop is saved under its photograph's stem: the photo judged right on another beat is never read as a crop."""
    calls: list = []
    _looks(monkeypatch, calls)
    pool, plan = _plan(tmp_path)
    beats = _beats()
    out, report = scene_planner.fit_to_lines(beats, list(plan), pool, "Colossi of Memnon", work_dir=tmp_path / "run")
    crop = out[2]
    twin = tmp_path / "prepared" / crop.name                                  # a photo with the crop's own name
    twin.parent.mkdir()
    Image.new("RGB", (64, 64)).save(twin)
    pictures = [out[0], out[1], out[2], twin]
    rows = _round(beats, pictures, set(), {**report, "fits": [4]})
    assert [r["tier"] for r in rows][2:] == [pc.DETAIL_CROP, pc.EXACT]


def test_a_line_flagged_twice_moves_down_only_when_a_lower_rung_exists(tmp_path, monkeypatch, world):
    calls: list = []
    _looks(monkeypatch, calls)
    pool, plan = _plan(tmp_path)
    beats = _beats()
    run = tmp_path / "run"
    out, report = scene_planner.fit_to_lines(beats, list(plan), pool, "Colossi of Memnon", work_dir=run)
    one = _round(beats, out, {3}, report)
    assert pc.demotions([one]) == {}
    demoted = pc.demotions([one, one])
    assert demoted == {BEAT7: {pc.DETAIL_CROP}}
    stays, _ = scene_planner.fit_to_lines(beats, list(plan), pool, "Colossi of Memnon", work_dir=run, demoted=demoted)
    assert pc.is_detail_crop(stays[2])                                    # nothing below: the crop stays
    graphic = tmp_path / "graphic_scale.mp4"
    graphic.write_bytes(b"clip")
    Image.new("RGB", (48, 48)).save(graphic.with_suffix(".jpg"))
    monkeypatch.setattr(scene_planner.graphic_match, "judgeable", lambda g: True)
    monkeypatch.setattr(scene_planner.graphic_match, "score", lambda g, line: 0.0)
    moved, report3 = scene_planner.fit_to_lines(beats, list(plan), [*pool, graphic], "Colossi of Memnon",
                                                work_dir=run, demoted=demoted)
    assert moved[2] == graphic and all(r["tier"] != pc.DETAIL_CROP for r in report3["tiers"])
    exact = [{**r, "tier": pc.EXACT} for r in one]
    assert pc.demotions([exact, exact]) == {}                               # the exact rung is the withdrawals' job


def test_an_unchanged_beat_flagged_after_it_passed_is_recorded_and_the_finding_stands():
    pics = [Path("01.jpg"), Path("02_commons.png"), Path("01_commons.jpg")]
    beats = [{"text": t} for t in ("a", "the ruptured lower half", "Strabo heard the statue")]
    r1 = pc.repair_round(beats, pics, {7}, {"fits": [1, 2, 3]})
    r2 = pc.repair_round(beats, pics, {2, 3}, {"fits": [1, 2, 3]})
    assert pc.flagged_unchanged([r1, r2]) == [{"beat": 2, "picture": "02_commons.png", "line": beats[1]["text"]},
                                              {"beat": 3, "picture": "01_commons.jpg", "line": beats[2]["text"]}]
    assert pc.kept_fallbacks([r2]) == {} and pc.flagged_unchanged([r1]) == []


def test_main_keeps_the_rounds_and_reports_a_flip_without_weakening_the_gate():
    import inspect

    import main
    source = inspect.getsource(main.PipelineCoordinator)
    assert "picture_coverage.repair_round(beats, planned, disqualified_beats, fit_report)" in source
    assert "kept=picture_coverage.kept_fallbacks(" in source and "demoted=picture_coverage.demotions(" in source
    assert '["flagged_unchanged"]' in source and "fit_mismatches" not in source
    assert 'picture_coverage.write(run_dir, beats, scenes, fit_report, subject=topic.get("title", ""))' in source
    assert '"crop_summary", "crop_check")}' in source                     # the run's record keeps the crop looks


# ------------------------------------------------------------------ the replay: Colossi beat 7, three rounds
def test_replay_of_the_colossi_beat_7_rounds_converges(tmp_path, monkeypatch):
    """Recorded: r1 chart crop (flagged), r2 crop of 07 (passed; beats 4 and 5 flagged), r3 crop of 06 (flagged,
    blocked). Replayed: the chart and the ground are refused by the crop's own look, the crop of 07 is planned in
    round 1 and kept, unchanged, in rounds 2 and 3; the video check (faked from the recorded findings) never flags
    beat 7, and no crop is drawn again."""
    calls: list = []
    _looks(monkeypatch, calls)
    pool, plan = _plan(tmp_path)
    beats = _beats()
    run = tmp_path / "run"

    def video_check(pictures, recorded_extra):
        flagged = set(recorded_extra)
        if pc.is_detail_crop(pictures[2]) and _source(pictures[2]) in ("12_commons.jpg", "06_commons.jpg"):
            flagged.add(3)
        return flagged
    rounds: list = []
    shown = []
    for extra in (set(), {2}, set()):      # round 2's recorded findings on other beats (4 and 5, here beat 2)
        out, report = scene_planner.fit_to_lines(beats, list(plan), pool, "Colossi of Memnon", work_dir=run,
                                                 kept=pc.kept_fallbacks(rounds), demoted=pc.demotions(rounds))
        shown.append(out[2])
        rounds.append(_round(beats, out, video_check(out, extra), report))
    assert shown[0] == shown[1] == shown[2] and _source(shown[0]) == "07_commons.jpg"
    assert [r[2]["flagged"] for r in rounds] == [False, False, False]
    assert calls.count("crop:06_commons.jpg") == 1 and calls.count("crop:12_commons.jpg") == 1   # round 1 only
    assert _crops(run) == ["07_commons.jpg"]


# ------------------------------------------------------------------ second review (179e6fc7)
def _graphic(tmp_path, monkeypatch, carries=None):
    g = tmp_path / "graphic_scale.mp4"
    g.write_bytes(b"clip")
    Image.new("RGB", (48, 48)).save(g.with_suffix(".jpg"))
    monkeypatch.setattr(scene_planner.graphic_match, "judgeable", lambda g: True)
    monkeypatch.setattr(scene_planner.graphic_match, "score", lambda g, line: 0.0)
    if carries is not None:
        monkeypatch.setattr(scene_planner.graphic_match, "carries", carries, raising=False)
    return g


def test_a_line_flagged_twice_on_the_graphic_is_not_moved_to_that_same_graphic(tmp_path, monkeypatch):
    """The failed rung is not a rung below it: with no crop, film or map possible, the graphic stays (today's)."""
    calls: list = []
    _looks(monkeypatch, calls)
    monkeypatch.setattr(config, "DETAIL_CROP_MIN_WIDTH", 99999)
    pool, plan = _plan(tmp_path)
    g = _graphic(tmp_path, monkeypatch)
    beats = _beats()
    out, _ = scene_planner.fit_to_lines(beats, list(plan), [*pool, g], "Colossi of Memnon", work_dir=tmp_path / "run")
    assert out[2] == g
    again, _ = scene_planner.fit_to_lines(beats, list(plan), [*pool, g], "Colossi of Memnon",
                                          work_dir=tmp_path / "run", demoted={BEAT7: {pc.GRAPHIC}})
    assert again[2] == g


def test_a_graphic_its_beat_does_not_carry_is_no_rung_below(tmp_path, monkeypatch):
    """With rc92-graphics' carries (merged), a graphic the beat cannot carry never counts as the next rung: the crop
    stays. The beat itself reaches the check and the cascade (beat=)."""
    calls: list = []
    _looks(monkeypatch, calls)
    pool, plan = _plan(tmp_path)
    seen: list = []
    g = _graphic(tmp_path, monkeypatch, carries=lambda g, b: seen.append(b.get("text")) or False)
    beats = _beats()
    out, _ = scene_planner.fit_to_lines(beats, list(plan), [*pool, g], "Colossi of Memnon", work_dir=tmp_path / "run",
                                        demoted={BEAT7: {pc.DETAIL_CROP}})
    assert pc.is_detail_crop(out[2]) and BEAT7 in seen
    import inspect
    assert "beat" in inspect.signature(scene_planner._cascade_fill).parameters
    assert "beat" in inspect.signature(scene_planner._lower_rung).parameters


def test_an_ordinary_named_subject_locates_its_crop_outside_the_cap(tmp_path, monkeypatch):
    calls: list = []
    _looks(monkeypatch, calls)
    pool, plan = _plan(tmp_path)
    run = tmp_path / "run"
    beats = _beats()
    beats[2] = dict(beats[2], text="The Osiris Gate stands at the northern end.")
    run.mkdir()
    (run / pl.RECORD_FILE).write_text(json.dumps({"verdicts": [
        {"sentence": b["text"], "kind": "unshown", "visual": "named_subject" if i == 2 else "shown"}
        for i, b in enumerate(beats)], "photos": []}), encoding="utf-8")
    (run / pc.DETAIL_DIR).mkdir()
    (run / pc.DETAIL_DIR / pc.CROP_LOOKS_FILE).write_text('{"looks": 6}', encoding="utf-8")   # the cap is spent
    asked: list = []
    monkeypatch.setattr(pc, "locate_feature", lambda photo, subject, line="": asked.append(subject) or None)
    monkeypatch.setattr(beat_images, "picture_look", lambda path, query, size=512, ask=None, **_k: {
        "checked": True, "shows": "Osiris" not in query, "burned_in_text": False, "reason": "r",
        "intruder": "none", "line": "against" if "Osiris" in query else "fits"})
    scene_planner.fit_to_lines(beats, list(plan), pool, "Karnak", work_dir=run)
    assert len(asked) == scene_planner.LOCATE_TRIES and pc._crop_looks(run) == 6   # as in base, never counted


def test_a_marked_line_keeps_the_model_s_class_in_the_coverage_record(tmp_path):
    run = tmp_path / "run"
    _record(run, sentences=[LINE])
    assert pc.beat_verdicts(run, [{"text": BEAT7}], "Colossi of Memnon")[0]["visual_subject"]
    assert pc.planned_visuals(run, [{"text": BEAT7}], "Colossi of Memnon") == [pc.ABSTRACT]


def test_a_kept_picture_s_tier_is_written_when_it_is_placed(tmp_path, monkeypatch):
    calls: list = []
    _looks(monkeypatch, calls)
    pool, plan = _plan(tmp_path)
    beats = _beats()
    run = tmp_path / "run"
    out, report = scene_planner.fit_to_lines(beats, list(plan), pool, "Colossi of Memnon", work_dir=run)
    kept = pc.kept_fallbacks([_round(beats, out, set(), report)])
    beat_images.FIT_CACHE_FILE.unlink(missing_ok=True)
    monkeypatch.setattr(beat_images, "picture_look", lambda *a, **k: {"checked": False, "shows": False,
                                                                       "burned_in_text": False, "reason": "down"})
    again, rep = scene_planner.fit_to_lines(beats, list(plan), pool, "Colossi of Memnon", work_dir=run, kept=kept)
    assert rep["stopped"] and again[2] == out[2]                           # the checks stopped on beat 2
    assert {"beat": 3, "tier": pc.DETAIL_CROP, "to": out[2].name, "cascade": True} in rep["tiers"]
    assert pc.coverage(beats, again, rep)[2]["tier"] == pc.DETAIL_CROP
