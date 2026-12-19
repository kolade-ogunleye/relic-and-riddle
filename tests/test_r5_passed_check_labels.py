"""No check on the "✅ Passed" list reads as a failure (r5, 2026-12-19).

The review panel's Checks page lists every passed check by its plain name (review_panel, "✅ Passed · N"), from
release.PLAIN_CHECKS or, for a check it does not name, the check's key in words. The passed check signed_figures_agree
was named "Signed figures disagree", and the unnamed picture_black, picture_freeze and audio_dropout read "Picture
black", "Picture freeze" and "Audio dropout": faults, on the list of what passed. A name says what was checked; a
fault word is the subject of a "... check" only. Every check a release report can hold is swept, by its source."""
import pathlib
import re

import pytest

from src import release

FAULT_WORDS = re.compile(r"\b(disagree\w*|fail\w*|missing|wrong|errors?|blocked|mismatch\w*|unreadable|invalid|"
                         r"broken|black|frozen|freeze|dropouts?|drift|clipp\w*|silen\w*|flash\w*|too|no|not|bad)\b",
                         re.I)
_SRC = pathlib.Path(__file__).resolve().parents[1] / "src"
_NAMED = [r"""["']name["']\s*:\s*["']([a-z][a-z_]+)["']\s*,\s*["']status["']""",   # {"name": ..., "status": ...}
          r"""\badd\(\s*["']([a-z][a-z_]+)["']""",                       # write_release_report's add()
          r"""^\s+name\s*=\s*["']([a-z][a-z_]+)["']\s*$"""]                        # picture_qa's gates


def _check_names() -> set[str]:
    names = set(release.PLAIN_CHECKS)
    for module in ("release.py", "picture_qa.py", "audio_qa.py", "video_qa.py", "music_content_id.py"):
        path = _SRC / module
        if path.exists():
            text = path.read_text(encoding="utf-8")
            for pattern in _NAMED:
                names |= set(re.findall(pattern, text, re.M))
    from src import audio_qa
    return names | set(audio_qa.NAMES)


def test_the_sweep_finds_the_checks_of_each_source():
    names = _check_names()
    assert {"signed_figures_agree", "picture_black", "picture_freeze", "picture_flash", "audio_dropout", "audio_phone",
            "caption_rate", "graphic_colour_vision", "loudness", "facts"} <= names


@pytest.mark.parametrize("name", sorted(_check_names()))
def test_a_passed_checks_name_never_reads_as_a_failure(name):
    label = release.plain_check(name)
    fault = FAULT_WORDS.search(label)
    assert not fault or label.endswith(" check"), f"{name} is listed as passed as {label!r}"


def test_signed_figures_that_agree_are_listed_as_agreeing():
    assert release.plain_check("signed_figures_agree") == "Signed figures agree"

