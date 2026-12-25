"""rc91: photos are shown as their source published them (owner's decision, 2026-12-24). Nothing looks for faces to blur
or alters a photo for them, and what releases until rc90 made with blurred copies still loads, posts and resumes
(docs/reviews/rc91-noblur-2026-12-24)."""
import json
import os
import re
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from src import audience, carousel_lazy, colour_balance, motion, retention
from src.lineage import record_derived, sidecar, source_chain

ROOT = Path(__file__).resolve().parents[1]
RETIRED = {"FACE_PRIVACY_ENABLED": "true", "FACE_PRIVACY_SKIN_THRESHOLD": "not-a-number", "FACE_VERIFY_CLOUD": "true",
           "FACE_VERIFY_CLOUD_AMBIGUOUS": "true", "FACE_THOROUGH_CHECK": "maybe"}
STORES = ("audit_log", "audience_", "cache/privacy", "assets/")


def _still(path: Path, seed: int = 1, size: tuple[int, int] = (1600, 2400)) -> Path:
    rng = np.random.default_rng(seed)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(rng.integers(60, 200, (*size[::-1], 3), dtype=np.uint8)).save(path)
    return path


def _blurred(still: Path, cache: Path) -> Path:
    """The copy a release until rc90 made of a still with a visitor in it: its own pixels, under cache/privacy."""
    copy = cache / f"{still.stem}_0123456789abcdef.png"
    copy.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(still) as im:
        im = im.convert("RGB")
        im.paste((128, 110, 100), (10, 10, 40, 40))
        im.save(copy)
    record_derived(copy, [still], "face_blur")
    return copy


# ------------------------------------------------------------------ nothing checks or alters a photo for faces

def test_no_code_setting_or_dependency_of_the_blur_is_left():
    assert not (ROOT / "src" / "privacy.py").exists()
    files = [ROOT / "main.py", ROOT / ".env.example", *(ROOT / "src").glob("*.py"), *(ROOT / "scripts").glob("*.py")]
    gone = re.compile("|".join([*RETIRED, "anonymi[sz]e_", "haarcascade", "FaceDetectorYN\\.", r"import privacy\b",
                                "detect_human_faces"]))
    assert [(p.name, m.group()) for p in files for m in [gone.search(p.read_text(encoding="utf-8"))] if m] == []


def test_a_prepared_still_reaches_the_render_pixel_for_pixel(monkeypatch, tmp_path):
    import main
    monkeypatch.setattr(colour_balance, "CACHE_DIR", tmp_path / "cache" / "colour_balance")
    photos = [_still(tmp_path / f"{i:02d}_commons.jpg", seed=i) for i in (1, 2)]
    before = [p.read_bytes() for p in photos]
    prepared = [main.prepared_still(p) for p in photos]
    scenes, hero, low = main.PipelineCoordinator._prepare_images([*photos, photos[0]], photos[1])
    assert scenes == [prepared[0], prepared[1], prepared[0]] and hero == prepared[1] and low == 0
    for shown, still in zip(scenes, [*prepared, prepared[0]], strict=True):
        with Image.open(shown) as a, Image.open(still) as b:
            assert np.array_equal(np.asarray(a), np.asarray(b))
    assert [p.read_bytes() for p in photos] == before


# ------------------------------------------------------------------ an .env written before rc91

def test_retired_settings_in_an_env_file_do_nothing_and_raise_nothing(tmp_path):
    """Whatever the lines hold (a threshold that is no number stopped the start until rc90), the settings load, the
    start's look at .env says nothing about them, and the file keeps them for a rollback."""
    template = (ROOT / ".env.example").read_text(encoding="utf-8")
    (tmp_path / ".env.example").write_text(template, encoding="utf-8", newline="\n")
    text = template + "".join(f"{k}={v}\n" for k, v in RETIRED.items())
    (tmp_path / ".env").write_text(text, encoding="utf-8", newline="\n")
    drop = set(re.findall(r"^#? ?([A-Z][A-Z0-9_]*)=", template, re.M)) | {*RETIRED, "RELIC_IGNORE_ENV_FILE",
                                                                         "RELIC_ENVIRONMENT"}
    env = {k: v for k, v in os.environ.items() if k not in drop}
    env.update(RELIC_APP_ROOT=str(tmp_path), PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE="1",
               PYTHONIOENCODING="utf-8")
    code = ("import json\nfrom src import config, env_sync\n"
            "print(json.dumps([[n for n in dir(config) if n.startswith('FACE_')], env_sync.sync_on_start()]))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, encoding="utf-8", env=env,
                         cwd=str(tmp_path), timeout=300, check=False)
    assert out.returncode == 0, out.stderr[-1500:]
    names, said = json.loads(out.stdout.strip().splitlines()[-1])
    assert names == [] and not any(k in said for k in RETIRED)
    assert (tmp_path / ".env").read_text(encoding="utf-8") == text


# ------------------------------------------------------------------ a paid motion clip made from a blurred copy

@pytest.fixture
def paid(monkeypatch, tmp_path):
    """(the still, its blurred copy, the earlier run's motion folder, its paid clip); buying a clip fails the test."""
    still = _still(tmp_path / "assets" / "07_commons.jpg", size=(40, 70))
    copy = _blurred(still, tmp_path / "cache" / "privacy")
    work = tmp_path / "run_a" / "motion"
    work.mkdir(parents=True)
    anchor, clip = work / "motion_01_anchor.png", work / "motion_01.mp4"
    Image.new("RGB", (40, 70), "white").save(anchor)
    clip.write_bytes(b"a paid clip")
    motion._record_lineage(copy, anchor, (clip, "kling-3.0"), "kling-3.0")
    clip.with_suffix(".qa.json").write_text(json.dumps({"pass": True, "accepted": True, "gate": motion.GATE_VERSION,
                                                        "sha256": motion._sha256(clip)}), encoding="utf-8")
    monkeypatch.setattr(motion.config, "MEDIA_MONTHLY_BUDGET_USD", 30.0)
    monkeypatch.setattr(motion.config, "MOTION_MAX_CLIPS", 1)
    monkeypatch.setattr(motion, "animate", lambda *a, **k: pytest.fail("the clip was bought again"))
    return still, copy, work, clip


def test_a_resumed_run_uses_its_paid_clip_again(paid, tmp_path):
    still, _copy, work, clip = paid
    other = tmp_path / "beat_02.jpg"
    assert motion.apply(None, [still, other], work, memo={}, allow_paid=True) == ([clip, other], ["kling-3.0"])


def test_a_new_version_carries_the_paid_clip_over(paid, tmp_path):
    still, _copy, work, clip = paid
    new = tmp_path / "run_b" / "motion"
    scenes, used = motion.apply(None, [still], new, memo={}, allow_paid=True, seed_dirs=[work])
    assert scenes == [new / clip.name] and used == ["kling-3.0"]
    assert source_chain(scenes[0])   # its credit still leads back to the photo


def test_the_clip_is_placed_only_on_the_still_its_blurred_copy_was_made_from(paid, tmp_path):
    still, copy, _work, clip = paid
    memo = {str(copy): (clip, "kling-3.0")}
    twin = tmp_path / "assets" / "08_commons.jpg"
    twin.write_bytes(still.read_bytes())   # the same bytes under another record: another credit
    assert motion._reuse([twin], memo) == ([twin], [])
    cropped = _still(tmp_path / "cache" / "crop.png", size=(30, 60))
    record_derived(cropped, [still], "text_crop")
    assert motion._reuse([still], {str(cropped): (clip, "kling-3.0")}) == ([still], [])   # a crop is another picture
    _still(still, seed=9, size=(40, 70))   # the photo was replaced
    assert motion._reuse([still], memo) == ([still], [])


# ------------------------------------------------------------------ bookings and the old copies

def test_a_booked_carousel_is_drawn_from_the_copies_it_was_approved_with(tmp_path):
    copy = _blurred(_still(tmp_path / "assets" / "01_commons.jpg"), tmp_path / "cache" / "privacy")
    before, run_dir = copy.read_bytes(), tmp_path / "run"
    payload = {"carousel_slides": [{"title": "A"}], "narration_script": "n"}
    assert carousel_lazy.plan(run_dir, [copy], payload)["stills"][0]["path"] == str(copy)
    assert carousel_lazy._checked_stills(run_dir, payload) == [copy] and copy.read_bytes() == before


def test_the_cache_clean_up_keeps_an_old_copy_in_use_and_frees_the_rest(tmp_path):
    cache, output = tmp_path / "cache", tmp_path / "output"
    stills = [_still(tmp_path / "assets" / f"0{i}_commons.jpg", seed=i, size=(60, 60)) for i in (1, 2)]
    used, unused = (_blurred(s, cache / "privacy") for s in stills)
    (output / "run_a").mkdir(parents=True)
    plan = json.dumps({"stills": [{"path": str(used)}]})
    (output / "run_a" / "carousel_plan.json").write_text(plan, encoding="utf-8")
    old = time.time() - 90 * 86400
    # a failed run, stopped before its provenance: only its paid clip's lineage names the copy
    still = _still(tmp_path / "assets" / "03_commons.jpg", seed=3, size=(60, 60))
    paid_for = _blurred(still, cache / "privacy")
    work = output / "run_b" / "motion"
    work.mkdir(parents=True)
    anchor, clip = work / "motion_01_anchor.png", work / "motion_01.mp4"
    Image.new("RGB", (6, 6)).save(anchor)
    clip.write_bytes(b"a paid clip")
    motion._record_lineage(paid_for, anchor, (clip, "kling-3.0"), "kling-3.0")
    for p in (cache / "privacy").iterdir():
        os.utime(p, (old, old))
    retention.free_caches(cache, output, 30)
    assert paid_for.is_file() and sidecar(paid_for).is_file()
    assert used.is_file() and sidecar(used).is_file() and not unused.exists()


# ------------------------------------------------------------------ the data map, and the rows it says are pruned

def test_the_cache_clean_up_keeps_every_step_a_paid_clip_was_made_through(tmp_path):
    """A stopped run's clip names its still; the still's own sources go with it, or the clip's lineage breaks."""
    def still(path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (40, 70), "gray").save(path)
        return path
    cache, output = tmp_path / "cache", tmp_path / "output"
    photo = still(tmp_path / "assets/x/01.jpg")
    chain = [photo]
    for name, step in (("upscaled/01.png", "upscale"), ("colour_balance/k/01.png", "colour_balance"),
                       ("privacy/01.png", "face_blur")):
        chain.append(still(cache / name))
        record_derived(chain[-1], [chain[-2]], step)
    spare = still(cache / "upscaled/02.png")
    clip = output / "run_a" / "motion" / "motion_01.mp4"
    clip.parent.mkdir(parents=True)
    clip.write_bytes(b"clip")
    record_derived(clip, [chain[-1]], "motion")
    old = time.time() - 90 * 86400
    for f in cache.rglob("*"):
        if f.is_file():
            os.utime(f, (old, old))
    retention.free_caches(cache, output, 30)
    assert all(f.is_file() for f in chain) and not spare.exists()
    source_chain(clip)   # raises when a step is gone


def test_the_data_map_has_its_four_tables_and_says_how_people_are_treated():
    text = (ROOT / "docs" / "privacy.md").read_text(encoding="utf-8")
    sections = re.split(r"^## ", text, flags=re.MULTILINE)
    tables = {s.splitlines()[0].split(". ", 1)[-1].strip(): s for s in sections if re.match(r"\d\. ", s)}
    assert set(tables) == {"Purpose", "Retention", "Processors", "Deletion"}
    for name, body in tables.items():
        assert "|---|" in body, name
        for store in STORES:
            assert store in body, (name, store)
    people = " ".join(next(s for s in sections if s.startswith("People in photos")).split())
    for said in ("shown as published by their source", "does not clear the rights of the people shown", "Contact line",
                 "Pause the post", "Replace the photo"):
        assert said in people, said


def test_audience_rows_are_pruned_and_not_measured_again(db):
    old = (datetime.now(UTC) - timedelta(days=800)).isoformat()
    audience.ensure_schema(db)
    db.create_run("run_old", "01_topic")
    db.record_publication("01_topic", "run_old", "upload-post", "published", {})
    with db._conn() as conn:
        conn.execute("UPDATE publications SET created_at = ?", (old,))
        conn.execute("INSERT INTO audience_metrics VALUES (?,?,?,?,?,?)",
                     ("run_old", "instagram", "28d", "x", "{}", old))
        conn.execute("INSERT INTO audience_media_ids VALUES (?,?,?,?,?)", ("run_old", "instagram", "1", "x", old))
        conn.execute("INSERT INTO audience_sources VALUES (?,?,?,?,?,?,?)",
                     (old, "run_old", "28d", "instagram", "x", "ok", ""))
    pruned = db.prune_history()
    assert {k: pruned.get(k) for k in ("audience_metrics", "audience_media_ids", "audience_sources")} == {
        "audience_metrics": 1, "audience_media_ids": 1, "audience_sources": 1}
    assert audience.due_snapshots(db) == []  # a pruned post is not measured again
