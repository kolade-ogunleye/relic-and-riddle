"""rc88 (ui.cut_short, 3 times in 3 production runs): the progress card cut the operator's regeneration note at
'inhabited', 'blur' and 'YouTube' with 2,366 and more characters to spare. The note was capped at 160 characters
when it was stored (main.py), whatever room the card had. It is now stored whole and a card shortens it only past its
own limit, at a sentence or a word end with a marker."""
import main
from src import card_ledger
from src import telegram_bot
from src.telegram_bot import TelegramApprovalBot
from src.telegram_pages import PAGE_ABOVE, _units, shorten_plain, shown_len

# The shapes of the three notes the ledger quoted: each passes 160 characters, and the old cap ended it on the
# word the ledger named.
MONTE_ALBAN = ("Caption: describe the Danzantes as war prisoners, matching the narration. Narration: call Monte "
               "Alban a Zapotec city with Olmec influence, not one inhabited by Olmecs.")
BOROBUDUR = ("The relief panels on the lower gallery look smeared in the second half; the stone carvings should be "
             "sharp and readable, not a soft blur over the whole frame. Keep the sunrise shot.")
COLOSSI = ("Say where the statues stand in the first line, and make the closing question one a viewer on Instagram "
           "or YouTube would answer in a comment rather than a yes or no.")


def offline_bot(db, monkeypatch):
    bot = TelegramApprovalBot(db=db, bot_token="123:offline", chat_id="555", approver_ids={"555"})
    sent = []
    monkeypatch.setattr(bot, "_api", lambda method, **kw: sent.append((method, kw)) or {"message_id": 300})
    return bot, sent


def test_the_stored_note_is_whole():
    # Before: main.py stored clip_words(text, 160), so every card that showed it showed it cut.
    for reason, note in (("facts", MONTE_ALBAN), ("pictures", BOROBUDUR), ("hook", COLOSSI)):
        stored = main.regeneration_note({"reason": reason, "text": note})
        assert stored.endswith(note) and "…" not in stored
    assert main.regeneration_note({"reason": "voice"}) == "Voice"


def test_the_progress_card_shows_the_note_whole_and_the_ledger_finds_nothing(db, monkeypatch, tmp_path):
    bot, sent = offline_bot(db, monkeypatch)
    monkeypatch.setattr(card_ledger.config, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(telegram_bot, "typical_run_seconds", lambda *a, **k: 900.0)   # a known length, as on production
    for n, note in enumerate((MONTE_ALBAN, BOROBUDUR, COLOSSI)):
        run_id = f"run_note_{n}"
        db.set_setting("run_mode:" + run_id, "dry_run")
        db.set_setting("regenerating:" + run_id, main.regeneration_note({"reason": "facts", "text": note}))
        assert bot.send_progress_card(run_id, "Topic")
        text = sent[-1][1]["data"]["text"]
        assert note in text and "…" not in text
        assert not [f for f in card_ledger.audit(tmp_path / run_id) if f[0] == "ui.cut_short"]


def test_a_note_past_the_page_is_shortened_at_a_sentence_end_with_a_marker(db, monkeypatch):
    bot, sent = offline_bot(db, monkeypatch)
    long_note = " ".join([MONTE_ALBAN] * 40)   # about 6,600 characters: more than one message holds
    db.set_setting("run_mode:run_long", "live")
    db.set_setting("regenerating:run_long", "Facts or wording: " + long_note)
    assert bot.send_progress_card("run_long", "Topic")
    text = sent[-1][1]["data"]["text"]
    assert shown_len(text) <= PAGE_ABOVE
    assert "Olmecs. …</b>" in text   # at a sentence end, marked
    assert shown_len(text) > PAGE_ABOVE - 200   # shortened only by what the page needed


def test_shorten_plain():
    assert shorten_plain(MONTE_ALBAN, 1000) == MONTE_ALBAN
    cut = shorten_plain(MONTE_ALBAN, 100)
    assert cut == "Caption: describe the Danzantes as war prisoners, matching the narration. …"
    word = shorten_plain("one two three four five six seven", 15)
    assert word == "one two three…" and _units(word) <= 15
    assert all(_units(shorten_plain(BOROBUDUR, room)) <= room for room in range(1, 200))


def test_the_review_card_keeps_a_long_note_whole_while_the_narration_fits():
    payload = {"title": "T", "narration_script": "word " * 150, "caption": "cap " * 300}
    card = TelegramApprovalBot._card_with_note(payload, "r", None, "Facts or wording: " + MONTE_ALBAN)
    assert MONTE_ALBAN in card
    huge = "Facts or wording: " + " ".join([MONTE_ALBAN] * 20)
    card = TelegramApprovalBot._card_with_note(payload, "r", None, huge)
    assert "[shortened:" not in card and "Olmecs. …" in card   # the narration first, the note in what is left


def test_an_abbreviation_is_not_a_sentence_end():
    """Review round 1: "e.g." and "Mr." inside a note are not where it is cut."""
    note = "Fix the map. Use e.g. the river names and Mr. Smith labels everywhere, please, every one of them"
    assert shorten_plain(note, 60) == "Fix the map. Use e.g. the river names and Mr. Smith labels…"
