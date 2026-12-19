"""r3 Windows CI: production's tree keeps files checked out with CRLF before the repository kept LF (2026-10-24), and
the Windows CI shards run the suite in a CRLF checkout. A hash recorded for a tracked TEXT file on an LF checkout
(the font licence notices in fonts/license_evidence.json) must still match there: with a CRLF notice, every derived
face was refused ("Derived font requires intact source rights: Anton-Regular.ttf"), src/video_composer.py could not
be imported, and 130 test files failed to collect. Binary files are compared byte for byte, as before."""
import hashlib
import json
import shutil
from pathlib import Path

from src import credits, font_evidence, video_qa

ROOT = Path(__file__).resolve().parent.parent
FONTS = ROOT / "fonts"


def _lf(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n")


def _fonts_copy(tmp_path: Path, crlf: bool) -> Path:
    """fonts/ (the faces, the catalogue and the notices) copied, every notice with LF or CRLF line endings."""
    fonts = tmp_path / "fonts"
    shutil.copytree(FONTS, fonts, ignore=shutil.ignore_patterns("cache"))
    for notice in (fonts / "licenses").iterdir():
        text = _lf(notice.read_bytes())
        notice.write_bytes(text.replace(b"\n", b"\r\n") if crlf else text)
    return fonts


def test_a_text_files_hashes_cover_both_line_endings_and_nothing_else(tmp_path):
    lf, crlf = tmp_path / "lf.txt", tmp_path / "crlf.txt"
    lf.write_bytes(b"one\ntwo\n")
    crlf.write_bytes(b"one\r\ntwo\r\n")
    assert credits.text_sha256s(lf) == credits.text_sha256s(crlf) == {
        hashlib.sha256(b"one\ntwo\n").hexdigest(), hashlib.sha256(b"one\r\ntwo\r\n").hexdigest()}
    assert hashlib.sha256(b"one\ntwo!\n").hexdigest() not in credits.text_sha256s(lf)   # a changed byte never matches
    assert credits.text_sha256s(tmp_path / "absent.txt") == set() and credits.text_sha256s(None) == set()


def test_a_font_keeps_its_rights_when_its_licence_notice_is_checked_out_with_crlf(tmp_path):
    record = next(r for r in json.loads((FONTS / "license_evidence.json").read_text(encoding="utf-8"))["fonts"]
                  if r["file"] == "Anton-Regular.ttf")
    for crlf in (False, True):
        fonts = _fonts_copy(tmp_path / str(crlf), crlf)
        notice = fonts / record["license_file"]
        assert (b"\r\n" in notice.read_bytes()) is crlf
        valid, found = font_evidence.font_rights(fonts / "Anton-Regular.ttf")
        assert valid, (crlf, found)
        # the notice's words still bind: one changed word is refused, whatever the line endings
        notice.write_bytes(notice.read_bytes().replace(b"Font Software", b"Font Softwares", 1))
        assert not font_evidence.font_rights(fonts / "Anton-Regular.ttf")[0], crlf


def test_the_font_licence_record_holds_for_a_video_when_the_notice_is_crlf(tmp_path):
    """The publish-time check of a video's font licence record (video_qa): the catalogue entry's licence hash, taken
    on an LF checkout, still holds for a CRLF notice; a changed notice still does not."""
    fonts = _fonts_copy(tmp_path, crlf=True)
    face = fonts / "Anton-Regular.ttf"
    notice = fonts / "licenses" / "Anton-Regular.ttf.OFL.txt"
    manifest = tmp_path / "composition.json"
    manifest.write_text(json.dumps({"fonts": {str(face): credits.sha256_file(face)}}), encoding="utf-8")
    recorded_lf = hashlib.sha256(_lf(notice.read_bytes())).hexdigest()   # as the video recorded it, on LF
    data = {"composition_manifest": {"path": str(manifest)},
            "resource_evidence": [{"path": str(notice), "sha256": recorded_lf}]}
    catalogue = fonts / video_qa.FONT_CATALOGUE
    assert video_qa._repository_record_problem(catalogue, "", data, tmp_path) == ""
    notice.write_bytes(notice.read_bytes().replace(b"Font Software", b"Font Softwares", 1))
    assert video_qa._repository_record_problem(catalogue, "", data, tmp_path) == \
        "the font licence record's entry for Anton-Regular.ttf has changed"
