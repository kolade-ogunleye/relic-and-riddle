"""rc86 bot fixes 1, A2, on the one list of rc93: a set held back for its rights beside an approved, held one. The two
once shared a name in the code, and the Pictures page did not open."""
import pytest

from src import control
from tests import test_r3_fixes_b as fixes_b
from tests.test_r5_held_topics_readiness import HOLDS
from tests.test_stab_rights_readiness import save_pool, unknown_author

assets = fixes_b.assets
SHORT, HELD = "01_topic", "02_topic"   # conftest's bank, in the list's order: the rights-short set comes first


@pytest.mark.parametrize("kind, first, second", [
    *((kind, SHORT, HELD) for kind in sorted(HOLDS)), ("undecided review", HELD, SHORT)])   # and in the other order
def test_each_topic_has_one_line_with_its_own_reason(db, assets, kind, first, second):
    hold, words = HOLDS[kind]
    save_pool(assets / first, [unknown_author(i) for i in range(1, 14)], reviewed=False)
    fixes_b._photo_set(assets / second, 12)
    if first == SHORT:
        hold(db)
    else:
        db.create_run("r_w", SHORT)
        db.record_approval("r_w", SHORT)
        db.update_run("r_w", "pending_approval")
    lines = control.picture_list(db, assets, "all")[0].split("\n")
    [short] = [line for line in lines if "held back for rights" in line]
    assert "⛔ 0 of 9, 13 held back for rights (author unknown)" in short
    [held] = [line for line in lines if "✅ 12 in use" in line]
    assert words in __import__("html").unescape(held)
    handler = control.make_command_handler(db, lambda: None, lambda **kw: "", assets_dir=assets)
    assert handler("images", "") == handler("cimages", "")
