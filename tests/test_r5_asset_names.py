"""r5 item 6: the operator's screens name an asset as the operator knows it, never by its file or a host path.

Checks said "a detail of one of the topic's photos is shown instead (26_commons.png)". 26_commons is a file; the
operator knows the photo by its number on the /photos sheet and its title ("photo 1, The north gate"), and a file's
number is not its sheet number (2026-10-27: naming 07_commons.jpg sent the operator to photo 7, when it was photo 3).
The same leak came from every surface that shows a run's notes or its checks' findings: the picture check's note
(its crop "26_commons.png", a cached copy "02_commons_252b7ccef833848f.jpg", a held repeat), the release gate's
findings ("Carousel slide 1 (carousel_slide_01.jpg)", "carousel/carousel_slide_03.jpg: ...", a rights finding that
named the photo's whole path), a notice's error, a failed run's reason (production sample, 2026-11-08: 02_commons_
<digest>.jpg on Antikythera's card; carousel_slide_01.jpg, story_02_reveal.jpg, thumbnail_cover.jpg, graphic_scale.mp4
in its checks).

Each surface is drawn for real from a realistic run and topic set, and its text is scanned with this file's own
patterns (not the module's), so a surface that still leaks fails here."""
import html
import json
import re
from pathlib import Path

import pytest
from PIL import Image

import test_ui01e_review_panel as ui01e
from src import config, scene_planner

# This file's own scan: a photo of the set by its file (NN_commons...), or a host's absolute path
FILE_NAME = re.compile(r"\b\d{1,3}_commons[\w-]*\.[a-z]{3,4}\b", re.I)
HOST_PATH = re.compile(r"(?<![\w/])[A-Za-z]:[\\/]|(?<![\w:/.])/(?:home|Users|tmp)/")
RUN_FILE = re.compile(r"\b(?:carousel_slide_\d+|story_\d+\w*|thumbnail_cover|graphic_[a-z]+)\.[a-z0-9]{3,4}\b")
USER_DIR = "C:\\Users\\someone.LAB\\relic-and-riddle"

# The topic's set: (file, title, the vision check's verdict). The sheet puts photos that show the topic first, so
# 26_commons is photo 1 and 02_commons photo 3: a file's number is not its sheet number.
SET = [("02_commons.jpg", "File:Walls of the old city.jpg", None),
       ("05_commons.jpg", "File:Market hall interior.jpg", "partly"),
       ("26_commons.jpg", "File:The north gate at dawn.jpg", "yes")]


@pytest.fixture(autouse=True)
def clean_chat(monkeypatch):   # production's chat: the review panel, the notifications panel (as ui01e's tests)
    from src import telegram_bot
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)
    monkeypatch.setattr(config, "PUSH_ALERT_SECONDS", 8.0, raising=False)
    monkeypatch.setattr(config, "REVIEW_UNDO_MINUTES", 10.0, raising=False)
    monkeypatch.setattr(config, "REVIEW_APPROVE_UNDO_LEAD_MINUTES", 15.0, raising=False)
    monkeypatch.setattr(telegram_bot, "_video_dimensions", lambda path: {"width": 720, "height": 1280})


def leaks(text: str) -> list[str]:
    return FILE_NAME.findall(text) + HOST_PATH.findall(text) + RUN_FILE.findall(text)


def topic_set(tmp_path: Path, topic_id: str, monkeypatch) -> dict[str, str]:
    """The topic's photo set in an assets folder of its own; returns each file's /photos name."""
    from src.photo_orientation import sheet_name
    assets = tmp_path / "assets"
    folder = assets / topic_id
    folder.mkdir(parents=True)
    images = []
    for name, title, shows in SET:
        Image.new("RGB", (40, 30), "grey").save(folder / name)
        row = {"file": name, "title": title, "license": "CC BY 4.0"}
        if shows:
            row["vision_review"] = {"shows_topic": shows, "usable": True, "safe": True, "duplicate_of": None}
        images.append(row)
    (folder / "credits.json").write_text(json.dumps({"images": images}), encoding="utf-8")
    monkeypatch.setattr(config, "ASSETS_DIR", assets)
    named = {row["file"]: sheet_name(folder, row) for row in images}
    assert named["26_commons.jpg"].startswith("photo 1, ") and named["02_commons.jpg"].startswith("photo 3, ")
    return named


def leaky_notes() -> str:
    """The picture check's lines as the run writes them (scene_planner.fit_note and hold_note, real report rows)."""
    fit = scene_planner.fit_note({"unshown": [
        {"beat": 4, "line": "The north gate faced the river.", "fallback": "detail_crop",
         "filled_by": "26_commons.png"},
        {"beat": 7, "line": "Its walls were rebuilt twice.", "fallback": "kept",
         "picture": "02_commons_252b7ccef833848f.jpg"},
        {"beat": 9, "line": "Traders met under one roof.", "fallback": "related", "related": "05_commons.jpg"}]})
    hold = scene_planner.hold_note({"short": True, "distinct": 3, "still_beats": 5, "merged": [],
                                    "repeats": [{"beat": 6, "first": 2, "picture": "05_commons.jpg"}]},
                                   ["26_commons.jpg"])
    return fit + "\n" + hold


def leaky_checks(topic_id: str) -> list[dict]:
    return [
        {"name": "visual_checks", "status": "fail", "detail": [
            {"issue": "Carousel slide 1 (carousel_slide_01.jpg): text over the subject: the title sits across the "
                      "gate."},
            {"issue": "carousel/carousel_slide_03.jpg: header_brand measures 4.21:1 on the delivered pixels (needs "
                      "4.5:1)"},
            {"issue": "Story frame 2 (story_02_reveal.jpg): text cut off mid-sentence."},
            {"issue": "Beat 2: the graphic does not show what the narration says here (graphic_scale.mp4); choose "
                      "a different picture for it."}]},
        {"name": "asset_rights", "status": "fail",
         "detail": [f"{USER_DIR}\\assets\\{topic_id}\\05_commons.jpg"]},
    ]


@pytest.fixture
def review(db, tmp_path, monkeypatch):
    """A delivered review whose run carries the leaky notes and findings, its topic's real photo set beside it."""
    bot, fake = ui01e.make_bot(db, monkeypatch)
    root, payload = ui01e.a_review(db, tmp_path, monkeypatch, "run_r5_names")
    from src import release
    report = release._ui01e_reports[str(root)]
    report["checks"] = report["checks"] + leaky_checks(payload["topic_id"])
    report["status"] = "fail"
    (root / "release_report.json").write_text(json.dumps(report), encoding="utf-8")
    named = topic_set(tmp_path, payload["topic_id"], monkeypatch)
    payload["scene_plan_note"] = leaky_notes()
    db.update_run("run_r5_names", "pending_approval", script_payload=payload)
    mid = ui01e.deliver(bot, db, root, payload, "run_r5_names")
    return bot, fake, mid, payload, report, named


def test_checks_names_every_photo_as_photos_does_and_shows_no_file_or_path(review):
    bot, fake, mid, payload, report, named = review
    key = bot.db.run_key("run_r5_names")
    ui01e.tap(bot, f"rvt:{key}:chk", mid)
    pages, seen = [], set()
    for n in range(1, 12):   # every page of Checks, through its own pager
        caption = fake.messages[mid].get("caption") or ""
        if caption in seen:
            break
        seen.add(caption)
        pages.append(caption)
        ui01e.tap(bot, f"rvi:{key}:{n + 1}", mid)
    text = html.unescape("\n".join(pages))
    assert "Pictures checked against their lines" in text and "Carousel slide 1" in text   # the leaky lines are here
    assert leaks(text) == [], leaks(text)
    # Named as /photos names them: the crop and the cached copy by the photo they were made from
    assert f"a detail of one of the topic's photos is shown instead ({named['26_commons.jpg']})" in text
    assert named["02_commons.jpg"] in text and named["05_commons.jpg"] in text
    assert "carousel slide 3: header_brand" in text and "(the scale graphic)" in text


def test_the_review_summary_and_the_review_card_show_no_file_or_path(review):
    bot, fake, mid, payload, report, named = review
    summary = html.unescape(fake.messages[mid].get("caption") or "")
    assert leaks(summary) == [], leaks(summary)
    from src.telegram_bot import TelegramApprovalBot
    card = html.unescape(TelegramApprovalBot.format_card_text(payload, "run_r5_names", report))
    assert "Pictures checked against their lines" in card
    assert leaks(card) == [], leaks(card)
    assert named["26_commons.jpg"] in card


def test_a_notice_and_a_dashboard_screen_name_no_file_or_host_path(db, tmp_path, monkeypatch):
    import test_ui01a_notifications_panel as ui01a
    from src import notifications
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)
    bot, fake = ui01a.make_bot(db, monkeypatch)
    topic = db.list_all_topics()[0]["id"]
    named = topic_set(tmp_path, topic, monkeypatch)
    db.create_run("run_r5_notice", topic)
    db.set_setting("telegram_dashboard_id", "60")
    bot.layout.ensure()
    bot.notify("⚠️ <b>Repair stopped</b>\n<b>Petra</b>\nRepair stopped: beat 2 (graphic_scale.mp4) was flagged; "
               f"26_commons.png could not be read from {USER_DIR}\\output\\run_r5_notice\\beat_images\\26_commons.png.",
               group="needs", key="repair:r5", run="run_r5_notice")
    item = next(i for i in notifications.open_items(db) if i["dedupe_key"] == "repair:r5")
    shown = item["title"] + "\n" + item["body"]
    assert leaks(shown) == [], leaks(shown)
    assert named["26_commons.jpg"] in shown and "the scale graphic" in shown
    # Any dashboard screen: a host path never reaches the chat
    bot.show_navigation_panel(60, f"⚠️ Interrupted: {USER_DIR}\\output\\run_r5_notice\\voiceover.mp3 is missing.")
    sent = [str(d.get("text") or "") for method, d in fake.calls if method in ("sendMessage", "editMessageText")]
    assert sent and all(not HOST_PATH.search(t) for t in sent), sent
    assert any("voiceover.mp3 is missing" in t for t in sent)


def test_a_failed_runs_reasons_name_no_file_or_host_path(db, tmp_path, monkeypatch):
    from src import control
    topic = db.list_all_topics()[0]["id"]
    named = topic_set(tmp_path, topic, monkeypatch)
    db.create_run("run_r5_failed", topic)
    db.update_run("run_r5_failed", "failed",
                  error=f"MissingAssetsError: {USER_DIR}\\assets\\{topic}\\05_commons.jpg could not be opened")
    run = db.get_run("run_r5_failed")
    monkeypatch.setattr(control, "_read_run_json", lambda run_id, name: None)
    reasons = "\n".join(control._run_findings(db, run))
    assert leaks(reasons) == [], reasons
    assert named["05_commons.jpg"] in reasons
    said = control.short_reason("OSError: cannot read /home/op/relic/output/run_r5_failed/carousel/"
                                "carousel_slide_02.jpg")
    assert leaks(said) == [], said
    assert said == "cannot read carousel slide 2"
    # With its release report, the gate's findings name the photo by its sheet number too
    monkeypatch.setattr(control, "_read_run_json",
                        lambda run_id, name: {"status": "fail", "checks": leaky_checks(topic)})
    reasons = "\n".join(control._run_findings(db, run))
    assert leaks(reasons) == [], reasons


def test_an_unreadable_photo_on_the_sheet_is_named_by_its_sheet_number(tmp_path, monkeypatch):
    from src.credits import unreadable_tiles
    named = topic_set(tmp_path, "r5_topic", monkeypatch)
    folder = tmp_path / "assets" / "r5_topic"
    (folder / "02_commons.jpg").write_bytes(b"not a picture")
    images = json.loads((folder / "credits.json").read_text(encoding="utf-8"))["images"]
    bad = unreadable_tiles(folder, images)
    assert bad and bad[0][1] == named["02_commons.jpg"]
    assert leaks(bad[0][1]) == []


# -------------------------------------------------------------------------------- the naming rules themselves
@pytest.mark.parametrize("raw, said", [
    ("Carousel slide 1 (carousel_slide_01.jpg): text over", "Carousel slide 1: text over"),
    ("Story frame 2 (story_02_reveal.jpg): cut off", "Story frame 2: cut off"),
    ("Reel cover 1 (thumbnail_cover.jpg): text over", "Reel cover 1: text over"),
    ("carousel/carousel_slide_03.jpg: header_brand", "carousel slide 3: header_brand"),
    ("does not show it (graphic_scale.mp4); choose", "does not show it (the scale graphic); choose"),
    ("Slide 4 (carousel_slide_04.jpg) is blank", "Slide 4 is blank"),
    ("Beat 2: the graphic graphic_map.mp4 is on screen", "Beat 2: the map graphic is on screen"),
    ("photo kept (07_commons.jpg)", "photo kept"),                      # no set known: the bracket only repeated it
    ("from /home/op/app/output/run_1/voice.json, then", "from voice.json, then"),
    ("C:/Users/op/app/x.png.", "x.png."),
    # Never touched: a Commons title, a URL, a track's own title (its credit), a relative note with no file
    ("File:North_gate.jpg by A, https://commons.wikimedia.org/wiki/File:North_gate.jpg",
     "File:North_gate.jpg by A, https://commons.wikimedia.org/wiki/File:North_gate.jpg"),
    ("🎵 Music: “soundscape1-freesound.wav” by Thoribass", "🎵 Music: “soundscape1-freesound.wav” by Thoribass"),
])
def test_operator_text_names_files_and_paths_as_the_operator_knows_them(raw, said):
    from src.asset_names import operator_text
    assert operator_text(raw) == said


def test_a_photo_and_its_copies_are_named_by_the_set_they_belong_to(tmp_path, monkeypatch):
    from src.asset_names import naming_for, operator_text
    named = topic_set(tmp_path, "r5_topic", monkeypatch)
    folder = tmp_path / "assets" / "r5_topic"
    for copy in ("26_commons.png", "26_commons_252b7ccef833848f.jpg", "26_commons.jpg"):
        assert operator_text(f"shows {copy} here", folder) == f"shows {named['26_commons.jpg']} here"
    with naming_for(folder):   # a surface's topic, for words written without it (a release check's finding)
        assert operator_text("(02_commons.jpg)") == f"({named['02_commons.jpg']})"
    assert operator_text("shows 02_commons.jpg") == "shows one of the topic's photos"   # the topic not known
    assert operator_text("shows 99_commons.jpg", folder) == "shows one of the topic's photos"   # not in the set
