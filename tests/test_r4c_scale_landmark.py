"""r4 fixes C, item 1(a): a landmark the video check found misread on the scale graphic is not drawn again.

Production 2026-12-19, run_singing_colossi_of_memnon_1797694835 (blocked at release): the video check flagged beat 3,
graphic_scale.mp4: "labels the comparison figure as 'Mount Rushmore Head 60 FEET' while displaying a stylized Moai
head". The landmark is chosen from the height alone (60 ft: the Rushmore head), so the re-plan drew the same graphic
and the repair stopped ("the next plan showed the same graphic"). The finding now excludes the landmark for the run
(the payload's scale_fact) and the graphic is drawn again in place against the next landmark that fits, or the person.

The stage is the real render loop offline (tests/test_d16_graphic_repair._setup), with a scale graphic whose bytes
are the landmark it is drawn against.
"""
from pathlib import Path

from PIL import Image

from src import graphic_repair, reference_facts
from src.graphic_repair import Flag
from src.models import QAIssue, QAReport

from tests.test_d16_graphic_repair import _photos, _setup

COLOSSI = {"value": 60, "unit": "ft", "dimension": "height", "subject": "Colossi of Memnon", "approximate": False}
FINDING = ("The scale graphic labels the comparison figure as 'Mount Rushmore Head 60 FEET' while displaying a "
           "stylized Moai head.")
LINES = ("Two stone giants have sat beside the Nile for 3,400 years.",
         "They guard the ruins of a vanished temple near Luxor.",
         "Each colossus stands about 60 feet tall.",
         "Travellers once heard one of them sing at dawn.")


def _flag(beat, text, severity):
    return QAReport(summary="", issues=[QAIssue(beat=beat, severity=severity, issue=text)])


def _drawn_scale(monkeypatch, drawn_against):
    """make_all's stand-in: the scale graphic's bytes name the landmark the payload's fact selects now."""
    import main

    def make_all(payload, topic, work_dir, **k):
        if k.get("retime"):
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
    payload = dict(curated_payload, caption="Story.", scale_fact=dict(COLOSSI))
    drawn: list = []
    plan = _scale_always(photos, tmp_path / "run") if planner == "always" else _scale_locked(photos)
    coord, renders, start = _setup(db, monkeypatch, tmp_path, photos, plan, [_flag(3, FINDING, "major")],
                                   lines=LINES)
    _drawn_scale(monkeypatch, drawn)
    db.create_run("r_colossi", "01_topic")
    start(payload, tmp_path / "run", "r_colossi")
    return payload, renders, drawn


def test_a_misread_landmark_is_excluded_and_the_beat_is_drawn_again(db, monkeypatch, tmp_path, curated_payload):
    """Base: one render, then "Repair stopped ... the next plan showed the same graphic". Now the Rushmore head is
    excluded for the run and the second render shows the scale graphic drawn against the person."""
    payload, renders, drawn = _run(db, monkeypatch, tmp_path, curated_payload, "always")
    assert len(renders) == 2
    assert [name for name, _sha in renders[1]][2] == "graphic_scale.mp4"
    assert renders[0][2][1] != renders[1][2][1]                        # its bytes changed: the span did
    assert drawn == [("R_RUSHMORE_HEAD", []), ("R_US_HEIGHT", ["scale"])]
    assert payload["scale_fact"]["excluded_references"] == ["R_RUSHMORE_HEAD"]
    rows = [r for a in payload["self_healing_actions"] for r in a.get("landmark_excluded") or []]
    assert rows == [{"beat": 3, "excluded": "Mount Rushmore head (Washington)", "finding": FINDING,
                     "drawn": "U.S. adult man (2021-23 mean)"}]
    assert not any(a.get("stopped") for a in payload["self_healing_actions"])
    assert "Repair stopped" not in (payload.get("scene_plan_note") or "")


def test_a_major_misread_redraws_the_graphic_rather_than_withdrawing_it(db, monkeypatch, tmp_path,
                                                                         curated_payload):
    """Base withdrew the scale graphic for a major finding (D-16b) when a photo could take the beat; now the beat keeps
    its size comparison, drawn against a landmark that is not misread."""
    payload, renders, _drawn = _run(db, monkeypatch, tmp_path, curated_payload, "locked")
    assert len(renders) == 2 and [name for name, _sha in renders[1]][2] == "graphic_scale.mp4"
    assert not (tmp_path / "run" / graphic_repair.WITHDRAWALS_FILE).exists()


def test_the_person_stands_in_only_where_it_reads_and_nothing_when_no_landmark_fits():
    fact = dict(COLOSSI, excluded_references=["R_RUSHMORE_HEAD"])
    assert reference_facts.selected_reference(dict(COLOSSI))["id"] == "R_RUSHMORE_HEAD"
    assert reference_facts.selected_reference(fact)["id"] == "R_US_HEIGHT"          # 10.4 times
    assert reference_facts.selected_reference(dict(fact, value=90)) is None          # 15.7 times: none reads
    assert reference_facts.selected_reference(dict(fact, value=120))["id"] == "R_LIBERTY"   # the next that fits
    assert reference_facts.selected_reference(dict(COLOSSI, excluded_references=["R_RUSHMORE_HEAD", "R_US_HEIGHT"])) \
        is None


def test_only_a_finding_that_names_the_drawn_landmark_excludes_it(tmp_path):
    clip = tmp_path / "graphic_scale.mp4"
    clip.write_bytes(b"x")

    def flag(text, source=clip):
        return Flag(3, source, text, graphic_repair.graphic_name(source), 6.0, 9.0, "d", "major")
    assert graphic_repair.misread_landmarks([flag(FINDING)], COLOSSI)[0]["id"] == "R_RUSHMORE_HEAD"
    assert graphic_repair.misread_landmarks([flag("George Washington's head reads as a Moai.")], COLOSSI)
    assert not graphic_repair.misread_landmarks([flag("The gold block reads as an office tower.")], COLOSSI)
    assert not graphic_repair.misread_landmarks([flag(FINDING, tmp_path / "temple.jpg")], COLOSSI)
    assert not graphic_repair.misread_landmarks([flag(FINDING)], dict(COLOSSI, value=3000))   # no landmark drawn


def test_a_failed_redraw_keeps_the_landmark_and_says_why():
    payload = {"scale_fact": dict(COLOSSI)}
    clip = Path("graphic_scale.mp4")
    found = [Flag(3, clip, FINDING, "scale", 6.0, 9.0, "d", "major")]
    rows = graphic_repair.exclude_misread_landmarks(found, payload, lambda: [])
    assert rows[0]["kept"].startswith("the drawing against U.S. adult man") and "excluded_references" not in \
        payload["scale_fact"]
    payload = {"scale_fact": dict(COLOSSI, value=90)}
    rows = graphic_repair.exclude_misread_landmarks(found, payload, lambda: [clip])
    assert rows[0]["kept"] == "no other landmark fits the subject" and "excluded_references" not in \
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


def test_the_scale_still_is_judged_before_the_render_and_a_misread_landmark_redrawn(monkeypatch, tmp_path):
    """r4 fixes C, item 1(c): the scale graphic's still goes to the video check (its prompt, tag and 768 px frame) as
    soon as it is drawn; a finding naming the landmark excludes it and draws the graphic again before any render."""
    import main
    from src import video_qa
    still = tmp_path / "graphics" / "graphic_scale.jpg"
    still.parent.mkdir()
    Image.new("RGB", (48, 48)).save(still)
    payload = {"scale_fact": dict(COLOSSI), "narration_script": " ".join(LINES)}
    asked, redrawn = [], []

    def judge(path, line):
        asked.append((Path(path).name, line))
        return _flag(1, FINDING, "major")
    monkeypatch.setattr(video_qa, "review_scale_still", judge, raising=False)
    coord = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    monkeypatch.setattr(coord, "_redraw_scale", lambda *a: redrawn.append(
        reference_facts.selected_reference(payload["scale_fact"])["id"]) or [still.with_suffix(".mp4")],
        raising=False)
    rows = coord._early_scale_check(payload, {}, tmp_path, None, {}, None)
    assert asked == [("graphic_scale.jpg", "Each colossus stands about 60 feet tall.")]
    assert payload["scale_fact"]["excluded_references"] == ["R_RUSHMORE_HEAD"]
    assert redrawn and redrawn[0] != "R_RUSHMORE_HEAD"
    assert rows and payload["self_healing_actions"][-1] == {"attempt": 0, "before_render": True,
                                                             "landmark_excluded": rows}
    # a clean still, or a checker that cannot run, changes nothing
    clean = {"scale_fact": dict(COLOSSI), "narration_script": " ".join(LINES)}
    monkeypatch.setattr(video_qa, "review_scale_still", lambda *a: None)
    assert coord._early_scale_check(clean, {}, tmp_path, None, {}, None) == []
    assert "excluded_references" not in clean["scale_fact"] and "self_healing_actions" not in clean


def test_the_early_check_asks_with_the_line_that_states_the_figure():
    from src import video_qa
    assert video_qa.scale_line({"scale_fact": {"value": 2.8, "unit": "m", "subject": "Gate of the Sun"},
                                "narration_script": "It is 1,500 years old. The gate stands 2.8 meters tall."}) \
        == "The gate stands 2.8 meters tall."
    assert video_qa.scale_line({"scale_fact": {"value": 60, "unit": "ft", "subject": "Colossi"},
                                "narration_script": "They are 160 years old."}) == "Colossi 60 ft"
