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


# The name a check is listed by on every list: a neutral "... check", never a result (r5 review F3: "Signed figures
# agree" named a held run's two disagreeing values as agreeing on the blocked list and the hold line)
NEUTRAL = re.compile(r"\b(agree\w*|pass\w*|ok|fine|good|clean|match\w*)\b", re.I)


@pytest.mark.parametrize("name", sorted(_check_names()))
def test_a_checks_name_never_states_its_result(name):
    label = release.plain_check(name)
    assert not NEUTRAL.search(label), f"{name} is named {label!r}, which reads wrong on the other list"


def test_signed_figures_read_right_when_they_disagree_and_when_they_agree():
    from src.review_evidence import ReviewEvidence
    disagree = ["'8–13 tonnes' (narration) and '8 to 15 tonnes' (caption) state one quantity two ways"]
    held = {"status": "needs_review", "dry_run": False,
            "checks": [{"name": "signed_figures_agree", "status": "needs_review", "detail": disagree}]}
    assert release.plain_block_reasons(held) == ["Signed-figures check: " + disagree[0]]
    evidence = ReviewEvidence(held, {}, release.blocking_checks(held))
    assert evidence.hold == "A check blocks this version: Signed-figures check"
    passed = {"status": "pass", "checks": [{"name": "signed_figures_agree", "status": "pass",
                                            "detail": "No two signed values state one quantity two ways."}]}
    assert release.blocking_checks(passed) == []
    assert release.plain_check("signed_figures_agree") == "Signed-figures check"   # the "✅ Passed" list's name

