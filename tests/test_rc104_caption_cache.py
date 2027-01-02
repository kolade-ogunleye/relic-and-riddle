"""The master cache must notice caption changes even when every word is identical."""

import ast
import json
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


def test_hook_rechecks_repetition_when_only_the_opening_break_changes(tmp_path, monkeypatch):
    from src import card_composition as cards, scene_planner, video_composer

    sheet = tmp_path / "sheet.json"
    statement = {"id": "s1", "fact_id": "f1", "text": "Stone steps"}
    sheet.write_text(json.dumps({"cards": {"statements": [statement]}}), encoding="utf-8")
    photo = tmp_path / "photo.jpg"
    photo.write_bytes(b"same photo")
    payload = {"design_card_sheet": str(sheet), "emphasis_words": ["stone steps"]}
    words = [{"word": w} for w in "Look at the stone steps".split()]
    records, emphasis_seen = [], []
    monkeypatch.setattr(scene_planner, "strong_shot", lambda _: True)
    monkeypatch.setattr(cards.card_fields, "verify_field", lambda *_: None)
    monkeypatch.setattr(cards, "load_contract", lambda _: None)

    def observe(self, stage, inputs):
        assert stage == "card" and inputs["kind"] == "hook"
        records.append(cards.fingerprint(inputs))
        return True

    def phrases(ws, emphasis=None):
        emphasis_seen.append(emphasis)
        return [ws[:2], ws[2:]] if len(records) < 2 else [ws]

    monkeypatch.setattr(cards.Checkpoints, "reusable", observe)
    monkeypatch.setattr(video_composer, "caption_phrases", phrases)
    for _ in range(3):
        cards.make_all(payload, tmp_path, photo=photo, words=words)
    assert len(records) == 3
    assert records[0] == records[1] != records[2]
    assert emphasis_seen == [payload["emphasis_words"]] * 3
