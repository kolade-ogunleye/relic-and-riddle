"""
rc87 (dev run 83, 2026-12-21): the release gate held a correct photo as asset_rights needs_review. The colour
balance and text crop caches were keyed by the source's bytes alone, so a run that re-fetched a byte-identical photo
into its own folder reused the copy made from the OTHER run's file, whose lineage names that file; the run's credit
names its own file, so the ledger could not match them. A cache hit now names this very file (lineage.source_key,
lineage.made_from), and a copy recorded from a different photo never lends that photo's rights.
Evidence: docs/reviews/rc87-rights-2026-12-21/.
"""

import hashlib
import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from src import beat_images, colour_balance, credits
from src.credits import sha256_file
from src.lineage import made_from, record_derived, sidecar, source_chain

CC_BY = {"title": "Stone door", "artist": "A. Photographer", "license": "CC BY 4.0",
         "license_url": "https://creativecommons.org/licenses/by/4.0/",
         "source_url": "https://commons.wikimedia.org/wiki/File:Door.jpg"}


@pytest.fixture(autouse=True)
def caches(monkeypatch, tmp_path):
    monkeypatch.setattr(colour_balance, "CACHE_DIR", tmp_path / "cache" / "colour_balance")
    monkeypatch.setattr(beat_images, "TEXT_CROP_DIR", tmp_path / "cache" / "text_crop")
    monkeypatch.setattr("src.config.ASSETS_DIR", tmp_path / "assets")


def _lamp_lit(path: Path, seed: int = 1) -> Path:
    """A lamp-lit stone wall under a yellow-green cast: colour_balance makes a copy of it."""
    rng = np.random.default_rng(seed)
    grey = np.repeat(rng.uniform(40, 140, (96, 96, 1)), 3, axis=2) + rng.normal(0, 4, (96, 96, 3))
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(np.clip(grey * np.array([1.15, 1.2, 0.7]), 0, 255).astype(np.uint8), "RGB").save(path, "JPEG",
                                                                                                    quality=95)
    return path


def _labelled(path: Path, seed: int = 0) -> Path:
    """A photo with a white accession card along its bottom edge: crop_text_band cuts it away."""
    im = Image.new("RGB", (1600, 2400), (200 - seed * 10, 190, 170))
    d = ImageDraw.Draw(im)
    d.ellipse((300, 300, 1300, 1700), fill=(140, 120, 90))
    d.rectangle((528, 2112, 960, 2256), fill=(255, 255, 255))
    path.parent.mkdir(parents=True, exist_ok=True)
    im.save(path, "JPEG", quality=92)
    return path


def _crop(path: Path):
    return beat_images.crop_text_band(path, "bottom", [880, 330, 940, 600])


def _run(tmp_path, name, make, photo="beat02_1.jpg", like=None):
    """A run folder holding `photo` (byte-identical to `like` when given) and its credit, as beat_images records it."""
    run = tmp_path / "output" / name
    run.mkdir(parents=True)
    target = run / photo
    if like is not None:
        target.write_bytes(Path(like).read_bytes())
    else:
        make(target)
    (run / "credits.json").write_text(json.dumps({"reviewed": False, "images": [{**CC_BY, "file": photo}]}),
                                      encoding="utf-8")
    return run, target


def _sources(out):
    return [Path(r["path"]).resolve() for r in source_chain(out) if r.get("kind") != "lineage"]


def _asset(run, item):
    master = run / "master.mp4"
    master.write_bytes(b"x")
    ledger = json.loads(credits.generate_provenance_ledger(run, {"id": "topic_x"}, {}, master, media_items=[item])
                        .read_text(encoding="utf-8"))
    return ledger["assets"][0], ledger["issues"]


@pytest.mark.parametrize("make, prepare", [(_lamp_lit, colour_balance.balanced), (_labelled, _crop)],
                         ids=["colour_balance", "text_crop"])
def test_a_byte_identical_refetch_in_a_new_run_resolves_its_own_rights(tmp_path, make, prepare):
    # Run 83's shape: run A prepared beat02_1.jpg; run B re-fetched the same bytes into its own folder and prepared
    # it after. Before: B got A's copy, lineage naming A's file -> rights unverified (release: needs_review).
    run_a, photo_a = _run(tmp_path, "run_a", make)
    run_b, photo_b = _run(tmp_path, "run_b", make, like=photo_a)
    assert photo_a.read_bytes() == photo_b.read_bytes()
    out_a = prepare(photo_a)
    out_b = prepare(photo_b)
    assert out_a not in (None, photo_a) and out_b not in (None, photo_b)
    assert _sources(out_b) == [photo_b.resolve()]          # this run's file, not the other run's
    assert _sources(out_a) == [photo_a.resolve()]          # and run A's copy still names run A's file
    asset, issues = _asset(run_b, out_b)
    assert asset["rights_status"] == "verified" and asset["license"] == "CC BY 4.0" and not issues
    assert asset["source_paths"] == [str(photo_b.resolve())]
    # The caption's credits follow the same lineage (beat_images.used_credits): B's credit is kept, not dropped.
    credit_b = {**CC_BY, "file": str(photo_b)}
    assert beat_images.used_credits([out_b], [credit_b]) == [credit_b]
    # Run A, rendered again after B, still resolves its own rights.
    asset_a, issues_a = _asset(run_a, prepare(photo_a))
    assert asset_a["rights_status"] == "verified" and not issues_a


@pytest.mark.parametrize("make, prepare", [(_lamp_lit, colour_balance.balanced), (_labelled, _crop)],
                         ids=["colour_balance", "text_crop"])
def test_a_cached_copy_recorded_from_another_photo_is_never_reused(tmp_path, make, prepare):
    # A copy in this photo's cache folder whose (valid) lineage names a DIFFERENT photo is made again from this one,
    # never returned: its record would credit the other photo. Before: any intact chain was reused as it was.
    photo = make(tmp_path / "pool" / "07_commons.jpg")
    other = make(tmp_path / "elsewhere" / "07_commons.jpg", seed=9)
    assert photo.read_bytes() != other.read_bytes()
    out = prepare(photo)
    record_derived(out, [other], "stale", {})               # a stale record naming the other photo
    assert _sources(out) == [other.resolve()]
    again = prepare(photo)
    assert _sources(again) == [photo.resolve()] and made_from(again, photo)


def test_a_copy_drawn_from_a_different_photo_never_passes_the_ledger(tmp_path):
    # No false pass: the run credits its own beat02_1.jpg, but the picture's lineage names a different photo
    # (another run's beat02_1.jpg, other bytes). Its rights stay unverified, before and after.
    run_a, photo_a = _run(tmp_path, "run_a", _lamp_lit)
    run_b, photo_b = _run(tmp_path, "run_b", lambda p: _lamp_lit(p, seed=5))
    assert photo_a.read_bytes() != photo_b.read_bytes()
    copy = tmp_path / "cache" / "colour_balance" / "x" / "beat02_1.png"
    copy.parent.mkdir(parents=True)
    Image.open(photo_a).save(copy, "PNG")
    record_derived(copy, [photo_a], colour_balance.OPERATION, {})
    asset, _ = _asset(run_b, copy)
    assert asset["rights_status"] == "unverified" and asset["license"] is None


# ---------------------------------------------------------------- fix round 1 (review F1): copies made before rc87

def _pre_rc87(make, photo: Path, recorded_from: Path) -> Path:
    """A copy as 0c5bb150 left it: in the folder its content-only key named (written out here as that commit had
    it, not through lineage.legacy_key), its lineage naming `recorded_from`."""
    sha = sha256_file(photo)
    if make is _lamp_lit:
        key, folder, op = f"{sha}|v{colour_balance.VERSION}", colour_balance.CACHE_DIR, colour_balance.OPERATION
    else:
        key, folder, op = f"{sha}|bottom|324", beat_images.TEXT_CROP_DIR, "text_crop"   # 13.5% of 2400 px
    out = folder / hashlib.sha256(key.encode()).hexdigest()[:16] / photo.with_suffix(".png").name
    out.parent.mkdir(parents=True)
    settings = {}
    with Image.open(photo) as original:
        if make is _labelled:  # rc86 kept the declared rectangle and its actual pixels
            area = (0, 0, original.width, original.height - 324)
            original.crop(area).convert("RGB").save(out, "PNG")
            settings = {"edge": "bottom", "fraction": 0.135, "text_box": [880, 330, 940, 600],
                        "pixels": list(area)}
        else:
            original.save(out, "PNG")
    record_derived(out, [recorded_from], op, settings)
    return out


@pytest.mark.parametrize("make, prepare", [(_lamp_lit, colour_balance.balanced), (_labelled, _crop)],
                         ids=["colour_balance", "text_crop"])
def test_a_copy_made_before_rc87_from_this_file_keeps_its_path(tmp_path, make, prepare):
    photo = make(tmp_path / "assets" / "topic_x" / "07_commons.jpg")
    legacy = _pre_rc87(make, photo, photo)
    assert prepare(photo) == legacy and made_from(legacy, photo)
    assert [p.parent for p in legacy.parent.parent.glob("*/*.png")] == [legacy.parent]   # no second copy made


def test_untrimmed_copy_with_the_right_filename_and_source_does_not_hide_the_label(tmp_path):
    photo = _labelled(tmp_path / "assets" / "topic_x" / "07_commons.jpg")
    legacy = _pre_rc87(_labelled, photo, photo)
    with Image.open(photo) as original:
        original.save(legacy, "PNG")
    record_derived(legacy, [photo], "text_crop", {"pixels": [0, 0, 1600, 2076]})
    assert made_from(legacy, photo)
    assert _crop(photo) is None


@pytest.mark.parametrize("make, prepare", [(_lamp_lit, colour_balance.balanced), (_labelled, _crop)],
                         ids=["colour_balance", "text_crop"])
def test_a_copy_made_before_rc87_from_another_file_is_not_reused(tmp_path, make, prepare):
    # Run 83 itself: the pre-rc87 copy was made from another run's byte-identical file. No false pass.
    _, photo_a = _run(tmp_path, "run_a", make)
    run_b, photo_b = _run(tmp_path, "run_b", make, like=photo_a)
    legacy = _pre_rc87(make, photo_b, photo_a)
    out = prepare(photo_b)
    assert out != legacy and _sources(out) == [photo_b.resolve()] and _sources(legacy) == [photo_a.resolve()]
    asset, issues = _asset(run_b, out)
    assert asset["rights_status"] == "verified" and not issues


def test_a_run_made_before_rc87_keeps_its_paid_motion_clip_on_a_re_render(tmp_path, monkeypatch):
    # Review F1 (deploy_miss.py): the AI-motion memo is keyed by the prepared photo's path. A re-render after install
    # must place the clip the earlier run paid for, not buy a new one (fix round 0: the path moved, nothing placed).
    from src import motion
    photo = _lamp_lit(tmp_path / "assets" / "topic_x" / "07_commons.jpg")
    prepared_then = _pre_rc87(_lamp_lit, photo, photo)
    clip = tmp_path / "output" / "run_x" / "motion" / "motion_01.mp4"
    clip.parent.mkdir(parents=True)
    clip.write_bytes(b"paid clip")
    monkeypatch.setattr(motion, "animatable", lambda p: True)
    scenes, placed = motion._reuse([colour_balance.balanced(photo)], {str(prepared_then): (clip, "kling")})
    assert placed == ["kling"] and scenes == [clip]


def test_made_from_names_this_path_and_these_bytes_only(tmp_path):
    photo = _lamp_lit(tmp_path / "a" / "p.jpg")
    twin = tmp_path / "b" / "p.jpg"
    twin.parent.mkdir()
    twin.write_bytes(photo.read_bytes())
    out = colour_balance.balanced(photo)
    assert made_from(out, photo) and not made_from(out, twin)        # identical bytes elsewhere: not this file
    assert not made_from(photo, photo)                               # no lineage record: nothing to reuse
    photo.write_bytes(_lamp_lit(tmp_path / "c" / "q.jpg", seed=3).read_bytes())
    assert not made_from(out, photo)                                 # its source changed since
    sidecar(out).write_text("{", encoding="utf-8")
    assert not made_from(out, twin)                                  # an unreadable record is never a hit
