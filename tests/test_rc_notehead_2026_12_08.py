"""rc-notehead (operator, 2026-12-08, from the phone's pinned Notifications panel): "Could we make the headings of
notifications intuitive, precise and concise instead of the ellipsis?"

A heading names the event and its subject in a few words: icon, event, the topic's short name (its short title,
"Nazca Lines", else its place: lander ruling 2026-12-08) and "run N" for a run, within notifications.HEADING_ROOM
visible units; too long, the run goes first, then the subject's last words, never an ellipsis and never a word cut.
The body adds facts and never repeats the heading.

The topics and hook titles are the dev database's (runs 49, 52, 53 and the Piri Reis topic, 2026-12-08); every item
is written by the real sender (the bot's notify into the panel, the conditions' sync, the coordinator's notice) and
read back from the real panel render."""
from __future__ import annotations

import html
import json
import re
import time
import pytest
from test_ui01b_dashboard_in_place import make_bot

import main
from src import asset_pipeline, config, notice_conditions, notifications as notes
from src.db import PipelineDatabase

TOPICS = [
    {"id": "nazca_lines_runway_paradox", "title": "The Nazca Lines", "hook": "h",
     "location": {"name": "Nazca Desert", "country": "Peru"}},
    {"id": "richat_structure_sahara_eye", "title": "The Richat Structure: The Eye of the Sahara", "hook": "h",
     "location": {"name": "Ouadane", "country": "Mauritania"}},
    {"id": "piri_reis_1513_map", "title": "The Piri Reis Map of 1513", "hook": "h",
     "location": {"name": "Topkapi Palace", "country": "Turkey"}},
    {"id": "kailasa_temple_monolith", "title": "The Kailasa Temple Monolith", "hook": "h",
     "location": {"name": "Kailasa Temple, Ellora Caves", "country": "India"}},
]
HOOKS = {   # the dev runs' script titles (runs 53, 52 and 49)
    "run_nazca_53": ("nazca_lines_runway_paradox", "The ancient desert lines etched across Peru 🇵🇪"),
    "run_nazca_52": ("nazca_lines_runway_paradox", "The Desert Lines Drawn Before Flight 🦅"),
    "run_richat_49": ("richat_structure_sahara_eye", "The Giant Saharan Bullseye Visible From Orbit 🛰️"),
    "run_kailasa_9": ("kailasa_temple_monolith", "The Rock-Cut Temple Carved Top Down From One Cliff 🏛️"),
}


@pytest.fixture(autouse=True)
def clean_chat(monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)


@pytest.fixture
def db(tmp_path):
    bank = tmp_path / "topic_bank.json"
    bank.write_text(json.dumps({"topics": TOPICS}), encoding="utf-8")
    store = PipelineDatabase(db_path=tmp_path / "test.db", topic_bank_file=bank)
    for run_id, (topic, hook) in HOOKS.items():
        store.create_run(run_id, topic)
        store.update_run(run_id, "producing", script_payload={"title": hook, "topic_id": topic})
    return store


def headings(db) -> list[str]:
    """The panel's item headings as the phone shows them, in the panel's order (Needs you, then info): each item's
    own view drawn (the open item's first line, the pin strip; an info item's page), its first line read. An item of
    a group is read as its group page's Open shows it (alone: a group's pin adds "(+k)" and its member's kind)."""
    now = time.time()
    st = notes.panel_items(db, now)
    out = []
    for item in st["needs"] + st["info"]:
        notes.set_view(db, 1, item["id"], tapped=now, alone=True)
        out.append(notes.plain(notes.render(db, now, db.run_key)[0]).split("\n", 1)[0])
    notes.set_view(db, tapped=now)
    return out


def heading_of(db, key) -> str:
    """An open item's heading as the panel shows it (notifications.shown_items: its run's names as they stand)."""
    item = next((i for i in notes.shown_items(db) if i["dedupe_key"] == key), None)
    assert item is not None, key
    return notes.plain(notes._heading(item, db.run_key))


def fits(heading: str) -> bool:
    return "…" not in heading and notes.tg_len(heading) <= notes.HEADING_ROOM


def pending(db, run_id):
    db.update_run(run_id, "pending_approval")
    db.record_approval(run_id, HOOKS[run_id][0], window_seconds=3600)


# ------------------------------------------------------------------------------------------ the screenshot's items
def test_a_long_hook_titles_review_waiting_heading_has_no_ellipsis_and_fits(db):
    """① 🎬 Review waiting · "The ancient desert lines etched… -> its place and run, whole."""
    pending(db, "run_nazca_53")
    notice_conditions.sync(db)
    shown = headings(db)
    # the heading names the day of a deadline that is not today (rc86 A8): in the hour before midnight this said
    # "closes 00:53" for a heading that reads "closes Mon 00:53" (the test failed by the clock)
    closes = notes.due_text(notes.open_item(db, "cond:reviews")["due_at"], time.time(), day=True)
    # a review closes: its pin is the compact form, its deadline kept whole (R2), its place and run whole
    assert shown == [f"🎬 Nazca Lines · review · run {db.run_key('run_nazca_53')} · {closes}"]
    assert fits(shown[0])
    item = notes.open_item(db, "cond:reviews")
    assert "ancient desert lines" not in notes.plain(item["body"])
    assert notes.plain(item["body"]).startswith("Closes at ")


def test_a_timed_out_reviews_heading_names_its_place_and_run_and_its_body_never_repeats_it(db, monkeypatch):
    """③ ⏰ Review timed out · "The Giant Saharan Bullseye Visible… and a body that started with the title again."""
    bot, _ = make_bot(db, monkeypatch)
    db.update_run("run_richat_49", "timeout")
    bot.timeout_notice("run_richat_49")
    heading = heading_of(db, "fail:run_richat_49")
    assert heading == f"⏰ Review timed out · Richat Structure · run {db.run_key('run_richat_49')}"
    assert fits(heading)
    body = notes.plain(notes.open_item(db, "fail:run_richat_49")["body"])
    assert body.startswith("No decision came within the review window, so nothing was posted.")
    assert "Bullseye" not in body and "Richat" not in body and "Review timed out" not in body


def test_the_piri_reis_item_reads_in_plain_words(db, monkeypatch):
    """⑤ 🖼 The Piri Reis Map of 1513 was not… / "was not started not approved"."""
    bot, _ = make_bot(db, monkeypatch)
    co = object.__new__(main.PipelineCoordinator)
    co.db, co.telegram_bot = db, bot
    reason = "not approved: 1 topic photo, 0 context: 1 of 9 usable"
    monkeypatch.setattr(asset_pipeline, "first_ready",
                        lambda topics, assets_dir=None, skipped=None: skipped.append((topics[0], reason)))
    result = co._named_topic_not_ready(db.get_topic_by_id("piri_reis_1513_map"))
    assert result["status"] == "not_ready"
    heading = heading_of(db, "not-ready:piri_reis_1513_map")
    assert heading == "🖼 Photos not ready · Piri Reis Map of 1513"
    assert fits(heading)
    body = notes.plain(notes.open_item(db, "not-ready:piri_reis_1513_map")["body"])
    assert body.startswith(f"Not started: its photo set is not ready ({reason}). Nothing was made or spent; it stays "
                           "in the queue.")
    assert "started not" not in body and "Piri Reis" not in body


def test_a_subject_too_long_drops_the_run_first_then_words_never_mid_word(db):
    item = {"emoji": "⚠️", "title": "Review not delivered", "subject": db.run_name("run_kailasa_9"),
            "run_id": "run_kailasa_9"}
    heading = notes.plain(notes._heading(item, db.run_key))
    assert heading == "⚠️ Review not delivered · Kailasa Temple Monolith"   # its run would make 57
    assert fits(heading)
    item["title"] = "Did it post?"
    assert notes.plain(notes._heading(item, db.run_key)) == (
        f"⚠️ Did it post? · Kailasa Temple Monolith · run {db.run_key('run_kailasa_9')}")
    item.update(emoji="🎞", title="Preparing the review video")   # 55 units whole: cut at a word
    assert notes.plain(notes._heading(item, db.run_key)) == "🎞 Preparing the review video · Kailasa Temple"
    # a cut never ends on a joining word ("Piri Reis Map of")
    assert notes.words_within("Piri Reis Map of 1513", lambda t: len(t) <= 17) == "Piri Reis Map"


# ------------------------------------------------------------------------------------------ every kind, table-driven
def _label(db, run_id):
    return html.escape(db.run_label(run_id))


KINDS = [
    # (kind, how it is said: a sender's text through the bot's notify, with its item fields; expected heading)
    ("review not delivered",
     lambda db: (f"⚠️ <b>Review not delivered</b> · {_label(db, 'run_nazca_52')}\n\nApproval is unavailable.",
                 {"group": "needs", "key": "undelivered:run_nazca_52", "run": "run_nazca_52",
                  "subject": db.run_label("run_nazca_52")}),
     "⚠️ Review not delivered · Nazca Lines · run {run_nazca_52}"),
    ("run interrupted",
     lambda db: (f"⚠️ <b>Run interrupted</b> · {_label(db, 'run_nazca_53')}\n\nIts worker ended.",
                 {"group": "needs", "key": "fail:run_nazca_53", "run": "run_nazca_53"}),
     "⚠️ Run interrupted · Nazca Lines · run {run_nazca_53}"),
    ("run failed (its failure notice)",
     lambda db: (f"❌ <b>Test run failed</b>\n\n<b>{_label(db, 'run_nazca_53')}</b>\nThe topic is set aside.",
                 {"group": "needs", "key": "fail:run_nazca_53", "run": "run_nazca_53"}),
     "❌ Test run failed · Nazca Lines · run {run_nazca_53}"),
    ("regenerating",
     lambda db: (f"🔄 <b>Regenerating</b> · {_label(db, 'run_nazca_52')}\n\nWith your feedback.",
                 {"group": "runs", "run": "run_nazca_52"}),
     "🔄 Regenerating · Nazca Lines · run {run_nazca_52}"),
    ("preparing the review video",
     lambda db: (f"🎞 <b>Preparing the review video</b> · {_label(db, 'run_richat_49')}\n\nThe review card follows.",
                 {"group": "reviews", "key": "review-video:run_richat_49", "run": "run_richat_49"}),
     "🎞 Preparing the review video · Richat Structure"),   # 56 with its run: the run goes
    ("review not sent",
     lambda db: (f"⚠️ <b>Review not sent</b> · {_label(db, 'run_richat_49')}\n\nHTTP 500",
                 {"group": "needs", "key": "review-lost:run_richat_49", "run": "run_richat_49"}),
     "⚠️ Review not sent · Richat Structure · run {run_richat_49}"),
    ("topics skipped (a long bold title)",
     lambda db: ("🖼 <b>Topics skipped: not enough photos a video can use</b>\n• The Piri Reis Map of 1513",
                 {"group": "info", "key": "photos-skipped"}),
     "🖼 Topics skipped"),
    ("pre-flight failed",
     lambda db: ("🩺 <b>Run not started: a pre-flight check failed</b>\n• services: HTTP 401",
                 {"group": "needs", "key": "preflight"}),
     "🩺 Run not started"),
    ("a posted receipt (a plain line naming the run)",
     lambda db: (f"✅ Reel posted for {_label(db, 'run_nazca_53')}", {"group": "info"}),
     "✅ Reel posted"),
    ("paused skip",
     lambda db: ("⏸ Scheduled run skipped (paused). Send /resume to re-enable.", {"group": "info", "key": "paused"}),
     "⏸ Scheduled run skipped"),
    ("an edit prompt closed (a comma clause)",
     lambda db: ("ℹ️ This edit prompt has closed, so nothing was changed today.", {"group": "info"}),
     "ℹ️ This edit prompt has closed"),
    ("taps cut off",
     lambda db: ("⚠️ <b>3 tap(s) cut off by the restart</b>\n\nThey were not run again.",
                 {"group": "needs", "key": "taps-interrupted"}),
     "⚠️ 3 tap(s) cut off by the restart"),
]


@pytest.mark.parametrize("kind, said, expected", KINDS, ids=[k[0] for k in KINDS])
def test_every_kinds_heading(db, monkeypatch, kind, said, expected):
    bot, _ = make_bot(db, monkeypatch)
    text, fields = said(db)
    if str(fields.get("key", "")).startswith("fail:"):
        db.update_run(fields["run"], "failed")   # a failure item stays while its run is stopped (notice_conditions)
    notes.say(bot.notify, text, **fields)
    item = max((i for i in notes.open_items(db) if not i["dedupe_key"].startswith("cond:")), key=lambda i: i["id"])
    heading = notes.plain(notes._heading(item, db.run_key))
    assert heading == expected.format(**{r: db.run_key(r) for r in HOOKS})
    assert fits(heading)
    body = notes.plain(item["body"])
    assert not body.startswith(item["title"]), body   # the body goes on from the heading, never repeats it
    if item.get("run_id"):
        assert db.run_label(item["run_id"]) not in body.splitlines()[0] or kind.startswith("run failed")


CONDITIONS = [
    # (kind, the state that raises it, its key, expected heading)
    ("reviews waiting (two)", lambda db: (pending(db, "run_nazca_53"), pending(db, "run_richat_49")),
     "cond:reviews", "🎬 Reviews waiting · 2"),
    ("did it post? (an upload of unknown outcome)", lambda db: db.update_run("run_nazca_52", "publish_unknown"),
     "cond:unconfirmed:run_nazca_52", "⚠️ Did it post? · Nazca Lines · run {run_nazca_52}"),
    ("review timed out (the condition)", lambda db: db.update_run("run_nazca_53", "timeout"),
     "cond:timed-out", "⏰ Review timed out · Nazca Lines · run {run_nazca_53}"),
    ("reviews timed out (two)", lambda db: (db.update_run("run_nazca_53", "timeout"),
                                             db.update_run("run_richat_49", "timeout")),
     "cond:timed-out", "⏰ 2 reviews timed out"),
]


@pytest.mark.parametrize("kind, state, key, expected", CONDITIONS, ids=[c[0] for c in CONDITIONS])
def test_every_conditions_heading(db, kind, state, key, expected):
    state(db)
    notice_conditions.sync(db)
    heading = heading_of(db, key)
    assert heading == expected.format(**{r: db.run_key(r) for r in HOOKS})
    assert fits(heading)


def test_direct_items_name_the_run_by_its_short_name(db):
    """review_panel's decisions and the bot's cancel/interrupt items give run_label as the subject: it is headed by
    the short name and run instead."""
    for title, emoji, run in (("Approved", "✅", "run_nazca_53"), ("Rejected", "❌", "run_richat_49"),
                              ("New version", "🔄", "run_nazca_52"), ("Render cancelled", "⏹️", "run_nazca_53")):
        notes.post(db, notes.INFO, f"{title}:{run}", title, "Nothing was posted.", emoji=emoji,
                   subject=db.run_label(run), run=run, replace=True)
        heading = heading_of(db, f"{title}:{run}")
        assert heading == f"{emoji} {title} · {db.run_name(run)} · run {db.run_key(run)}"
        assert fits(heading)


def test_short_names_come_from_the_topic(db):
    assert db.run_name("run_nazca_53") == "Nazca Lines"
    assert db.run_name("run_richat_49") == "Richat Structure"
    # the place was imprecise for an object (lander ruling 2026-12-08): the Piri Reis Map's is "Topkapi Palace"
    db.create_run("run_piri", "piri_reis_1513_map")
    assert db.run_name("run_piri") == "Piri Reis Map of 1513"
    pending_piri = {"emoji": "🎬", "title": "Review waiting", "subject": db.run_name("run_piri"), "run_id": "run_piri"}
    # 49 units with its run: within the room of 50 (round 3), the name and run stay whole
    assert notes.plain(notes._heading(pending_piri, db.run_key)) == (
        f"🎬 Review waiting · Piri Reis Map of 1513 · run {db.run_key('run_piri')}")
    with db._conn() as conn:   # the place only when the topic has no usable title
        conn.execute("UPDATE topics SET title = '' WHERE id = 'piri_reis_1513_map'")
    assert db.run_name("run_piri") == "Topkapi Palace"
    from src.db import short_title
    assert short_title("The Richat Structure: The Eye of the Sahara") == "Richat Structure"
    assert short_title("The Piri Reis Map of 1513") == "Piri Reis Map of 1513"
    assert short_title("Ancient Skull Surgery (Trepanation)") == "Ancient Skull Surgery"
    assert short_title("Great Zimbabwe") == "Great Zimbabwe"
    # round 1c: a leading framing phrase goes too, so the subject begins with the thing itself
    assert short_title("The Mystery of Roman Self-Healing Concrete") == "Roman Self-Healing Concrete"
    assert short_title("The Legend of the Lost City") == "Lost City"
    assert short_title("Secret of Sigiriya") == "Sigiriya"
    assert short_title("The Dyatlov Pass Mystery") == "Dyatlov Pass Mystery"   # only a leading phrase
    assert short_title("The Story") == "Story"   # nothing after the phrase: the title stays


def test_the_heading_room_keeps_the_run_with_most_events(db):
    """Round 1c: HEADING_ROOM 50 (round 3; 48 in round 1c) (with "① " under two phone lines of about 34) keeps
    "run N" with the review events and a long-titled topic is cut only after its run goes, never to a framing
    phrase ("Mystery of Roman")."""
    assert notes.HEADING_ROOM == 50
    run = "run_richat_49"
    for title, emoji in (("Review timed out", "⏰"), ("Review not sent", "⚠️"), ("Review waiting", "🎬")):
        item = {"emoji": emoji, "title": title, "subject": db.run_name(run), "run_id": run}
        heading = notes.plain(notes._heading(item, lambda r: "49"))
        assert heading.endswith("Richat Structure · run 49") and fits(heading), heading
    from src.db import short_title
    item = {"emoji": "🔁", "title": "Failed after rendering",
            "subject": short_title("The Mystery of Roman Self-Healing Concrete"), "run_id": run}
    assert notes.plain(notes._heading(item, lambda r: "47")) == "🔁 Failed after rendering · Roman Self-Healing"


def test_the_posting_receipt_is_headed_by_the_short_name_not_the_hook(db, monkeypatch):
    """Its header named the episode by its hook title ("✅ Posted · The ancient desert lines etched…")."""
    bot, _ = make_bot(db, monkeypatch)
    from src.telegram_bot import PublishReceipt
    receipt = PublishReceipt(bot, "run_nazca_53", HOOKS["run_nazca_53"][1], ["instagram", "facebook"])
    receipt.update_platform("instagram", "live")
    receipt.update_platform("facebook", "live")
    receipt.finalize()
    heading = heading_of(db, "posted:run_nazca_53")
    assert heading == f"✅ Posted · Nazca Lines · run {db.run_key('run_nazca_53')}"
    assert fits(heading)


# ------------------------------------------------------------------------------------------ round 2 (review F1-F4, F6)
LONG = {   # dev topics (title, place) whose short title is long, with a review's or a gate's event
    "piri_reis_1513_map": ("The Piri Reis Map of 1513", "Topkapi Palace"),
    "antikythera_mechanism": ("The Antikythera Mechanism: 2,000-Year-Old Analog Computer", "Antikythera Shipwreck"),
    "greek_fire_siphon": ("Byzantine Greek Fire: The Lost Thermal Weapon", "The Golden Horn"),
    "trepanation": ("Ancient Skull Surgery (Trepanation)", "Paracas Peninsula"),
    "tunguska": ("The Tunguska Event of 1908", "Podkamennaya Tunguska"),
    "dyatlov": ("The Dyatlov Pass Mystery", "Kholat Syakhl"),
    "dancing_plague": ("The Dancing Plague of 1518", "Strasbourg"),
    "claw_of_archimedes": ("The Claw of Archimedes", "Syracuse"),
    "thonis_heracleion": ("The Sunken City of Thonis-Heracleion", "Abukir Bay"),
}


@pytest.fixture
def long_db(tmp_path):
    bank = tmp_path / "topic_bank.json"
    bank.write_text(json.dumps({"topics": [{"id": k, "title": t, "hook": "h", "location": {"name": p, "country": "X"}}
                                           for k, (t, p) in LONG.items()]}), encoding="utf-8")
    store = PipelineDatabase(db_path=tmp_path / "long.db", topic_bank_file=bank)
    for topic in LONG:
        store.create_run(f"run_{topic}", topic)
        store.update_run(f"run_{topic}", "producing", script_payload={"title": "A Long Hook Title Said Once 🛰️"})
    return store


@pytest.mark.parametrize("topic", ["piri_reis_1513_map", "antikythera_mechanism", "greek_fire_siphon", "trepanation",
                                   "tunguska", "dyatlov", "dancing_plague"])
def test_f1_a_review_waiting_never_ends_on_a_bare_run(long_db, topic):
    """F1: the condition put "· run N" in its subject, so a long name lost "60" and kept "· run". The item now has
    its run; "· run N" goes first and whole, and stays in the alert line."""
    db, run = long_db, f"run_{topic}"
    pending(db, run) if run in HOOKS else (db.update_run(run, "pending_approval"),
                                          db.record_approval(run, topic, window_seconds=3600))
    notice_conditions.sync(db)
    [shown] = headings(db)
    name, key = db.run_name(run), db.run_key(run)
    closes = notes.due_text(notes.open_item(db, "cond:reviews")["due_at"], time.time(), day=True)   # as above
    # a review closes, so its pin is the compact form (R2): the place (cut at words first), "review", the run
    # whole where the heading names it, and the deadline never cut
    said = re.fullmatch(rf"🎬 (.+) · review(?: · run {key})? · {closes}", shown)
    assert said and name.startswith(said.group(1)) and fits(shown), shown
    assert notes.open_item(db, "cond:reviews")["alert"] == f"Review waiting · {name} · run {key}"
    if topic == "piri_reis_1513_map":
        # rc86 fix round 1, A8 (ruling): the run number gives way first, then words from the end. It read
        # "Piri Reis Map · review · run N · closes 23:40": the name was cut to keep the run.
        named_day = len(closes.split()) > 2                            # "closes Mon 00:53", not "closes 23:40"
        assert shown == f"🎬 {'Piri Reis Map' if named_day else 'Piri Reis Map of 1513'} · review · {closes}"
        # fix round 2, F5: the line above checks the one form the hour of the run gives. Both, at a fixed clock:
        # the same item closing at 15:29, read an hour before (the same day) and 23 hours before (the day before)
        from datetime import datetime, timedelta
        from src.local_time import local
        due = (local(datetime(2026, 12, 20, 12, 0).timestamp()) + timedelta(days=1)).replace(
            hour=15, minute=29, second=0, microsecond=0).timestamp()
        item = {**notes.open_item(db, "cond:reviews"), "due_at": due}
        heads = [notes.plain(notes.open_heading(item, db.run_key, due - hours * 3600)) for hours in (1, 23)]
        assert heads == ["🎬 Piri Reis Map of 1513 · review · closes 15:29",
                         f"🎬 Piri Reis Map · review · closes {local(due).strftime('%a')} 15:29"]


def _gate(db, monkeypatch, run):
    bot, _ = make_bot(db, monkeypatch)
    db.update_run(run, "failed")
    notes.say(bot.notify, f"⛔ <b>Blocked at the release gate</b>, not approved (by you)\n\n"
              f"<b>{html.escape(db.run_label(run))}</b>\nNothing was posted.", group="needs", key=f"gate:{run}",
              run=run)
    return heading_of(db, f"gate:{run}")


@pytest.mark.parametrize("topic, expected", [
    ("claw_of_archimedes", "⛔ Blocked at the release gate · Claw of Archimedes"),   # 50: fits whole
    ("thonis_heracleion", "⛔ Blocked at the release gate · Sunken City"),
    ("piri_reis_1513_map", "⛔ Blocked at the release gate · Piri Reis Map"),
])
def test_r3_the_title_cut_at_words_comes_before_the_place(long_db, monkeypatch, topic, expected):
    """Round 3 (lander ruling): one list, the first that fits: title and run, title, title cut at words (two content
    words), the place whole, the event alone."""
    heading = _gate(long_db, monkeypatch, f"run_{topic}")
    assert heading == expected and fits(heading)


def test_f2_the_platform_is_the_events_and_never_cut(long_db):
    """A TikTok and a photo card of one run read apart ("Did it post? · Sunken City" lost "TikTok")."""
    db, run = long_db, "run_thonis_heracleion"
    db.update_run(run, "approved")
    for kind in ("tiktok", "fb_photo"):
        db.add_scheduled_post(run, kind, "2026-12-08T12:00:00+00:00", [], status="unknown")
    notice_conditions.sync(db)
    shown = sorted(h for h in headings(db) if "did it post?" in h)
    assert shown == ["⚠️ Photo card: did it post? · Sunken City", "⚠️ TikTok: did it post? · Sunken City"]
    assert all(fits(h) for h in shown)


def test_r3_no_two_content_words_and_no_place_leave_the_event_whole():
    """Topic-agnostic: the event is never trimmed ("🎞 Preparing · …" lost its meaning); with no cut of two content
    words and no place it stands alone."""
    item = {"emoji": "🎞", "title": "Preparing the review video", "subject": "Thonis-Heracleion Sunken Harbour City"}
    assert notes.plain(notes._heading(item)) == "🎞 Preparing the review video"
    item = {"emoji": "⛔", "title": "Blocked at the release gate", "subject": "Underground City of Derinkuyu"}
    assert notes.plain(notes._heading(item)) == "⛔ Blocked at the release gate · Underground City"


def test_f3_two_runs_of_one_topic_are_two_items_each_with_its_link(db, monkeypatch):
    """F3: an automatic key of (event, short name) merged runs 52 and 53 into one item ×2 with the later link."""
    bot, _ = make_bot(db, monkeypatch)
    for run in ("run_nazca_52", "run_nazca_53"):
        key = db.run_key(run)
        notes.say(bot.notify, f"✅ TikTok posted for {html.escape(db.run_label(run))}", group="info", run=run,
                  buttons=[[{"text": "🗓️ Posting", "callback_data": f"cpost:{key}"}]])
        notes.say(bot.notify, f"🎬 <b>Review still waiting</b> · {html.escape(db.run_name(run))}\n\nIt waits.",
                  group="runs", run=run)
    for event in ("TikTok posted", "Review still waiting"):
        mine = [i for i in notes.open_items(db) if i["title"] == event]
        assert sorted(i["run_id"] for i in mine) == ["run_nazca_52", "run_nazca_53"]
        assert all(int(i["count"]) == 1 for i in mine)
        assert {heading_of(db, i["dedupe_key"]).rpartition(" · ")[2] for i in mine} == {
            f"run {db.run_key(r)}" for r in ("run_nazca_52", "run_nazca_53")}
    posted = {i["run_id"]: i["actions"] for i in notes.open_items(db) if i["title"] == "TikTok posted"}
    assert posted == {r: [{"text": "🗓️ Posting", "callback_data": f"cpost:{db.run_key(r)}"}]
                      for r in ("run_nazca_52", "run_nazca_53")}


def test_f3_the_slot_and_still_waiting_senders_pass_their_run():
    import inspect
    source = inspect.getsource(main)
    for event in ("Still held at its slot", "Slot missed", "Review still waiting"):
        at = source.index(event)
        assert 'run=post["run_id"]' in source[at:at + 700] or 'run=result["run_id"]' in source[at:at + 700], event


def test_f4_items_stored_before_read_in_the_new_form_without_a_rewrite(db):
    """F4: the operator's screenshot rows as base stored them (the subject the long run_label, the not-started
    title cut with "…") read in the new form: a run item at render time, the not-started item said again once by
    the condition sync (its time kept, no ring)."""
    now = time.time() - 3600
    old = [("fail:run_richat_49", "⏰", "Review timed out", db.run_label("run_richat_49"), "run_richat_49"),
           ("regen:run_nazca_52", "🔄", "New version", db.run_label("run_nazca_52"), "run_nazca_52"),
           ("not-ready:piri_reis_1513_map", "🖼", "The Piri Reis Map of 1513 was not…", "", None)]
    db.update_run("run_richat_49", "timeout")
    notes.ensure(db)
    with db._conn() as conn:
        for key, emoji, title, subject, run in old:
            conn.execute("INSERT INTO notifications (dedupe_key, section, emoji, title, subject, body, run_id, "
                         "created_at, updated_at) VALUES (?, 'needs', ?, ?, ?, 'The Piri Reis Map of 1513 was not "
                         "started not approved: 1 topic photo, 0 context: 1 of 9 usable.', ?, ?, ?)",
                         (key, emoji, title, subject, run, now, now))
    assert notes.open_item(db, "fail:run_richat_49")["subject"] == db.run_label("run_richat_49")   # stored as it was
    shown = headings(db)
    assert f"⏰ Review timed out · Richat Structure · run {db.run_key('run_richat_49')}" in shown
    assert f"🔄 New version · Nazca Lines · run {db.run_key('run_nazca_52')}" in shown
    notice_conditions.sync(db)
    item = notes.open_item(db, "not-ready:piri_reis_1513_map")
    assert (item["title"], item["subject"]) == ("Photos not ready", "Piri Reis Map of 1513")
    assert notes.plain(item["body"]).startswith("Not started: its photo set is not ready (")
    assert float(item["updated_at"]) == pytest.approx(now) and not item["push_pending"]
    assert "🖼 Photos not ready · Piri Reis Map of 1513" in headings(db)
    assert all("…" not in h and fits(h) for h in headings(db))


def test_r3_two_timed_out_reviews_name_no_topic_and_are_not_said_again(long_db, monkeypatch):
    """R2-2: one timed-out review, then two, through the real sync: the count kept the first run, so it read
    "2 reviews timed out · Claw of Archimedes" and was posted again on every sync."""
    db, late = long_db, ["run_claw_of_archimedes"]
    monkeypatch.setattr(db, "timed_out_reviews", lambda: [{"run_id": r} for r in late])
    notice_conditions.sync(db)
    assert heading_of(db, "cond:timed-out") == f"⏰ Review timed out · Claw of Archimedes · run {db.run_key(late[0])}"
    late.append("run_dyatlov")
    notice_conditions.sync(db)
    item = notes.open_item(db, "cond:timed-out")
    assert heading_of(db, "cond:timed-out") == "⏰ 2 reviews timed out" and not item["run_id"]
    assert notice_conditions.sync(db, time.time() + 20)["updated"] == 0
    assert notes.open_item(db, "cond:timed-out")["updated_at"] == item["updated_at"]


def test_r3_a_subject_only_names_its_run_when_it_is_exactly_its_label(db):
    """R2-3: the label matched by its start, so a sender's "<label> · TikTok" lost "TikTok" to the short name."""
    label = db.run_label("run_nazca_53")
    undated = label.rpartition(" · ")[0]
    assert notes.run_labelled(db, "run_nazca_53", label) and notes.run_labelled(db, "run_nazca_53", "")
    assert notes.run_labelled(db, "run_nazca_53", f"{undated} · 07 Dec 23:15")   # written in another zone
    assert not notes.run_labelled(db, "run_nazca_53", f"{undated} · TikTok")
    assert not notes.run_labelled(db, "run_nazca_53", f"{label} · TikTok")
    notes.post(db, notes.INFO, "", "Posted", subject=f"{undated} · TikTok", run="run_nazca_53")
    assert [i["subject"] for i in notes.open_items(db)] == [f"{undated} · TikTok"]
