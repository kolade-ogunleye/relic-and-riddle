"""Maps16 round 6b-2 (lander rulings on round 6b-1, 2026-12-02).

Hal Saflieni 9:16 (option 2): a dot's leader may run past MAP_LEADER_MAX, up to MAP_LEADER_OWN_GROUND_MAX (twice it),
ONLY when the site's own landmass is all that keeps every standard leader place off it. Other ground in the way keeps
the standard leader and the ruled fallback."""
import logging
import math

import numpy as np

from omission_ledger import omission_ledger  # noqa: F401  (autouse: renders record into a ledger, as make_all)
from src import graphics

W, H = 1080, 1920
DOT = (540.0, 900.0)


def _disc(r_out: float, r_in: float = 0.0) -> np.ndarray:
    yy, xx = np.mgrid[0:H, 0:W]
    d = np.hypot(xx - DOT[0], yy - DOT[1])
    return (d <= r_out) & (d >= r_in)


def test_the_cap_is_twice_the_standard_leader() -> None:
    assert graphics.MAP_LEADER_OWN_GROUND_MAX == 2 * graphics.MAP_LEADER_MAX


def test_own_island_alone_in_the_way_takes_a_longer_leader_clear_of_it(caplog) -> None:
    own = _disc(70)
    with caplog.at_level(logging.INFO):
        lay = graphics.leader_marker(DOT, "Hal Saflieni Hypogeum", W, H, own, own)
    assert "longer leader" in caplog.text
    assert "no clear place for the site's name on a leader" not in caplog.text
    assert graphics.MAP_LEADER_MAX + 0.5 < math.dist(*lay.leader) <= graphics.MAP_LEADER_OWN_GROUND_MAX + 0.5
    air = graphics.MARKER_LABEL_CLEAR
    x0, y0, x1, y1 = (int(v) for v in lay.label_box)
    assert not own[max(0, y0 - air):y1 + air, max(0, x0 - air):x1 + air].any(), lay.label_box


def test_other_ground_in_the_way_keeps_the_standard_leader_and_the_ruled_fallback(caplog) -> None:
    own = _disc(10)
    other = _disc(85, 75)     # a separate islet ring round the site: not the site's own ground
    with caplog.at_level(logging.INFO):
        lay = graphics.leader_marker(DOT, "Hal Saflieni Hypogeum", W, H, own | other, own)
    assert "longer leader" not in caplog.text
    assert "no clear place for the site's name on a leader" in caplog.text
    assert math.dist(*lay.leader) <= graphics.MAP_LEADER_MAX + 0.5


def test_own_island_past_the_cap_keeps_the_ruled_fallback(caplog) -> None:
    own = _disc(160)
    with caplog.at_level(logging.INFO):
        lay = graphics.leader_marker(DOT, "Hal Saflieni Hypogeum", W, H, own, own)
    assert "longer leader" not in caplog.text
    assert "no clear place for the site's name on a leader" in caplog.text
    assert math.dist(*lay.leader) <= graphics.MAP_LEADER_MAX + 0.5


def _two_row_plate(one_plate: bool, keep_off=()):
    from PIL import Image

    from src import brand
    from src.graphics import get_font
    from src.typography import plan_label
    ground = Image.new("RGB", (1080, 1920), (150, 140, 125))
    font = get_font(brand.TEXT_FONT, 36, weight=700)
    rows = [((540, 900), "KAILASA TEMPLE,", font, "ms", 0), ((540, 950), "ELLORA CAVES", font, "ms", 0)]
    plates, rec = plan_label(ground, rows, (brand.BONE,), target=brand.TEXT_CONTRAST, only=("plate", 0),
                             extra=graphics.plate_ring_extra(rows, 1080), one_plate=one_plate, keep_off=keep_off)
    assert rec.get("shown"), rec
    return [p.backing.parent.box for p in plates]


def test_a_two_row_name_plate_is_one_rounded_shape_not_stepped() -> None:
    """Review F5: each row's band of a two-row map name is as wide as the widest, so the plate's outline is one
    rounded rectangle (top corners on the top row, bottom corners on the bottom row), not a stair-step.
    Revert: plan_label's one_plate ignored (each row its own width)."""
    stepped = _two_row_plate(False)
    assert abs(stepped[0][0] - stepped[1][0]) > 2   # the rows differ: the old plate stepped
    top, bottom = _two_row_plate(True)
    assert (top[0], top[2]) == (bottom[0], bottom[2]), (top, bottom)
    assert top[3] == bottom[1]   # the bands meet: one shape
    assert top[0] <= min(stepped[0][0], stepped[1][0]) and top[2] >= max(stepped[0][2], stepped[1][2])


def test_a_two_row_map_name_through_place_plate_set_is_one_plate_not_stepped() -> None:
    """Re-review R5 (lander ruling, 2026-12-02): F5 guarded where the map draws it. A two-row site name of different
    row widths, planned by place_plate_set on a ground only a held plate holds (black and white 8 px squares), gives
    one plate box per row with equal x-extents, the bands meeting: one rounded shape.
    Revert: place_plate_set's "one_plate" set to False (each row its own width) fails it."""
    from PIL import Image

    from src import brand
    from src.graphics import get_font
    rng = np.random.default_rng(7)
    squares = rng.integers(0, 2, (H // 8, W // 8)).astype(np.uint8) * 255
    ground = Image.fromarray(np.kron(squares, np.ones((8, 8), np.uint8))).convert("RGB")
    font = get_font(brand.TEXT_FONT, 36, weight=700)
    rows = [((540, 900), "KAILASA TEMPLE,", font, "ms"), ((540, 950), "ELLORA CAVES", font, "ms")]
    assert abs(font.getlength(rows[0][1]) - font.getlength(rows[1][1])) > 20   # the rows differ in width
    (plates,) = graphics.place_plate_set(ground, [rows])
    boxes = [p.backing.parent.box for p in plates if getattr(p, "backing", None) is not None]
    assert len(boxes) == 2, [p.text for p in plates]   # one held plate box per row
    top, bottom = boxes
    assert (top[0], top[2]) == (bottom[0], bottom[2]), (top, bottom)
    assert top[3] == bottom[1], (top, bottom)


def test_the_one_plate_still_keeps_off_its_marker() -> None:
    """F4 stays binding: a keep_off box beside the shorter row still cuts that row's band back."""
    top, bottom = _two_row_plate(True)
    pin = (bottom[2] - 30, bottom[1] + 8, bottom[2] + 10, bottom[3] - 8)
    _top2, bottom2 = _two_row_plate(True, keep_off=(pin,))
    assert bottom2[2] < pin[0], (bottom2, pin)


ODESSA = {"lat": 46.47747, "lon": 30.73262, "country": "Ukraine", "label": "Odessa", "approximate": False}


def _geo_ready() -> bool:
    from src import geo
    return geo.available() and geo.RELIEF_FILE.exists() and geo.COUNTRIES_10M_FILE.is_file()


def _odessa(tmp_path, name, monkeypatch):
    """Odessa 9:16 as a slide's redraw renders it (poster only): (labels.json names, layout, omissions, frame)."""
    import json

    from src import refusal
    kept = {}
    monkeypatch.setattr(graphics, "_encode",
                        lambda frames, out, n, **_k: kept.__setitem__("frame", list(frames)[-1].copy()) or out)
    with refusal.collecting() as omitted, graphics.poster_only():
        assert graphics.render_locator(ODESSA, tmp_path / f"{name}.mp4", width=1080, height=1920)
    labels = json.loads((tmp_path / f"{name}.mp4.labels.json").read_text(encoding="utf-8"))["labels"]
    lay = json.loads((tmp_path / f"{name}.mp4.layout.json").read_text(encoding="utf-8"))
    return labels, lay, [dict(r) for r in omitted], kept["frame"]


def test_n5_seeded_a_name_the_final_base_draws_on_a_blocked_side_is_dropped_and_recorded(tmp_path, monkeypatch):
    """Review N5, restated as a seeded test on one real map (lander rulings on the independent review and round 3).

    Why seeded: the base's own N5 branch needs a non-neighbour name the FINAL base still draws. On real data the
    round-9 give-way takes those out first whenever a neighbour is unnamed: of 112 corpus renders (review 2026-12-01)
    and five probes at round 6b-2 (Hal Saflieni and Odessa 9:16; Sri Lanka, Damascus and Portugal 16:9), the final
    base drew no non-neighbour name, so side_blocked's base call never had a candidate. The one seed: the give-way's
    adjacency read (neighbours_in_view without `where`) sees no neighbour, so Odessa 9:16's base keeps BULGARIA, which
    lies on the side of HUNGARY, a neighbour with no room. Everything after it is the renderer's own: side_blocked
    finds the side, and the N5 branch draws the base again without the name and records it.
    Reference render: the same seed with side_blocked answering nothing, so the name stays in the base.
    Revert: `if base_blocked:` -> `if False:` (the name stays drawn and unrecorded)."""
    import pytest
    if not _geo_ready():
        pytest.skip("Natural Earth data and relief not downloaded (a real map)")
    from src.graphics import NEIGHBOUR_FIRST_RULE
    real_niv = graphics.neighbours_in_view

    def niv(*a, **k):
        got = real_niv(*a, **k)
        return got if k.get("where") is not None else [(n, False) for n, _adj in got]
    monkeypatch.setattr(graphics, "neighbours_in_view", niv)
    plans: list = []   # each resting plan of the base's names ({"name", "box" (frame px), "mask"})
    real_plan = graphics.map_label_plan
    monkeypatch.setattr(graphics, "map_label_plan",
                        lambda *a, **k: (lambda g: plans.append(g[-1]) or g)(real_plan(*a, **k)))
    seen: list[list[str]] = []
    real_sb = graphics.side_blocked
    monkeypatch.setattr(graphics, "side_blocked", lambda c, u, w, a: seen.append(list(c)) or {})
    _l1, _lay1, _om1, frame1 = _odessa(tmp_path, "kept", monkeypatch)
    assert seen and seen[-1], ("the seed leaves a non-neighbour in the final base", seen)
    target = seen[-1][0]
    drawn = next((lab for lab in plans[-1] if lab["mask"] is not None
                  and str(lab["name"]).upper().replace(" ", "") == target), None)
    assert drawn is not None, (target, [lab["name"] for lab in plans[-1]])
    monkeypatch.setattr(graphics, "side_blocked", real_sb)
    _l2, lay2, om2, frame2 = _odessa(tmp_path, "blocked", monkeypatch)
    assert target not in lay2.get("neighbours", []), lay2.get("neighbours")
    rows = {o["omitted"]: o for o in om2}
    row = rows.get(f"the neighbour's name {target}")
    assert row is not None and row["rule"] == NEIGHBOUR_FIRST_RULE and "lies on the side" in row["reason"],         (target, list(rows))
    # its ink is gone from the resting frame: the pixels in its box changed
    x0, y0, x1, y1 = (int(round(v)) for v in drawn["box"])
    a1 = np.asarray(frame1.convert("RGB"))[y0:y1, x0:x1].astype(int)
    a2 = np.asarray(frame2.convert("RGB"))[y0:y1, x0:x1].astype(int)
    assert a1.size and (np.abs(a1 - a2).sum(-1) > 30).mean() > 0.05, (drawn["box"], target)
