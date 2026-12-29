"""rc86 bot fixes 1, A9: no raw errors and no retries that cannot work.

A mistyped topic or set number became a "failed" job ("Inspect /jobs before explicitly retrying.", Try again); an
exception's text or a failed request's address reached the screen ("⚠️ /images failed: 'str' object has no attribute
'append'", "HTTPSConnectionPool(host=...)"); a screen whose topic or set was gone said "Could not open this screen.
Please try again." with a Try again that was refused the same way; `filmlist:` with no topic raised a bad unpack; and
`/posts 9999` showed the last page without saying so (since rc102 the
number is an episode's). The real handler runs behind the real bot here."""
import json

import pytest
import requests

from src import control, operator_jobs
from tests.test_tg_g4_fix import SyncPool, _pool
from tests.test_ui01b_dashboard_in_place import clean_chat as clean_chat
from tests.test_ui01b_dashboard_in_place import make_bot

BANNED = ("failed:", ": failed", "Traceback", "object has no attribute", "HTTPSConnectionPool", "not enough values",
          "Inspect /jobs", "/images", "/image ", "/filmlist", "/filmundo", "/restore", "/review", "/fetchimages",
          "Could not open")
HOME = [["🏠 Home"]]


def _rig(db, monkeypatch, tmp_path):
    from src import topic_proposer
    monkeypatch.setattr(topic_proposer, "BANK", db.topic_bank_file)   # never the real bank's lock (data/topics)
    assets = tmp_path / "assets"
    _pool(assets / db.list_all_topics()[0]["id"])
    bot, wire = make_bot(db, monkeypatch)
    monkeypatch.setattr(bot, "_background", lambda: SyncPool())
    monkeypatch.setattr(bot, "_pages", lambda: SyncPool())
    handle = control.make_command_handler(db, lambda: None, lambda: "", send_photo=bot.send_photo, assets_dir=assets)
    panel = bot.show_dashboard("home")
    return bot, wire, handle, panel


def _tap(bot, handle, panel, data):
    bot._process_update({"callback_query": {"id": f"tap-{data}", "data": data, "from": {"id": 7},
                                            "message": {"message_id": panel, "chat": {"id": 100}}}}, handle)


def _type(bot, handle, text, mid=5000):
    bot._process_update({"message": {"message_id": mid, "text": text, "chat": {"id": 100}, "from": {"id": 7}}},
                        handle)


def _shown(wire, panel):
    message = wire.messages[panel]
    rows = json.loads(message.get("reply_markup") or "{}").get("inline_keyboard", [])
    return message.get("text") or message.get("caption") or "", [[b["text"] for b in row] for row in rows]


def _jobs(db):
    with db._conn() as conn:
        return conn.execute("SELECT COUNT(*) FROM settings WHERE key LIKE 'operator_job:%'").fetchone()[0]


def _everything_said(wire):
    return " ".join(str(d.get("text") or d.get("caption") or "") for _, d in wire.calls)


def _plain(wire, panel):
    text, rows = _shown(wire, panel)
    said = _everything_said(wire)
    assert not [b for b in BANNED if b in said], ([b for b in BANNED if b in said], said[-400:])
    assert "Try again" not in [b for row in rows for b in row], rows
    return text, rows


@pytest.mark.parametrize(("typed", "words"), [
    ("/photos 9999 review", "🤔 Unknown topic number"),
    ("/photos review 0", "🤔 Unknown topic number"),
    ("/photos review ~deadbeefdeadbeef", "🤔 Unknown topic; use its number or ID from /queue"),
    ("/photos fetch 9999", "🤔 Unknown topic number"),
    ("/photos fetch -1", "🤔 Unknown topic; use its number or ID from /queue"),
    ("/footage 9999 find", "🤔 Unknown topic number"),
])
def test_a_mistyped_number_is_answered_at_once_and_starts_no_job(db, tmp_path, monkeypatch, typed, words):
    bot, wire, handle, panel = _rig(db, monkeypatch, tmp_path)
    _type(bot, handle, typed)
    text, rows = _plain(wire, bot._current_panel(panel))                # rc92: it comes down under what was typed
    assert text == f"{words}\nNothing was done.\nYou sent: <code>{typed}</code>" and rows == HOME
    assert _jobs(db) == 0                                              # base: 1 "failed" job each


@pytest.mark.parametrize("data", ["review:1000000000", "review:~deadbeefdeadbeef", "fetchimages:1000000000",
                                  "fetchimages:<b>&amp;</b>", "filmfind:", "filmfind:1000000000"])
def test_a_job_button_for_a_topic_or_set_that_is_gone_starts_no_job(db, tmp_path, monkeypatch, data):
    bot, wire, handle, panel = _rig(db, monkeypatch, tmp_path)
    _tap(bot, handle, panel, data)
    text, rows = _plain(wire, panel)
    assert text.startswith("🤔 That is no longer here.\n") and rows[-1][-1] == "🏠 Home"
    assert _jobs(db) == 0


@pytest.mark.parametrize("data", ["filmlist:", "filmundo:", "filmlist:1000000000", "filmundo:0", "filmlist:abc",
                                  "imagehelp:1000000000", "imagehelp:3.5", "restore:1000000000",
                                  "restore:~deadbeefdeadbeef", "restore:<b>&amp;</b>"])
def test_a_screen_for_an_unknown_or_empty_reference_says_it_is_no_longer_here(db, tmp_path, monkeypatch, data):
    bot, wire, handle, panel = _rig(db, monkeypatch, tmp_path)
    _tap(bot, handle, panel, data)
    text, rows = _plain(wire, panel)
    assert text.startswith("🤔 That is no longer here.\n")   # base: "Could not open…"
    assert rows[-1][-1] == "🏠 Home"


@pytest.mark.parametrize(("typed", "words"), [
    ("/photos 0", "🤔 Unknown topic number"),
    ("/photos -1", "🤔 Unknown topic; use its number or ID from /queue"),
    ("/footage 0", "🤔 Unknown topic number"),
    ("/photos restore 0", "🤔 Unknown topic number"),
])
def test_a_typed_command_that_is_refused_never_names_the_handlers_own_command(db, tmp_path, monkeypatch, typed,
                                                                             words):
    bot, wire, handle, panel = _rig(db, monkeypatch, tmp_path)
    _type(bot, handle, typed)
    text, rows = _plain(wire, bot._current_panel(panel))   # base: "⚠️ /image failed: Unknown topic number"
    assert text == f"{words}\nNothing was done.\nYou sent: <code>{typed}</code>"
    assert rows[-1][-1] == "🏠 Home"   # and its way back


def test_an_exception_or_a_failed_requests_address_never_reaches_the_screen(db, tmp_path, monkeypatch):
    bot, wire, handle, panel = _rig(db, monkeypatch, tmp_path)
    topic = db.list_all_topics()[0]["id"]

    def offline(*a, **k):
        raise requests.exceptions.ConnectionError(
            "HTTPSConnectionPool(host='commons.example.org', port=443): Max retries exceeded with url: /w/api.php?q=1")
    monkeypatch.setattr("src.telegram_images.fetch_images", offline)
    _tap(bot, handle, panel, f"fetchimages:{topic}")
    text, rows = _shown(wire, panel)
    assert text == ("⚠️ <b>Fetching images</b>: failed.\nTopic 1 · #1\n"
                    "A network request did not go through. Try again in a while.")
    said = _everything_said(wire)
    assert "HTTPSConnectionPool" not in said and "example.org" not in said and "Inspect /jobs" not in said
    with db._conn() as conn:   # the log's own record keeps the detail
        job = json.loads(conn.execute("SELECT value FROM settings WHERE key LIKE 'operator_job:%'").fetchone()[0])
    assert "HTTPSConnectionPool" in job["error_detail"] and job["refused"] is False

    def broken(db_, *a, **k):
        return [].append(1).nothing                                    # an AttributeError inside a screen
    monkeypatch.setattr(control, "picture_list", broken)
    _type(bot, handle, "/photos", 5001)
    text, rows = _shown(wire, panel)
    assert "object has no attribute" not in _everything_said(wire) and "/images" not in _everything_said(wire)
    assert operator_jobs.NOT_SAID in text


def test_a_job_its_handler_refuses_is_not_a_failed_job_and_offers_no_retry(db, tmp_path, monkeypatch):
    bot, wire, handle, panel = _rig(db, monkeypatch, tmp_path)
    _tap(bot, handle, panel, "tadd:1000000000")   # an idea that is not waiting any more: no job, the ideas to decide on
    assert _plain(wire, panel)[0].startswith("❓ <b>Nothing waits for your word</b>") and _jobs(db) == 0

    def refuse(*a, **k):
        raise ValueError("Its subject page is not set.")
    monkeypatch.setattr("src.telegram_images.fetch_images", refuse)
    _tap(bot, handle, panel, f"fetchimages:{db.list_all_topics()[0]['id']}")
    text, rows = _plain(wire, panel)
    assert text.startswith("⚠️ <b>Fetching images</b>: not done.\n") and "Its subject page is not set." in text
    assert rows[-1] == ["🏠 Home"] and ["Jobs"] not in rows


def test_an_episode_that_is_not_on_posting_is_said_above_the_page(db, tmp_path, monkeypatch):
    bot, wire, handle, panel = _rig(db, monkeypatch, tmp_path)
    _type(bot, handle, "/posts 9999")
    text, rows = _shown(wire, panel)
    assert text.startswith("🗓 There is no episode 9999 on Posting.\n\n🗓 <b>Posting</b>")
    assert handle("cposts", "9999")[0].startswith("<i>That page does not exist: Posting has 1 page.")   # an old arrow
    _type(bot, handle, "/posts", 5002)
    panel = bot._current_panel(panel)                                  # rc92: it came down under the text that stays
    assert _shown(wire, panel)[0].startswith("🗓 <b>Posting</b>")       # a page that exists says nothing more


def test_only_a_sentence_this_program_raised_is_shown_as_written():
    def own():
        raise ValueError("This topic is producing; images cannot be changed or approved")

    def caught(work):
        try:
            work()
        except Exception as e:  # noqa: BLE001 - the classifier takes any exception
            return e

    assert operator_jobs.refusal_of(caught(own)) == "This topic is producing; images cannot be changed or approved"
    for pythons_own in (lambda: int("x"), lambda: (lambda a, *b: a)(*[]), lambda: json.loads("{"),
                        lambda: b"\xff".decode("utf-8"), lambda: {}["missing"], lambda: None.nothing):
        error = caught(pythons_own)
        assert operator_jobs.refusal_of(error) == "" and operator_jobs.failure_words(error) == operator_jobs.NOT_SAID
    assert operator_jobs.failure_words(caught(lambda: (_ for _ in ()).throw(TimeoutError("api.example.org")))) \
        == operator_jobs.NO_NETWORK
