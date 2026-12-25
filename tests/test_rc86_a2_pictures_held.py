"""rc86 bot fixes 1, A2: the Pictures hub lists the held approved sets, and only those.

control.images_text kept the approved-but-held sets in the list `held`, and its rights-short branch rebound the same
name to a string (image_review.rights_held_text). A set short for rights listed BEFORE an approved, held topic then
raised AttributeError ("'str' object has no attribute 'append'": the Pictures hub and /photos did not open); with
rights-short sets only, "Approved but held" counted the string's characters and listed them one a line."""
import pytest

from src import control
from tests import test_r3_fixes_b as fixes_b
from tests.test_r5_held_topics_readiness import HOLDS
from tests.test_stab_rights_readiness import save_pool, unknown_author

assets = fixes_b.assets
SHORT, HELD = "01_topic", "02_topic"   # conftest's bank, in the hub's order: the rights-short set comes first


def _hub(db, assets):
    """The Pictures hub as the bot opens it (Dashboard › Pictures, and a typed /photos)."""
    handler = control.make_command_handler(db, lambda: None, lambda **kw: "", assets_dir=assets,
                                           send_message=lambda *a, **k: None)
    text, _buttons = handler("cimages", "")
    assert handler("images", "")[0] == text
    return text.split("\n")


def _block(lines, head):
    at = next((i for i, line in enumerate(lines) if line.startswith(head)), None)
    if at is None:
        return None
    end = next((i for i in range(at + 1, len(lines)) if not lines[i]), len(lines))
    return lines[at + 1:end]


@pytest.mark.parametrize("kind", sorted(HOLDS))
def test_a_rights_short_set_before_an_approved_held_topic_opens_with_one_held_line(db, assets, kind):
    hold, words = HOLDS[kind]
    save_pool(assets / SHORT, [unknown_author(i) for i in range(1, 14)], reviewed=False)
    fixes_b._photo_set(assets / HELD, 12)
    hold(db)
    lines = _hub(db, assets)                                   # base: AttributeError
    assert "<b>Photo sets</b> · 1 approved · 0 to review · 1 short" in lines
    assert "<b>Approved but held</b> · 1 · production will not pick them now" in lines
    [held] = _block(lines, "<b>Approved but held</b>")           # exactly the one held approved set
    assert held.startswith(f"  • #2 · Topic 2 · 12 photos · {words}"), held
    [short] = _block(lines, "<b>Short of ")
    assert short == ("  • #1 · Topic 1 · 13 photos · has 0, needs at least 9 usable pictures · "
                     "13 held back for rights (author unknown)")


def test_rights_short_sets_alone_show_no_held_block(db, assets):
    save_pool(assets / SHORT, [unknown_author(i) for i in range(1, 14)], reviewed=False)
    lines = _hub(db, assets)
    assert "<b>Photo sets</b> · 0 approved · 0 to review · 1 short" in lines
    assert _block(lines, "<b>Approved but held</b>") is None, lines   # base: "· 40 ·" and a line a character
    assert len(_block(lines, "<b>Short of ")) == 1


def test_a_held_set_listed_before_a_rights_short_one_is_still_one_line(db, assets):
    """The other order (the held topic first), which did not crash on the base but lost the held list all the same."""
    fixes_b._photo_set(assets / SHORT, 12)
    save_pool(assets / HELD, [unknown_author(i) for i in range(1, 14)], reviewed=False)
    db.create_run("r_w", SHORT)
    db.record_approval("r_w", SHORT)
    db.update_run("r_w", "pending_approval")
    lines = _hub(db, assets)
    assert "<b>Approved but held</b> · 1 · production will not pick them now" in lines
    assert len(_block(lines, "<b>Approved but held</b>")) == 1
