from src import parallax


def test_presets_loop_seam_and_variety():
    names = [parallax.preset_for(i, 8) for i in range(8)]
    assert names[0] == names[-1] == "push"
    assert len(set(names[1:-1])) >= 3


def test_unavailable_returns_none(monkeypatch, tmp_path):
    monkeypatch.setattr(parallax, "available", lambda: False)
    assert parallax.render_scenes([tmp_path / "a.jpg"], [3.0], tmp_path, 0.4) is None

