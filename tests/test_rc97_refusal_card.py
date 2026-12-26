"""rc97: a refused Edit text says on the review's card which sentence was refused and why, in words to act on.

Production, 2026-12-26: the card said only "Not changed: the new caption failed the fact check (1 claim refused)."; the
sentence and the reason stood in the log, the reason with the facts' ids ("fact_4's reading"). No paid call is made."""
import json

import pytest

from src import edit_refusal, trace_check
from tests.test_rc97_readings import FACTS, sheet

DISPUTED = "Tarn Hallow was a <royal> retreat & more."


def found(sentence=DISPUTED):
    return trace_check.disputed_readings([("caption", sentence)], sheet())


def test_a_disputed_reading_is_said_with_the_other_fact_and_what_to_do():
    [claim] = edit_refusal.claims(found(), sheet()["facts"])
    assert claim["why"] == (f"this is disputed; another fact says “{FACTS['f6']}” Say it as one view (“thought to be "
                            "…”, “one view is …”) or leave it out.")
    # and what it proposes passes the check
    for said in ("Tarn Hallow is thought to be a royal retreat.", "One view is that Tarn Hallow was a royal retreat."):
        assert found(said) == []


@pytest.mark.parametrize("why, said", [
    ("untraced: No fact gives a name.", "no fact on the sheet says this: No fact gives a name."),
    ("untraced: ", "no fact on the sheet says this."),
    ("contradicts: fact_2", "a fact on the sheet says otherwise: the fact “It was built without tools”."),
    ("untraced: The F-16, the F1 and an F 12 engine are not named",
     "no fact on the sheet says this: The F-16, the F1 and an F 12 engine are not named."),
    ("contradicts: fact_2 says otherwise [fact_2, tools-made].",
     "a fact on the sheet says otherwise: the fact “It was built without tools” says otherwise."),
    ("contradicts: tools-made and fact_2 differ.",
     "a fact on the sheet says otherwise: the fact “Bronze tools were found” and another fact differ."),
    ("unsupported: Quote 12 names no one.", "the sources do not say this: a source names no one."),
    ("number check", "Take the figure out, or use the one the facts give."),
    ("the checker reviewed no claim in it", "the checker reviewed no claim in it."),
])
def test_a_reason_is_plain_and_holds_no_id(why, said):
    facts = [{"id": "fact_2", "statement": "It was built without tools."},
             {"id": "tools-made", "statement": "Bronze tools were found."}]
    assert edit_refusal.plain_reason(why, facts) == said
    assert edit_refusal.plain_reason(said, facts) == said      # a kept refusal is read again when Posts is opened


def test_the_notice_fits_and_keeps_the_reason_whole():
    long = {"claim": "A long sentence about the town " * 20, "where": "caption", "why": found()[0]["why"]}
    said = edit_refusal.card_notice(edit_refusal.reply("caption", edit_refusal.claims([long] * 30)))
    assert len(said) <= 500 and "or leave it out." in said and said.endswith("The others stand under Posts.")
    cancelled = "❌ Not changed: the edit was cancelled."
    assert edit_refusal.card_notice(cancelled) == cancelled


def test_a_short_id_is_one_where_the_sheet_writes_them_so_or_is_not_known():
    why = "overstated: drops the hedge of F31 (F31)."
    said = "the facts are less sure of this than the sentence: drops the hedge of a fact."
    assert edit_refusal.plain_reason(why) == said
    assert edit_refusal.plain_reason(why, [{"id": "F1", "statement": "It is old."}]) == said
    lower = [{"id": "f1", "statement": "It is old."}]
    assert "the F31 engine." in edit_refusal.plain_reason("untraced: the F31 engine", lower)


def test_a_quoted_fact_in_the_middle_of_a_reason_stays_in_the_reason():
    found = edit_refusal.claims([{"claim": "It was (old): a town.", "where": "caption",
                                  "why": "contradicts: fact_2: the opposite"}],
                                [{"id": "fact_2", "statement": "It was built without tools."}])
    _, said, why = edit_refusal.card_notice(edit_refusal.reply("caption", found)).split("\n")
    assert said == "“It was (old): a town.”" and why.endswith("the fact “It was built without tools”: the opposite.")


def test_a_reason_that_ends_on_a_quoted_fact_keeps_its_why():
    found = edit_refusal.claims([{"claim": "It had “tools”.", "where": "caption", "why": "contradicts: fact_2"}],
                                [{"id": "fact_2", "statement": "It was built without tools."}])
    _, said, why = edit_refusal.card_notice(edit_refusal.reply("caption", found)).split("\n")
    assert said == "“It had “tools”.”" and why.startswith("Why: a fact on the sheet says otherwise")


def test_the_card_of_a_refused_edit_says_the_sentence_and_why(db, tmp_path, monkeypatch):
    """Through the real panel: what the owner reads after the answer, on the page with the buttons."""
    from tests.test_rc90_edit_text import answered, panel
    from tests.test_ui01e_review_panel import caption, typed
    bot, wire, mid = panel(db, tmp_path, monkeypatch)
    reply = edit_refusal.reply("caption", edit_refusal.claims(found(), sheet()["facts"]))
    typed(bot, DISPUTED, handler=lambda command, args: reply, wait=False)
    answered(bot)
    shown = caption(wire, mid)
    assert "failed the fact check (1 claim refused)." in shown
    assert "Tarn Hallow was a &lt;royal&gt; retreat &amp; more." in shown or DISPUTED in shown
    assert "Why: this is disputed; another fact says" in shown and "or leave it out." in shown
    assert "f5" not in shown and "reading as settled" not in shown and "whole in the card above" not in shown


def test_an_edit_refused_by_the_checker_names_the_fact_in_its_words(db, tmp_path, monkeypatch):
    """main.edit_copy gives the reason the run's own facts."""
    import main
    from tests import test_rc87_edit_text_scope as rc87
    review = rc87.review.__wrapped__(db, tmp_path, monkeypatch)

    def check(payload, facts, *, only=None):
        return False, 0.0, [], trace_check.Findings("refused", [
            {"claim": "The slabs line the plaza.", "where": "caption", "why": "contradicts: F1 says otherwise."}])
    monkeypatch.setattr(trace_check, "check", check)
    reply = main.PipelineCoordinator.edit_copy(review, "review", {"caption": "The slabs line the plaza.\n\n#History"})
    assert "the fact “Workers levelled the mountaintop to build the city” says otherwise." in reply
    assert "F1" not in reply
    kept = json.loads((review.run_dir / edit_refusal.EDIT_REFUSED_FILE).read_text(encoding="utf-8"))
    assert "F1" not in kept["claims"][0]["why"]
