"""QF-90: THIRD_PARTY_NOTICES.md names every package production installs with the licence pip-licenses reports,
tools/MANIFEST.json records each model's source, licence, converter and sha256, and a missing YuNet model is
logged once and never leaves a cached blur (the copy is _partial)."""
import hashlib
import json
import logging
import shutil
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "tools" / "MANIFEST.json"


def _notices():
    from scripts import third_party_notices
    return third_party_notices


def _manifest():
    return json.loads(MANIFEST.read_text(encoding="utf-8"))["files"]


def test_every_installed_package_has_a_row_at_its_locked_version():
    assert _notices().check(ROOT, {}) == []
    rows = _notices().committed_rows(ROOT)
    assert len(rows) == len(_notices().lock_entries(ROOT)) > 60
    assert rows["pillow"] == ("13.0.0", "MIT-CMU") and rows["edge-tts"][1].startswith("GNU Lesser General Public")


def test_the_notices_match_pip_licenses_on_this_environment():
    pytest.importorskip("piplicenses", reason="pip-licenses is in the dev group; CI installs it")
    nt = _notices()
    reported = nt.pip_licenses()
    assert nt.check(ROOT, reported) == []
    locked = {k: v for k, v, _ in [(n.lower().replace("_", "-"), v, p) for n, v, p in nt.lock_entries(ROOT)]}
    compared = [k for k, (v, _) in reported.items() if locked.get(k) == v]
    assert len(compared) > 60                       # most of the lock was installed and compared here


def test_a_licence_that_differs_from_pip_licenses_is_reported():
    nt = _notices()
    problems = nt.check(ROOT, {"pillow": ("13.0.0", "GPL")})
    assert problems == ["pillow 13.0.0: pip-licenses reports 'GPL', THIRD_PARTY_NOTICES.md says 'MIT-CMU'"]


def test_a_missing_row_or_an_extra_one_is_reported(tmp_path):
    for name in ("requirements.lock", "THIRD_PARTY_NOTICES.md"):
        shutil.copy(ROOT / name, tmp_path / name)
    (tmp_path / "tools").mkdir()
    shutil.copy(MANIFEST, tmp_path / "tools" / "MANIFEST.json")
    notices = tmp_path / "THIRD_PARTY_NOTICES.md"
    text = notices.read_text(encoding="utf-8")
    notices.write_text(text.replace("| `scipy` | 1.17.1 |", "| `scipy` | 1.0.0 |")
                       .replace("| `pillow` |", "| `pillow-extra` |"), encoding="utf-8")
    problems = _notices().check(tmp_path, {})
    assert "THIRD_PARTY_NOTICES.md lists scipy 1.0.0, requirements.lock installs 1.17.1" in problems
    assert "THIRD_PARTY_NOTICES.md has no row for pillow==13.0.0 (requirements.lock)" in problems
    assert "THIRD_PARTY_NOTICES.md lists pillow-extra, which requirements.lock does not install" in problems


def test_ci_checks_the_notices_on_the_installed_lock():
    workflow = (ROOT / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
    step = next(s for s in workflow.split("\n      - ") if "third_party_notices.py --check" in s)
    assert "if: matrix.shard == 1" in step
    import tomllib
    dev = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["dependency-groups"]["dev"]
    assert any(d.startswith(f"pip-licenses=={_notices().PIP_LICENSES}") for d in dev)


def test_the_manifest_records_every_model_the_code_loads():
    """Read from the source: the suite's conftest points some model constants at stand-ins."""
    import re
    from src import photo_subject
    files = {f["file"]: f for f in _manifest()}
    loaded = set()
    for path in sorted((ROOT / "src").glob("*.py")):
        for m in re.finditer(r'"tools"((?:\s*/\s*"[^"]+")+)', path.read_text(encoding="utf-8")):
            rel = "tools/" + "/".join(re.findall(r'"([^"]+)"', m.group(1)))
            if rel.endswith((".onnx", ".exe")):
                loaded.add(rel)
    loaded |= {f"tools/models/subject/{name}" for _, name, *_ in photo_subject.MODELS}
    assert {"tools/yunet.onnx", "tools/models/depth_anything_v2_small.onnx",
            "tools/models/realesrgan_x4plus.onnx"} <= loaded
    for rel in sorted(loaded):
        assert rel in files, rel
    for f in files.values():
        assert f["source"] and f["licence"] and f["converter"] and f["used_by"]
        assert (f["sha256"] is None) == (not f["provisioned"])
        if f["sha256"]:
            assert len(f["sha256"]) == 64 and f["bytes"] > 0


def test_present_model_files_match_their_recorded_hash():
    """tools/ is gitignored: on a machine that has the files (the workstation, production), each matches."""
    checked = 0
    for f in _manifest():
        path = ROOT / f["file"]
        if f["sha256"] and path.is_file():
            assert hashlib.sha256(path.read_bytes()).hexdigest() == f["sha256"], f["file"]
            checked += 1
    if not checked:
        pytest.skip("no tools/ model files on this machine")


def test_the_upscaler_hash_agrees_with_the_docs_and_the_deploy_script():
    sha = next(f["sha256"] for f in _manifest() if f["file"] == "tools/models/realesrgan_x4plus.onnx")
    assert sha in (ROOT / "docs" / "upscaler.md").read_text(encoding="utf-8")
    assert sha in (ROOT / "deployment" / "windows" / "Update-ContentReleaseTree.ps1").read_text(encoding="utf-8")
    yunet = next(f["sha256"] for f in _manifest() if f["file"] == "tools/yunet.onnx")
    assert yunet in (ROOT / "docs" / "sources.md").read_text(encoding="utf-8")


def test_the_notices_name_every_model_and_the_bundled_detectors():
    text = (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    for f in _manifest():
        assert f"`{f['file']}`" in text
    for needed in ("haarcascade_frontalface_alt2.xml", "Intel License Agreement", "Tesseract", "Apache-2.0",
                   "fonts/licenses", "data/nlp/en_core_web_sm"):
        assert needed in text, needed


@pytest.fixture
def no_yunet(tmp_path, monkeypatch):
    from src import privacy
    monkeypatch.setattr(privacy, "MODEL_PATH", tmp_path / "missing" / "yunet.onnx")
    monkeypatch.setattr(privacy, "_yunet_missing_said", False)
    monkeypatch.setattr(privacy, "CACHE_DIR", tmp_path / "cache")
    return privacy


def test_a_missing_yunet_model_is_logged_once(no_yunet, caplog):
    with caplog.at_level(logging.WARNING, logger="src.privacy"):
        assert no_yunet._get_yunet(64, 64) is None
        assert no_yunet._get_yunet(128, 128) is None
    said = [r for r in caplog.records if "YuNet face model" in r.getMessage()]
    assert len(said) == 1 and "no result is cached" in said[0].getMessage()


def test_a_missing_yunet_model_marks_the_answer_incomplete(no_yunet):
    status = {}
    no_yunet.detect_human_faces(np.full((64, 64, 3), 128, np.uint8), status=status)
    assert status["complete"] is False


def test_a_blur_made_without_yunet_is_not_cached(no_yunet, tmp_path, monkeypatch):
    import cv2

    class Cascade:
        def detectMultiScale(self, gray, **kwargs):
            return [(40, 40, 60, 60)]
    monkeypatch.setattr(no_yunet, "_get_cascade", lambda: Cascade())
    monkeypatch.setattr(no_yunet, "_local_verdict", lambda img, box, score: True)
    monkeypatch.setattr(no_yunet, "FACE_PRIVACY_ENABLED", True)
    monkeypatch.setattr(no_yunet, "is_artwork", lambda path: False)
    monkeypatch.setattr(no_yunet, "looks_like_art", lambda path: False)
    photo = tmp_path / "visitor.jpg"
    cv2.imwrite(str(photo), np.full((200, 200, 3), 128, np.uint8))
    out = no_yunet.blur_human_faces(photo)
    assert out.name.endswith("_partial.png") and out.is_file()
    assert no_yunet.blur_human_faces(photo) == out    # rebuilt each time: never read back as a cache
    assert not [p for p in (tmp_path / "cache").iterdir() if not p.name.endswith("_partial.png")]
