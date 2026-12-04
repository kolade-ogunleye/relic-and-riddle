"""The hook and reveal draw each photograph's credit on the frame. The recorded NASA photograph in the Richat
reveal is public domain and now takes a courtesy credit under FZ-STORY (2026-12-04)."""
import json

import numpy as np
import pytest
from PIL import Image

from src import subject_region as sr
from src.multi_format import MultiFormatGenerator, story_credit, story_credit_report

SLIDE = {"kicker": "EIGHTEEN STOREYS DOWN", "line1": "A CITY", "line2": "UNDER THE FIELDS",
         "body": "Stone doors a metre wide rolled shut from the inside."}
BY = {"title": "File:Rolling stone door Derinkuyu.jpg", "artist": "Arian Zwegers", "license": "CC BY 2.0",
      "license_url": "https://creativecommons.org/licenses/by/2.0/", "attribution_required": True,
      "source_url": "https://commons.wikimedia.org/wiki/File:Rolling_stone_door_Derinkuyu.jpg"}
# the shape of the two reveals' photograph's record (development credits.json, 19_commons.jpg)
PD = {"title": "File:Richat Structure ISS030-E-12516.jpg", "artist": "NASA", "license": "Public domain",
      "license_url": "", "attribution_required": False, "categories": ["PD NASA"],
      "source_url": "https://commons.wikimedia.org/wiki/File:Richat_Structure_ISS030-E-12516.jpg"}


def _photos(tmp_path):
    """Two files with the same pixels (a 3:2 photograph, as the reveals'), one CC BY and one public domain."""
    folder = tmp_path / "topic"
    folder.mkdir(exist_ok=True)
    rng = np.random.default_rng(5)
    px = (rng.random((1200, 1800, 3)) * 120 + 60).astype("uint8")
    for name in ("by.jpg", "pd.jpg"):
        Image.fromarray(px).save(folder / name, quality=95)
    (folder / "credits.json").write_text(json.dumps({"reviewed": True, "images": [
        dict(BY, file="by.jpg"), dict(PD, file="pd.jpg")]}), encoding="utf-8")
    return folder / "by.jpg", folder / "pd.jpg"


@pytest.mark.parametrize("index", [0, 1])                        # the hook and the reveal (no third frame, QF-80)
def test_every_story_frame_that_draws_a_photo_carries_the_credit_its_licence_asks_for(tmp_path, index):
    sr.clear_cache()
    by, pd = _photos(tmp_path)
    gen = MultiFormatGenerator()
    im_by, lay_by = gen._render_story_frame(by, SLIDE, index, 2, {})
    im_pd, lay_pd = gen._render_story_frame(pd, SLIDE, index, 2, {})
    assert lay_by.meta["zones"]["mode"] == "zoned"                # the shipped path for an unreviewed photograph
    credit = lay_by.meta["photo_credit"]
    assert credit["required"] and credit["complete"] and credit["lines"] == story_credit(by)["lines"]
    assert [e["box"] for e in lay_by.elements if e["name"] == "photo_credit"] == [list(credit["box"])]
    # The light glyphs must be visible inside the credit box on the rendered ink zone.
    box = tuple(round(v) for v in credit["box"])
    a = np.asarray(im_by.convert("L").crop(box), dtype=np.int16)
    assert (a > 100).mean() > 0.01                                  # the ink zone reads 24, the glyphs 177
    courtesy = lay_pd.meta["photo_credit"]
    assert not courtesy["required"] and courtesy["drawn"] == ["Photo: NASA"]
    assert [e["box"] for e in lay_pd.elements if e["name"] == "photo_credit"] == [courtesy["box"]]
    assert (np.asarray(im_pd.convert("L").crop(tuple(courtesy["box"]))) > 100).mean() > 0.01
    sr.clear_cache()


def test_the_release_gate_holds_a_sequence_whose_photo_frame_lost_its_credit(tmp_path):
    sr.clear_cache()
    by, pd = _photos(tmp_path)
    gen = MultiFormatGenerator()
    gen._match_photos = lambda cards, stills: [by, pd]
    payload = {"title": "Derinkuyu", "narration_script": "x", "first_comment": "?", "hashtags": ["#x"],
               "story_slides": [SLIDE, dict(SLIDE, kicker="THE REVEAL")], "poll": {}}
    frames = gen.generate_story_sequence(by, payload, tmp_path / "run", scene_images=[by, pd])
    report = story_credit_report(frames)
    assert report["problems"] == [] and [c["frame"] for c in report["credited"]] == [f.name for f in frames]
    layout_file = frames[0].parent / "layout.json"
    layout = json.loads(layout_file.read_text(encoding="utf-8"))
    layout[1]["photo_credit"] = dict(layout[1]["photo_credit"], lines=[])  # the reveal drawn without its credit
    layout_file.write_text(json.dumps(layout), encoding="utf-8")
    problems = story_credit_report(frames)["problems"]
    assert len(problems) == 1 and problems[0].startswith(frames[1].name)
    # A planned credit alone cannot clear release. Keep the hook's metadata and remove its actual drawn element.
    from src import still_layout
    side = still_layout.sidecar(frames[0])
    layouts = json.loads(side.read_text(encoding="utf-8"))
    hook = layouts[frames[0].name]
    hook["elements"] = [e for e in hook["elements"] if e["name"] != "photo_credit"]
    side.write_text(json.dumps(layouts), encoding="utf-8")
    assert any(frames[0].name in p and "no drawn photo credit" in p for p in story_credit_report(frames)["problems"])
    sr.clear_cache()
