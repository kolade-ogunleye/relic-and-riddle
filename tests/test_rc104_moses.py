"""Incident 127. Keep alternative readings distinct from claims that the translation was a mistake."""
import pytest

from src import fact_scope, fb_text_supply, trace_check

TOPIC = "moses_michelangelo_horns"
AMBIGUOUS = "In European art, horns became his traditional mark, though an inaccurate one."
HOOK = "One Latin word put horns on Moses' head."
LATIN = "In his Latin Bible, Jerome described the prophet's face as cornuta, literally horned."


def sheet():
    return {"topic_id": TOPIC, "facts": [{"id": "F1", "statement": LATIN}]}


@pytest.mark.parametrize("payload", [
    {"narration_script": LATIN + " " + AMBIGUOUS},
    {"narration_script": "So the horns stand for divine radiance: "
                         "the Hebrew word, qeren, also indicates rays of light."},
    {"caption": HOOK},
    {"description": "Why Michelangelo Gave Moses Horns: " + HOOK},
    {"carousel_caption": "Those horns resulted from a translation error."},
    {"carousel_slides": [{"heading": "The horns", "body": "Jerome mistranslated the Hebrew word."}]},
    {"title": "A single Latin word gave Moses horns"},
    {"carousel_slides": [{"heading": "A statue", "body": "His horns represent divine light."}]},
    {"carousel_slides": [{"heading": "The story", "body": "The horns came from a translation mistake."}]},
    {"card_copy": [HOOK]},
    {"first_comment": "The horns came from a simple mistranslation."},
])
def test_unsupported_certainty_is_held(payload):
    with pytest.raises(trace_check.FactCheckRefused, match="meaning of Moses"):
        trace_check.confirm_readings(payload, sheet())


@pytest.mark.parametrize("text", [
    LATIN, "Horns were a traditional attribute of Moses in European art.",
    "Many translations describe the face of Moses as shining.",
    "Did a single Latin word give Moses horns?",
    "Were the horns the result of a mistranslation?",
    "It is debated whether Jerome mistranslated the Hebrew.",
    "Some see the horns as rays of divine radiance.",
    "The horns may stand for divine radiance.",
    "Jerome did not simply mistranslate the Hebrew.",
    "The horns are not the result of a simple mistranslation.",
    "The Hebrew noun qeren can also describe rays.",
])
def test_retains_source_supported_readings_and_questions(text):
    trace_check.confirm_readings({"caption": text}, sheet())


def test_no_unrelated_topic_hold():
    text = "The horns stand for divine radiance."
    assert not fact_scope.held(text, fact_scope.applicable("ancient symbols " + text))


def test_cache_and_daily_copy_exclude_disputed_claim(monkeypatch):
    from src import fact_sheet, feed_facts
    record = sheet()
    record["facts"].append({"id": "F2", "statement": AMBIGUOUS})
    monkeypatch.setattr(fact_sheet, "used_sheet", lambda tid: record)
    monkeypatch.setattr(feed_facts, "over", lambda tid, value: value)
    assert fb_text_supply.sheet_of(TOPIC)["facts"] == sheet()["facts"]
    assert fact_scope.filtered(record, {})["facts"] == sheet()["facts"]
    assert len(record["facts"]) == 2


@pytest.mark.parametrize("qualified", [
    "One interpretation: The horns stand for divine radiance.",
    "The horns represent divine light, according to one interpretation.",
    "Jerome mistranslated the Hebrew, some historians argue.",
    "An early reading: the horns were a translation mistake.",
    "One theory: A single Latin word gave Moses horns.",
    "According to one account, horns became his traditional mark, though an inaccurate one.",
    "The horns stand for divine radiance, in one reading.",
    "Jerome mistranslated the Hebrew, or did he?",
    "Some scholars think the horns represent divine light.",
])
def test_qualification_is_preserved(qualified):
    assert not fact_scope.held(qualified, fact_scope.applicable(TOPIC))
    trace_check.confirm_readings({"caption": qualified}, sheet())


@pytest.mark.parametrize("held", [
    "The horns stand for divine radiance.",
    "His horns represent divine light.",
    "Jerome mistranslated the Hebrew.",
    "Those horns resulted from a translation error.",
    HOOK,
    AMBIGUOUS,
])
def test_second_sentence_of_a_saved_fact_is_checked(monkeypatch, held):
    from src import fact_sheet, feed_facts
    record = sheet()
    before = "Some scholars propose a different interpretation."
    record["facts"].append({"id": "F2", "statement": before + " " + held})
    record["facts"].append({"id": "F3", "statement": LATIN + "\n" + held})
    monkeypatch.setattr(fact_sheet, "used_sheet", lambda tid: record)
    monkeypatch.setattr(feed_facts, "over", lambda tid, value: value)
    assert fb_text_supply.sheet_of(TOPIC)["facts"] == sheet()["facts"]
    assert fact_scope.filtered(record, {})["facts"] == sheet()["facts"]
    assert len(record["facts"]) == 3


@pytest.mark.parametrize("bad", [
    "One Latin word put horns on Moses’ head; the carving may have taken years.",
    "One Latin word put horns on Moses’ head; how long did the carving take?",
    "The carving may date to 1545; the horns stand for divine radiance.",
    "The horns stand for divine radiance, and the work may date to 1545.",
    "So the horns stand for divine radiance: the Hebrew word, qeren, may also indicate rays of light.",
    "One Latin word put horns on Moses' head; according to one theory, the tomb was delayed.",
])
def test_a_hedge_about_a_different_claim_does_not_clear_the_assertion(bad):
    assert fact_scope.held(bad, fact_scope.applicable(TOPIC))
    with pytest.raises(trace_check.FactCheckRefused, match="meaning of Moses"):
        trace_check.confirm_readings({"narration_script": bad}, sheet())


@pytest.mark.parametrize("text", [
    "The horns stand for divine radiance, though that claim is disputed.",
    "A reading: the horns represent divine radiance.",
    "The statue: the horns represent divine radiance, in one interpretation.",
])
def test_retain_explicit_attribution_even_with_a_heading(text):
    assert not fact_scope.held(text, fact_scope.applicable(TOPIC))
    trace_check.confirm_readings({"caption": text}, sheet())
