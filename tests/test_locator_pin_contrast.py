"""Locator pins need separation from their ground, including warm shaded land."""

import numpy as np
import pytest
from PIL import Image

from src import brand, colour_vision, graphics


def _render(rgb, *, k=1.0):
    im = Image.new("RGB", (1080, 1920), rgb)
    return graphics._draw_pin(im, (540.3, 960.7), k, graphics.pin_motion(5.0))


@pytest.mark.parametrize("rgb", [(193, 151, 63), (208, 164, 69)])
@pytest.mark.parametrize("k", [1.0, 1.33])
def test_pin_separates_gold_from_light_terrain(rgb, k):
    # Median colours around the pin on the California and Angkor locator cards.
    frame = _render(rgb, k=k)
    report = colour_vision.check(frame, kind="map")
    (gold,) = [row for row in report["nontext"] if row["mark"] == "gold"]
    assert gold["meets"]
    head = round(960.7 - 56 * k)
    edge = np.array(frame.getpixel((round(540.3 - 26 * k), head)))
    assert abs(edge - brand.INK).max() < 15
    assert abs(np.array(frame.getpixel((540, head))) - brand.GOLD).max() < 15
    for vision in colour_vision.VISIONS:
        fg, bg = [colour_vision.simulate(colour_vision.linear(c), vision) for c in (edge, rgb)]
        assert colour_vision.contrast(fg, bg) >= colour_vision.NONTEXT_MIN


def test_dark_ground_keeps_the_original_gold_outline():
    im = _render(brand.INK)
    edge = np.array(im.getpixel((514, 905)))
    assert abs(edge - brand.GOLD).max() < 15


def test_resting_terrain_selects_the_edge_even_when_the_marker_is_in_motion():
    # An approaching pin can pass over dark water on its way to light land.
    ground = Image.new("RGB", (1080, 1920), brand.INK)
    ground.paste((193, 151, 63), (480, 844, 600, 990))
    tip = (540.3, 960.7)
    pose = graphics.pin_motion(graphics.MAP_PIN_AT + 0.12)
    assert pose.drop < -70
    frame = graphics._draw_pin(ground.copy(), tip, 1.0, pose)
    edge = np.array(frame.getpixel((514, round(tip[1] - 56 + pose.drop))))
    assert abs(edge - brand.INK).max() < 15


def test_a_mixed_coast_keeps_the_gold_rim_over_water():
    ground = Image.new("RGB", (1080, 1920), brand.INK)
    ground.paste(brand.HOME_TINT, (525, 0, 1080, 1920))
    frame = graphics._draw_pin(ground.copy(), (540.3, 960.7), 1.0, graphics.pin_motion(6))
    assert abs(np.array(frame.getpixel((514, 905))) - brand.GOLD).max() < 15


def test_target_and_label_overlays_do_not_choose_the_edge():
    ground = Image.new("RGB", (1080, 1920), brand.HOME_TINT)
    drawn = Image.new("RGB", ground.size, brand.INK)
    edge = graphics._pin_needs_ink(ground, (540.3, 960.7), 1.0)
    frame = graphics._draw_pin(drawn, (540.3, 960.7), 1.0, graphics.pin_motion(6), ink_edge=edge)
    assert abs(np.array(frame.getpixel((514, 905))) - brand.INK).max() < 15
    assert abs(np.array(frame.getpixel((540, 905))) - brand.GOLD).max() < 15
