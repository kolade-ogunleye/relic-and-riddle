"""rc97: a carousel slide that shows the run's own map needs no photo credit.

Production, 2026-12-26: the Colossi carousel was held at its slot, because its map had been redrawn for the slide and
the episode's record names the map's sources (Natural Earth, public domain) but no licence of its own. Every booked
carousel with a map would have been held the same way."""
import json

import pytest

from src.credits import ledger_photo_credits

FREE = {"path": "geo/countries.geojson", "license": "Public domain", "attribution_required": False,
        "source_url": "https://www.naturalearthdata.com/"}


def _ledger(tmp_path, **asset):
    """A run's record of its map clip, and the slide's own redrawing of it, as production has them."""
    clip = tmp_path / "graphics" / "graphic_map.mp4"
    slide = tmp_path / "carousel_draw" / "graphics_redrawn" / "abc" / "graphic_map.jpg"
    for path, data in ((clip, b"clip"), (slide, b"slide")):
        path.parent.mkdir(parents=True)
        path.write_bytes(data)
    from src.lineage import record_derived   # as multi_format writes it
    record_derived(slide, [clip], "redrawn_poster", {"original_drawing": True, "source_credits": []})
    record = {"path": str(clip), "origin": "source_media", "license": None, "attribution_required": None,
              "rights_status": "verified", "source_paths": [],
              "embedded_source_credits": [FREE, {**FREE, "license": "CC0"}]}
    return {"assets": [record | asset], "derived_sources": []}, slide


def test_the_runs_own_map_asks_for_no_credit(tmp_path):
    ledger, slide = _ledger(tmp_path)
    assert ledger_photo_credits(json.loads(json.dumps(ledger)), slide) == []
    ledger["assets"][0]["license"] = "Public domain"   # found in the record: the cases below test the rule
    assert ledger_photo_credits(ledger, slide) == []


@pytest.mark.parametrize("asset", [
    {"embedded_source_credits": [FREE, {**FREE, "license": "CC BY 4.0"}]},          # one source with terms
    {"embedded_source_credits": [{**FREE, "attribution_required": True}]},          # public domain, a credit asked
    {"embedded_source_credits": [{k: v for k, v in FREE.items() if k != "attribution_required"}]},
    {"embedded_source_credits": []}, {"embedded_source_credits": None}, {"embedded_source_credits": ["x"]},
    {"rights_status": "unverified"}, {"license": "All rights reserved"},
])
def test_whatever_is_not_plainly_free_still_holds_the_carousel(tmp_path, asset):
    ledger, slide = _ledger(tmp_path, **asset)
    assert ledger_photo_credits(ledger, slide) is None
