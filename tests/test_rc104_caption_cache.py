"""The master cache must notice caption changes even when every word is identical."""

import ast
from pathlib import Path

from src.checkpoints import Checkpoints, file_inputs


def test_each_master_invalidates_on_a_caption_rule_change(tmp_path):
    root = Path(__file__).resolve().parents[1]
    tree = ast.parse((root / "main.py").read_text(encoding="utf-8"))
    masters = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or getattr(node.func, "id", None) != "file_inputs":
            continue
        files = {n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
        if "src/graphic_timing.py" in files and "src/video_composer.py" in files:
            masters.append(files)
    assert len(masters) == 2
    for i, files in enumerate(masters):
        cache = Checkpoints(tmp_path / str(i))
        master = tmp_path / "master.mp4"
        master.write_bytes(b"saved master")
        rule = tmp_path / "caption_construct.py"
        rule.write_text("old", encoding="utf-8")
        paths = [rule if f == "src/caption_construct.py" else root / f for f in files if f.endswith(".py")]
        cache.complete("master", file_inputs(paths), [master])
        assert cache.reusable("master", file_inputs(paths))
        rule.write_text("new", encoding="utf-8")
        assert not cache.reusable("master", file_inputs(paths))
