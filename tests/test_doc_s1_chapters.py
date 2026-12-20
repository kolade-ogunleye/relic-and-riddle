"""doc-S1 (16:9 documentary rebuild): a chapter heading never fails the run. Checkers and the retitle are offline
stubs; the signed gate, the card sheet, the chapter list and the interval rules are real.

Measured failure: dev run run_derinkuyu_underground_city_1797717099_long stopped with "Chapter 2 heading failed
evidence verification: Evidence checker returned no reviewed claims." for "Subterranean Architecture and
Engineering"."""
import json

import pytest
from test_design_cards_2026_11_03 import SHEET

from src import card_composition

# the real Derinkuyu deep dive's act titles and cited facts (run 1797717099_long, script_metadata.json); the facts
# are mapped onto the shared test sheet's ids
DERINKUYU = ["The Stone Iceberg", "Subterranean Architecture and Engineering", "Origins and Byzantine Expansion",
             "Defense, Abandonment, and Rediscovery", "Archaeological Significance"]
FALSE = "Aliens built the ring"


def _acts(titles=DERINKUYU):
    return [{"act_number": i, "act_title": t, "claim_fact_ids": ["f_cons", "f_len"],
             "narration_text": f"Act {i} narration about the ring."} for i, t in enumerate(titles, 1)]


def _files(tmp_path):
    source, target = tmp_path / "research.json", tmp_path / "card-fact-sheet.json"
    source.write_text(json.dumps(SHEET), encoding="utf-8")
    return source, target


def _trace_ok(payload, sheet):
    return True, 100, [{"claim": payload["title"], "where": "title", "fact_ids": ["f_cons"],
                        "claim_type": "rhetorical_framing", "verdict": "traced"}], "mock"


def _evidence_ok(payload, sheet):
    return "pass", 100, [{"claim": payload["title"], "where": "title", "quote_ids": [],
                          "claim_type": "rhetorical_framing", "verdict": "supported"}], "mock"


def _evidence_none(payload, sheet):
    return "fail", 0.0, [], "Evidence checker returned no reviewed claims."


def _no_retitle(*_a):
    raise AssertionError("no retitle expected")


def test_a_heading_with_zero_claims_is_asked_once_more_and_then_passes(tmp_path):
    source, target = _files(tmp_path)
    payload = {"acts": _acts()}
    seen, calls = [], {}

    def evidence(probe, sheet):
        seen.append(probe)
        calls[probe["title"]] = calls.get(probe["title"], 0) + 1
        if probe["title"] == DERINKUYU[1] and calls[probe["title"]] == 1:
            return _evidence_none(probe, sheet)
        return _evidence_ok(probe, sheet)

    assert card_composition.check_chapter_fields(payload, source, target, trace=_trace_ok, evidence=evidence,
                                                 retitle=_no_retitle) == target
    sheet = json.loads(target.read_text(encoding="utf-8"))
    assert [g["payload"]["title"] for g in sheet["chapter_gates"]] == DERINKUYU
    assert calls[DERINKUYU[1]] == 2 and all(calls[t] == 1 for t in DERINKUYU if t != DERINKUYU[1])
    outcome = sheet["chapter_outcomes"][1]
    assert outcome["status"] == "checked_on_retry" and outcome["shown_title"] == DERINKUYU[1]
    assert payload["chapter_outcomes"] == sheet["chapter_outcomes"]
    # each heading is checked with its own act's cited facts and narration as context, never as checked copy
    ctx = next(p for p in seen if p["title"] == DERINKUYU[1])["heading_context"]
    assert ctx["act_number"] == 2 and ctx["narration"] == "Act 2 narration about the ring."
    assert [f["id"] for f in ctx["facts"]] == ["f_cons", "f_len"] and ctx["facts"][0]["statement"]
    assert all("heading_context" not in g["payload"] for g in sheet["chapter_gates"])


def test_the_trace_checker_with_zero_claims_is_asked_once_more_too(tmp_path):
    source, target = _files(tmp_path)
    count = {"n": 0}

    def trace(probe, sheet):
        count["n"] += 1
        if count["n"] == 1:
            return False, 0.0, [], "Fact checker returned no reviewed claims."
        return _trace_ok(probe, sheet)

    card_composition.check_chapter_fields({"acts": _acts()}, source, target, trace=trace, evidence=_evidence_ok,
                                          retitle=_no_retitle)
    sheet = json.loads(target.read_text(encoding="utf-8"))
    assert len(sheet["chapter_gates"]) == 5 and count["n"] == 6


def test_zero_claims_twice_gets_one_retitle_for_that_act_only(tmp_path):
    source, target = _files(tmp_path)
    payload = {"acts": _acts()}
    retitles = []

    def evidence(probe, sheet):
        return _evidence_none(probe, sheet) if probe["title"] == DERINKUYU[1] else _evidence_ok(probe, sheet)

    def retitle(act, facts, failed, why):
        retitles.append((act["act_number"], [f["id"] for f in facts], failed, why))
        return "Underground Levels", ["gemini-test-writer"]

    card_composition.check_chapter_fields(payload, source, target, trace=_trace_ok, evidence=evidence,
                                          retitle=retitle)
    assert len(retitles) == 1 and retitles[0][:3] == (2, ["f_cons", "f_len"], DERINKUYU[1])
    assert "no reviewed claims" in retitles[0][3]
    sheet = json.loads(target.read_text(encoding="utf-8"))
    gate = next(g for g in sheet["chapter_gates"] if g["number"] == 2)
    assert gate["payload"]["title"] == "Underground Levels"
    assert gate["payload"]["llm_models"] == {"writer": ["gemini-test-writer"]}   # L-2 for the evidence check
    assert sheet["chapter_outcomes"][1]["status"] == "retitled"
    acts = card_composition.chapter_acts(payload["acts"], target)
    assert [a["act_title"] for a in acts] == [DERINKUYU[0], "Underground Levels", *DERINKUYU[2:]]
    chapters = [{"act_number": a["act_number"], "title": a["act_title"], "start_sec": i * 20.0}
                for i, a in enumerate(acts)]
    assert card_composition.gated_chapters(chapters, target) == chapters


@pytest.mark.parametrize("retitle", [lambda *a: ("", []), lambda *a: (_ for _ in ()).throw(RuntimeError("quota"))],
                         ids=["unusable", "raises"])
def test_a_failed_retitle_drops_that_card_and_the_run_goes_on(tmp_path, retitle):
    import main
    source, target = _files(tmp_path)
    payload = {"acts": _acts()}

    def evidence(probe, sheet):
        return _evidence_none(probe, sheet) if probe["title"] == DERINKUYU[1] else _evidence_ok(probe, sheet)

    assert card_composition.check_chapter_fields(payload, source, target, trace=_trace_ok, evidence=evidence,
                                                 retitle=retitle) == target
    sheet = json.loads(target.read_text(encoding="utf-8"))
    assert [g["number"] for g in sheet["chapter_gates"]] == [1, 3, 4, 5]
    assert sheet["chapter_outcomes"][1]["status"] == "dropped" and sheet["chapter_outcomes"][1]["shown_title"] is None
    acts = card_composition.chapter_acts(payload["acts"], target)
    words = [{"word": w, "start": i * .5, "dur": .4} for i, w in enumerate(
        " ".join(a["narration_text"] for a in payload["acts"]).split())]
    chapters, text, _ = main.compute_act_chapters(acts, words, len(words) * .5)
    # the YouTube chapter keeps its timestamp under the neutral label, the unchecked heading is not shown
    assert [c["title"] for c in chapters] == [DERINKUYU[0], card_composition.NEUTRAL_CHAPTER_LABEL, *DERINKUYU[2:]]
    assert DERINKUYU[1] not in text and len(text.splitlines()) == 6
    assert [c["act_number"] for c in card_composition.gated_chapters(chapters, target)] == [1, 3, 4, 5]
    # a second call reuses the recorded outcome (no checker or retitle spend)
    card_composition.check_chapter_fields(payload, source, target, trace=_no_retitle, evidence=_no_retitle,
                                          retitle=_no_retitle)


def test_a_false_heading_is_never_shown_even_after_a_false_retitle(tmp_path, monkeypatch):
    from src import design_cards as dc
    from src import graphics
    source, target = _files(tmp_path)
    titles = [FALSE, *DERINKUYU[1:]]
    payload = {"acts": _acts(titles)}

    def trace(probe, sheet):
        bad = "Aliens" in probe["title"]
        return (not bad, 50 if bad else 100,
                [{"claim": probe["title"], "where": "title", "fact_ids": ["f_cons"], "claim_type": "domain_fact",
                  "verdict": "contradicts" if bad else "traced"}], "mock")

    retitled = []

    def retitle(act, facts, failed, why):
        retitled.append(failed)
        return "Aliens carved the tunnels", []

    card_composition.check_chapter_fields(payload, source, target, trace=trace, evidence=_evidence_ok,
                                          retitle=retitle)
    sheet = json.loads(target.read_text(encoding="utf-8"))
    assert retitled == [FALSE]   # a real finding is not asked again: straight to the retitle
    assert "Aliens" not in json.dumps(sheet["chapter_gates"])
    acts = card_composition.chapter_acts(payload["acts"], target)
    assert acts[0]["act_title"] == card_composition.NEUTRAL_CHAPTER_LABEL
    # the false heading cannot borrow a card either
    chapters = [{"act_number": i, "title": t, "start_sec": (i - 1) * 10.0} for i, t in enumerate(titles, 1)]
    assert [c["act_number"] for c in card_composition.gated_chapters(chapters, target)] == [2, 3, 4, 5]

    def encode(images, out, count, width, height):
        last = list(images)[-1]
        last.convert("RGB").save(out.with_suffix(".jpg"))
        out.write_bytes(b"offline chapter encoder fixture")
    monkeypatch.setattr(dc, "_encode", encode)
    monkeypatch.setattr(graphics.geo, "locate", lambda *_: None)
    monkeypatch.setattr(graphics, "graded_frame", lambda *_a, **_k: None)
    payload.update(design_card_sheet=str(target), chapters=chapters)
    paths = graphics.make_all(payload, {}, tmp_path / "documentary", width=1920, height=1080)
    shown = [card_composition.load_contract(p)["checked_text"] for p in paths]
    # a card the renderer refuses (here a contrast floor without a photo) is one more partial gap, never fatal
    assert FALSE not in shown and shown and set(shown) <= set(DERINKUYU[1:])
    missing = card_composition.require_chapters(paths, chapters)
    assert missing[0] == 1 and len(missing) == 5 - len(shown)


def test_require_chapters_accepts_a_partial_set_but_never_an_unchecked_card(monkeypatch):
    records = {f"graphic_chapter_{n:02d}.mp4": {"kind": "chapter", "number": n} for n in (1, 3, 5)}
    monkeypatch.setattr(card_composition, "is_card", lambda p: str(p) in records)
    monkeypatch.setattr(card_composition, "load_contract", lambda p: records[str(p)])
    expected = [{"act_number": n} for n in range(1, 6)]
    assert card_composition.require_chapters([*records, "photo.jpg"], expected) == [2, 4]
    assert card_composition.require_chapters([], expected) == [1, 2, 3, 4, 5]
    with pytest.raises(ValueError, match="not the checked chapters"):
        card_composition.require_chapters(list(records), expected[:2])   # 3 and 5 were not checked
    with pytest.raises(ValueError, match="not the checked chapters"):
        card_composition.require_chapters([*records, *records], expected)   # a card twice


def test_chapter_cuts_accept_a_partial_set_and_skip_a_chapter_that_cannot_hold_its_interval():
    words = [{"word": str(i), "start": i * .5, "dur": .4} for i in range(100)]
    cuts = [{"start": float(i), "end": float(i + 5)} for i in range(0, 50, 5)]
    # acts 1, 3 and 5 only (2 and 4 dropped); act 6 overlaps act 5's reading interval; act 7 runs past the end
    chapters = [{"act_number": 1, "start_sec": 0.0}, {"act_number": 3, "start_sec": 20.0},
                {"act_number": 5, "start_sec": 40.0}, {"act_number": 6, "start_sec": 42.0},
                {"act_number": 7, "start_sec": 48.0}]
    result = card_composition.chapter_cuts(cuts, chapters, words, 50)
    assert " ".join(b["text"] for b in result).split() == [w["word"] for w in words]
    assert sum(b["end"] - b["start"] for b in result) == 50
    for start in (0.0, 20.0, 40.0):
        assert next(b for b in result if b["start"] == start)["end"] == start + 3.5
    assert not any(b["start"] in (42.0, 48.0) for b in result)


DERINKUYU_DRAFT1 = ["The Stone Iceberg", "Physical Architecture and Engineering", "Origins and Byzantine Expansion",
                    "Defense, Abandonment, and Rediscovery", "Archaeological Significance"]


def test_a_16x9_only_video_is_fit_checked_on_1920x1080_only():
    from src import design_cards as dc
    # the dev run's draft 1 was sent back for a 1080x1920 chapter card the documentary never draws
    assert dc.chapter_fit_problems(DERINKUYU_DRAFT1) == []
    assert dc.CHAPTER_FORMATS == ((1920, 1080),)
    portrait = dc.chapter_fit_problems(DERINKUYU_DRAFT1, formats=((1080, 1920),))
    assert len(portrait) == 2 and all("1080x1920" in p for p in portrait)
    # a title the 16:9 card cannot set is still sent back
    wide = dc.chapter_fit_problems(["The Stone Iceberg", "Archaeological Excavations and Unsubstantiated Speculations"])
    assert len(wide) == 1 and "1920x1080" in wide[0]


def test_checkers_read_the_heading_context_outside_the_checked_copy(monkeypatch):
    from src import fact_evidence, trace_check
    probe = {"title": "Underground Levels", "heading_context": {
        "act_number": 2, "narration": "The city goes down many levels.",
        "facts": [{"id": "f_cons", "statement": "The ring formed through erosion"}]}}
    assert trace_check.surfaces(probe) == [("title", "Underground Levels")]
    assert fact_evidence.public_fingerprint(probe) == fact_evidence.public_fingerprint({"title": "Underground Levels"})
    prompts = []

    def call(system, prompt, schema, **_k):
        prompts.append(prompt)
        return schema(claims=[])
    monkeypatch.setattr(trace_check.free_llm, "call", call)
    monkeypatch.setattr(trace_check.free_llm, "structured", lambda system, prompt, schema, **_k: call(system, prompt,
                                                                                                         schema))
    monkeypatch.setattr(trace_check, "gemini_checker_available", lambda: True)
    assert trace_check.check(probe, SHEET)[0] is False
    trace_check.evidence_check(probe, SHEET)
    assert len(prompts) == 2
    for prompt in prompts:
        assert "The city goes down many levels." in prompt and "f_cons: The ring formed through erosion" in prompt
        assert trace_check.HEADING_CONTEXT_NOTE in prompt


def test_the_writers_own_chapter_list_never_shows_a_heading_that_did_not_pass(tmp_path):
    # dev dry run 1797722421_long: the writer's description repeated its chapter list, act 4's failed heading with it
    source, target = _files(tmp_path)
    titles = [*DERINKUYU[:3], "Regional Linkages and Final Abandonment", DERINKUYU[4]]
    payload = {"acts": _acts(titles)}

    def trace(probe, sheet):
        bad = probe["title"] in (titles[3], DERINKUYU[1])
        return (not bad, 50 if bad else 100,
                [{"claim": probe["title"], "where": "title", "fact_ids": ["f_cons"], "claim_type": "domain_fact",
                  "verdict": "overstated" if bad else "traced"}], "mock")

    def retitle(act, facts, failed, why):
        return ("Later Refuge and Final Abandonment", []) if act["act_number"] == 4 else ("", [])

    card_composition.check_chapter_fields(payload, source, target, trace=trace, evidence=_evidence_ok,
                                          retitle=retitle)
    description = ("A look at the ring.\n\nChapters:\n- Act 1: The Stone Iceberg\n"
                   "- Act 2: Subterranean Architecture and Engineering\n0:43 Act 3 - Origins and Byzantine Expansion\n"
                   "4. Regional linkages and final abandonment.\n- Later Refuge and Final Abandonment\n"
                   "1. The ring is about 40 km across\n"
                   "Regional Linkages and Final Abandonment shaped the city's last centuries.\n\nSources: Wikipedia")
    got = card_composition.public_description(description, payload["acts"], target)
    # the writer's untimed chapter list is gone (headings authored or as checked, act labels, its heading line); a
    # numbered line of anything else and prose that only contains a heading's words stay
    assert got == ("A look at the ring.\n\n1. The ring is about 40 km across\n"
                   "Regional Linkages and Final Abandonment shaped the city's last centuries.\n\nSources: Wikipedia")
    assert card_composition.public_description(description, payload["acts"], None).count("Act ") == 0


# the dev dry run's final copy (run 1797722421_long): the writer's list and the timed list, as published
DESCRIPTION = ("An exploration of the ring.\n\nChapters:\n- Act 1: Rediscovery in the Desert\n"
               "- Act 2: Erosion and Engineering\n\nCHAPTERS:\n0:00 Act 1 - Rediscovery in the Desert\n"
               "0:43 Act 2 - Erosion and Engineering\n2:15 Erosion and Engineering\n1:02:03 The Ring Today\n"
               "3. The ring is about 40 km across\n4) Chapter 2: The ring formed through erosion")


def test_chapter_ordinals_labels_and_timestamps_are_never_read_as_figures():
    from src import trace_check
    payload = {"title": "The ring", "description": DESCRIPTION, "caption": "The ring\n\n" + DESCRIPTION}
    assert trace_check.untraced_numbers(payload, SHEET) == []
    described = dict(trace_check.surfaces(payload))["description"]
    assert "Act" not in described and "0:43" not in described and "about 40 km across" in described


@pytest.mark.parametrize("line", ["- Act 2: The ring is 999 km across", "0:43 The 999 km ring",
                                  "3. The ring is 999 km across", "The ring is 999 km across.",
                                  "Chapter 2 - 999 people built it"])
def test_a_real_untraced_figure_in_the_description_still_fails(line):
    from src import trace_check
    payload = {"title": "The ring", "description": DESCRIPTION + "\n" + line, "caption": line}
    found = trace_check.untraced_numbers(payload, SHEET)
    assert "description: 999 is not in the fact sheet" in found and "caption: 999 is not in the fact sheet" in found


def test_the_timed_chapter_list_has_no_act_label():
    import main
    acts = [{"act_number": i, "act_title": t, "narration_text": f"Act {i} words here."}
            for i, t in enumerate(DERINKUYU[:2], 1)]
    words = [{"word": w, "start": i * .5, "dur": .4} for i, w in enumerate(
        " ".join(a["narration_text"] for a in acts).split())]
    _, text, _ = main.compute_act_chapters(acts, words, 5.0)
    assert text.splitlines() == ["CHAPTERS:", "0:00 The Stone Iceberg", "0:02 " + DERINKUYU[1]]
