"""The review in the navigator (rc93, step 4 of the bot remodel; UI-01e's rules for what decides are unchanged).

A review is on record when it is delivered and opens when it is asked for: the navigator shows all it is made of, and
its video under it carries the verdict and the buttons. The bot runs down to its HTTP request; telegram_stand_in.Chat
keeps the chat as Telegram would, so what is left in it, what was bound and what a restart finds are read there."""

import json
import re
import shutil
import time
from datetime import UTC, datetime, timedelta
from itertools import count
from pathlib import Path

import pytest
from PIL import Image
from telegram_stand_in import Chat as FakeTelegram

from src import config, review_card, review_panel, telegram_bot

FIXTURE = (
    Path(__file__).resolve().parent / "fixtures" / "ui02_review_v2" / "run_gol_gumbaz_whispering_gallery_1793278143"
)


@pytest.fixture(autouse=True)
def clean_chat(monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)
    monkeypatch.setattr(config, "REVIEW_UNDO_MINUTES", 10.0, raising=False)
    monkeypatch.setattr(config, "REVIEW_APPROVE_UNDO_LEAD_MINUTES", 15.0, raising=False)
    monkeypatch.setattr(telegram_bot, "_video_dimensions", lambda path: {"width": 720, "height": 1280})


def make_bot(db, monkeypatch, fake=None, token="123:abc"):
    """A bot whose requests end at the stand-in, with its pinned card and Home in the chat."""
    from src import notice_conditions
    from src.telegram_bot import TelegramApprovalBot

    bot = TelegramApprovalBot(db=db, bot_token=token, chat_id="100", approver_ids={"7"})
    fresh, fake = fake is None, fake or FakeTelegram()
    monkeypatch.setattr(telegram_bot, "_post", fake.post)
    monkeypatch.setattr(telegram_bot.time, "sleep", lambda s: None)
    monkeypatch.setattr(bot, "_queue_navigation", lambda work: work() or True)
    monkeypatch.setattr(bot, "_delete_soon", lambda mid: bot.delete_message(mid) if mid else None)
    monkeypatch.setattr(notice_conditions, "current", lambda db_: [])
    bot.layout.timer = lambda *a, **k: type("T", (), {"start": lambda self: None, "daemon": True})()
    if fresh:
        bot.layout.tick(force=True)  # the chat as it stands: the pinned card and Home
        bot.show_dashboard()
        fake.calls.clear()
        fake.uploads.clear()
    return bot, fake


def a_review(db, tmp_path, monkeypatch, run_id, *, passing=True, slides=2, closes=None, topic=None):
    """The real development run's records (tests/fixtures/ui02_review_v2) in a folder of its own, with a stand-in
    video and cover (bytes only); `passing` turns its two failed checks to pass (an approvable version). Two carousel
    slides are its pictures; a Story picture, as an earlier release drew, is shown nowhere.
    `slides=0`: none drawn yet, as for a carousel drawn at its slot (a drawn one has no Preview carousel)."""
    from src import release
    from src.telegram_state import initialize

    initialize(db)
    root = tmp_path / run_id
    shutil.copytree(FIXTURE, root)
    report = json.loads((root / "release_report.json").read_text(encoding="utf-8"))
    if passing:
        report["status"] = "pass"
        report["checks"] = [{**c, "status": "pass"} for c in report["checks"]]
    (root / "release_report.json").write_text(json.dumps(report), encoding="utf-8")
    (root / "master.mp4").write_bytes(b"offline review video " + run_id.encode())
    Image.new("RGB", (20, 20), "blue").save(root / "thumbnail_cover.jpg")
    (root / "stories").mkdir(exist_ok=True)
    Image.new("RGB", (9, 16), "red").save(root / "stories" / "story_01.jpg")
    if slides:
        (root / "carousel").mkdir(exist_ok=True)
    for n in range(1, slides + 1):
        Image.new("RGB", (8, 10), "red").save(root / "carousel" / f"carousel_slide_{n:02d}.jpg")
    reports = getattr(release, "_ui01e_reports", {})
    reports[str(root)] = report
    release._ui01e_reports = reports
    monkeypatch.setattr(
        release,
        "write_release_report",
        lambda run, dry_run=False: release._ui01e_reports[str(Path(run["master_video_path"]).parent)],
    )
    payload = json.loads((root / "script_metadata.json").read_text(encoding="utf-8"))
    # each review its own topic while there is one: two versions of one topic never wait side by side
    with db._conn() as conn:
        made = {row[0] for row in conn.execute("SELECT topic_id FROM runs")}
    listed = [t["id"] for t in db.list_all_topics()]
    topic = topic or next((t for t in listed if t not in made), None)
    if not topic:
        topic = f"more_{len(made)}"
        with db._conn() as conn:
            row = dict(conn.execute("SELECT * FROM topics WHERE id=?", (listed[0],)).fetchone())
            row.update(id=topic, title=f"Topic {len(made) + 1}")
            marks = ",".join("?" * len(row))
            conn.execute(f"INSERT INTO topics ({','.join(row)}) VALUES ({marks})", tuple(row.values()))
    payload["topic_id"] = topic
    db.create_run(run_id, topic)
    db.update_run(
        run_id,
        "pending_approval",
        script_payload=payload,
        master_video_path=root / "master.mp4",
        thumbnail_cover_path=root / "thumbnail_cover.jpg",
    )
    return root, payload


def deliver(bot, db, root, payload, run_id, closes=None, open_=True):
    """The review is on record, and open (as after a tap on the pinned card) unless another one is. Returns the message
    with the buttons, or None."""
    sent = bot.send_approval_request(root / "master.mp4", root / "thumbnail_cover.jpg", payload, run_id)
    if closes is not None:
        with db._conn() as conn:
            conn.execute("UPDATE approvals SET expires_at=? WHERE run_id=?", (closes, run_id))
    if sent and open_ and not bot.review.message():
        bot.review.open(run_id)
    return bot.review.board() if sent else None


_QUERIES = count()


def tap(bot, data, mid, qid=None, handler=None):
    """A tap on the button drawn with this code (and its run): with the revision and the prompt it carries."""
    fake = telegram_bot._post.__self__
    data = next(
        (
            b["callback_data"]
            for row in rows(fake, mid)
            for b in row
            if b.get("callback_data", "").rpartition(":")[0] == data
            or (data.startswith("v2.ok:") and b.get("callback_data", "").startswith(data + ":"))
        ),
        data,
    )
    return bot.review.tap(
        {
            "id": qid or f"q{next(_QUERIES)}",
            "data": data,
            "from": {"id": 7, "first_name": "Op"},
            "message": {"message_id": mid, "chat": {"id": 100}},
        },
        handler,
    )


def rows(fake, mid):
    return fake.rows(mid)


def labels(fake, mid):
    return [[b["text"] for b in row] for row in rows(fake, mid)]


def callback_for(fake, mid, label):
    """The code of the button with these words; its picture sign may be left out."""
    return next(
        b["callback_data"] for row in rows(fake, mid) for b in row if label in (b["text"], b["text"].partition(" ")[2])
    )


def approve_of(fake, mid):
    """The data of the Approve on the card, or None: found by its code, whatever episode it names."""
    return next(
        (b["callback_data"] for row in rows(fake, mid) for b in row if b.get("callback_data", "").startswith("v2.ok:")),
        None,
    )


def caption(fake, mid):
    """What a message says: a video's words (HTML), or a card's (its blocks, a line each)."""
    m = fake.messages.get(mid) or {}
    return m.get("caption") or (
        review_card.read(json.loads(m["rich_message"])["blocks"]) if m.get("rich_message") else m.get("text") or ""
    )


def card(bot):
    """What the open review's card says: all the review is made of."""
    return caption(telegram_bot._post.__self__, bot.review.message())


def answers(fake):
    return [d.get("text") for m, d in fake.calls if m == "answerCallbackQuery"]


def items(db, prefix=""):
    from src import notifications

    return [i for i in notifications.open_items(db) if i["dedupe_key"].startswith(prefix)]


def settled(bot, seconds=60):
    """Waits for the edits the review started beside itself (rc90: every Edit text runs as a job)."""
    end = time.monotonic() + seconds
    while bot.jobs.active and time.monotonic() < end:
        threading_pause()
    assert not bot.jobs.active


def threading_pause():
    import threading

    threading.Event().wait(0.01)


def typed(bot, text, message_id=900, handler=None, wait=True, reply=None):
    message = {
        "message_id": message_id,
        "text": text,
        "chat": {"id": 100},
        "from": {"id": 7},
        "date": int(bot.review.clock()),
        **({"reply_to_message": reply} if reply else {}),
    }
    bot._process_update({"update_id": message_id, "message": message}, handler or (lambda c, a: ""))
    if wait:
        settled(bot)


def Opened(db, tmp_path, monkeypatch, run_id="rv", **review):
    """(bot, chat, the message with the buttons, the run's key) of one open review."""
    bot, fake = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, run_id, **review)
    return bot, fake, deliver(bot, db, root, payload, run_id), db.run_key(run_id)


def home(bot):
    """A tap on Dashboard under the open review, through the bot's own poll."""
    poll_button(bot, "cdash:")


def poll_button(bot, data):
    """Deliver the displayed button through intake, including the dashboard activity timestamp."""
    bot.layout.start = lambda: None
    fake = telegram_bot._post.__self__
    n = next(_QUERIES)
    update = {
        "update_id": 10_000 + n,
        "callback_query": {
            "id": f"h{n}",
            "data": data,
            "from": {"id": 7},
            "message": {
                "message_id": bot.review.board(),
                "chat": {"id": 100},
                **({"video": {}} if bot.review.video_message() else {}),
            },
        },
    }
    real = fake._do
    fake._do = lambda m, d, k: [update] if m == "getUpdates" else real(m, d, k)
    try:
        bot.poll_once(lambda c, a: ("🏛️ Home", []), timeout=0)
    finally:
        fake._do = real


# ------------------------------------------------------------------------------------------------ on record, and opened
def test_a_new_review_sends_nothing_and_opens_when_asked(db, tmp_path, monkeypatch):
    bot, fake = make_bot(db, monkeypatch)
    before = dict(fake.messages)
    root, payload = a_review(db, tmp_path, monkeypatch, "rv")
    assert deliver(bot, db, root, payload, "rv", open_=False) is None
    assert set(fake.messages) == set(before) and not fake.uploads  # nothing lies in the chat by itself
    assert db.get_approval("rv")["telegram_message_id"] is None  # and nothing on the screen can decide it
    tap(bot, f"rvshow:{db.run_key('rv')}", max(before))
    nav, board = bot.review.message(), bot.review.board()
    assert set(fake.messages) == {min(before), nav, board} and nav < board  # the pinned card, the card, its video
    assert fake.messages[board]["video"] and "rich_message" in fake.messages[nav]
    assert db.get_setting("telegram_dashboard_id") == str(nav)  # the card is the navigator
    assert db.get_approval("rv")["telegram_message_id"] == board  # decided where the video is


def test_the_words_under_the_video_are_few_and_the_card_has_everything(db, tmp_path, monkeypatch):
    bot, fake, board, key = Opened(db, tmp_path, monkeypatch)
    payload = db.get_run("rv")["script_payload"]
    under = caption(fake, board)
    assert "\n\n" not in under and len(under.split("\n")) <= 5  # no empty lines: the video stays in sight
    assert f"run #{key}" in under.split("\n")[0] and "✅ Can be approved · " in under.split("\n")[1]
    assert not rows(fake, bot.review.message())  # the buttons are in one place
    text = card(bot)
    flat = " ".join(text.split())
    for said in (payload["narration_script"], payload["title"], payload["first_comment"]):
        assert " ".join(said.split()) in flat
    for section in ("What is said", "Cover", "Facts and checks", "Posts"):
        assert section in text
    order = [text.index(x) for x in (payload["title"], "What is said", "Cover", "Facts and checks", "Posts")]
    assert order == sorted(order)
    assert "Can be approved" not in text  # the verdict stands with the video


def test_the_first_line_says_which_bot_on_both_messages(db, tmp_path, monkeypatch):
    from src.bot_identity import DEVELOPMENT_BOT_ID

    bot, fake = make_bot(db, monkeypatch, token=f"{DEVELOPMENT_BOT_ID}:x")
    root, payload = a_review(db, tmp_path, monkeypatch, "rv")
    board = deliver(bot, db, root, payload, "rv")
    assert caption(fake, board).startswith("🧪 TEST · ") and card(bot).startswith("🧪 TEST BOT · ")


def test_next_changes_both_messages_in_place_and_uploads_nothing_twice(db, tmp_path, monkeypatch):
    bot, fake = make_bot(db, monkeypatch)
    now = time.time()
    for run, closes in (("late", now + 9000), ("soon", now + 5000)):
        root, payload = a_review(db, tmp_path, monkeypatch, run)
        deliver(bot, db, root, payload, run, closes=closes, open_=False)
    tap(bot, "rvshow:", 1)  # with none named: the one that closes first
    board, nav = bot.review.board(), bot.review.message()
    assert bot.review.view()["run"] == "soon" and "review 1 of 2" in caption(fake, board)
    bot.review.prepare("late")
    videos = [names for m, names in fake.uploads if m == "sendVideo"]
    shown = fake.messages[board]["video"]
    assert len(videos) == 2
    fake.calls.clear()
    tap(bot, f"rvshow:{db.run_key('late')}", board)
    assert (bot.review.board(), bot.review.message()) == (board, nav)  # nothing moved
    assert [m for m, _ in fake.calls if m.startswith(("send", "delete"))] == []
    assert fake.messages[board]["video"] != shown and db.run_key("late") in caption(fake, board)
    assert (
        db.get_approval("late")["telegram_message_id"] == board
        and db.get_approval("soon")["telegram_message_id"] is None
    )
    assert len([1 for m, _ in fake.uploads if m == "sendVideo"]) == 2


def test_pictures_show_the_cover_the_frames_each_drawn_picture_beside_its_source_and_the_slides(
    db, tmp_path, monkeypatch
):
    bot, fake = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, "pic")
    (root / "qa_frames").mkdir()
    for n in range(14):
        Image.new("RGB", (9, 16), (n * 9, 0, 0)).save(root / "qa_frames" / f"qa_{n:02d}.jpg")
    art, ref = root / "gap_gen_beat02.jpg", root / "ref.jpg"
    Image.new("RGB", (8, 8), "red").save(art)
    Image.new("RGB", (8, 8), "green").save(ref)
    payload["picture_fit"] = {
        "generated": [
            {
                "beat": 2,
                "path": str(art),
                "line": "A gallery that whispers",
                "references": [{"path": str(ref), "title": "Dome plan", "licence": "CC0"}],
            }
        ]
    }
    db.update_run("pic", "pending_approval", script_payload=payload)
    deliver(bot, db, root, payload, "pic")
    text = card(bot)
    assert "Pictures · 10 from the video" in text and "Drawn pictures · 1" in text and "Carousel · 2 slides" in text
    assert "“A gallery that whispers”" in text and "Dome plan (CC0)" in text and "could not be shown" not in text
    assert (root / "review_pairs" / "beat_2.jpg").is_file()


# ------------------------------------------------------------------------------------------------ the uploads
def quiet(bot, monkeypatch):
    """Uploads run at once, and the operator was last active long ago."""
    monkeypatch.setattr(bot.review, "_start", lambda work: work())
    bot._last_activity = 0.0
    return bot.review.clock()


def test_files_go_ahead_silently_and_leave_nothing_in_the_chat(db, tmp_path, monkeypatch):
    bot, fake = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, "up")
    deliver(bot, db, root, payload, "up", open_=False)
    before, now = set(fake.messages), quiet(bot, monkeypatch)
    assert bot.review.upload_ahead(now)
    assert set(fake.messages) == before and fake.uploads
    assert all(d.get("disable_notification") == "true" for m, d in fake.calls if m.startswith("send"))
    assert not any(bot.review._missing(bot.review.record("up")))
    assert not bot.review.upload_ahead(now + 5000)  # once
    uploads = len(fake.uploads)
    bot.review.open("up")
    assert len(fake.uploads) == uploads  # opened from Telegram's own numbers


def test_no_upload_while_the_operator_is_active_or_an_approve_is_on_the_screen(db, tmp_path, monkeypatch):
    bot, fake = make_bot(db, monkeypatch)
    for run in ("one", "two"):
        root, payload = a_review(db, tmp_path, monkeypatch, run)
        deliver(bot, db, root, payload, run, open_=False)
    now = quiet(bot, monkeypatch)
    bot._last_activity = now - 119
    assert not bot.review.upload_ahead(now) and not fake.uploads
    bot._last_activity = 0.0
    bot.review.open("one")
    seen = len(fake.uploads)
    assert not bot.review.upload_ahead(now + 600) and len(fake.uploads) == seen
    bot.review.draw({**bot.review.view(), "asleep": True})
    assert bot.review.upload_ahead(now + 600)  # no Approve in the way: "two" goes up


@pytest.mark.parametrize("says", [(400, "Bad Request: wrong file"), "down"])
def test_a_review_whose_video_did_not_upload_opens_and_says_so_without_an_approve(db, tmp_path, monkeypatch, says):
    bot, fake = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, "nv")
    fake.says["sendVideo"] = says
    board = deliver(bot, db, root, payload, "nv")
    assert board == bot.review.message() and bot.review.video_message() is None
    text = caption(fake, board)
    assert "Its video could not be shown".lower() in text.lower() and " ".join(
        payload["narration_script"].split()
    ) in " ".join(text.split())
    assert approve_of(fake, board) is None and ["🎞 Send the video again"] in labels(fake, board)
    assert db.get_approval("nv")["telegram_message_id"] is None
    fake.says.clear()
    tap(bot, callback_for(fake, board, "🎞 Send the video again"), board)
    assert bot.review.video_message() and approve_of(fake, bot.review.board())


def test_pictures_that_did_not_upload_are_counted_on_the_card(db, tmp_path, monkeypatch):
    bot, fake = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, "np")
    fake.says["sendMediaGroup"] = (400, "Bad Request: failed to get HTTP URL content")
    deliver(bot, db, root, payload, "np")
    assert re.search(r"[34] pictures could not be shown here", card(bot)) and approve_of(fake, bot.review.board())


def test_a_card_refused_with_its_pictures_is_sent_without_them(db, tmp_path, monkeypatch):
    bot, fake = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, "rf")
    fake.says["sendRichMessage"] = [(400, "Bad Request: wrong file identifier")]
    deliver(bot, db, root, payload, "rf")
    assert "The pictures could not be shown here" in card(bot) and approve_of(fake, bot.review.board())


# ------------------------------------------------------------------------------------------------ leaving
@pytest.mark.parametrize("way", ["home", "typed", "idle", "start", "clear", "repost"])
def test_every_way_of_leaving_takes_the_video_and_unbinds_the_review(db, tmp_path, monkeypatch, way):
    bot, fake, board, _ = Opened(db, tmp_path, monkeypatch)
    nav = bot.review.message()
    if way == "home":
        home(bot)
        assert db.get_setting("telegram_dashboard_id") == str(nav)  # turned back into Home in place
    elif way in ("typed", "start", "clear"):
        fake.next_id = 950
        fake.messages[950] = {"text": "typed"}
        typed(
            bot,
            {"typed": "/queue", "start": "/start", "clear": "/clear"}[way],
            950,
            handler=lambda c, a: ("📋 Queue", []),
        )
    elif way == "idle":
        bot._dashboard_touched = time.time() - 16 * 60
        assert bot.dashboard_idle_tick()
    else:
        monkeypatch.setattr(bot.layout.repost, "sleep", lambda s: None)
        bot.layout.repost.rebuild()
    assert board in fake.deleted and not bot.review.view() and bot.review.message() is None
    assert db.get_approval("rv")["telegram_message_id"] is None
    now = int(db.get_setting("telegram_dashboard_id"))
    assert "rich_message" not in fake.messages[now]
    assert not [m for m in fake.messages.values() if m.get("video")]
    tap(bot, "rvshow:", now)  # and it opens again where it stands
    assert bot.review.view()["run"] == "rv" and approve_of(fake, bot.review.board())


def approved(db, tmp_path, monkeypatch):
    bot, fake, board, key = Opened(db, tmp_path, monkeypatch)
    tap(bot, f"v2.ok:{key}", board)
    assert db.get_approval("rv")["decision"] == "approved"
    return bot, fake, board, key


@pytest.mark.parametrize("way", ["idle", "repost", "restart"])
def test_a_card_whose_undo_runs_stays_when_the_bot_itself_leaves_and_its_undo_works(db, tmp_path, monkeypatch, way):
    bot, fake, board, key = approved(db, tmp_path, monkeypatch)
    if way == "idle":
        bot._dashboard_touched = time.time() - 16 * 60
        assert not bot.dashboard_idle_tick()
    elif way == "repost":
        monkeypatch.setattr(bot.layout.repost, "sleep", lambda s: None)
        bot.layout.repost.rebuild()
    else:
        monkeypatch.setattr(review_panel.ReviewPanel, "_process", lambda self: "the next process")
        bot, _ = make_bot(db, monkeypatch, fake)
        bot.show_dashboard("🏛️ started", [])  # the start's own card comes first
        bot.review.start_up()
    assert board in fake.deleted and bot.review.video_message() is None  # its video goes
    nav = bot.review.board()
    assert nav and "✅ Approved · " in caption(fake, nav)
    undo = next(b["callback_data"] for row in rows(fake, nav) for b in row if b["text"].startswith("↩️ Undo"))
    assert undo.startswith(f"v2.undo:{key}:")
    bot.layout._last_edit = 0  # force the immediate renderer tick that a slow machine can hit during Undo
    poll_button(bot, undo)
    assert db.get_approval("rv")["decision"] == "pending"
    assert approve_of(fake, bot.review.board())


def test_the_operator_may_leave_an_approved_card_and_the_pinned_card_keeps_its_undo(db, tmp_path, monkeypatch):
    bot, fake, board, key = approved(db, tmp_path, monkeypatch)
    home(bot)
    assert board in fake.deleted and not bot.review.view()
    assert items(db, "posted:rv")[0]["actions"] == [{"text": "Undo approval", "callback_data": f"rvua:{key}"}]


def test_a_restart_leaves_an_open_review_and_its_old_buttons_decide_nothing(db, tmp_path, monkeypatch):
    bot, fake, board, key = Opened(db, tmp_path, monkeypatch)
    old = approve_of(fake, board)
    monkeypatch.setattr(review_panel.ReviewPanel, "_process", lambda self: "the next process")
    bot, _ = make_bot(db, monkeypatch, fake)
    bot.review.start_up()
    assert board in fake.deleted and not bot.review.view()
    tap(bot, old, board)
    assert db.get_approval("rv")["decision"] == "pending" and "nothing was done" in answers(fake)[-1]


def test_what_the_bot_draws_by_itself_never_covers_an_open_review(db, tmp_path, monkeypatch):
    bot, fake, board, _ = Opened(db, tmp_path, monkeypatch)
    nav, before = bot.review.message(), dict(fake.messages)
    assert bot.show_dashboard("a run ended", []) == nav  # not the operator's own tap
    bot.db.set_setting(bot.DASHBOARD_ASK_KEY, json.dumps({"text": "asked elsewhere", "buttons": []}))
    bot.draw_asked_dashboard()
    bot.draw_reviews_dashboard()
    assert fake.messages == before and bot.review.board() == board


def test_the_hourly_sweep_leaves_the_open_reviews_video(db, tmp_path, monkeypatch):
    from src.layout_repost import NEWEST_KEY, chat_scope, cursor_key

    bot, fake, board, key = Opened(db, tmp_path, monkeypatch)
    stray = fake._keep("sendMessage", {"text": "a stray line"})["message_id"]
    db.set_setting(cursor_key(NEWEST_KEY, chat_scope(bot)), str(stray + 1))
    bot.layout.repost.sweep(force=True)
    assert stray in fake.deleted and board not in fake.deleted and bot.review.message() not in fake.deleted


def test_a_crash_between_the_two_messages_leaves_no_video_for_good(db, tmp_path, monkeypatch):
    bot, fake, board, _ = Opened(db, tmp_path, monkeypatch)
    due = [a for a in bot.layout._due_alerts() if a["id"] == board]
    assert due and due[0]["until"] <= bot.review.clock() + review_panel.VIDEO_KEPT_SECONDS
    db.set_setting(review_panel.OPEN, "")  # the process that knew it is gone
    bot.layout.delete_due_alerts(time.time() + review_panel.VIDEO_KEPT_SECONDS + 1)
    assert board in fake.deleted


# ------------------------------------------------------------------------------------------------ what blocks it
def test_a_blocked_review_says_why_and_what_fixes_it_in_approves_place(db, tmp_path, monkeypatch):
    bot, fake, board, key = Opened(db, tmp_path, monkeypatch, passing=False)
    under = caption(fake, board)
    assert "⛔ Cannot be approved yet" in under and "Why: " in under and "(more above)" in under
    assert approve_of(fake, board) is None and "Why: " in card(bot) and "What fixes it: " in card(bot)
    fix = rows(fake, board)[2]
    assert len(fix) == 1 and fix[0]["callback_data"].partition(":")[0] in ("rvg", "rve", "resend")
    stamp = f"{db.get_approval('rv')['revision']:x}"
    tap(bot, f"v2.ok:{key}:0:{stamp}", board)
    assert db.get_approval("rv")["decision"] == "pending" and "Not approved" in answers(fake)[-1]


def test_missing_checks_offer_to_run_them_again(db, tmp_path, monkeypatch):
    bot, fake, board, _ = Opened(db, tmp_path, monkeypatch)
    (tmp_path / "rv" / "release_report.json").unlink()
    bot.review.draw()
    assert ["🔍 Run the checks again"] in labels(fake, board) and approve_of(fake, board) is None


# ------------------------------------------------------------------------------------------------ Reject, New version
def test_reject_asks_for_a_reason_then_a_note_and_the_card_stays_with_undo(db, tmp_path, monkeypatch):
    bot, fake, board, key = Opened(db, tmp_path, monkeypatch)
    tap(bot, f"rvr:{key}", board)
    assert "❌ What was wrong?" in caption(fake, board) and labels(fake, board)[0] == ["Pictures", "Facts or wording"]
    assert db.get_approval("rv")["decision"] == "pending"
    tap(bot, f"rvs:{key}:facts", board)
    assert db.get_approval("rv")["decision"] == "rejected" and "Add a note" in caption(fake, board)
    typed(bot, "The depth is wrong.", 901)
    assert json.loads(db.get_setting("decision_reason:rv"))["text"] == "The depth is wrong."
    assert "❌ Rejected" in caption(fake, board) and "Undo until" in caption(fake, board)
    assert labels(fake, board)[0][0].startswith("↩️ Undo · until") and bot.review.view()["run"] == "rv"
    tap(bot, f"v2.undo:{key}", board)
    assert db.get_approval("rv")["decision"] == "pending" and approve_of(fake, bot.review.board())


def test_a_new_version_starts_without_a_reason_and_the_card_says_so(db, tmp_path, monkeypatch):
    bot, fake, board, key = Opened(db, tmp_path, monkeypatch)
    tap(bot, f"rvg:{key}", board)
    assert "🔄 What should change?" in caption(fake, board)
    tap(bot, f"rvn:{key}", board)
    assert db.get_approval("rv")["decision"] == "regenerate"
    assert "🔄 New version ordered" in caption(fake, board) and labels(fake, board)[0] == ["⏳ Progress"]


def test_in_my_words_rejects_with_the_typed_text(db, tmp_path, monkeypatch):
    bot, fake, board, key = Opened(db, tmp_path, monkeypatch)
    tap(bot, f"rvr:{key}", board)
    tap(bot, f"rvs:{key}:other", board)
    assert "In your words" in caption(fake, board) and db.get_approval("rv")["decision"] == "pending"
    typed(bot, "The hook promises a secret the film never tells.", 901)
    assert 901 in fake.deleted and db.get_approval("rv")["decision"] == "rejected"
    reason = json.loads(db.get_setting("decision_reason:rv"))
    assert (reason["reason"], reason["text"]) == ("other", "The hook promises a secret the film never tells.")
    assert "Your words: “The hook promises" in caption(fake, board)


def test_a_reason_page_goes_back_after_five_minutes_and_its_note_is_kept_even_when_the_review_is_left(
    db, tmp_path, monkeypatch
):
    bot, fake, board, key = Opened(db, tmp_path, monkeypatch)
    tap(bot, f"rvg:{key}", board)
    late = callback_for(fake, board, "Voice")
    typed(bot, "Slower, please.", 901)
    assert "📝 Note kept: “Slower, please.”" in caption(fake, board)
    now = time.time() + review_panel.REASON_SECONDS + 1
    monkeypatch.setattr(bot.review, "clock", lambda: now)
    bot.review.tick(now)
    assert "timed out" in caption(fake, board) and approve_of(fake, board)
    tap(bot, late, board)
    assert db.get_approval("rv")["decision"] == "pending" and "timed out" in answers(fake)[-1]
    home(bot)
    bot.review.open("rv")
    board = bot.review.board()
    tap(bot, f"rvg:{key}", board)
    assert "📝 Note kept: “Slower, please.”" in caption(fake, board)


# ------------------------------------------------------------------------------------------------ Edit text
def test_edit_text_is_asked_under_the_video_and_a_refusal_keeps_the_words(db, tmp_path, monkeypatch):
    bot, fake, board, key = Opened(db, tmp_path, monkeypatch)
    seen = []

    def handler(command, args):
        seen.append((command, args))
        return "❌ Not changed: the depth has no source."

    tap(bot, f"rve:{key}", board, handler=handler)
    assert "Edit the post text" in caption(fake, board) and bot.review.armed("7") and approve_of(fake, board) is None
    fake.messages[901] = {"text": "A new caption."}
    typed(bot, "A new caption.", 901, handler=handler)
    revision = db.get_approval("rv")["revision"]
    assert seen == [("edittext", f"{key}@{revision} A new caption.")]
    assert "Not changed: the depth has no source." in caption(fake, board) and 901 in fake.messages
    assert approve_of(fake, board)


def test_an_edit_that_passed_is_on_the_card_in_the_same_messages(db, tmp_path, monkeypatch):
    bot, fake, board, key = Opened(db, tmp_path, monkeypatch)
    root = tmp_path / "rv"

    def handler(command, args):
        payload = {**db.get_run("rv")["script_payload"], "caption": args.partition(" ")[2]}
        assert db.commit_review_copy("rv", db.get_approval("rv")["revision"], payload)
        assert deliver(bot, db, root, payload, "rv", open_=False)
        return "✅ Caption updated and fact-checked."

    tap(bot, f"rve:{key}", board)
    old = approve_of(fake, board)
    fake.messages[901] = {"text": "x"}
    typed(bot, "Whispers travel along this dome.", 901, handler=handler)
    assert bot.review.board() == board and "Whispers travel along this dome." in card(bot)
    assert 901 in fake.deleted and old is None and approve_of(fake, board)
    assert db.get_approval("rv")["telegram_message_id"] == board


def test_a_command_while_words_are_awaited_is_a_command(db, tmp_path, monkeypatch):
    bot, fake, board, key = Opened(db, tmp_path, monkeypatch)
    tap(bot, f"rve:{key}", board)
    fake.next_id = 950
    fake.messages[950] = {"text": "/queue"}
    typed(bot, "/queue", 950, handler=lambda c, a: ("📋 <b>Queue</b>", []))
    nav = int(db.get_setting("telegram_dashboard_id"))
    assert (
        "Queue" in fake.messages[nav]["text"] and "The review was waiting for your words" in fake.messages[nav]["text"]
    )
    assert nav > 950 and not bot.review.armed()


def test_a_photo_for_words_is_refused_where_they_are_asked(db, tmp_path, monkeypatch):
    bot, fake, board, key = Opened(db, tmp_path, monkeypatch)
    tap(bot, f"rve:{key}", board)
    bot._process_update(
        {"update_id": 5, "message": {"message_id": 905, "photo": [{}], "chat": {"id": 100}, "from": {"id": 7}}},
        lambda c, a: "",
    )
    assert "That was a photo; type the text instead." in caption(fake, board) and bot.review.armed("7")


# ------------------------------------------------------------------------------------------------ messages meanwhile
def test_a_message_that_must_go_out_puts_approve_to_sleep_first(db, tmp_path, monkeypatch):
    bot, fake, board, key = Opened(db, tmp_path, monkeypatch)
    fake.calls.clear()
    old = approve_of(fake, board)
    bot._api("sendMessage", data={"chat_id": "100", "text": "🔔 something rings"})
    assert [m for m, _ in fake.calls] == ["editMessageCaption", "sendMessage"]  # first the button, then the message
    assert ["👁 Show Approve again"] in labels(fake, board) and approve_of(fake, board) is None
    tap(bot, old, board)
    assert db.get_approval("rv")["decision"] == "pending" and "Not approved yet" in answers(fake)[-1]
    tap(bot, f"v2.wake:{key}", board)
    assert approve_of(fake, board)


def test_a_runs_own_process_asks_the_renderer_to_put_approve_to_sleep(db, tmp_path, monkeypatch):
    from src.telegram_bot import TelegramApprovalBot

    bot, fake, board, _ = Opened(db, tmp_path, monkeypatch)
    worker = TelegramApprovalBot(db=db, bot_token="123:abc", chat_id="100", approver_ids={"7"})
    worker.layout.owner = "a run's process"
    monkeypatch.setattr(review_panel.time, "sleep", lambda s: bot.review.redraw_if_asked())
    worker._api("sendMessage", data={"chat_id": "100", "text": "its progress card"})
    assert ["👁 Show Approve again"] in labels(fake, board)


def test_the_ring_line_opens_the_review_in_one_tap_and_goes(db, tmp_path, monkeypatch):
    from src import notice_conditions

    real = notice_conditions._reviews
    bot, fake = make_bot(db, monkeypatch)
    monkeypatch.setattr(notice_conditions, "current", real)
    root, payload = a_review(db, tmp_path, monkeypatch, "rv")
    deliver(bot, db, root, payload, "rv", open_=False)
    notice_conditions.sync(db)
    bot.layout.push(time.time() + 90)
    ring = next(m for m, v in fake.messages.items() if (v.get("text") or "").startswith("🔔 Review ready"))
    assert (
        fake.messages[ring].get("disable_notification") != "true"
        and rows(fake, ring)[0][0]["text"] == "🎬 Open the review"
    )
    tap(bot, rows(fake, ring)[0][0]["callback_data"], ring)
    assert bot.review.view()["run"] == "rv" and ring in fake.deleted
    shown = bot.review.view()["shown_at"]
    assert shown >= bot._chat_moved_at  # nothing moves after the card is up


# ------------------------------------------------------------------------------------------------ time over, elsewhere
def test_a_review_whose_time_is_over_says_so_and_offers_to_open_it_again(db, tmp_path, monkeypatch):
    bot, fake = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, "to")
    deliver(bot, db, root, payload, "to", open_=False)
    assert db.mark_review_stale("to")
    bot.timeout_notice("to")
    assert not items(db)  # nothing needs you: it left quietly
    tap(bot, f"rvshow:{db.run_key('to')}", 1)
    board = bot.review.board()
    assert "This review is closed. Nothing was posted." in caption(fake, board)
    assert labels(fake, board)[0] == ["🎬 Open again"] and approve_of(fake, board) is None


def test_a_decision_taken_elsewhere_is_shown_and_the_card_never_jumps(db, tmp_path, monkeypatch):
    bot, fake, board, _ = Opened(db, tmp_path, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, "next")
    deliver(bot, db, root, payload, "next")
    assert db.update_approval_decision("rv", "rejected", decided_by="cli")
    bot.review.tick()
    assert (
        bot.review.view()["run"] == "rv" and "❌ Rejected" in caption(fake, board) and approve_of(fake, board) is None
    )


def test_an_interrupted_edit_of_the_card_is_drawn_again_and_decides_nothing_before(db, tmp_path, monkeypatch):
    bot, fake, board, key = Opened(db, tmp_path, monkeypatch)
    approve = approve_of(fake, board)
    # the process stopped with an edit on its way
    bot.review._suspend(bot.review.view())
    assert db.get_approval("rv")["telegram_message_id"] is None
    tap(bot, approve, board)
    assert db.get_approval("rv")["decision"] == "pending"
    # which video it shows is not known: two new ones
    bot.review.tick()
    new = bot.review.board()
    assert new != board and board in fake.deleted and fake.messages[new]["video"]
    assert db.get_approval("rv")["telegram_message_id"] == new and approve_of(fake, new)


@pytest.mark.parametrize(
    "says, stays", [((400, "Bad Request: nope"), True), ("lost", False), ((502, "Bad Gateway"), False)]
)
def test_an_edit_that_is_refused_changes_nothing_and_one_without_an_answer_is_replaced(
    db, tmp_path, monkeypatch, says, stays
):
    bot, fake, board, key = Opened(db, tmp_path, monkeypatch)
    fake.says["editMessageCaption"] = [says] * 3
    tap(bot, f"rvr:{key}", board)
    if stays:
        assert (
            bot.review.board() == board and approve_of(fake, board) and "Could not open that page" in answers(fake)[-1]
        )
    else:
        assert bot.review.board() != board and board in fake.deleted
        assert "What was wrong?" in caption(fake, bot.review.board())
    assert db.get_approval("rv")["telegram_message_id"] == bot.review.board()


def test_files_changed_after_the_review_was_shown_decide_nothing(db, tmp_path, monkeypatch):
    bot, fake, board, key = Opened(db, tmp_path, monkeypatch)
    (tmp_path / "rv" / "master.mp4").write_bytes(b"another film")
    tap(bot, f"v2.ok:{key}", board)
    assert db.get_approval("rv")["decision"] == "pending" and "Not decided" in answers(fake)[-1]
    assert ["🎬 Open it again"] in labels(fake, bot.review.board())


# ------------------------------------------------------------------------------------------------ the carousel preview
def test_a_carousel_drawn_at_its_slot_is_previewed_on_the_card(db, tmp_path, monkeypatch):
    from src import publishable

    bot, fake = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, "cp", slides=0)
    real = publishable.card_record
    monkeypatch.setattr(publishable, "card_record", lambda *a, **k: {**real(*a, **k), "carousel_at_slot": True})
    board, key = deliver(bot, db, root, payload, "cp"), db.run_key("cp")
    Image.new("RGB", (8, 10), "blue").save(root / "preview_1.jpg")

    def handler(command, args):
        return ""

    handler.carousel_pages = lambda ref: {
        "pages": [{"path": str(root / "preview_1.jpg"), "caption": "Slide 1: a dome"}],
        "note": "Both copies pass.",
    }
    assert labels(fake, board)[0] == ["✏️ Edit text", "🖼 Preview carousel"]
    tap(bot, f"rvx:{key}", board, handler=handler)
    settled(bot)
    assert "Both copies pass." in card(bot) and "Slide 1: a dome" in card(bot) and approve_of(fake, bot.review.board())


# ------------------------------------------------------------------------------------------------ the numbers
def _three(db, tmp_path, monkeypatch, **closes):
    """(bot, chat, the tapping handler) with three reviews that came in this order: old, mid, new."""
    from src.control import make_command_handler

    bot, fake = make_bot(db, monkeypatch)
    for name in ("old", "mid", "new"):
        root, payload = a_review(db, tmp_path, monkeypatch, name)
        deliver(bot, db, root, payload, name, closes=time.time() + 3600 * closes.get(name, 10), open_=False)
    return bot, fake, make_command_handler(db, lambda: None, lambda *a, **k: "")


def _places(bot, fake, db, handler):
    """The number of each review on every page that numbers them."""
    from src import notice_conditions

    out = {}
    for name in ("old", "mid", "new"):
        bot.review.open(name)
        said = re.search(r"review (\d) of 3", card(bot))
        assert f"review {said[1]} of 3" in caption(fake, bot.review.board())
        out[name] = {int(said[1])}
        assert f"Review {said[1]} of 3" in handler("reviews", said[1])[0]
        assert handler("reviews", said[1])[1][0][0]["callback_data"] == f"rvshow:{db.run_key(name)}"
    text, buttons = handler("creviews", "")
    [item] = notice_conditions._reviews(db)
    for name in out:
        out[name] |= {
            int(b["text"]) for row in buttons for b in row if b["callback_data"] == f"rvshow:{db.run_key(name)}"
        }
        for words in (text, item["body"]):
            out[name] |= {
                int(n)
                for n in re.findall(rf"^(\d)\. .*\({db.run_key(name)}\)|^(\d)\. .*#{db.run_key(name)}\b", words)
                for n in n
                if n
            }
    assert item["actions"][0]["callback_data"] == f"rvshow:{db.run_key('new')}"  # and one tap opens number 1
    return out


def test_the_newest_review_is_number_1_on_every_page_and_keeps_its_place(db, tmp_path, monkeypatch):
    bot, fake, handler = _three(db, tmp_path, monkeypatch, old=2)  # the oldest runs out first
    assert _places(bot, fake, db, handler) == {"new": {1}, "mid": {2}, "old": {3}}
    # opened again, or its caption corrected
    run = db.get_run("old")
    assert bot.send_approval_request(
        Path(run["master_video_path"]), Path(run["thumbnail_cover_path"]), run["script_payload"], "old"
    )
    assert _places(bot, fake, db, handler) == {"new": {1}, "mid": {2}, "old": {3}}
    root, payload = a_review(db, tmp_path, monkeypatch, "version")  # a new version is a new review
    deliver(bot, db, root, payload, "version", open_=False)
    assert bot.review.waiting() == ["version", "new", "mid", "old"]


def test_a_review_that_runs_out_before_number_1_is_named_and_its_reminder_opens_it(db, tmp_path, monkeypatch):
    from src import notice_conditions, notifications
    from src.local_time import show

    bot, fake, handler = _three(db, tmp_path, monkeypatch, old=2)
    at = float(db.get_approval("old")["expires_at"])
    line = f"Closes first: 3 · {db.run_name_within('old', 24)} · {show(at, '%a %H:%M')}"
    assert line in handler("creviews", "")[0] and (
        f"{db.run_name_within('old', 26)} · by {show(at, '%a %H:%M')}" in notice_conditions._reviews(db)[0]["body"])
    bot.review.open("new")
    assert line in card(bot)
    bot.review.open("old")
    assert "Closes first" not in card(bot)  # it says its own time
    home(bot)
    monkeypatch.setattr(notice_conditions, "current", lambda db_: notice_conditions._reviews(db_))
    bot.review.remind("old", at)
    [item] = [i for i in notifications.open_items(db) if i["dedupe_key"].endswith("reviews")]
    assert item["alert"].startswith("⏰ Review closes")
    assert bot.layout._ring_button([item["id"]])[0][0]["callback_data"] == f"rvshow:{db.run_key('old')}"
    # number 1 runs out first: nothing to add
    with db._conn() as conn:
        conn.execute("UPDATE approvals SET expires_at=? WHERE run_id='new'", (time.time() + 60,))
    assert "Closes first" not in handler("creviews", "")[0]


@pytest.mark.parametrize("name", ["old", "mid", "new"])
def test_a_number_on_an_old_list_opens_the_review_it_named(db, tmp_path, monkeypatch, name):
    bot, fake, handler = _three(db, tmp_path, monkeypatch)
    drawn = {b["text"]: b["callback_data"] for row in handler("creviews", "")[1] for b in row}
    number = {"new": "1", "mid": "2", "old": "3"}[name]
    # one arrives between the list and the tap
    root, payload = a_review(db, tmp_path, monkeypatch, "later")
    deliver(bot, db, root, payload, "later", open_=False)
    tap(bot, drawn[number], 1)
    assert bot.review.view()["run"] == name
    assert {r: db.get_approval(r)["decision"] for r in ("old", "mid", "new", "later")} == dict.fromkeys(
        ("old", "mid", "new", "later"), "pending"
    )
    tap(bot, approve_of(fake, bot.review.board()), bot.review.board())
    assert (
        db.get_approval(name)["decision"] in ("approved", "pending")
        and db.get_approval("later")["decision"] == "pending"
    )
    with db._conn() as conn:
        conn.execute("UPDATE approvals SET decision='rejected' WHERE run_id=?", (name,))
    db.update_run(name, "rejected")
    home(bot)
    # decided meanwhile: nothing opens in its place
    tap(bot, drawn[number], 1)
    assert not bot.review.message() and "no longer waits" in answers(fake)[-1]


# ------------------------------------------------------------------------------------------------ the labels and limits
def test_every_page_keeps_telegrams_limits_and_the_label_length(db, tmp_path, monkeypatch):
    from src import telegram_ui

    bot, fake = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, "lm")
    payload.update(narration_script="A long sentence about a dome. " * 1500, caption="Why? " * 400, title="T" * 300)
    db.update_run("lm", "pending_approval", script_payload=payload)
    board, key = deliver(bot, db, root, payload, "lm"), db.run_key("lm")
    assert board and "did not fit in one Telegram message" in card(bot)  # Chat refuses what Telegram would
    for code in ("rvr", "rvk", "rvg", "rvk", "rve", "rvc"):
        tap(bot, f"{code}:{key}", board)
        assert not telegram_ui.long_labels(rows(fake, board)) and len(rows(fake, board)) >= 2
        homes = [b for row in rows(fake, board) for b in row if b.get("callback_data") == telegram_ui.HOME_CB]
        assert len(homes) == 1


def test_a_process_that_is_not_the_renderer_only_records_the_review(db, tmp_path, monkeypatch):
    from src.telegram_bot import TelegramApprovalBot

    bot, fake, board, key = Opened(db, tmp_path, monkeypatch)
    worker = TelegramApprovalBot(db=db, bot_token="123:abc", chat_id="100", approver_ids={"7"})
    worker.layout.owner = "a run's process"
    fake.calls.clear()
    payload = {**db.get_run("rv")["script_payload"], "first_comment": "Another first comment"}
    db.update_run("rv", "pending_approval", script_payload=payload)
    assert worker.send_approval_request(
        tmp_path / "rv" / "master.mp4", tmp_path / "rv" / "thumbnail_cover.jpg", payload, "rv"
    )
    assert not fake.calls and db.get_setting(review_panel.REDRAW_KEY) == "rv"
    bot.layout.tick()
    assert "Another first comment" in card(bot) and db.get_approval("rv")["telegram_message_id"] == board


def test_with_the_clean_chat_off_the_same_review_opens_from_one_line(db, tmp_path, monkeypatch):
    bot, fake = make_bot(db, monkeypatch)
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", False)
    root, payload = a_review(db, tmp_path, monkeypatch, "off")
    deliver(bot, db, root, payload, "off", open_=False)
    line = max(fake.messages)
    assert "Review ready" in fake.messages[line]["text"]
    tap(bot, callback_for(fake, line, "🎬 Open the review"), line)
    assert approve_of(fake, bot.review.board())


def book(db, run_id, minutes):
    due = datetime.now(UTC) + timedelta(minutes=minutes)
    db.update_run(run_id, "scheduled")
    return db.add_scheduled_post(run_id, "reel", due.isoformat(), [])


def test_undoing_a_booked_approval_runs_postings_cancel_without_the_locks(db, tmp_path, monkeypatch):
    bot, fake, board, key = approved(db, tmp_path, monkeypatch)
    book(db, "rv", 120)
    bot.review.booked("rv")
    free = []

    def handler(command, args):
        free.append((command, bot.review._lock._is_owned(), bot._dashboard_lock._is_owned()))
        with db._conn() as conn:
            conn.execute("UPDATE scheduled_posts SET status='cancelled'")
        return "⏹ Booking cancelled."

    tap(bot, f"v2.undo:{key}", board, handler=handler)
    assert free == [("cancelpost", False, False)] and "Taken back" in caption(fake, board)
