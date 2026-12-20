"""r5 review F4: the operator's chat never shows a run's file names or a host path, on every send path.

r5 item 6 named assets as the operator knows them (src/asset_names.operator_text) on the screens it found. The review
found real names it still let through and send paths that skipped it:
- real data (production sample): a Photo rights finding listed the parallax clips by file ("scene_01.mp4, ..."), and
  a Pictures note named a cached beat picture ("shown instead (beat05_2_d375732b7b74337a.jpg)"); gapNN_N.jpg is the
  same class;
- send paths: send_photo's new-message caption, nudge, the progress card's first send and self-heal resend (the edit
  path was named, the resend sent the text as it was), _answer_callback's toasts, and the upload wizard's error toast
  (str(exc)[:150], an OSError's host path cut before it was named).
Applied per operator-facing path, never in _api: a post's own text quoted to the operator is never rewritten.
Each path is drawn here with the leaking names and scanned with this file's own pattern."""
import re

import pytest
from PIL import Image

import test_ui01a_notifications_panel as ui01a
from src import notifications

USER_DIR = "C:\\Users\\op\\relic-and-riddle"
LEAKY = (f"beat 5: a related photo is shown instead (beat05_2_d375732b7b74337a.jpg); "
         f"{USER_DIR}\\output\\run_r5\\parallax\\scene_03.mp4 and gap02_2.jpg could not be read")
# This file's own scan: any media file name, or a host's absolute path
SCAN = re.compile(r"[\w-]+\.(?:jpe?g|png|webp|tiff?|mp4|mov)\b|(?<![\w/])[A-Za-z]:[\\/]"
                  r"|(?<![\w:/.])/(?:home|Users|tmp)/", re.I)


def leaks(text) -> list[str]:
    return SCAN.findall(str(text or ""))


def named(text: str) -> bool:   # the clip and the fetched picture by their beats
    return "beat 3's moving shot" in text and "beat 2's picture" in text


@pytest.mark.parametrize("raw, said", [
    ("Photo rights: scene_01.mp4, scene_03.mp4", "Photo rights: beat 1's moving shot, beat 3's moving shot"),
    ("shown instead (beat05_2_d375732b7b74337a.jpg)", "shown instead (beat 5's picture)"),
    ("gap02_2.jpg was fetched", "beat 2's picture was fetched"),
    ("cached as gap02_2_ac9c2fa6dc1e110c.jpg", "cached as beat 2's picture"),
    ("beat11_1_68c6601ac9a8be23_dbd534505a3067fd.jpg", "beat 11's picture"),   # two digests (production sample)
    ("line04_1.jpg", "beat 4's picture"),
    (f"{USER_DIR}\\output\\run_r5\\parallax\\scene_12.mp4 is unverified", "beat 12's moving shot is unverified"),
])
def test_the_rules_name_moving_shots_and_beat_pictures(raw, said):
    from src.asset_names import operator_text
    assert operator_text(raw) == said


def test_the_photo_rights_finding_names_its_clips_by_beat():
    """The real finding (production sample, run_trepanation_miracle): the rights check lists each clip's whole path."""
    from src import release
    check = {"name": "asset_rights", "status": "needs_review",
             "detail": [f"{USER_DIR}\\output\\run_r5\\parallax\\scene_01.mp4",
                        f"{USER_DIR}\\output\\run_r5\\parallax\\scene_03.mp4"]}
    found = release.check_problems(check)
    assert leaks(" ".join(found)) == [], found
    assert any("beat 1's moving shot" in f for f in found) and any("beat 3's moving shot" in f for f in found)


@pytest.fixture
def bot(db, monkeypatch):
    bot, fake = ui01a.make_bot(db, monkeypatch)
    bot.fake = fake
    yield bot
    for timer in list(bot.__dict__.get("_nudge_timers", ())):   # a nudge's leave timer: never left running
        timer.cancel()


def _sent(fake, *methods) -> list[str]:
    return [str(d.get("text") or d.get("caption") or "") for method, d in fake.calls if method in methods]


def test_a_new_photo_message_names_no_file_or_path(bot, tmp_path):
    picture = tmp_path / "sheet.jpg"
    Image.new("RGB", (20, 20), "grey").save(picture)
    bot.send_photo(picture, "🖼 <b>Pictures</b>\n" + LEAKY)
    [caption] = _sent(bot.fake, "sendPhoto")
    assert leaks(caption) == [] and named(caption), caption


def test_a_nudge_names_no_file_or_path(bot, monkeypatch):
    monkeypatch.setattr(bot, "NUDGE_SECONDS", 3600)
    bot.nudge("⚠️ " + LEAKY)
    [text] = _sent(bot.fake, "sendMessage")
    assert leaks(text) == [] and named(text), text


def test_the_progress_cards_resend_names_no_file_or_path(bot, db):
    topic = db.list_all_topics()[0]["id"]
    db.create_run("run_r5_progress", topic)
    db.update_run("run_r5_progress", "producing")
    bot.update_progress_card(5, 2, 8, "Petra", "run_r5_progress", details=LEAKY, redraw=True)
    sent = _sent(bot.fake, "sendMessage")
    assert sent and all(leaks(t) == [] for t in sent), sent
    assert any(named(t) for t in sent)


def test_a_toast_names_no_file_or_path(bot):
    bot._answer_callback("cq-r5", LEAKY[:180])
    [toast] = _sent(bot.fake, "answerCallbackQuery")
    assert leaks(toast) == [] and named(toast), toast


def test_the_upload_wizards_error_toast_is_named_before_it_is_cut(bot, db, monkeypatch):
    """An OSError's host path in the wizard's ValueError: cut at 150 characters first, the rest of a path was a part of
    the user's folder, which no rule can name."""
    from src import config
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)   # an item's action, as production
    db.set_setting("telegram_dashboard_id", "60")
    bot.layout.ensure()

    class Wizard:
        def answer(self, chat_id, user_id, licence, expected_id=None, expected_stage=None):
            raise ValueError(f"The photo could not be read: {USER_DIR}\\cache\\uploads\\a-long-folder-name-"
                             f"{'x' * 90}\\beat05_2_d375732b7b74337a.jpg")

        def load(self, chat_id, user_id):
            return None
    monkeypatch.setattr(bot, "image_wizard", lambda: Wizard())
    notifications.say(bot.notify, "⚠️ <b>Upload</b>\n<b>Petra</b>\nChoose its licence.", group="needs",
                      key="probe:upload", run="r1", replace=True,
                      actions=[{"text": "CC BY 4.0", "callback_data": "uploadlic:u1:CC BY 4.0"}])
    item = next(i for i in notifications.open_items(db) if i["dedupe_key"] == "probe:upload")
    action = item["actions"][0]
    ui01a.tap(bot, f"n:{item['id']}:{notifications.action_ref(action)}", lambda a, r: "")
    toasts = _sent(bot.fake, "answerCallbackQuery")
    shown = toasts + [str(i.get("last") or "") + str(i.get("body") or "") for i in notifications.open_items(db)]
    assert toasts and all(leaks(t) == [] for t in shown), shown
    assert not any("Users" in t or "op\\" in t for t in shown), shown


def test_a_toast_named_after_its_caller_fitted_it_stays_within_telegrams_limit(bot):
    """r5 re-review N2: the naming runs after a caller fitted the toast (notifications.toast, 200 characters), and a
    name is longer than its file: a 197-character toast holding "26_commons.png" became 208, which Telegram refuses
    (answerCallbackQuery's text is at most 200 characters), and the toast was lost."""
    from src.notifications import TOAST_LIMIT, toast
    said = "The crop of 26_commons.png could not be drawn: the frame is too narrow for its subject"
    fitted = toast(said + " and so on" * ((197 - len(said)) // 10) + "." * ((197 - len(said)) % 10))
    assert len(fitted) == 197 and "26_commons.png" in fitted
    bot._answer_callback("cq-r5-long", fitted)
    [sent] = _sent(bot.fake, "answerCallbackQuery")
    assert len(sent) <= TOAST_LIMIT and leaks(sent) == [], (len(sent), sent)
    assert "one of the topic's photos" in sent
