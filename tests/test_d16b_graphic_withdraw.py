"""D-16b (lander ruling, 2026-12-08): an optional graphic never blocks a release on its own.

The Nazca dev run (run_nazca_lines_runway_paradox_1796698298) ended with one major video-check finding, on the map
at beat 2. The planner locks the map to the beat that names the place (scene_planner.lock_narrative_graphics), so
every re-plan put it back; D-16 then stopped the loop before an identical render and the release stayed blocked.
Now the stop withdraws such a graphic from the run, the beat shows its own photo, and that pass renders (never an
extra pass); a resume keeps the withdrawal, a Regenerate (a new run folder) offers the graphic again.

The beats and the finding are that run's own (its first four lines; its qa_report.json). The stage is the real render
loop offline (tests/test_d16_graphic_repair._stage): planner, picture look and video check are stand-ins.
"""
import json

from src import graphic_repair
from src.models import QAIssue, QAReport

from tests.test_d16_graphic_repair import _photos, _stage

NAZCA = ("How did ancient builders draw massive figures before flight existed?",
         "Across the arid Nazca Desert in southern Peru,",
         "cultures created vast geoglyphs between 500 BC and 500 AD.",
         "Archaeological surveys describe the complex as covering anywhere from 50 square")
FINDING = ("The map scale is mathematically contradictory: 200 km is depicted as equal to 60 miles, but 200 km is "
           "approximately 124 miles (or 60 miles is around 97 km).")
TIMELINE_FINDING = "The timeline graphic shows 500 BC after 500 AD, the wrong way round for this beat."
RECORD = "graphic_withdrawals.json"   # the run folder's record (graphic_repair.WITHDRAWALS_FILE)


def _withdrawn(run):
    """The clips the run folder's record lists ([] without one)."""
    path = run / RECORD
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []


def _flag(beat, text, severity="major"):
    return QAReport(summary="", issues=[QAIssue(beat=beat, severity=severity, issue=text)])


def _locked(photos, offered=None):
    """The planner as the lock makes it: the map on beat 2 and the timeline on beat 3 whenever they are offered
    (Nazca's own plan); `offered` collects the clips each plan was offered."""
    hook, plateau, scraped, stakes = photos

    def plan(media, feedback):
        names = {m.name: m for m in media}
        if offered is not None:
            offered.append(sorted(n for n in names if n.startswith("graphic_")))
        return [hook, names.get("graphic_map.mp4", plateau), names.get("graphic_timeline.mp4", scraped), stakes]
    return plan


def _names(render):
    return [name for name, _sha in render]


def test_a_flagged_locked_map_is_withdrawn_and_its_beat_shows_its_photo_in_one_more_render(
        db, monkeypatch, tmp_path, curated_payload):
    """Base stopped after one render with the map still on beat 2 (blocked). Now: the map is withdrawn, the second
    render shows beat 2's photo, and the run folder records the withdrawal."""
    photos = _photos(tmp_path)
    payload = dict(curated_payload, caption="Story.")
    renders = _stage(db, monkeypatch, tmp_path, payload, photos, _locked(photos), [_flag(2, FINDING)], lines=NAZCA)
    assert len(renders) == 2                                           # one more render than base, not more
    assert _names(renders[0])[1] == "graphic_map.mp4"
    assert _names(renders[1]) == ["desert_wide.jpg", "plateau_aerial.jpg", "scraped_ground.jpg", "wooden_stake.jpg"]
    rows = json.loads((tmp_path / "run" / RECORD).read_text(encoding="utf-8"))
    assert [(r["clip"], r["beat"], r["span"], r["severity"], r["shown"]) for r in rows] == [
        ("graphic_map", 2, [3.0, 6.0], "major", "photo")]
    acts = [a for a in payload["self_healing_actions"] if a.get("withdrawn_graphics")]
    assert acts and acts[0]["attempt"] == 2
    assert not any(a.get("stopped") for a in payload["self_healing_actions"])
    assert payload["video_check"]["issues"] == []                      # the release is no longer held by the map


def test_each_withdrawal_renders_within_the_three_pass_cap(db, monkeypatch, tmp_path, curated_payload):
    """The map flagged on pass 1, the timeline on pass 2: each is withdrawn and its pass renders; three renders in
    all, the loop's cap, never a fourth (base: one render, then the stop)."""
    photos = _photos(tmp_path)
    payload = dict(curated_payload, caption="Story.")
    renders = _stage(db, monkeypatch, tmp_path, payload, photos, _locked(photos),
                     [_flag(2, FINDING), _flag(3, TIMELINE_FINDING), _flag(4, "The photo is blurred and unclear.")],
                     lines=NAZCA, drawn=("map", "timeline"))
    assert len(renders) == 3
    assert _names(renders[1])[1:3] == ["plateau_aerial.jpg", "graphic_timeline.mp4"]
    assert not any(n.startswith("graphic_") for n in _names(renders[2]))
    assert [r["clip"] for r in _withdrawn(tmp_path / "run")] == ["graphic_map", "graphic_timeline"]


def test_no_withdrawal_when_no_real_picture_would_take_the_beat(db, monkeypatch, tmp_path, curated_payload):
    """Withdrawn, the map's beat would show another of our graphics (the timeline), not a photo or footage: nothing
    is withdrawn, the stop stands as before (one render, the card says what could not be changed). Base never tried
    the plan without the map."""
    photos = _photos(tmp_path)
    hook, _plateau, scraped, stakes = photos
    gdir = tmp_path / "run" / "graphics"
    offered = []

    def plan(media, feedback):
        names = {m.name: m for m in media}
        offered.append(sorted(n for n in names if n.startswith("graphic_")))
        return [hook, names.get("graphic_map.mp4", gdir / "graphic_timeline.mp4"), scraped, stakes]
    payload = dict(curated_payload, caption="Story.")
    renders = _stage(db, monkeypatch, tmp_path, payload, photos, plan, [_flag(2, FINDING)], lines=NAZCA,
                     drawn=("map", "timeline"))
    assert ["graphic_timeline.mp4"] in offered                         # the plan without the map was tried
    assert len(renders) == 1 and _names(renders[0])[1] == "graphic_map.mp4"
    assert "Repair stopped: beat 2" in payload["scene_plan_note"] and "withdrawn" not in payload["scene_plan_note"]
    assert not (tmp_path / "run" / RECORD).exists()
    assert not any(a.get("withdrawn_graphics") for a in payload["self_healing_actions"])


def test_withdrawable_needs_a_major_finding_on_our_graphic_and_a_real_picture(tmp_path):
    """Only our graphics go, only for a major (or critical) finding, and never when every candidate is a graphic."""
    the_map, photo = tmp_path / "graphic_map.mp4", tmp_path / "plateau_aerial.jpg"
    major = graphic_repair.Flag(2, the_map, FINDING, "map", 3.0, 6.0, "d", "major")
    minor = graphic_repair.Flag(2, the_map, FINDING, "map", 3.0, 6.0, "d", "minor")
    on_photo = graphic_repair.Flag(3, photo, "The photo is blurred.", None, 6.0, 9.0, "d", "major")
    assert graphic_repair.withdrawable([major, minor, on_photo], [photo, the_map]) == [major]
    assert graphic_repair.withdrawable([major], [the_map, tmp_path / "graphic_timeline.mp4"]) == []
    assert graphic_repair.WITHDRAWALS_FILE == RECORD


def test_the_card_says_plainly_what_was_withdrawn(db, monkeypatch, tmp_path, curated_payload):
    """The review card names the graphic, the beat and the finding in words; no file name, no code."""
    photos = _photos(tmp_path)
    payload = dict(curated_payload, caption="Story.")
    _stage(db, monkeypatch, tmp_path, payload, photos, _locked(photos), [_flag(2, FINDING)], lines=NAZCA)
    note = payload["scene_plan_note"]
    assert (f"🗺 Map withdrawn at beat 2: the video check found “{FINDING}”. The beat shows its photo instead; "
            "a Regenerate offers the map again.") in note
    line = next(n for n in note.splitlines() if "withdrawn" in n)
    assert "graphic_" not in line and ".mp4" not in line and "major" not in line


def test_a_resume_keeps_the_withdrawal(db, monkeypatch, tmp_path, curated_payload):
    """A run resumed in its own folder plans without the withdrawn map from its first pass, and its card still says
    so (base: the map back on beat 2)."""
    photos = _photos(tmp_path)
    run = tmp_path / "run"
    run.mkdir(parents=True, exist_ok=True)
    (run / RECORD).write_text(json.dumps([
        {"clip": "graphic_map", "beat": 2, "span": [3.0, 6.0], "finding": FINDING, "severity": "major",
         "attempt": 2, "shown": "photo"}]), encoding="utf-8")
    offered = []
    payload = dict(curated_payload, caption="Story.")
    renders = _stage(db, monkeypatch, tmp_path, payload, photos, _locked(photos, offered), [], lines=NAZCA)
    assert len(renders) == 1 and "graphic_map.mp4" not in _names(renders[0])
    assert offered and all("graphic_map.mp4" not in o for o in offered)
    assert "Map withdrawn at beat 2" in payload["scene_plan_note"]


def test_a_regenerate_starts_fresh_with_the_graphic_offered_again(db, monkeypatch, tmp_path, curated_payload):
    """Regenerate makes a new run in its own folder (PipelineCoordinator.remake_args: --regenerate-from); the
    withdrawal is the old run's record only, so the new run shows the map on its beat again."""
    photos = _photos(tmp_path)
    first = dict(curated_payload, caption="Story.")
    _stage(db, monkeypatch, tmp_path, first, photos, _locked(photos), [_flag(2, FINDING)], lines=NAZCA)
    assert [r["clip"] for r in _withdrawn(tmp_path / "run")] == ["graphic_map"]
    again = dict(curated_payload, caption="Story.")
    renders = _stage(db, monkeypatch, tmp_path, again, photos, _locked(photos), [], lines=NAZCA,
                     run="run_regenerated", run_id="r_nazca_regenerated")
    assert _names(renders[0])[1] == "graphic_map.mp4"
    assert "withdrawn" not in (again.get("scene_plan_note") or "")
    assert _withdrawn(tmp_path / "run_regenerated") == []


def test_remake_of_a_rejected_run_is_a_new_run(db):
    """Regenerate (and Re-render of a rejected run) is a regeneration into a new run, never a resume in place."""
    from main import PipelineCoordinator
    db.create_run("r_old", "01_topic")
    db.update_run("r_old", "rejected")
    assert PipelineCoordinator(db).remake_args("r_old")[:2] == ["--regenerate-from", "r_old"]
