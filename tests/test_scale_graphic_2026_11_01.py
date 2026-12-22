"""The 9:16 scale graphic (2026-11-01): the landmark's silhouette to true proportion, one line of meaning, every
line at a measured contrast inside the Reel text box."""

import json
from pathlib import Path

import pytest

from src import graphics
from omission_ledger import omission_ledger  # noqa: F401  (autouse: the ledger round each test, as make_all)

needs_ffmpeg = pytest.mark.skipif(not __import__("shutil").which("ffmpeg"), reason="ffmpeg not installed")


def _record(out: Path) -> dict:
    return json.loads(Path(str(out) + graphics.CONTRAST_SIDECAR).read_text(encoding="utf-8"))


@needs_ffmpeg
@pytest.mark.parametrize("fact,first", [
    ({"value": 280.0, "unit": "ft", "dimension": "depth", "subject": "Derinkuyu underground city", "approximate": True},
     "The Statue of Liberty, about 305 ft,"),      # round 4: sentence case (review 2: as its file signs it)
    ({"value": 32.0, "unit": "m", "dimension": "height", "subject": "Kailasa temple monolith", "approximate": True},
     "Kailasa temple monolith: about 32 m."),      # round 4: the subject first; cycle 0 r7 (F12): a metre fact
    #                                                 leads in metres (it read "about 105 ft")
])
def test_scale_says_what_the_comparison_means(tmp_path: Path, monkeypatch, fact, first) -> None:
    monkeypatch.setattr(graphics, "CLIP_SECONDS", 3.5)
    # FX-MOTION round 4 (lander ruling 2026-12-04): the 16:9 deep dive says what the comparison means in its line of
    # meaning; the 9:16 Reel's compact form leaves the sentence to the narration and labels the landmark instead
    wide = _record(graphics.render_scale(fact, tmp_path / "scale_wide.mp4", width=1920, height=1080))
    wide_texts = {e["name"]: e["text"] for e in wide["elements"]}
    # freeze lane A cycle 3: a 32 m subject compares with the nearer sourced landmark (the Statue of Liberty since
    # r4 lander D1 took the Rushmore head out of use), whose sentence goes on after the subject's figure: the subject
    # and its signed figure still lead it
    said = " ".join(t for n, t in sorted(wide_texts.items()) if n.startswith("meaning"))   # its rows, in order
    assert said.startswith(first.rstrip(".,")), said
    out = graphics.render_scale(fact, tmp_path / "scale.mp4")
    rec = _record(out)
    texts = {e["name"]: e["text"] for e in rec["elements"]}
    assert texts["figure"].startswith("ABOUT ")
    # changed pin, r4 fixes C lander D3 (2026-12-19): the subject line stays off the compact form, but its bar is named
    # (subject_name, one or two lines) over its own figure
    assert not [n for n in texts if n.startswith(("meaning", "figure_metric")) or n == "subject"]
    assert any(n.startswith(("ref_label", "ref_name")) for n in texts)   # the landmark labelled on the drawing
    x0, y0, x1, y1 = graphics.get_text_box(1080, 1920)
    for e in rec["elements"]:
        assert e["drawn"] >= 4.5, e
        b = e["box"]
        assert x0 <= b[0] and b[2] <= x1 and y0 <= b[1] and b[3] <= y1, e


def test_depth_wording_when_the_landmark_would_vanish() -> None:
    from PIL import Image, ImageDraw
    d = ImageDraw.Draw(Image.new("RGB", (1080, 1920)))
    assert graphics._silhouette(d, "Great Pyramid (original)", 540, 1000, 300, (180, 180, 180)) == pytest.approx(471)
    # rc85 comparators: the Statue of Liberty is its NPS photo cut-out, its width per px of height the cut-out's own
    assert graphics._silhouette_width("Statue of Liberty (total)") == pytest.approx(0.36, abs=0.005)
