"""r4 fixes C, item 1(a) and its review: a landmark the video check found misread on the scale graphic is not drawn
again; the Mount Rushmore head is out of use; the person is drawn only where it reads.

Production 2026-12-19, run_singing_colossi_of_memnon_1797694835 (blocked at release): the video check flagged beat 3,
graphic_scale.mp4: "labels the comparison figure as 'Mount Rushmore Head 60 FEET' while displaying a stylized Moai
head". The landmark is chosen from the height alone, so the re-plan drew the same graphic and the repair stopped ("the
next plan showed the same graphic"). A finding that says the drawn landmark reads as something else now excludes it
for the run (the payload's scale_fact and the run folder's record) and the graphic is drawn again in place against the
next landmark that fits, or the person where it reads. Lander D1 (2026-12-19): the Rushmore head fails the likeness
gate on every judge and is never selected; the Colossi (60 ft) then draw no scale graphic (the person would be 10.4
times smaller, 43 px on the 9:16 frame). The repair cases use a 290 ft subject: the Statue of Liberty (305 ft), then
the Great Pyramid (481 ft) once Liberty is excluded (rc85 comparators: Elizabeth Tower is dropped).

The stage is the real render loop offline (tests/test_d16_graphic_repair._setup), with a scale graphic whose bytes
are the landmark it is drawn against.
"""
from types import SimpleNamespace
import json
from pathlib import Path

import pytest
from PIL import Image

from src import graphic_repair, reference_facts
from src.graphic_repair import Flag
from src.models import QAIssue, QAReport

from tests.test_d16_graphic_repair import _photos, _setup

from omission_ledger import omission_ledger

_AUTOUSE = (omission_ledger,)   # autouse: the omission ledger opens round each test, as make_all opens it

COLOSSI = {"value": 60, "unit": "ft", "dimension": "height", "subject": "Colossi of Memnon", "approximate": False}
TOWER = {"value": 290, "unit": "ft", "dimension": "height", "subject": "Test tower", "approximate": False}
FINDING = ("The scale graphic labels the comparison figure as 'Statue of Liberty 305 FEET' while displaying what "
           "looks like a lamp post.")
COLOSSI_FINDING = ("The scale graphic labels the comparison figure as 'Mount Rushmore Head 60 FEET' while displaying "
                   "a stylized Moai head.")
WIELICZKA_FINDING = ("The graphic compares the mine's depth to the Great Pyramid's height, but the narration "
                     "discusses its designation as a UNESCO World Heritage site.")
LINES = ("A tower rose over the harbour for a thousand years.",
         "Its light guided ships into the port.",
         "It stood about 290 feet tall.",
         "Earthquakes brought it down.")


def _flag(beat, text, severity):
    return QAReport(summary="", issues=[QAIssue(beat=beat, severity=severity, issue=text)])


def _drawn_scale(monkeypatch, drawn_against):
    """make_all's stand-in: the scale graphic's bytes name the landmark the payload's fact selects now."""
    import main

    def make_all(payload, topic, work_dir, **k):
        if k.get("beat"):
            return []
        ref = reference_facts.selected_reference(payload.get("scale_fact"))
        if ref is None:
            return []
        clip = Path(work_dir) / "graphic_scale.mp4"
        clip.parent.mkdir(parents=True, exist_ok=True)
        clip.write_bytes(f"scale against {ref['id']}".encode())
        Image.new("RGB", (48, 48)).save(clip.with_suffix(".jpg"))
        drawn_against.append((ref["id"], sorted(k.get("only") or [])))
        return [clip]
    monkeypatch.setattr(main.graphics, "make_all", make_all)


def _scale_locked(photos):
    """The planner as the lock makes it: the scale graphic on beat 3 whenever it is offered."""
    hook, temple, giants, dawn = photos

    def plan(media, feedback):
        names = {m.name: m for m in media}
        return [hook, temple, names.get("graphic_scale.mp4", giants), dawn]
    return plan


def _scale_always(photos, run):
    """The planner as production's composer behaved: the scale graphic's clip on beat 3 whatever it is offered, so a
    withdrawal (D-16b) finds no real picture on the span and the repair stops (D-16)."""
    hook, temple, _giants, dawn = photos
    return lambda media, feedback: [hook, temple, run / "graphics" / "graphic_scale.mp4", dawn]


def _run(db, monkeypatch, tmp_path, curated_payload, planner):
    photos = _photos(tmp_path)
    payload = dict(curated_payload, caption="Story.", scale_fact=dict(TOWER))
    drawn: list = []
    plan = _scale_always(photos, tmp_path / "run") if planner == "always" else _scale_locked(photos)
    coord, renders, start = _setup(db, monkeypatch, tmp_path, photos, plan, [_flag(3, FINDING, "major")],
                                   lines=LINES)
    _drawn_scale(monkeypatch, drawn)
    db.create_run("r_colossi", "01_topic")
    start(payload, tmp_path / "run", "r_colossi")
    return payload, renders, drawn


def test_a_misread_landmark_is_excluded_and_the_beat_is_drawn_again(db, monkeypatch, tmp_path, curated_payload):
    """Base: one render, then "Repair stopped ... the next plan showed the same graphic". Now the Statue of Liberty is
    excluded for the run, recorded in the run folder, said on the card, and the second render shows the scale graphic
    drawn against the Great Pyramid."""
    payload, renders, drawn = _run(db, monkeypatch, tmp_path, curated_payload, "always")
    assert len(renders) == 2
    assert [name for name, _sha in renders[1]][2] == "graphic_scale.mp4"
    assert renders[0][2][1] != renders[1][2][1]                        # its bytes changed: the span did
    assert drawn == [("R_LIBERTY", []), ("R_PYRAMID", ["scale"])]
    assert payload["scale_fact"]["excluded_references"] == ["R_LIBERTY"]
    rows = [r for a in payload["self_healing_actions"] for r in a.get("landmark_excluded") or []]
    assert [(r.get("id"), r["excluded"], r.get("drawn")) for r in rows] == [("R_LIBERTY", "Statue of Liberty (total)",
                                                                    "Great Pyramid (original)")]
    assert not any(a.get("stopped") for a in payload["self_healing_actions"])
    assert "Repair stopped" not in (payload.get("scene_plan_note") or "")
    # review F3 and F8: kept in the run folder, and the card says what changed and why, in plain words
    assert [r["id"] for r in graphic_repair.recorded_exclusions(tmp_path / "run")] == ["R_LIBERTY"]
    note = payload.get("scene_plan_note") or ""
    assert "Scale comparison changed: Great Pyramid replaces Statue of Liberty" in note and "R_LIBERTY" not in note


def test_a_major_misread_redraws_the_graphic_rather_than_withdrawing_it(db, monkeypatch, tmp_path,
                                                                         curated_payload):
    """Base withdrew the scale graphic for a major finding (D-16b) when a photo could take the beat; now the beat keeps
    its size comparison, drawn against a landmark that is not misread."""
    payload, renders, _drawn = _run(db, monkeypatch, tmp_path, curated_payload, "locked")
    assert len(renders) == 2 and [name for name, _sha in renders[1]][2] == "graphic_scale.mp4"
    assert not (tmp_path / "run" / graphic_repair.WITHDRAWALS_FILE).exists()


def test_a_cut_off_or_narration_finding_never_swaps_the_landmark(db, monkeypatch, tmp_path, curated_payload):
    """Review F4: the repair acted on any finding that named the landmark: a minor cut-off label, or Wieliczka's beat 6
    (dev run 1792974672), a narration mismatch that names the Great Pyramid."""
    clip = tmp_path / "graphic_scale.mp4"
    clip.write_bytes(b"x")
    pyramid = dict(TOWER, value=900)                                 # drawn against the Great Pyramid
    assert reference_facts.selected_reference(pyramid)["id"] == "R_PYRAMID"
    for text, severity in ((WIELICZKA_FINDING, "minor"), (WIELICZKA_FINDING, "major"),
                           ("The 'Great Pyramid' label is slightly cut off at the left margin.", "major"),
                           ("The Great Pyramid looks like a plain triangle.", "minor")):
        found = [Flag(3, clip, text, "scale", 6.0, 9.0, "d", severity)]
        assert graphic_repair.misread_landmarks(found, pyramid) == [], text
    found = [Flag(3, clip, "The Great Pyramid looks like a plain triangle.", "scale", 6.0, 9.0, "d", "major")]
    assert graphic_repair.misread_landmarks(found, pyramid)


def test_rushmore_is_out_of_use_and_the_person_stands_in_only_where_it_reads():
    """Lander D1 and D2: no height selects the Rushmore head (rc87: its NPS photo cut-out did not pass the blind
    likeness gate either; it is kept, inactive); the person only up to 4 times smaller than the subject (112 px on the
    9:16 frame), in its own band or as the stand-in; nothing below that. Changed pin (rc87): rc85 had it selected."""
    assert all((reference_facts.selected_reference(dict(COLOSSI, value=v)) or {}).get("id") != "R_RUSHMORE_HEAD"
               for v in range(18, 200))
    assert reference_facts.selected_reference(dict(COLOSSI)) is None                 # 10.4 times: none reads
    assert reference_facts.selected_reference(dict(COLOSSI, value=20))["id"] == "R_US_HEIGHT"
    assert reference_facts.selected_reference(dict(COLOSSI, value=23))["id"] == "R_US_HEIGHT"
    assert reference_facts.selected_reference(dict(COLOSSI, value=24)) is None
    assert reference_facts.selected_reference(dict(COLOSSI, value=12))["id"] == "R_US_HEIGHT"   # its own band
    fact = dict(TOWER, excluded_references=["R_LIBERTY"])
    assert reference_facts.selected_reference(TOWER)["id"] == "R_LIBERTY"
    assert reference_facts.selected_reference(fact)["id"] == "R_PYRAMID"             # the next that fits
    assert reference_facts.selected_reference(dict(fact, excluded_references=["R_LIBERTY", "R_PYRAMID"])) is None
    assert "R_RUSHMORE_HEAD" in reference_facts.INACTIVE                            # kept, never selected


NOT_MISREADS = (   # review G4's false-positive probes, each a major finding on the scale graphic
    ("liberty", "The Statue of Liberty silhouette is stylized but clearly recognisable; the subject bar lacks a name."),
    ("pyramid", "The narration line is generic and never mentions the Great Pyramid shown on screen."),
    ("liberty", "The figure for the Statue of Liberty is incorrect: 305 ft includes the pedestal, the narration says "
                "151 ft."),
    ("liberty", "The subject bar is labelled as 'ABOUT 290 FEET' but the narration says 300 feet; the Statue of "
                "Liberty is fine"),
    ("person", "The subject bar does not show a human scale at all; the U.S. adult man is far too small to read."),
    ("person", "The beat shows a man-made tower rather than the temple named in the narration."),
)


@pytest.mark.parametrize(("kind", "finding"), NOT_MISREADS)
def test_a_cue_and_a_landmark_in_different_clauses_or_a_weak_word_is_not_a_misread(kind, finding):
    """Review G4: the matcher acts only where a cue that says what the drawing reads as and the landmark (or the
    comparison drawing) stand together in one clause; "stylized", "generic", "incorrect", "rather than" and "does not
    show" are not cues, and "labelled as" counts only with a landmark's name after it."""
    assert not graphic_repair.misread_finding(finding, "major", graphic_repair.LANDMARK_WORDS[kind])
    assert graphic_repair.misread_finding("Labelled as Mount Rushmore but shows a moai.", "major",
                                          graphic_repair.LANDMARK_WORDS["rushmore"])


def test_only_a_finding_that_says_the_drawn_landmark_reads_as_something_else_excludes_it(tmp_path):
    clip = tmp_path / "graphic_scale.mp4"
    clip.write_bytes(b"x")

    def flag(text, source=clip, severity="major"):
        return Flag(3, source, text, graphic_repair.graphic_name(source), 6.0, 9.0, "d", severity)
    assert graphic_repair.misread_landmarks([flag(FINDING)], TOWER)[0]["id"] == "R_LIBERTY"
    assert graphic_repair.misread_landmarks([flag("Lady Liberty's statue reads as a street lamp.")], TOWER)
    assert graphic_repair.misread_landmarks(
        [flag("The comparison figure is a generic spire, not the landmark its label names.")], TOWER)
    tower = dict(TOWER, excluded_references=["R_LIBERTY"])        # drawn against the Great Pyramid
    assert graphic_repair.misread_landmarks([flag("Labelled as the Great Pyramid but shows a mountain.")], tower)
    assert graphic_repair.misread_landmarks([flag("The pyramid drawing does not look like the Great Pyramid.")], tower)
    assert not graphic_repair.misread_landmarks([flag("Labelled as the Great Pyramid but shows a mountain.")], TOWER)
    assert not graphic_repair.misread_landmarks([flag("The gold block reads as an office tower.")], TOWER)
    assert not graphic_repair.misread_landmarks([flag(FINDING, tmp_path / "temple.jpg")], TOWER)
    assert not graphic_repair.misread_landmarks([flag(FINDING, severity="minor")], TOWER)
    assert not graphic_repair.misread_landmarks([flag(FINDING)], dict(TOWER, value=3000))   # no landmark drawn


def test_a_failed_redraw_keeps_the_landmark_and_says_why():
    payload = {"scale_fact": dict(TOWER)}
    clip = Path("graphic_scale.mp4")
    found = [Flag(3, clip, FINDING, "scale", 6.0, 9.0, "d", "major")]
    rows = graphic_repair.exclude_misread_landmarks(found, payload, lambda: [])
    assert str(rows[0].get("kept")).startswith("the drawing against Great Pyramid") and "excluded_references" not in \
        payload["scale_fact"]
    # only the Statue of Liberty fits 103 ft (changed pin, rc87: rc85 used the Colossi against the Rushmore head,
    # which is inactive again)
    payload = {"scale_fact": dict(TOWER, value=103)}
    rows = graphic_repair.exclude_misread_landmarks(found, payload, lambda: [clip])
    assert rows[0].get("kept") == "no other landmark fits the subject" and "excluded_references" not in \
        payload["scale_fact"]


def test_the_height_subject_is_a_plain_bar_with_no_building_cue():
    """r4 fixes C, item 6 (lander, 2026-12-19): the subject block's stripes, string courses and stepped top read as an
    office tower beside the Colossi of Memnon (and the video-check judge read it so on three heights). The subject is
    now a plain bar: its top flat across its whole width at the figure's height, two tones (lit face, shade plane)."""
    from PIL import ImageDraw

    from src import brand, graphics
    draw_subject = getattr(graphics, "_height_bar", None) or graphics._monolith  # the base tree has the old name
    im = Image.new("RGBA", (400, 700), (0, 0, 0, 255))
    draw_subject(ImageDraw.Draw(im, "RGBA"), 100, 300, 650, 500)
    inside = {im.getpixel((x, y))[:3] for x in range(102, 298, 3) for y in range(153, 648, 3)}
    assert inside <= {tuple(brand.GOLD), tuple(brand.GOLD_DIM)}               # no courses, bays or joints
    assert all(im.getpixel((x, 151))[:3] != (0, 0, 0) for x in range(102, 298, 4))   # a flat top, not stepped


def test_the_early_check_asks_with_the_line_that_states_the_figure():
    from src import video_qa
    assert video_qa.scale_line({"scale_fact": {"value": 2.8, "unit": "m", "subject": "Gate of the Sun"},
                                "narration_script": "It is 1,500 years old. The gate stands 2.8 meters tall."}) \
        == "The gate stands 2.8 meters tall."
    assert video_qa.scale_line({"scale_fact": {"value": 60, "unit": "ft", "subject": "Colossi"},
                                "narration_script": "They are 160 years old."}) == "Colossi 60 ft"


def _still_report(reads: bool, reads_as: str = ""):
    """The early check's report with its likeness answer (video_qa.ScaleStillReport; a stand-in of the same shape
    where the module has none)."""
    from src import video_qa
    cls = getattr(video_qa, "ScaleStillReport", None)
    if cls is None:
        class cls(QAReport):   # noqa: N801 - the same fields as video_qa.ScaleStillReport
            comparison_reads_as_label: bool = True
            comparison_reads_as: str = ""
    return cls(summary="", issues=[], comparison_reads_as_label=reads, comparison_reads_as=reads_as)


def _coordinator(monkeypatch, payload, still):
    import main
    coord = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    redrawn = []
    monkeypatch.setattr(coord, "_redraw_scale", lambda *a: redrawn.append(
        reference_facts.selected_reference(payload["scale_fact"])["id"]) or [still.with_suffix(".mp4")],
        raising=False)
    return coord, redrawn


def _still(tmp_path):
    still = tmp_path / "graphics" / "graphic_scale.jpg"
    still.parent.mkdir(exist_ok=True)
    Image.new("RGB", (48, 48)).save(still)
    return still


def test_the_scale_still_is_asked_whether_its_landmark_reads_and_a_misread_one_is_redrawn(monkeypatch, tmp_path):
    """r4 fixes C, item 1(c), review F4: the scale graphic's still goes to the video check as soon as it is drawn, with
    a direct likeness question on its comparison drawing; a "no" excludes the landmark, records it in the run folder
    and draws the graphic again before any render. A free-text finding alone (no answer) changes nothing."""
    from src import video_qa
    still = _still(tmp_path)
    payload = {"scale_fact": dict(TOWER), "narration_script": " ".join(LINES)}
    asked = []

    def judge(path, line, label=""):
        asked.append((Path(path).name, line, label))
        return _still_report(False, "a street lamp")
    monkeypatch.setattr(video_qa, "review_scale_still", judge)
    coord, redrawn = _coordinator(monkeypatch, payload, still)
    rows = coord._early_scale_check(payload, {}, tmp_path, None, {}, None)
    assert asked == [("graphic_scale.jpg", "It stood about 290 feet tall.", "the Statue of Liberty")]   # its kind
    assert payload["scale_fact"]["excluded_references"] == ["R_LIBERTY"] and redrawn == ["R_PYRAMID"]
    assert rows[0]["finding"] == "the comparison drawing reads as a street lamp, not as the Statue of Liberty"
    assert payload["self_healing_actions"][-1] == {"attempt": 0, "before_render": True, "landmark_excluded": rows}
    assert [r["id"] for r in graphic_repair.recorded_exclusions(tmp_path)] == ["R_LIBERTY"]
    # a drawing that reads as its label, or a report with only free-text findings, changes nothing
    for report in (_still_report(True),
                   QAReport(summary="", issues=[QAIssue(beat=1, severity="major", issue=FINDING)])):
        clean = {"scale_fact": dict(TOWER), "narration_script": " ".join(LINES)}
        monkeypatch.setattr(video_qa, "review_scale_still", lambda *a, _r=report: _r)
        coord, redrawn = _coordinator(monkeypatch, clean, still)
        assert coord._early_scale_check(clean, {}, tmp_path / "x", None, {}, None) == [] and not redrawn
        assert "excluded_references" not in clean["scale_fact"]


def test_the_likeness_question_names_what_is_drawn_and_never_asks_about_the_person(monkeypatch, tmp_path):
    """Review G5 (lander ruling): the question asks whether a drawing reads as what is drawn ("a pyramid", never
    "Great Pyramid", whose word no drawing shows); the person is never asked, D2 gating it by its measured size."""
    from src import video_qa
    still = _still(tmp_path)
    asked = []
    monkeypatch.setattr(video_qa, "review_scale_still", lambda path, line, label="": asked.append(label))
    for value, want in ((500, ["a pyramid"]), (12, [])):
        asked.clear()
        payload = {"scale_fact": {**TOWER, "value": value}, "narration_script": " ".join(LINES)}
        coord, _redrawn = _coordinator(monkeypatch, payload, still)
        assert coord._early_scale_check(payload, {}, tmp_path, None, {}, None) == []
        assert asked == want, (value, asked)


def test_the_early_check_never_holds_the_run(monkeypatch, tmp_path):
    """Review F7: the early check is advisory; a check that runs past its time limit or fails leaves the run as it
    was, at once."""
    import time
    from src import video_qa
    still = _still(tmp_path)
    monkeypatch.setattr(video_qa, "SCALE_STILL_TIMEOUT_S", 0.2, raising=False)
    for judge in (lambda *a: time.sleep(3), lambda *a: 1 / 0):
        payload = {"scale_fact": dict(TOWER), "narration_script": " ".join(LINES)}
        monkeypatch.setattr(video_qa, "review_scale_still", judge)
        coord, redrawn = _coordinator(monkeypatch, payload, still)
        t0 = time.perf_counter()
        assert coord._early_scale_check(payload, {}, tmp_path, None, {}, None) == []
        assert time.perf_counter() - t0 < 2 and not redrawn and "excluded_references" not in payload["scale_fact"]


def test_the_early_check_runs_in_the_runs_context(monkeypatch, tmp_path):
    """Review G1: the early check's call runs on its own thread in the run's context, so its cost is the run's and
    its stage's, and a caller's free-only guard holds (a bare submit saw no run, no stage and no guard)."""
    from src import free_llm, run_cost, video_qa
    still = _still(tmp_path)
    seen = []
    monkeypatch.setattr(video_qa, "review_scale_still", lambda *a: seen.append(
        (run_cost.current_run_id(), run_cost.current_stage(), free_llm.paid_fallback_allowed())) or None)
    payload = {"scale_fact": dict(TOWER), "narration_script": " ".join(LINES)}
    coord, _redrawn = _coordinator(monkeypatch, payload, still)
    monkeypatch.setattr(free_llm, "ALLOW_PAID_FALLBACK", True)
    with run_cost.run_context("run_probe_1"), run_cost.stage_context("media"), free_llm.free_only():
        assert coord._early_scale_check(payload, {}, tmp_path, None, {}, None) == []
    assert seen == [("run_probe_1", "media", False)]


def test_the_early_check_drops_source_label_findings_as_the_video_check_does(monkeypatch, tmp_path):
    """Review F9: review_scale_still filters its findings as review_render does (designed backdrops, source labels)."""
    from src import video_qa
    still = _still(tmp_path)
    label = "The image carries a small source label in its corner."
    monkeypatch.setattr(video_qa, "source_label_finding", lambda issue: issue == label)
    monkeypatch.setattr(video_qa, "claude_available", lambda: True)
    monkeypatch.setattr(video_qa.free_llm, "enabled", lambda: False)
    monkeypatch.setattr(video_qa, "image_block", lambda path, size: {"type": "text", "text": "image"})
    report_cls = getattr(video_qa, "ScaleStillReport", QAReport)
    monkeypatch.setattr(video_qa, "structured_call", lambda system, content, model, **k: report_cls(
        summary="", issues=[QAIssue(beat=1, severity="minor", issue=label),
                            QAIssue(beat=1, severity="major", issue=FINDING)]))
    report = video_qa.review_scale_still(still, "It stood about 290 feet tall.")
    assert [i.issue for i in report.issues] == [FINDING]


def test_a_re_render_keeps_the_landmark_the_run_excluded(tmp_path):
    """Review F3: a Re-render resumes from verified_script.json, saved before the exclusion; the run folder's record
    puts it back on the scale fact when the graphics are drawn, so the misread landmark is not drawn again."""
    from src import graphics
    run = tmp_path / "run"
    (run / "graphics").mkdir(parents=True)
    (run / "scale_exclusions.json").write_text(
        '[{"beat": 3, "id": "R_LIBERTY", "label": "Statue of Liberty (total)", "excluded": "Statue of Liberty (total)",'
        ' "finding": "reads as a street lamp", "drawn": "Great Pyramid (original)", "fact": [290, "ft"]}]',
        encoding="utf-8")
    payload = {"scale_fact": dict(TOWER)}                      # as verified_script.json saved it
    graphics.make_all(payload, {"id": "t", "title": "T"}, run / "graphics", only={"timeline"})
    assert payload["scale_fact"].get("excluded_references") == ["R_LIBERTY"]
    other = {"scale_fact": dict(TOWER, value=300)}            # another fact: the record does not apply
    graphics.make_all(other, {"id": "t", "title": "T"}, run / "graphics", only={"timeline"})
    assert "excluded_references" not in other["scale_fact"]


def test_a_regenerate_that_keeps_the_script_keeps_the_landmark_excluded(monkeypatch, tmp_path):
    """Review F3: a Regenerate for pictures, sound or the cover keeps the previous run's verified script; the landmark
    that run's video check found misread stays excluded."""
    import json

    import main
    previous = tmp_path / "run_prev"
    previous.mkdir()
    saved = {"guardrail_passed": True, "narration_script": " ".join(LINES), "scale_fact": dict(TOWER)}
    (previous / "verified_script.json").write_text(json.dumps(saved), encoding="utf-8")
    (previous / "scale_exclusions.json").write_text(json.dumps([{
        "beat": 3, "id": "R_LIBERTY", "label": "Statue of Liberty (total)", "excluded": "Statue of Liberty (total)",
        "finding": "reads as a street lamp", "drawn": "Great Pyramid (original)", "fact": [290, "ft"]}]),
        encoding="utf-8")
    coord = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    monkeypatch.setattr(coord, "_previous_run_dir", lambda: previous, raising=False)
    monkeypatch.setattr(main.PipelineCoordinator, "_passes_today", staticmethod(lambda saved, origin: True))
    import src.script_library as script_library
    monkeypatch.setattr(script_library, "reuses", lambda what: True)
    coord.db = SimpleNamespace(get_run=lambda run_id: None, get_topic_by_id=lambda topic_id: None)
    kept = coord._script_from_previous({"from_run": "run_prev", "reason": "pictures"})
    assert kept["scale_fact"]["excluded_references"] == ["R_LIBERTY"]


def test_on_9x16_the_bar_is_named_and_each_legend_stands_under_its_own_figure(monkeypatch, tmp_path):
    """Lander D3 (review F1, F2): the compact 9:16 drawing named nothing at the gold bar and set the landmark's legend
    under it ("U.S. ADULT MAN" under a 60 ft bar read as a 60-foot man). The bar carries its name, alone (review G7:
    the heading states its figure), over it; the landmark's legend stands under the landmark, right of the bar."""
    import numpy as np
    from src import graphics
    from tests.test_r4_graphics_2026_11_02 import _render
    fact = dict(COLOSSI, value=19, subject="The Colossi of Memnon")   # the person (from 20 ft, the Rushmore head)
    st = _render(monkeypatch, lambda: graphics.render_scale(fact, tmp_path / "s.mp4", 1080, 1920), fps=1)
    rows = dict(st["plates"])
    assert rows.get("subject_name") is not None and rows["subject_name"].text == "COLOSSI OF MEMNON"
    assert "block_label" not in rows
    frame = np.asarray(st["frames"][-1]).astype(int)
    band = frame[int(frame.shape[0] * 0.3):int(frame.shape[0] * 0.48)]   # under the heading, over the ground
    ys, xs = np.nonzero(np.abs(band - np.array(graphics.brand.GOLD)).sum(axis=2) < 40)
    bar = (xs.min(), ys.min() + int(frame.shape[0] * 0.3), xs.max())                  # the gold bar: left, top, right
    name = rows["subject_name"].box
    assert name[3] < bar[1] and name[0] < bar[2] and name[2] > bar[0]                 # the name over its bar
    legend = [p for n, p in st["plates"] if n.startswith("ref_name")]
    assert legend and "ADULT MAN" in " ".join(p.text for p in legend)
    assert min(p.box[0] for p in legend) > bar[2] - 10                                # not under the bar


@pytest.mark.parametrize(("fact", "name"), [
    ({"value": 138.0, "unit": "ft", "dimension": "length", "subject": "Unfinished obelisk", "approximate": True},
     "UNFINISHED OBELISK"),
    ({"value": 330, "unit": "ft", "dimension": "height", "subject": "Lighthouse of Alexandria (Pharos)",
      "approximate": True}, "LIGHTHOUSE OF ALEXANDRIA")], ids=["aswan-length", "pharos-long-name"])
def test_every_9x16_bar_is_named_a_lengths_and_a_long_names_too(monkeypatch, tmp_path, fact, name):
    """Review G2 (lander ruling: every bar is named, lengths included): a lying bar was never named and a name over
    28 characters was dropped without a record ("Lighthouse of Alexandria (Pharos)"). The name drops its bracketed
    aside and takes one to three lines; only where no form fits is it recorded."""
    from src import graphics
    from tests.test_r4_graphics_2026_11_02 import _render
    st = _render(monkeypatch, lambda: graphics.render_scale(fact, tmp_path / "s.mp4", 1080, 1920), fps=1)
    lines = [p.text for n, p in st["plates"] if n.startswith("subject_name")]
    assert " ".join(lines) == name and "block_label" not in dict(st["plates"]), (lines, st["omitted"])


def test_an_axis_figure_and_its_tick_keep_clear_of_the_landmarks_words(monkeypatch, tmp_path):
    """Review G8: with Liberty excluded, Kailasa (107 ft) was drawn against Elizabeth Tower, and the axis "300" kept
    its own box 6 px clear of the legend while its tick ran into "ELIZABETH TOWER". A figure and its tick (ruler
    figures stand 14 px left of the tick, which runs 24 px past them) keep SCALE_TEXT_GAP from the landmark's words.
    rc85 comparators (Elizabeth Tower dropped): the 178 ft mausoleum with Liberty excluded, against the pyramid."""
    from src import graphics
    from tests.test_r4_graphics_2026_11_02 import _render
    fact = {"value": 178.0, "unit": "ft", "dimension": "height", "subject": "Mausoleum of Mohammed Adil Shah",
            "approximate": False, "excluded_references": ["R_LIBERTY"]}
    st = _render(monkeypatch, lambda: graphics.render_scale(fact, tmp_path / "s.mp4", 1080, 1920), fps=1)
    words = [p.box for n, p in st["plates"] if n.startswith(("ref_label", "ref_note", "ref_name"))]
    assert words and any("PYRAMID" in p.text for n, p in st["plates"] if n.startswith(("ref_", "ref")))
    for n, p in st["plates"]:
        if n.startswith("ruler"):
            reach = (p.box[0], p.box[1], p.box[2] + 24, p.box[3])
            clear = graphics.LayoutConstraintSolver.boxes_intersect
            assert not any(clear(reach, b, graphics.SCALE_TEXT_GAP) for b in words), (p.text, p.box, words)


def _gap(a, b) -> float:
    """The clear air between two boxes: the larger of their horizontal and vertical separations (0 where they touch)."""
    return max(0.0, b[0] - a[2], a[0] - b[2], b[1] - a[3], a[1] - b[3])


@pytest.mark.parametrize(("fact", "narration", "name"), [
    ({"value": 330, "unit": "ft", "dimension": "height", "subject": "Lighthouse of Alexandria (Pharos)",
      "approximate": True}, "The Lighthouse of Alexandria rose about 330 feet.", "LIGHTHOUSE OF ALEXANDRIA"),
    ({"value": 178.0, "unit": "ft", "dimension": "height", "subject": "Mausoleum of Mohammed Adil Shah",
      "approximate": True}, "The interior hall forms a single chamber measuring roughly 135.5 feet (41.3 meters) "
     "across and 178 feet (54 meters) in height from the floor to the dome's apex.",
     "MAUSOLEUM OF MOHAMMED ADIL SHAH")],
    ids=["pharos-330ft", "gol-gumbaz-178ft"])
def test_a_bars_name_keeps_clear_of_every_axis_tick_and_figure(monkeypatch, tmp_path, fact, narration, name):
    """Review H1 (r5): the name sat about 8 px from an axis tick's dash, so it read as the tick's value ("400 -
    LIGHTHOUSE OF ALEXANDRIA" over a 330 ft bar, "200 - OF MOHAMMED" over 178 ft). Every axis figure, its box run on
    to the tick's end (rule_x + 10; figures stand 14 px left of the tick, which runs 24 px past them), keeps
    SCALE_TEXT_GAP from every line of the name; the name is drawn whole, never dropped for a tick."""
    from src import graphics
    from tests.test_r4_graphics_2026_11_02 import _render
    st = _render(monkeypatch, lambda: graphics.render_scale(fact, tmp_path / "s.mp4", 1080, 1920,
                                                            narration=narration), fps=1)
    lines = [p for n, p in st["plates"] if n.startswith("subject_name")]
    assert " ".join(p.text for p in lines) == name, ([p.text for p in lines], st["omitted"])
    rulers = [p for n, p in st["plates"] if n.startswith("ruler")]
    assert len(rulers) >= 2
    tick_end = max(p.box[2] for p in rulers) + 24
    gaps = [(_gap(ln.box, (r.box[0], r.box[1], max(r.box[2], tick_end), r.box[3])), r.text, ln.text)
            for ln in lines for r in rulers]
    assert min(gaps)[0] >= graphics.SCALE_TEXT_GAP, sorted(gaps)[:3]


def test_a_two_or_three_line_name_over_the_taller_bar_is_drawn(monkeypatch, tmp_path):
    """Review H2 (r5): the layout reserved one name line over the bar, so a name needing two or three lines over a
    subject taller than its comparison always dropped (the Colossi's 4 m pedestal against the person). The room over
    the bar is the name's own stack."""
    from src import graphics
    from tests.test_r4_graphics_2026_11_02 import _render
    fact = {"value": 4.0, "unit": "m", "dimension": "height", "subject": "pedestal of the Colossi of Memnon",
            "approximate": False}
    narration = ("Reaching a total height of 18 meters including their 4-meter pedestals, each colossus weighs an "
                 "estimated 720 tons.")
    st = _render(monkeypatch, lambda: graphics.render_scale(fact, tmp_path / "s.mp4", 1080, 1920,
                                                            narration=narration), fps=1)
    lines = [p.text for n, p in st["plates"] if n.startswith("subject_name")]
    assert " ".join(lines) == "PEDESTAL OF THE COLOSSI OF MEMNON", (lines, st["omitted"])
    assert not [r for r in st["omitted"] if "subject's name" in json.dumps(r, default=str)]
