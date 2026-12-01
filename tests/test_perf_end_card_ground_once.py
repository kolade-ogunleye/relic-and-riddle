"""Stream perf P1 (queue/RCA-evidence-2026-12-01): end_card.frames builds each frame's ground once.

The masthead pass, the line gate and the draw each asked for the same frame's ground (two Lanczos camera pushes and a
whole-frame float blend), ~900 builds for a 300-frame card. Now each frame's ground is built once and the frames are
the same pixels and the same record as when every pass built its own.
"""
from __future__ import annotations

import hashlib

import numpy as np
import pytest
from PIL import Image


def _short(monkeypatch):
    from src import end_card
    monkeypatch.setattr(end_card, "END_SCREEN_SECONDS", 1.0)
    monkeypatch.setattr(end_card, "SECONDS", 1.0)
    monkeypatch.setattr(end_card, "reading_need", lambda *a, **k: 0.0)   # short: lane E tests the hold
    return end_card


def _ground(size):
    rng = np.random.default_rng(7)
    h, w = size[1], size[0]
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    grad = np.stack([xx / w * 150 + 40, yy / h * 120 + 50, (xx + yy) / (w + h) * 110 + 30], axis=-1)
    return Image.fromarray((grad + rng.normal(0, 12, (h, w, 3))).clip(0, 255).astype(np.uint8))


def _draw(end_card, size):
    stats: dict = {}
    frames = [hashlib.sha256(f.tobytes()).hexdigest() for f in end_card.frames(_ground(size), "Share this with a friend.",
                                                                                stats)]
    return frames, repr(sorted((k, repr(v)) for k, v in stats.items()))


@pytest.mark.parametrize("size", [(1920, 1080), (1080, 1920)])
def test_each_frame_ground_is_built_once(monkeypatch, size):
    end_card = _short(monkeypatch)
    real, calls = end_card._pushed, []

    def counted(*a, **k):
        calls.append(a[1])
        return real(*a, **k)
    monkeypatch.setattr(end_card, "_pushed", counted)
    frames, stats = _draw(end_card, size)
    assert "'shown', True" in stats or "'shown': True" in stats   # the masthead pass ran (its gate held)
    # one ground per frame: two camera pushes (the picture and its softened copy), never one per pass
    assert len(calls) == 2 * len(frames), (len(calls), len(frames))


@pytest.mark.parametrize("size", [(1920, 1080), (1080, 1920)])
def test_the_frames_and_the_record_are_those_of_a_ground_per_pass(monkeypatch, size):
    end_card = _short(monkeypatch)
    once = _draw(end_card, size)

    class EveryPass:   # the card before P1: each pass builds its own ground
        def __init__(self, build):
            self._build = build

        def __call__(self, t):
            return self._build(t)

        take = __call__
    monkeypatch.setattr(end_card, "_FrameGrounds", EveryPass)
    assert _draw(end_card, size) == once


@pytest.mark.parametrize("size", [(1920, 1080), (1080, 1920)])
def test_the_memo_is_bounded_and_a_frame_past_it_is_the_same(monkeypatch, size):
    """Past GROUND_MEMO_BYTES a ground is built again where it is asked for: more builds, the same frames."""
    end_card = _short(monkeypatch)
    once = _draw(end_card, size)
    real, calls = end_card._pushed, []

    def counted(*a, **k):
        calls.append(a[1])
        return real(*a, **k)
    monkeypatch.setattr(end_card, "_pushed", counted)
    monkeypatch.setattr(end_card, "GROUND_MEMO_BYTES", 5 * size[0] * size[1] * 3)   # five grounds
    assert _draw(end_card, size) == once
    assert len(calls) > 2 * len(once[0])   # the frames past the budget were rebuilt, not kept
