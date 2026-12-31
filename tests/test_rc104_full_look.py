"""A still's approval belongs to the exact image and everything spoken over it."""

import pytest
from PIL import Image

from src import beat_images as bi
from src import config, lineage, prevoice_lines, scene_planner
from src import picture_coverage as pc
from tests.test_rc104_picture_match import EVENT, MASK, MEETING, MINE, OCTOBER, _answers, _photo, _record, _write

SUBJECT = "The giant stones"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(bi, "FIT_CACHE_FILE", tmp_path / "decisions.json")
    monkeypatch.setattr(config, "PICTURE_VISION_CHECK", True)
    monkeypatch.setattr(config, "PRE_RENDER_PICTURE_FIT", True, raising=False)
    monkeypatch.setattr(config, "GENERATIVE_GAP_FILLING", False, raising=False)
    monkeypatch.setattr(config, "PICTURE_CASCADE", False, raising=False)
    monkeypatch.setattr(scene_planner, "_show_reference", lambda *a, **k: None)
    monkeypatch.setattr(scene_planner, "_stand_in", lambda *a, **k: None)
    monkeypatch.setattr(bi, "picture_look", lambda *a, **k: pytest.fail("unexpected photo request"))
    scene_planner._folder_credits.cache_clear()
    yield
    scene_planner._folder_credits.cache_clear()


def script(folder, *lines, visual=pc.NAMED_SUBJECT, cuts=()):
    text = " ".join(lines)
    kind = "abstract" if visual == pc.ABSTRACT else "shown"
    _write(folder, "verified_script.json", {"narration_script": text})
    _write(folder, prevoice_lines.RECORD_FILE, {"verdicts": [
        {"sentence": s, "visual": visual, "kind": kind} for s in lines]})
    words = text.split()
    _write(folder, "words.json", [{"word": w, "start": n / 4, "dur": 0.25} for n, w in enumerate(words)])
    ends = cuts or [len(" ".join(lines[:n]).split()) for n in range(1, len(lines))]
    return [{"text": " ".join(words[a:b]), "start": a / 4, "end": b / 4, "word_span": [a, b]}
            for a, b in zip([0, *ends], [*ends, len(words)], strict=True)]


def plan(folder, beats, scenes, extras=(), **options):
    return scene_planner.fit_to_lines(beats, scenes, [*scenes, *extras], SUBJECT,
                                      work_dir=folder, topic={"title": SUBJECT}, **options)


@pytest.mark.parametrize("storyboard", [False, True])
def test_check_the_hook_and_a_cut_on_a_whole_sentence_each_time(tmp_path, monkeypatch, storyboard):
    beats = script(tmp_path, MINE, EVENT, cuts=[4, len(MINE.split()) + 3])
    pics = [_photo(tmp_path / str(n), color) for n, color in enumerate(("red", "green", "blue"))]
    _record(pics[0], "Second Baalbeck large stone, 2009")
    calls = _answers(monkeypatch)
    shown, report = plan(tmp_path, beats, pics, storyboard=storyboard)
    assert shown == pics
    assert [a[1] for a in calls] == [MINE, MINE + " " + EVENT, EVENT]
    assert "Second Baalbeck large stone" in calls[0][2]["ask"]
    assert report["fits"] == [1, 2, 3]
    cached, again = plan(tmp_path, beats, pics, max_calls=0, storyboard=storyboard)
    assert cached == pics and again["fits"] == [1, 2, 3] and not again["stopped"]
    assert len(calls) == 3
    rows = pc.write(tmp_path, beats, shown, report, SUBJECT)["beats"]
    assert [r["sentence"] for r in rows] == [a[1] for a in calls]
    assert all(r["tier"] == pc.EXACT and r["match"] == "fits" for r in rows)


def test_replace_a_wrong_opening_only_with_a_checked_unused_strong_photo(tmp_path, monkeypatch):
    beats = script(tmp_path, MINE)
    old, weak, good = [_photo(tmp_path / name, color) for name, color in zip(
        ("second", "context", "first"), ("green", "red", "blue"), strict=True)]
    _record(old, "Second Baalbeck large stone, 2009")
    monkeypatch.setattr(scene_planner, "strong_shot", lambda p: p != weak)
    calls = []

    def look(path, query, **kwargs):
        calls.append((path, query))
        return {"checked": True, "shows": True, "line": "against" if path == old else "fits",
                "reason": "a different stone" if path == old else "the named stone", "burned_in_text": False}

    monkeypatch.setattr(bi, "picture_look", look)
    shown, report = plan(tmp_path, beats, [old], [weak, good])
    assert calls == [(old, MINE), (good, MINE)] and shown == [good]
    assert report["swapped"][0]["opening"] and report["fits"] == [1]
    # A storyboard is checked but cannot be rearranged.
    shown, report = plan(tmp_path, beats, [old], [weak, good], storyboard=True)
    assert shown == [old] and report["fits"] == []
    assert pc.write(tmp_path, beats, shown, report, SUBJECT)["beats"][0]["match"] == "against"


@pytest.mark.parametrize("visual", [pc.NAMED_SUBJECT, pc.KIND_OF_THING])
@pytest.mark.parametrize("answer", ["neutral", "against"])
def test_topic_only_never_approves_a_named_subject_or_its_kind(tmp_path, monkeypatch, visual, answer):
    beats = script(tmp_path, MASK, visual=visual)
    old, new = _photo(tmp_path / "head"), _photo(tmp_path / "another", "yellow")
    _answers(monkeypatch, line=answer)
    shown, report = plan(tmp_path, beats, [old], [new])
    assert report["fits"] == [] and shown == [old] and not report["swapped"]
    record = pc.write(tmp_path, beats, shown, report, SUBJECT)
    assert record["beats"][0]["tier"] != pc.EXACT
    assert record["beats"][0]["match"] == answer
    assert pc.sentence_problems(record) == [1]


def test_the_topic_can_still_illustrate_an_abstract_line_honestly(tmp_path, monkeypatch):
    beats = script(tmp_path, "Why does it matter?", visual=pc.ABSTRACT)
    _answers(monkeypatch, line="neutral")
    shown, report = plan(tmp_path, beats, [_photo(tmp_path / "still")])
    record = pc.write(tmp_path, beats, shown, report, SUBJECT)
    assert not pc.sentence_problems(record)
    assert record["beats"][0]["match"] == "neutral"
    assert record["beats"][0]["tier"] != pc.EXACT and not report["fits"]


def test_no_look_for_an_unplaced_fragment_no_unearned_fit(tmp_path, monkeypatch):
    beats = script(tmp_path, MINE, OCTOBER)
    beats[1]["word_span"] = [0, 1]
    pics = [_photo(tmp_path / str(j), c) for j, c in enumerate(("red", "blue"))]
    calls = _answers(monkeypatch)
    shown, report = plan(tmp_path, beats, pics)
    assert [r[1] for r in calls] == [MINE]
    assert report["fits"] == [1]
    assert pc.sentence_problems(pc.write(tmp_path, beats, shown, report, SUBJECT)) == [2]


@pytest.mark.parametrize("change", ["bytes", "record", "replace", "sentence", "subject", "fragment"])
def test_never_transfer_a_fit_to_a_changed_plan_or_reused_name(tmp_path, monkeypatch, change):
    beats = script(tmp_path, OCTOBER)
    pic = _photo(tmp_path / "shot")
    _record(pic, "14 October 1962")
    _answers(monkeypatch)
    shown, report = plan(tmp_path, beats, [pic])
    assert report["fits"] == [1]
    subject = SUBJECT
    if change == "bytes":
        Image.new("RGB", (80, 80), "black").save(pic)
    elif change == "replace":
        shown = [_photo(tmp_path / "swap", "blue")]
    elif change == "record":
        _record(pic, "1 November 1962")
    elif change == "sentence":
        beats = script(tmp_path, MEETING)
    elif change == "subject":
        subject = "A different episode"
    else:
        beats[0]["text"] = "different timing"
    record = pc.write(tmp_path, beats, shown, report, subject)
    assert record["beats"][0]["tier"] != pc.EXACT
    assert pc.sentence_problems(record) == [1]


def test_an_old_fit_number_and_a_new_filename_never_earn_exact_on_their_own(tmp_path):
    beats = script(tmp_path, EVENT)
    pic = _photo(tmp_path / "still")
    fit = {"fits": [1], "tiers": [{"beat": 1, "to": pic.name, "tier": pc.EXACT}]}
    record = pc.write(tmp_path, beats, [pic], fit, SUBJECT)
    assert record["beats"][0]["tier"] == pc.UNJUDGED and pc.sentence_problems(record) == [1]


def test_a_detail_needs_its_own_check_even_under_the_same_words(tmp_path, monkeypatch):
    beats = script(tmp_path, EVENT, cuts=[5])
    parent = _photo(tmp_path / "block")
    crop = _photo(tmp_path / "detail", "red")
    lineage.record_derived(crop, [parent], pc.DETAIL_OPERATION)
    _record(parent, "A different stone")
    calls = _answers(monkeypatch)
    shown, report = plan(tmp_path, beats, [parent, crop], storyboard=True)
    assert [a[0] for a in calls] == [parent, crop]
    assert "Judge this crop alone" in calls[1][2]["ask"] and EVENT in calls[1][2]["ask"]
    assert "A different stone" in calls[1][2]["ask"]
    rows = pc.write(tmp_path, beats, shown, report, SUBJECT)["beats"]
    assert rows[0]["tier"] == pc.EXACT and rows[1]["tier"] == pc.DETAIL_CROP
    assert [r["match"] for r in rows] == ["fits", "fits"]
    assert rows[0]["match_key"] != rows[1]["match_key"]


def test_call_limit_and_cancellation_include_the_opening(tmp_path, monkeypatch):
    beats = script(tmp_path, MINE, EVENT)
    pics = [_photo(tmp_path / str(j), color) for j, color in enumerate(("red", "blue"))]
    cancelled = []
    calls = _answers(monkeypatch)
    shown, report = plan(tmp_path, beats, pics, max_calls=1, cancel=lambda: cancelled.append(True))
    assert len(cancelled) == len(calls) == report["judged"] == 1 and calls[0][1] == MINE
    assert "budget" in report["stopped"]
    assert pc.sentence_problems(pc.write(tmp_path, beats, shown, report, SUBJECT)) == [2]


def test_new_cuts_must_update_the_proof_and_cannot_retry_the_budget(tmp_path, monkeypatch):
    from src.picture_checks import final_check

    beats = script(tmp_path, MINE, EVENT)
    pics = [_photo(tmp_path / str(j), color) for j, color in enumerate(("red", "blue"))]
    calls = _answers(monkeypatch)
    shown, report = plan(tmp_path, beats, pics)
    assert len(calls) == 2
    full = script(tmp_path, MINE, EVENT, cuts=[len(MINE.split()) + 2])
    final_check(tmp_path, full, shown, report, SUBJECT)
    assert len(calls) == 3 and calls[-1][1] == MINE + " " + EVENT
    assert not pc.sentence_problems(pc.assessed(tmp_path, full, shown, report, SUBJECT))
    monkeypatch.setattr(config, "PICTURE_FIT_MAX_CALLS", 3, raising=False)
    final_check(tmp_path, full, list(reversed(shown)), report, SUBJECT)
    assert len(calls) == 3 and report["fits"] == []


def test_hold_repair_uses_the_whole_sentence_and_no_guess_for_a_repeated_fragment(tmp_path, monkeypatch):
    import main

    folder = tmp_path / "trial"
    folder.mkdir()
    script(folder, OCTOBER, MEETING)
    calls = _answers(monkeypatch)
    monkeypatch.setattr(main.config, "OUTPUT_DIR", tmp_path)
    obj = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    obj._held_looks = 1
    monkeypatch.setattr(obj, "_check_cancel", lambda rid: None)
    pic = _photo(tmp_path / "view")
    check, save = obj._line_check("trial", {"title": SUBJECT}, {})
    assert check(pic, "photographs") is None and not calls
    assert check(pic, "brought the photographs") is True and calls[0][1] == MEETING
    assert check(pic, "to President Kennedy.") is True and len(calls) == 1
    assert check(pic, "928 photographs") is None and len(calls) == 1
    save()


@pytest.mark.parametrize("visual", [pc.NAMED_SUBJECT, pc.KIND_OF_THING])
def test_a_named_detail_fails_before_a_render_and_at_release(tmp_path, monkeypatch, visual):
    from src import picture_checks

    beats = script(tmp_path, MASK, visual=visual)
    _answers(monkeypatch, line="neutral")
    shown, report = plan(tmp_path, beats, [_photo(tmp_path / "heads")])
    checked = picture_checks.check_plan(tmp_path, beats, shown, report, SUBJECT,
                                        {"ok": False, "problems": ["another issue"]})
    assert not checked["ok"] and checked["problems"][0] == "another issue"
    assert "shows only the topic" in checked["problems"][1] and checked["picture_lines"][0]["beat"] == 1
    saved = pc.write(tmp_path, beats, shown, report, SUBJECT)
    receipt = {"picture_sentences": picture_checks.proof(saved)}
    refusal = picture_checks.release(tmp_path, {"beat_coverage": receipt}, receipt)
    assert refusal["status"] == "fail" and "beat 1" in refusal["detail"]


def test_a_checked_master_cannot_lose_or_borrow_another_cuts_proof(tmp_path, monkeypatch):
    from src import picture_checks

    beats = script(tmp_path, MEETING)
    _answers(monkeypatch)
    shown, report = plan(tmp_path, beats, [_photo(tmp_path / "meeting")])
    assert picture_checks.check_plan(tmp_path, beats, shown, report, SUBJECT, {"ok": True})["ok"]
    saved = pc.write(tmp_path, beats, shown, report, SUBJECT)
    bound = {"picture_sentences": picture_checks.proof(saved)}
    payload = {"beat_coverage": dict(bound)}
    assert picture_checks.release(tmp_path, payload, bound)["status"] == "pass"
    assert picture_checks.release(tmp_path, payload, None)["status"] == "fail"
    assert picture_checks.release(tmp_path, {}, bound)["status"] == "fail"
    saved["beats"][0]["picture"] = "changed.jpg"
    _write(tmp_path, pc.COVERAGE_FILE, saved)
    assert picture_checks.release(tmp_path, payload, bound)["status"] == "fail"
    (tmp_path / pc.COVERAGE_FILE).unlink()
    assert picture_checks.release(tmp_path, payload, bound)["status"] == "fail"
    # A real pre-change booking has neither receipt.
    assert picture_checks.release(tmp_path, {"beat_coverage": {"summary": {}}}, {"scene_frames": []}) is None


def test_a_down_or_disabled_look_cannot_pass_a_new_reel(tmp_path, monkeypatch):
    from src import picture_checks

    beats = script(tmp_path, MINE)
    pic = _photo(tmp_path / "hero")
    for stopped in ("off", "the picture check could not run", "error: no service"):
        report = {"fits": [1], "stopped": stopped}
        guard = picture_checks.check_plan(tmp_path, beats, [pic], report, SUBJECT, {"ok": True})
        assert not guard["ok"] and guard["picture_lines"][0]["match"] == pc.UNJUDGED
    assert not picture_checks.check_plan(tmp_path, beats, [], {}, SUBJECT, {"ok": True})["ok"]


@pytest.mark.parametrize("detail", [False, True])
def test_the_question_needs_the_name_from_the_following_sentence_but_not_its_own_picture(tmp_path, monkeypatch, detail):
    from src import picture_checks, prompt_fence

    hook = "Why did Romans leave this giant stone in a quarry in Lebanon?"
    first = "Hajjar al-Hibla was meant for the Temple of Jupiter."
    second = "The second monolith lies in a nearby quarry."
    beats = script(tmp_path, hook, first)
    photo = _photo(tmp_path / "photo")
    _record(photo, "Second Baalbeck large stone, photographed 2009")
    pic = photo
    if detail:
        pic = _photo(tmp_path / "detail", "red")
        lineage.record_derived(pic, [photo], pc.DETAIL_OPERATION)
    calls = _answers(monkeypatch)
    shown, report = plan(tmp_path, beats[:1], [pic], storyboard=True)
    assert len(calls) == 1
    mark, asked = calls[0][2]["mark"], calls[0][2]["ask"]
    assert prompt_fence.fence("narration", hook, mark) in asked
    assert prompt_fence.fence("identification_only", "After: " + first, mark) in asked
    assert "Second Baalbeck" in asked and "2009" in asked
    assert picture_checks.check_plan(tmp_path, beats[:1], shown, report, SUBJECT, {"ok": True})["ok"]
    assert len(calls) == 1
    script(tmp_path, hook, second)
    assert not pc.assessed(tmp_path, beats[:1], shown, report, SUBJECT)["beats"][0]["match_key"]
    plan(tmp_path, beats[:1], shown, storyboard=True)
    assert len(calls) == 2 and second in calls[1][2]["ask"] and first not in calls[1][2]["ask"]


def test_repeated_words_do_not_borrow_the_wrong_neighbours(tmp_path):
    from src import picture_sentence

    line = "Why did they stop?"
    script(tmp_path, line, "The first stone broke.", line, "The second stone was too large.")
    assert not picture_sentence.identify(tmp_path, line)
    assert not picture_sentence.identify(tmp_path, "stop?")
    assert picture_sentence.identify(tmp_path, "The first stone broke.") == "Before: " + line + "\nAfter: " + line


def test_real_release_report_binds_the_saved_decision_to_the_actual_master(tmp_path, monkeypatch):
    from src import picture_checks, release
    from src.credits import sha256_file

    beats = script(tmp_path, MEETING)
    _answers(monkeypatch)
    shown, report = plan(tmp_path, beats, [_photo(tmp_path / "meeting")])
    record = pc.write(tmp_path, beats, shown, report, SUBJECT)
    receipt = {"picture_sentences": picture_checks.proof(record)}
    master = tmp_path / "master.mp4"
    master.write_bytes(b"one cut")
    run = {"master_video_path": str(master), "script_payload": {"beat_coverage": receipt}}
    _write(tmp_path, "master.composition.json", {**receipt, "master_sha256": sha256_file(master)})
    assert release.plain_check("picture_sentences") == "Pictures and narration"

    def check():
        results = release.write_release_report(run, dry_run=True)
        return [c["status"] for c in results["checks"] if c["name"] == "picture_sentences"]

    assert check() == ["pass"]
    master.write_bytes(b"different cut")
    assert check() == ["fail"]
    master.write_bytes(b"one cut")
    (tmp_path / pc.COVERAGE_FILE).unlink()
    assert check() == ["fail"]


@pytest.mark.parametrize("detail", [False, True])
def test_two_timed_identical_questions_get_different_neighbours_for_the_same_frame(tmp_path, monkeypatch, detail):
    from src import picture_checks
    line = "Why did they leave this stone?"
    west, east = "The western stone was broken.", "The eastern stone was too large."
    beats = script(tmp_path, line, west, line, east)
    pic = _photo(tmp_path / "photos")
    if detail:
        source, pic = pic, _photo(tmp_path / "crop", "red")
        lineage.record_derived(pic, [source], pc.DETAIL_OPERATION)
    calls = _answers(monkeypatch)
    _, first = plan(tmp_path, beats[:1], [pic], storyboard=True)
    assert len(calls) == 1 and west in calls[0][2]["ask"] and east not in calls[0][2]["ask"]
    assert not pc.assessed(tmp_path, beats[2:3], [pic], first, SUBJECT)["beats"][0]["match_key"]
    second = _answers(monkeypatch, line="against")
    gate = picture_checks.check_plan(tmp_path, beats[2:3], [pic], {}, SUBJECT, {"ok": True})
    assert len(second) == 1 and "After: " + east in second[0][2]["ask"]
    assert gate["ok"] is False
    assert picture_checks.check_plan(tmp_path, beats[:1], [pic], first, SUBJECT, {"ok": True})["ok"]
    assert len(second) == 1


@pytest.mark.parametrize("bad", [True, 1, "false", None])
def test_a_blocked_or_incomplete_frame_cannot_reuse_a_positive_cache_entry(tmp_path, monkeypatch, bad):
    beats = script(tmp_path, MASK)
    pic = _photo(tmp_path / "mask")
    _answers(monkeypatch)
    shown, report = plan(tmp_path, beats, [pic])
    cache = bi.load_fit_cache()
    key = report["match_keys"][0]
    if bad is None:
        del cache[key]["screen_blocked"]
    else:
        cache[key]["screen_blocked"] = bad
    bi.save_fit_cache(cache)
    assert pc.sentence_problems(pc.assessed(tmp_path, beats, shown, report, SUBJECT)) == [1]


@pytest.mark.parametrize("schema", [bi.LineVerdict, bi.DetailVerdict])
@pytest.mark.parametrize("field", ["shows_subject", "burned_in_text", "cut_off", "something_to_see"])
def test_require_explicit_boolean_answers_before_pydantic_can_coerce_them(schema, field):
    from pydantic import ValidationError
    data = dict(shows_subject=True, burned_in_text=False, reason="The right photo.", line="fits")
    if schema is bi.DetailVerdict:
        data.update(cut_off=False, something_to_see=True)
    if field not in data:
        assert field not in schema.model_fields
        return
    assert schema.model_validate(data).line == "fits"
    for bad in (None, "no", "true", 1):
        row = {**data, field: bad}
        if bad is None:
            del row[field]
        with pytest.raises(ValidationError):
            schema.model_validate(row)


@pytest.mark.parametrize("sentence", [
    "Crews cut trenches along its sides to make room to work.",
    "Why were the Sanxingdui bronzes broken, burned, and buried in Sichuan, China?",
    "Their tools weighed roughly 9 to 15 pounds.",
    "China's first astronaut couldn't see the Great Wall from space.",
    "Why did European maps show California as an island?",
    "The bronze masks had protruding pupils.",
    "Large gears turned.",
    "The west tower fell.",
    "On the morning of October 14, 1962, a U-2 aircraft brought back 928 photographs.",
])
def test_a_topic_photo_does_not_suffice_for_visible_events_misclassified_as_abstract(tmp_path, monkeypatch, sentence):
    from src import picture_checks

    beats = script(tmp_path, sentence, visual=pc.ABSTRACT)
    _answers(monkeypatch, line="neutral")
    gate = picture_checks.check_plan(tmp_path, beats, [_photo(tmp_path / "pool")], {}, SUBJECT, {"ok": True})
    assert not gate["ok"] and gate["picture_lines"][0]["planned_visual"] == pc.NAMED_SUBJECT
