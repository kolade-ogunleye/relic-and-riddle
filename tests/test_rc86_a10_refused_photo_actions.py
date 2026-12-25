"""rc86 bot fixes 1, A10: a refused photo action answers on the screen it was tapped on.

Approve, keep or drop tapped for a set that is not there (no set, a set that is gone, an unknown topic) left the
navigator as it stood and filed an Info item "That did not work: ...". A stale keep or drop on a set that exists
already answered on the navigator ("These photos changed. Open the current set."); the refused ones now do too, with a
way on, and file nothing. The real handler runs behind the real bot."""
import json

import pytest

from src import control, notifications
from src.telegram_images import topic_ref
from tests.test_tg_g4_fix import SyncPool, _pool
from tests.test_ui01b_dashboard_in_place import clean_chat as clean_chat
from tests.test_ui01b_dashboard_in_place import make_bot


def _rig(db, monkeypatch, tmp_path):
    assets = tmp_path / "assets"
    first, second, _ = db.list_all_topics()
    _pool(assets / first["id"])                                        # the first topic has a set, the second none
    bot, wire = make_bot(db, monkeypatch)
    monkeypatch.setattr(bot, "_background", lambda: SyncPool())
    handle = control.make_command_handler(db, lambda: None, lambda: "", send_photo=bot.send_photo, assets_dir=assets)
    return bot, wire, handle, bot.show_dashboard("the photo sheet"), first["id"], second["id"]


def _tap(bot, handle, panel, data):
    bot._process_update({"callback_query": {"id": f"tap-{data}", "data": data, "from": {"id": 7},
                                            "message": {"message_id": panel, "chat": {"id": 100}}}}, handle)


def _rows(db):
    with db._conn() as conn:
        return conn.execute("SELECT COUNT(*) FROM notifications").fetchone()[0]


@pytest.mark.parametrize(("data", "words"), [
    ("imgok:{none}", "This topic has no fetched images; open /photos to fetch or upload"),      # no set
    ("imgok:~deadbeefdeadbeefdead:deadbeef", "No unique fetched image set; open /photos"),      # a set that is gone
    ("photoundo:nosuchtopic:deadbeef", "Use a topic number or ID from /photos"),
])
def test_a_refused_photo_action_answers_on_the_navigator_and_files_no_item(db, tmp_path, monkeypatch, data, words):
    bot, wire, handle, panel, has_set, none = _rig(db, monkeypatch, tmp_path)
    before = _rows(db)
    _tap(bot, handle, panel, data.format(none=none))
    shown = wire.messages[panel]
    assert shown["text"] == f"🤔 That is no longer here.\n{words}"       # base: still "the photo sheet"
    rows = json.loads(shown["reply_markup"])["inline_keyboard"]
    assert [[b["callback_data"] for b in row] for row in rows] == [["cimages:", "cdash:"]]     # a way on, and home
    assert _rows(db) == before                                          # base: 1 new row, "That did not work"
    assert not [i for i in notifications.open_items(db) if "did not work" in (i["title"] + i["body"])]
    assert not any("did not work" in str(d.get("text") or "") for _, d in wire.calls)


def test_a_stale_tap_on_a_set_that_exists_still_offers_the_current_set(db, tmp_path, monkeypatch):
    """The answer the refused ones now sit beside (itself unchanged by this row), on the same navigator."""
    bot, wire, handle, panel, has_set, none = _rig(db, monkeypatch, tmp_path)
    _tap(bot, handle, panel, f"imgok:{none}")
    assert wire.messages[panel]["text"].startswith("🤔 That is no longer here.")    # base: "the photo sheet"
    _tap(bot, handle, panel, f"imgok:{topic_ref(has_set)}@deadbeef")
    assert wire.messages[panel]["text"].startswith("Images changed since this review. Open its photo set again")


def test_keep_and_drop_are_typed_and_no_button_runs_them(db, tmp_path, monkeypatch):
    """No screen draws a button with these codes, so rc92's safe approval counts such a tap among the old ones: the set
    stays as it is and Home opens. Typed (/photos N keep 2), they work and refuse as before."""
    bot, wire, _handle, panel, has_set, _none = _rig(db, monkeypatch, tmp_path)
    for data in (f"keep:{has_set} @deadbeef 1", f"drop:{has_set} @deadbeef 1"):
        _tap(bot, lambda *a: pytest.fail("handed on as a command"), panel, data)
        assert "RELIC" in wire.messages[panel]["text"]


def test_a_refused_screen_button_is_answered_there_with_no_back_to_itself(db, tmp_path, monkeypatch):
    """The same answer for any button a handler refuses: a screen's own button (Covers) refused on the navigator
    says so there, and its Back is never the screen that was just refused (rc86 A11)."""
    bot, wire, handle, panel, first, none = _rig(db, monkeypatch, tmp_path)
    bot._panel_trail[panel] = ["cdash:", "covers:"]                    # as the poll loop leaves it for this tap
    before = _rows(db)

    def refuses(action, args):
        raise ValueError("Nothing to show a cover for yet")
    _tap(bot, refuses, panel, "covers:")
    message = wire.messages[panel]
    rows = [[b["text"] for b in row] for row in json.loads(message["reply_markup"])["inline_keyboard"]]
    assert message["text"] == "🤔 Nothing to show a cover for yet"     # base: the navigator as it stood
    assert rows == [["🏠 Dashboard"]] and _rows(db) == before          # base: an Info item "That did not work"
