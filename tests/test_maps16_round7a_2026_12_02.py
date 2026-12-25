"""Maps16 round 7a (lander rulings on the re-review of rounds 3-6, R2, 2026-12-02).

"The site's name is the word nearest its marker" is truth, not restated. When the own-ground longer leader fires
(round 6b-2, MAP_LEADER_OWN_GROUND_MAX), the country's name keeps out of the disc round the marker whose radius is the
site name box's nearest distance plus SITE_NAME_DISC_AIR (graphics.site_name_disc) and takes its next legal place
outside it, at every step of the home name's ladder (in its fill, on open water, framed closer, panned, off its
ground: R3). With none legal at any step it is withheld with a ledger row (SITE_NAME_DISC_DROP)."""
from omission_ledger import omission_ledger  # noqa: F401  (autouse: renders record into a ledger, as make_all)
from src import graphics
from tests.test_map_marker_2026_11_03 import PLACE
from tests.test_r3_graphics_2026_11_02 import fake_geo  # noqa: F401  (fixture)
from tests.test_r4_graphics_2026_11_02 import _render_fast


def _lay(own_ground: bool) -> graphics.MarkerLayout:
    return graphics.MarkerLayout("leader", (540.0, 900.0), (), 36, (500.0, 990.0, 700.0, 1060.0), "leader",
                                 ((560.0, 990.0), (540.0, 920.0)), (528.0, 888.0, 552.0, 912.0),
                                 own_ground=own_ground)


def test_the_disc_is_only_drawn_round_an_own_ground_leader() -> None:
    assert graphics.SITE_NAME_DISC_AIR == 8
    assert graphics.site_name_disc(_lay(False)) == 0.0
    assert graphics.site_name_disc(_lay(True)) == 90.0 + 8.0     # the box's top is 90 px under the dot


def test_a_smaller_in_fill_name_keeps_out_of_the_disc() -> None:
    """The in-fill search's smaller sizes may sit at COUNTRY_SMALL_LAB_SHARE of the site name's distance; inside the
    disc they may not. A fill round the marker that holds the name only near it: none with the disc."""
    ring = [(340.0, 760.0), (740.0, 760.0), (740.0, 1000.0), (340.0, 1000.0)]
    label = (520.0, 1100.0, 760.0, 1160.0)   # the site's name far under the dot (a longer leader)
    got = graphics.country_name_place("TURKEY", [ring], (540.0, 900.0), label, [], 1080, 1920, px=24)
    assert got is not None and graphics.box_distance((540.0, 900.0), got[1]) < 200.0 + 8.0
    assert graphics.country_name_place("TURKEY", [ring], (540.0, 900.0), label, [], 1080, 1920, px=24,
                                       site_disc=200.0 + 8.0) is None


def test_with_no_legal_place_outside_the_disc_the_country_name_is_withheld_and_recorded(tmp_path, monkeypatch,
                                                                                         fake_geo, caplog):  # noqa: F811
    """The ruled fallback: a disc no place clears (its air widened past the frame) withholds TURKEY with a ledger row
    naming the rule (the ladder's closer and panned views closed here). The cycle-7 R3 rule then decides whether the
    map stands: this one names TURKEY's neighbours, so it is declined (a map naming the neighbours and not the home).
    Revert: site_name_disc returning 0 (the disc never drawn) names TURKEY and fails this."""
    import logging

    import pytest

    from src.refusal import LayoutError
    from tests.test_r4_graphics_2026_11_02 import LAST_OMITTED
    caplog.set_level(logging.INFO, logger="src.graphics")
    monkeypatch.setattr(graphics, "MAP_MARKER_STYLE", "leader")
    monkeypatch.setattr(graphics, "SITE_NAME_DISC_AIR", 4000)
    # the ladder's reframing steps closed (a closer view here takes the standard leader, so no disc): only the
    # fallback is left to show
    monkeypatch.setattr(graphics, "HOME_ZOOM_MIN", 10.0)
    monkeypatch.setattr(graphics, "HOME_PANS", ())
    with pytest.raises(LayoutError, match="site name holds the marker's nearest place"):
        _render_fast(monkeypatch, lambda: graphics.render_locator(PLACE, tmp_path / "m.mp4", width=1080, height=1920))
    assert "longer leader" in caplog.text          # the own-ground leader fired (the disc's only trigger)
    rows = [r for r in LAST_OMITTED if r["omitted"] == "the home's name TURKEY"]
    assert rows and graphics.SITE_NAME_DISC_DROP in str(rows[0]["reason"]), LAST_OMITTED
