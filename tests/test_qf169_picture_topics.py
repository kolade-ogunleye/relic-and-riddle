"""Every actionable number in Pictures refers to the database topic displayed beside it."""
import pytest

from src import control
from src.credits import load_credits
from tests.test_control import _image_set


def _button(rows, *, label=None, action=None):
    return next(b for row in rows for b in row if
                (b["text"] == label if label else b.get("callback_data", "").startswith(action + ":")))


def _tap(handler, button):
    action, ref = button["callback_data"].split(":", 1)
    return handler(action, ref)


def _rename_third(db, topic_id):
    with db._conn() as conn:
        conn.execute("UPDATE topics SET id=?, title='Canal & Garden' WHERE id='03_topic'", (topic_id,))


@pytest.mark.parametrize("topic_id", ["01_garden", "Review"])
def test_displayed_number_and_copied_edit_change_only_that_topic(db, tmp_path, topic_id):
    _rename_third(db, topic_id)
    first = _image_set(tmp_path, "01_topic", n=2)
    third = _image_set(tmp_path, topic_id, n=2)
    before = load_credits(first)
    sheets = []
    handler = control.make_command_handler(db, lambda: None, lambda: "", assets_dir=tmp_path,
                                           send_photo=lambda *args: sheets.append(args) or True)

    hub, rows = handler("cimages", "")
    assert "#3 · Canal &amp; Garden · 2 photos" in hub
    picker, rows = _tap(handler, _button(rows, action="imagepick"))
    assert "<b>#3</b> · Canal &amp; Garden" in picker
    detail, rows = _tap(handler, _button(rows, label="3"))
    assert "#3 · Canal &amp; Garden" in detail
    _tap(handler, _button(rows, action="review"))
    path, caption, rows = sheets[-1]
    assert path.parent == third and "#3 · Canal &amp; Garden" in caption

    command = _button(rows, label="📎 Copy drop command")["copy_text"]["text"] + "1"
    verb, args = command[1:].split(" ", 1)
    handler(verb, args)
    assert len(load_credits(third)["images"]) == 1
    assert load_credits(first) == before
    assert all((first / image["file"]).is_file() for image in before["images"])


@pytest.mark.parametrize("topic_id", ["01_" + "園" * 30, "1"])
def test_number_buttons_follow_the_same_id_after_renumbering(db, tmp_path, topic_id):
    _rename_third(db, topic_id)
    third = _image_set(tmp_path, topic_id, n=2)
    sheets = []
    handler = control.make_command_handler(db, lambda: None, lambda: "", assets_dir=tmp_path,
                                           send_photo=lambda *args: sheets.append(args) or True)
    _, photo_rows = handler("imagepick", "")
    _, review_rows = handler("reviewpick", "")
    photo, sheet = _button(photo_rows, label="3"), _button(review_rows, label="3")
    with db._conn() as conn:
        conn.execute("DELETE FROM topics WHERE id='01_topic'")

    detail, actions = _tap(handler, photo)
    assert "#2 · Canal &amp; Garden" in detail
    _tap(handler, sheet)
    path, caption, sheet_actions = sheets[-1]
    assert path.parent == third and "#2 · Canal &amp; Garden" in caption
    for rows in (photo_rows, review_rows, actions, sheet_actions):
        for row in rows:
            for button in row:
                assert len(button["text"]) <= 28
                assert len(button.get("callback_data", "").encode()) <= 64


def test_missing_topic_id_cannot_fall_through_to_another_sets_suffix(db, tmp_path):
    other = _image_set(tmp_path, "02_01_topic", n=2)
    handler = control.make_command_handler(db, lambda: None, lambda: "", assets_dir=tmp_path)
    with pytest.raises(ValueError):
        handler("review", "01_topic")
    with pytest.raises(ValueError):
        control._resolve_topic_dir("2", tmp_path)
    assert len(load_credits(other)["images"]) == 2
