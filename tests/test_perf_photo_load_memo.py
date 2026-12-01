"""Stream perf P5: photo_fitness.load keeps each photograph's clean picture per file (path, size, mtime).

Measured: one social job loaded 7 photographs 39 times (decode, EXIF turn, hero-window clean each time). A repeat
is now the kept picture, a copy per caller: the same pixels and box, and no caller sees another's edits.
"""
from __future__ import annotations

import os

import numpy as np
from PIL import Image

from src import photo_fitness as pf


def _photo(path, seed=3):
    rng = np.random.default_rng(seed)
    arr = rng.integers(0, 255, (300, 400, 3), dtype=np.uint8)
    arr[:24] = 250   # a bright band at the top edge, as a caption strip may be
    Image.fromarray(arr).save(path, quality=92)
    return path


def test_a_repeat_load_is_the_same_picture_without_decoding_again(tmp_path, monkeypatch):
    p = _photo(tmp_path / "a.jpg")
    pf._loaded.clear()
    opened = []
    real = Image.open
    monkeypatch.setattr(Image, "open", lambda fp, *a, **k: opened.append(fp) or real(fp, *a, **k))
    first, box1 = pf.load(p)
    second, box2 = pf.load(p)
    assert len(opened) == 1
    assert box1 == box2 and first.tobytes() == second.tobytes() and first.size == second.size
    pf._loaded.clear()
    monkeypatch.setattr(Image, "open", real)
    fresh, box3 = pf.load(p)
    assert fresh.tobytes() == first.tobytes() and box3 == box1


def test_each_caller_gets_its_own_copy(tmp_path):
    p = _photo(tmp_path / "b.jpg")
    pf._loaded.clear()
    a, _ = pf.load(p)
    a.paste((0, 0, 0), (0, 0, a.width, a.height))
    b, _ = pf.load(p)
    assert b.getextrema() != ((0, 0), (0, 0), (0, 0))


def test_a_changed_file_is_loaded_again(tmp_path):
    p = _photo(tmp_path / "c.jpg")
    pf._loaded.clear()
    a, _ = pf.load(p)
    _photo(p, seed=9)
    st = os.stat(p)
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 10_000_000))
    b, _ = pf.load(p)
    assert a.tobytes() != b.tobytes()


def test_the_memo_is_bounded(tmp_path, monkeypatch):
    pf._loaded.clear()
    monkeypatch.setattr(pf, "LOAD_MEMO_BYTES", 400 * 300 * 3 * 2)   # two pictures
    for k in range(4):
        pf.load(_photo(tmp_path / f"d{k}.jpg", seed=k))
    assert len(pf._loaded) <= 2
    pf._loaded.clear()
