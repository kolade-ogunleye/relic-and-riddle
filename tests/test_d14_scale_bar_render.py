"""D-14 on drawn maps (slow: real geodata). The Nazca run's place and both frames: the bar written to .scale.json
names each tick with its own label, its labels never meet, it is inside the frame's content box (on 9:16 the Reel
box's text column above the caption band), clear of the map's words, and its figures measure at least
brand.TEXT_CONTRAST on the delivered frame. Every other map or route a test draws is held to the same rules by
tests/conftest.py (scale_bar_layout_checked)."""
import json

import pytest
from omission_ledger import omission_ledger

from src import brand, geo, graphics


_LEDGER = omission_ledger   # autouse: the omission ledger round each test, as make_all opens it

OUADANE = {"lat": 20.931944444444444, "lon": -11.619583333333333, "qid": "Q843127", "country": "Mauritania",
           "label": "Ouadane", "approximate": False}
NAZCA = {"lat": -14.828888888889, "lon": -74.943611111111, "qid": "Q1711521", "country": "Peru", "label": "Nazca",
         "approximate": True, "region": "Nazca", "city": "Nazca"}


@pytest.mark.skipif(not geo.available(), reason="needs the geodata in tools/geo")
@pytest.mark.parametrize(("place", "size"), [(NAZCA, (1080, 1920)), (OUADANE, (1920, 1080))])
def test_the_run_maps_bar_keeps_every_layout_rule(tmp_path, place, size):
    """Nazca 9:16 (the D-14 run) and Ouadane 16:9 (the Richat run's 16:9 map; Nazca's 16:9 map is declined for its
    site name, a separate finding)."""
    out = tmp_path / "m.mp4"
    with graphics.poster_only():
        made = graphics.render_map(place, out, *size, narration="")
    assert made
    rec = json.loads((tmp_path / "m.mp4.scale.json").read_text(encoding="utf-8"))
    if rec.get("omitted"):
        pytest.fail(f"the map drew no scale bar: {rec}")
    assert rec["faults"] == [], rec["faults"]
    assert rec["anchor"] == "ink_end_on_tick"
    labels = rec["labels"]
    assert [lab["side"] for lab in labels] == ["above", "below"][:len(labels)]
    for lab in labels:
        assert abs(lab["box"][2] - lab["tick_x"]) <= 1.0
        assert lab["box"][0] - rec["zero_x"] >= graphics.SCALE_RUN_AIR - 1.0
    tb = graphics.get_text_box(*size)
    b = rec["box"]
    assert tb[0] - 0.5 <= b[0] and b[2] <= tb[2] + 0.5 and tb[1] - 0.5 <= b[1] and b[3] <= tb[3] + 0.5
    contrast = json.loads((tmp_path / "m.mp4.contrast.json").read_text(encoding="utf-8"))
    rows = {e["name"]: e for e in contrast["elements"]}
    for lab in labels:
        row = rows[lab["name"]]
        got = row["graded"] if row.get("graded") is not None else row["drawn"]
        assert got >= brand.TEXT_CONTRAST, (lab["name"], got)
    layout = json.loads((tmp_path / "m.mp4.layout.json").read_text(encoding="utf-8"))
    for key in ("label_box",):
        assert graphics.scale_bar_faults(rec, *size, keep_clear=[tuple(layout[key])]) == []
