"""Every button an item can carry either opens something or acts (r5, 2026-12-19; r4 last review F2-1..F2-4).

A notification item's action that is not a replayable screen was run as an action (_act_on_item), and an action that
raised no error closes its item as handled. So a button that only opens a question, a look-up or an edit closed its
item before anything was answered: ✏️ Edit text (fbtedit) closed the Facebook text draft's Needs-you item while the
post was still a draft, and nothing reopens it (fb_text_post.set_text never calls reopen_item); 🖼 Review the set and
Review waiting closed their job result's item as the review opened; Cancel job of a long or paid job closed its item
as its question opened.

The rule is a partition, so a new button forces a decision: every callback key the bot dispatches that is not a
replayable screen (and not a panel's own control) is either an opener (telegram_ui.OPENS_ONLY), an asker
(telegram_ui.ASKS_WHEN_TAPPED, decided when it runs) or one of the actions named below. Each opener is tapped end to
end on an item, which stays open."""
import json
import pathlib
import re

import pytest
import test_ui01a_notifications_panel as ui01a

from src import config, notifications, telegram_bot, telegram_ui


@pytest.fixture(autouse=True)
def clean_chat(monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)


# The buttons that act: tapping one decides, records or starts something, so its item closes once it is done (or
# says why not). Named one by one: a key in neither set fails test_every_item_button_opens_or_acts.
ACTS = {
    # a reason on an earlier release's card
    "rsn", "whytext",
    # posting: post, book, retry, cancel and move a booking, the platform fixes, a new version
    "pubok", "pubno", "simpub", "promote", "postnow", "resend", "rerender", "newversion", "rebook", "fbcaptions",
    "fbcover", "ytshort", "ytthumb", "cancelpost", "movepost", "rpok", "rpno", "carexpire", "carredraw", "carspace",
    "upd", "v2.srcset", "v2.srccheck", "v2.feedon", "v2.feedoff", "v2.feedplan", "v2.weekgo", "v2.weekskip",
    "v2.weekswap",
    "v2.reelset", "v2.selfgo", "v2.selfset", "v2.selfleave", "v2.selfstock", "v2.timeok", "v2.timeundo",
    "v2.claudeon", "v2.done", "v2.undone", "v2.claudeset", "v2.claudecmp",
    "v2.openaiset", "v2.openaigo",   # rc104: OpenAI's switch and brake, and the start of a measurement
    "v2.openaion",   # rc104 review: the answer of "Turn OpenAI on?"
    "v2.factsok", "v2.factsundo",   # rc103: a file with checked topic records, and its Undo
    # the queue and the run slot
    "qrender", "qdoc", "qretry", "requeue", "unqueue", "runstopok", "cresume", "cpause",
    # rc93: Make, Next to be made, Take it out and Put it back on a topic's page
    "v2.make", "v2.front", "v2.out", "v2.back",
    # jobs: Yes, cancel and Keep running answer Cancel job's question
    "jobok", "jobkeep",
    # photos, film, music, covers: a decision on the set or a search that stores what it finds
    "phundo", "fetchimages", "filmfind", "filmundo", "mfetch", "mkeep", "mdel", "cov", "covlock",
    "uploadcancel", "uploadlic", "uploadnew", "uploadown",
    # rc87: /photos N subject sets the page a topic's photos are checked against (typed; never an item's button)
    "photosubject",
    # ideas, improvement proposals
    "cpropose", "ptadd", "ptskip", "impok", "impno", "imprev",
    "v2.ideaall", "v2.ideabest", "v2.ideaundo", "v2.ideafill", "v2.idealeave", "v2.ideaadd", "v2.ideano", "v2.ideaback",
    "v2.ideaseek", "v2.ideago", "v2.idealimit",
    "v2.slideset", "v2.slidedraw", "v2.slideuse", "v2.slidekeep",   # rc102: a correction of a carousel's slides
    # Facebook text and photo cards, TikTok, the YouTube Short: the answers of their questions
    "fbtgo", "fbtskip", "fbtundo", "fbtok", "fbtno", "fbpgo", "fbpskip", "fbpundo", "fbpok", "fbpno", "ttok", "ttno",
    "shlive", "shnot", "shundo",
}
# The openers, by name: each is tapped on an item below (a literal, so a key taken out of OPENS_ONLY fails here too)
OPENERS = ["ccar", "edit", "fbpask", "fbtask", "fbtedit", "filmlist", "mcancel", "mfmenu", "mnext", "mreview",
           "postreal", "runstop", "shfind", "upload", "v2.claudeask", "v2.feedask", "v2.openaiask", "v2.slidedeck", "v2.slidetype",
           "v2.timeat", "v2.timetype", "v2.weekask"]
_PATTERNS = [r"""callback_data['"]?\s*[:=]\s*f?['"]([a-z_]+):""", r"""\bbutton\(\s*[^,()]+,\s*f?['"]([a-z_]+):""",
             r"""job_button\(\s*db,\s*f?['"]([a-z_]+):"""]
_SRC = pathlib.Path(__file__).resolve().parents[1] / "src"


def _item_buttons() -> set[str]:
    """Every callback key a button is made with in src/, and every key the bot dispatches, that is not a replayable
    screen or a panel's own control: what can become an item's action that is not plainly a screen."""
    keys: set[str] = set()
    for path in _SRC.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for pattern in _PATTERNS:
            keys |= set(re.findall(pattern, text))
    tb = telegram_bot
    keys |= (tb.PANEL_ACTIONS | tb.ONE_SHOT | tb.SAY_THEIR_OUTCOME | tb.DONE_ON_DELIVERY
             | tb.CLOSE_THEIR_ITEM | tb.PROPOSAL_DECISIONS | tb.JOB_TAPS | tb.DELETE_FIRST | tb.EDIT_IN_PLACE
             | tb.NUDGE_REPLIES | telegram_ui.NOT_REPLAYABLE)
    return {k for k in keys if not telegram_ui.replayable(f"{k}:x") and k not in telegram_ui.PANEL_KINDS}


def test_the_scan_finds_the_buttons_it_is_meant_to_sort():
    found = _item_buttons()
    assert {"fbtedit", "fbtask", "fbpask", "shfind", "mreview", "jobcancel", "postreal", "unqueue"} <= found
    assert not {"cposts", "cpost", "chist", "n", "rvshow"} & found   # screens and panel controls


def test_every_item_button_opens_or_acts():
    assert sorted(telegram_ui.OPENS_ONLY) == OPENERS
    assert telegram_ui.ASKS_WHEN_TAPPED == {"jobcancel"}
    found = _item_buttons()
    opens, asks = telegram_ui.OPENS_ONLY, telegram_ui.ASKS_WHEN_TAPPED
    assert not opens & ACTS and not asks & ACTS and not opens & asks   # one kind each
    unsorted = sorted(found - opens - asks - ACTS)
    assert unsorted == [], f"decide whether each opens (telegram_ui.OPENS_ONLY) or acts (ACTS here): {unsorted}"
    assert not (ACTS | opens | asks) - found, "a sorted key no button or dispatch uses any more"


@pytest.mark.parametrize("callback", OPENERS)
def test_an_opener_is_never_run_as_an_items_action_and_is_never_replayed(callback):
    assert notifications.opens_a_screen(f"{callback}:x")
    assert not telegram_ui.replayable(f"{callback}:x")   # ← still never repeats it


@pytest.mark.parametrize("callback", sorted(ACTS))
def test_an_action_runs_as_an_items_action(callback):
    assert not notifications.opens_a_screen(f"{callback}:x1:t0k3n")


@pytest.mark.parametrize("callback, opens", [
    ("mreview:", True), ("mreview:undo 7f3a", False),               # Review waiting opens; Undo removal acts
    ("ytshort:k1", True), ("ytshort:k1:t0k3n", False),              # bare: asks Post Short now? first; confirmed: posts
])
def test_a_key_that_both_opens_and_acts_is_read_with_its_arguments(callback, opens):
    assert notifications.opens_a_screen(callback) is opens


# ------------------------------------------------------------------ each opener tapped on an item, end to end
def _bot(db, monkeypatch):
    bot, fake = ui01a.make_bot(db, monkeypatch)
    db.set_setting("telegram_dashboard_id", "60")
    bot.layout.ensure()
    return bot, fake


def _item(db, bot, callback, key="probe:r1", group="needs"):
    notifications.say(bot.notify, "⚠️ <b>Something to settle</b>\n<b>Petra</b>\nIts body.", group=group, key=key,
                      run="r1", replace=True, actions=[{"text": "Open it", "callback_data": callback},
                                                       {"text": "🗓️ Posting", "callback_data": "cposts:"}])
    return next(i for i in notifications.open_items(db) if i["dedupe_key"] == key)


def _tap_action(bot, item, prefix, handler):
    action = next(a for a in item["actions"] if a["callback_data"].startswith(prefix))
    ui01a.tap(bot, f"n:{item['id']}:{notifications.action_ref(action)}", handler)


@pytest.mark.parametrize("key", sorted(set(OPENERS) - {"upload"}))   # upload: its own test below
def test_tapping_an_opener_on_an_item_leaves_the_item_open(db, monkeypatch, key):
    bot, _fake = _bot(db, monkeypatch)
    item = _item(db, bot, f"{key}:k1")

    def handler(action, args):
        return "❓ <b>A question</b>\nAnswer it with its own buttons.", [[{"text": "Yes", "callback_data": "jobs:"}]]
    _tap_action(bot, item, f"{key}:", handler)
    assert notifications.get(db, item["id"])["state"] == notifications.OPEN     # nothing is answered yet


def test_upload_my_image_on_an_item_opens_the_upload_and_leaves_the_item_open(db, monkeypatch):
    bot, _fake = _bot(db, monkeypatch)
    begun = []

    class Wizard:
        def begin(self, chat_id, user_id, target, msg_id):
            begun.append(target)
            return {"stage": "licence", "topic": target}
    monkeypatch.setattr(bot, "image_wizard", lambda: Wizard())
    monkeypatch.setattr(bot, "show_upload", lambda state, note="": True)
    item = _item(db, bot, "upload:k1", group="info")
    _tap_action(bot, item, "upload:", lambda a, r: "")
    assert begun == ["k1"]                                                      # the upload was opened
    assert notifications.get(db, item["id"])["state"] == notifications.OPEN


# Cancel job: a long or paid job asks first (U-09); the item stays open until Yes, cancel or Keep running
@pytest.mark.parametrize("elapsed, spent, asked", [(300, 0.0, True), (5, 0.4, True), (5, 0.0, False)])
def test_cancel_job_on_an_item_stays_open_while_it_asks_and_closes_once_it_cancels(db, monkeypatch, elapsed, spent,
                                                                                   asked):
    bot, fake = _bot(db, monkeypatch)
    cancelled = []
    monkeypatch.setattr(bot.jobs, "stakes", lambda key: {"title": "Fetching images", "state": "running",
                                                         "elapsed": elapsed, "spent": spent})
    monkeypatch.setattr(bot.jobs, "cancel", lambda key: cancelled.append(key) or True)
    item = _item(db, bot, "jobcancel:j7")
    _tap_action(bot, item, "jobcancel:", lambda a, r: "")
    state = notifications.get(db, item["id"])["state"]
    if asked:
        assert cancelled == []                                                  # only the question was drawn
        assert any("Cancel" in str(d.get("text", "")) for _m, d in fake.calls)
        assert state == notifications.OPEN
        assert not notifications.get(db, item["id"]).get("note")               # no "not done" line on it
    else:
        assert cancelled == ["j7"]                                              # a short free job: cancelled at once
        assert state == notifications.HANDLED


def test_a_job_results_review_buttons_leave_its_item_open(db, monkeypatch):
    """F2-3: a job whose screen the operator left ends as an info item (start_operator_job's complete) carrying its
    result's buttons: 🖼 Review the set (fetchimages, control.py) and Review waiting (mfetch) open a review."""
    bot, _fake = _bot(db, monkeypatch)
    captured = {}
    monkeypatch.setattr(bot.jobs, "submit", lambda pool, title, work, complete, resource, announce, waiting=None, **_:
                        captured.update(complete=complete) or {"id": "j9"})
    monkeypatch.setattr(bot, "update_navigation_target", lambda *a, **k: False)   # the screen was left meanwhile
    bot.start_operator_job("Fetching images", lambda: None, "fetchimages:k1", navigation=(60, False, 0))
    result = ("🖼 <b>Photos fetched</b>\n12 eligible photos for <b>Petra</b>; review them before a video uses them.",
              [[{"text": "🖼 See its pictures", "callback_data": "v2.pics:k1"}],
               [{"text": "Review waiting", "callback_data": "mreview:"}]])
    captured["complete"]({"id": "j9", "state": "completed"}, result)
    item = next(i for i in notifications.open_items(db) if i["dedupe_key"] == "job:j9")
    for prefix in ("mreview:",):
        _tap_action(bot, item, prefix, lambda a, r: ("🖼 <b>Review</b>", [[{"text": "Keep", "callback_data": "jobs:"}]]))
        assert notifications.get(db, item["id"])["state"] == notifications.OPEN, prefix


# ------------------------------------------------------------------ F2-1: the Facebook text draft's real item
@pytest.mark.parametrize("cb", ["fbtedit", "fbtask"])
def test_edit_text_on_a_facebook_text_drafts_item_keeps_it_open_while_it_is_a_draft(db, monkeypatch, cb):
    from src import fb_text_post as ft
    from tests import test_qf151_fb_text_posts as qf151
    monkeypatch.setattr(config, "FB_TEXT_POSTS", True)   # as test_qf151_fb_text_posts's setup fixture
    monkeypatch.setattr(config, "FB_TEXT_POST_DAYS", ["mon:F1"])   # one topic gives one post a week (rc100)
    monkeypatch.setattr(config, "FB_TEXT_POST_TIME", "09:00")
    monkeypatch.setattr(config, "TIMEZONE", config.POST_TIMEZONE)
    monkeypatch.setattr(config, "CAROUSEL_DAYS", ["tue", "wed", "thu"])
    monkeypatch.setattr("src.fact_sheet.load", lambda topic_id, max_age_days=0: json.loads(json.dumps(qf151.SHEET)))
    pid = qf151._draft_post(db, monkeypatch)
    monkeypatch.setattr(ft, "slot_for", qf151._fixed_slot(ft.slot_for))
    ft.reopen_item(db, ft.get(db, pid))
    bot, _fake = _bot(db, monkeypatch)
    item = notifications.open_item(db, ft.item_key(pid))
    assert any(a["callback_data"].startswith(cb + ":") for a in item["actions"])   # the card's own row
    shown = []

    def handler(action, args):
        out = ft.handle(db, action, args, dry_run=True)
        shown.append(out[0] if isinstance(out, tuple) else str(out))
        return out
    _tap_action(bot, item, f"{cb}:", handler)
    assert shown, "the screen was drawn"
    assert ft.get(db, pid)["status"] == "draft"                               # nothing was decided
    assert notifications.has_open(db, ft.item_key(pid))                        # so its item is still open
