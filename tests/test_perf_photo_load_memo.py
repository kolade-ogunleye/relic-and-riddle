"""Stream perf P5: photo_fitness.load keeps each photograph's clean picture per file (path, size, mtime).

Measured: one social job loaded 7 photographs 39 times (decode, EXIF turn, hero-window clean each time). A repeat
is now the kept picture, a copy per caller: the same pixels and box, and no caller sees another's edits.

perf2 F5 (queue/REVIEW-perf-c8, lander ruling): its size is PHOTO_LOAD_MEMO_MB (src/config.py), off unless set, so a
production run holds none of it; the board's processes set 800 (board_speed.install); a deck render's kept pictures
are dropped when it ends (photo_fitness.loads_cleared, in main.py's run and carousel_lazy.draw).
"""
from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from src import photo_fitness as pf

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def memo_on(monkeypatch):
    """These tests are of the memo itself: on, at the board's 800 MB."""
    monkeypatch.setenv("PHOTO_LOAD_MEMO_MB", "800")
    pf.clear_loaded()
    yield
    pf.clear_loaded()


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
    monkeypatch.setenv("PHOTO_LOAD_MEMO_MB", str(400 * 300 * 3 * 2 / 1e6))   # two pictures
    for k in range(4):
        pf.load(_photo(tmp_path / f"d{k}.jpg", seed=k))
    assert len(pf._loaded) <= 2
    pf._loaded.clear()


def _opens(monkeypatch):
    opened = []
    real = Image.open
    monkeypatch.setattr(Image, "open", lambda fp, *a, **k: opened.append(fp) or real(fp, *a, **k))
    return opened


@pytest.mark.parametrize("value", [None, "0", "not a number"])
def test_the_memo_is_off_unless_set(tmp_path, monkeypatch, value):
    """A production run (no PHOTO_LOAD_MEMO_MB in its .env) keeps nothing: each load decodes, the same picture."""
    if value is None:
        monkeypatch.delenv("PHOTO_LOAD_MEMO_MB", raising=False)
    else:
        monkeypatch.setenv("PHOTO_LOAD_MEMO_MB", value)
    from src import config
    assert config.photo_load_memo_bytes() == 0
    p = _photo(tmp_path / "e.jpg")
    opened = _opens(monkeypatch)
    a, box_a = pf.load(p)
    b, box_b = pf.load(p)
    assert len(opened) == 2 and not pf._loaded
    assert a.tobytes() == b.tobytes() and box_a == box_b


def test_the_setting_is_in_megabytes(monkeypatch):
    from src import config
    monkeypatch.setenv("PHOTO_LOAD_MEMO_MB", "800")
    assert config.photo_load_memo_bytes() == 800_000_000
    monkeypatch.setenv("PHOTO_LOAD_MEMO_MB", "-5")
    assert config.photo_load_memo_bytes() == 0
    assert "PHOTO_LOAD_MEMO_MB" in (ROOT / ".env.example").read_text(encoding="utf-8")


def test_a_production_process_starts_with_the_memo_off(tmp_path):
    """main.py's own process, as a run starts it, with nothing setting PHOTO_LOAD_MEMO_MB: the memo is off and a
    load keeps nothing (production's and the dev checkout's .env leave it unset; a checkout whose .env sets it is
    not this case)."""
    env = {k: v for k, v in os.environ.items() if k != "PHOTO_LOAD_MEMO_MB"}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    p = _photo(tmp_path / "f.jpg")
    code = ("import sys; import main; from src import config, photo_fitness as pf; pf.load(sys.argv[1]); "
            "print('PHOTO_LOAD_MEMO_MB' in config.ENV_FILE_KEYS, config.photo_load_memo_bytes(), len(pf._loaded))")
    out = subprocess.run([sys.executable, "-c", code, str(p)], cwd=str(ROOT), env=env, capture_output=True,
                         text=True, timeout=300)
    assert out.returncode == 0, out.stderr[-2000:]
    from_env_file, limit, kept = out.stdout.split()[-3:]
    if from_env_file == "True":
        pytest.skip("this checkout's .env sets PHOTO_LOAD_MEMO_MB")
    assert (limit, kept) == ("0", "0")


def test_the_board_turns_the_memo_on_and_an_explicit_value_wins(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "docs" / "reviews" / "freeze-system-2026-11-15"))
    import board_speed
    from src import config
    try:
        monkeypatch.delenv("PHOTO_LOAD_MEMO_MB", raising=False)
        board_speed.install()
        assert config.photo_load_memo_bytes() == 800_000_000
        monkeypatch.setenv("PHOTO_LOAD_MEMO_MB", "0")
        board_speed.install()
        assert config.photo_load_memo_bytes() == 0
    finally:
        board_speed.uninstall()


def test_a_deck_render_drops_what_it_kept(tmp_path, monkeypatch):
    """loads_cleared: the pictures kept during a deck render are gone after it, also when it raises."""
    p = _photo(tmp_path / "g.jpg")
    with pf.loads_cleared():
        pf.load(p)
        pf.load(p)
        assert len(pf._loaded) == 1
    assert not pf._loaded
    with pytest.raises(RuntimeError):
        with pf.loads_cleared():
            pf.load(p)
            raise RuntimeError("the deck failed")
    assert not pf._loaded


def test_the_carousel_draw_drops_what_its_deck_kept(tmp_path, monkeypatch):
    """carousel_lazy.draw (a slot, a preview, a dry run's review drawing): both copies drawn, then the memo empty."""
    from src import carousel_lazy
    p = _photo(tmp_path / "h.jpg")
    seen = []

    class Gen:
        def generate_carousel_sequence(self, stills, payload, stage, facebook=False, **_k):
            pf.load(p)
            seen.append(len(pf._loaded))
            raise RuntimeError("stop after the load")
    monkeypatch.setattr(carousel_lazy, "_checked_stills", lambda run_dir, payload, home=None: [p])
    monkeypatch.setattr(carousel_lazy, "digest", lambda run_dir, payload, home=None: "d")
    rec = carousel_lazy.draw(tmp_path / "run", {}, Gen(), auditor=None, reuse=False)
    assert seen == [1] and rec["held"]
    assert not pf._loaded


def test_the_run_drops_the_kept_pictures_after_its_deck_renders():
    """main.py's run: the covers and posters are rendered inside loads_cleared()."""
    tree = ast.parse((ROOT / "main.py").read_text(encoding="utf-8"))
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.With):
            calls = [i.context_expr for i in node.items if isinstance(i.context_expr, ast.Call)]
            names = [getattr(c.func, "id", getattr(c.func, "attr", "")) for c in calls]
            if "ThreadPoolExecutor" in names:
                body = ast.unparse(node)
                if "generate_thumbnails" in body:
                    found.append(names)
    # QF-68 (cost per run) binds the media stage on the same with-statement, innermost: it exits first, the pool then
    # joins its workers, and loads_cleared drops the kept pictures last, after every deck render, as before
    assert found == [["loads_cleared", "ThreadPoolExecutor", "stage_context"]]
