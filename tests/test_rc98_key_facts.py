"""rc98: the facts a topic is told for reach its fact sheet (development, 26 December 2026: a riddle about a wrong map
ended on who posted a letter, while a king's decree that the map was wrong stood on a page the topic itself names, and
that page was refused because no sentence of it repeats the topic's title)."""
import inspect

import pytest

from src import fact_sheet, free_evidence as fe, free_llm, topic_subject
from src.models import DraftFact, FactSheetDraft

TOPIC = {"id": "t", "title": "The Norland Island: How Maps Made It", "hook": "Why was Norland drawn as an island?",
         "location": {"name": "Upper Norland", "city": "", "region": "Upper Norland", "country": "Norland"},
         "key_facts": ["In 1747 the king of Osmark decreed that Norland is not an island.",
                       "Most mapmakers worked far away, in Brenn and Tallow, while Osmark kept its own maps secret.",
                       "The monk Fennick drew the island in 1620."],
         "sources": [{"title": "Quill Magazine: old maps", "url": "https://magazine.quill.edu/norland"}]}
DECREE = "In 1747 King Aldo of Osmark signed a decree that Norland was no island."
SECRET = "Osmark kept what its captains saw secret, and the workshops of Brenn guessed."
GUIDE = "The Harbour Museum has 14 rooms and a cafe for 60 guests."
FILLER = [f"Norland has {n} farms along the coast road." for n in range(200, 330)]


@pytest.fixture(autouse=True)
def _a_place_name_is_a_common_word(monkeypatch):
    """As a well-known land's name is: the topic's place says it too, so no word of the title names the subject."""
    from src import photo_queries
    common = photo_queries.common_words()
    monkeypatch.setattr(photo_queries, "common_words", lambda: {*common, "norland"})


def _page(monkeypatch, text):
    monkeypatch.setattr(fe, "page_text", lambda url: text)
    return [q["quote"] for q in fe.declared_quotes(TOPIC, topic_subject.subject_terms(TOPIC))[0]]


def test_a_declared_page_is_used_for_what_the_topic_is_told_for(monkeypatch):
    names = topic_subject.naming_test(TOPIC)
    assert not any(map(names, (DECREE, SECRET, TOPIC["key_facts"][0])))   # why the page was refused
    assert _page(monkeypatch, f"{GUIDE} {DECREE} {SECRET}") == [DECREE, SECRET]           # and still no museum


def test_a_declared_page_about_something_else_is_still_refused(monkeypatch, caplog):
    caplog.set_level("INFO", "src.free_evidence")
    page = f"{GUIDE} The ferry of Osmark leaves at 1400 from the pier. Parking costs 9 crowns there."
    assert _page(monkeypatch, page) == []
    assert "names the subject or bears on a key fact" in caplog.text


def test_a_declared_study_is_judged_the_same_way(monkeypatch):
    found = [{"url": "https://doi.org/10.1/x", "quote": q, "tier": 1} for q in (GUIDE, DECREE)]
    monkeypatch.setattr(fe, "_openalex_quotes", lambda *a: (found, [{"title": "s", "url": "https://doi.org/10.1/x"}]))
    topic = {**TOPIC, "sources": [{"url": "https://doi.org/10.1/x"}]}
    assert [q["quote"] for q in fe.declared_quotes(topic, ["norland"])[0]] == [DECREE]


def test_two_ordinary_words_are_chance_and_a_year_with_the_subject_is_not():
    decree, maps, _ = fe.key_facts(TOPIC)
    assert decree.names == {"1747", "osmark"} and "norlan" not in decree.words
    assert fe.bears_on("Norland in 1747 was a quiet place.", decree) == {"1747"}
    assert not fe.bears_on("The mapmakers worked in the attic.", maps)
    assert not fe.bears_on("Osmark is a kingdom.", decree) and not fe.bears_on("", decree)
    [blamed] = fe.key_facts({"title": "X", "key_facts": ["The historian al-Maqrizi blamed one man."]})
    assert blamed.names == {"maqriz"}


@pytest.mark.parametrize("limit", [8, 12, 45])
def test_every_key_fact_has_its_place_on_a_long_page(limit):
    crowd = [f"The king of Osmark decreed the tax of 17{n} on salt." for n in range(10, 40)]   # one fact's words
    page = [*FILLER, *crowd, DECREE, SECRET]
    chosen = fe.choose(page, lambda s: "Norland" in s or any(c.isdigit() for c in s),
                       fe._asked(TOPIC, ["norland"]), limit, fe.key_facts(TOPIC))
    assert DECREE in chosen and SECRET in chosen and len(chosen) == limit
    assert [page.index(s) for s in chosen] == sorted(page.index(s) for s in chosen)


def test_a_topic_without_key_facts_is_read_as_before():
    assert fe.key_facts({"title": "X"}) == []
    assert fe.choose(FILLER, lambda _s: True, set(), 12, []) == FILLER[:12]
    quotes = [{"quote": s, "url": "u"} for s in FILLER]
    assert fe.within(quotes, 80, []) == quotes[:80] and fe.within(quotes, 500, fe.key_facts(TOPIC)) is quotes


def test_the_cut_keeps_what_bears_on_a_key_fact_from_every_page():
    quotes = [{"quote": s, "url": "https://a.example"} for s in [*FILLER, *[DECREE] * 5]]
    quotes.append({"quote": DECREE, "url": "https://b.example"})
    kept = fe.within(quotes, 80, fe.key_facts(TOPIC))
    assert len(kept) == 80 and kept[-1]["url"] == "https://b.example"
    assert sum(q["quote"] == DECREE for q in kept) == fe.KEY_FACT_QUOTES and kept[0] is quotes[0]


# ------------------------------------------------------------------------------------------------ the sheet

def _fact(fid, statement, quotes, key=0, **more):
    return DraftFact(**{"id": fid, "statement": statement, "kind": "event", "quote_ids": quotes, "disputed": False,
                        "hedge": "", "key_fact": key, **more})


def _build(monkeypatch, facts, quotes):
    from src import card_fields, host_state
    seen = {}

    def call(system, prompt, schema, **kwargs):
        seen.update(system=system, prompt=prompt)
        return FactSheetDraft(facts=facts)
    monkeypatch.setattr(free_llm, "enabled", lambda: True)
    monkeypatch.setattr(free_llm, "call", call)
    sources = [{"title": "Norland", "url": quotes[0]["url"]}]
    monkeypatch.setattr(fe, "quotes_for", lambda topic, terms, **k: (quotes, sources))
    monkeypatch.setattr(fact_sheet, "_unesco_evidence", lambda topic: ([], None))
    monkeypatch.setattr(card_fields, "check_cards", lambda sheet: None)
    monkeypatch.setattr(host_state, "write_json", lambda *a, **k: None)
    return fact_sheet.build(TOPIC, least=1), seen


def test_the_sheets_writer_is_told_where_to_look_and_the_list_proves_nothing(monkeypatch):
    quotes = [{"url": "https://magazine.quill.edu/norland", "quote": s, "fetch": "declared"}
              for s in [*FILLER[:90], DECREE]]
    sheet, seen = _build(monkeypatch, [
        _fact("F1", "Maps show 200 farms on the coast road of Norland.", [1]),
        _fact("F2", "In 1747 the king of Osmark decreed that Norland was no island.", [80], key=1),
        _fact("F3", "Osmark kept its maps of Norland secret.", [], key=2),   # no quote: the list is no evidence
        _fact("F4", "In 1748 the king of Osmark decreed it again in Norland.", [80], key=1)], quotes)
    assert "1. In 1747 the king of Osmark decreed that Norland is not an island. [look at Q80]" in seen["prompt"]
    assert "3. The monk Fennick drew the island in 1620. [none picked out: read them all for it]" in seen["prompt"]
    assert f"Q80: [magazine.quill.edu, tier 1] {DECREE}" in seen["prompt"] and "Q81:" not in seen["prompt"]
    assert "never evidence" in seen["system"]
    assert [(f["id"], f.get("key_fact")) for f in sheet["facts"]] == [("F1", None), ("F2", 1)]
    assert {d["id"]: d["reason"] for d in sheet["dropped"]} == {
        "F3": "no valid evidence quote", "F4": "numbers not in its evidence: [1748.0]"}


MINT = "In 1747 the king of Osmark opened a mint beside Norland."


@pytest.mark.parametrize("statement, quote, key, marked", [
    ("In 1747 the king of Osmark signed a decree: Norland is no island.", DECREE, 1, 1),
    # the bank's sentence beside a quote about farms, then beside one with its year, king and land, and no decree
    ("The king of Osmark decreed that Norland is not an island.", FILLER[0], 1, None),
    (TOPIC["key_facts"][0], MINT, 1, None),
    ("A mint was opened there.", MINT, 1, None),          # another fact, whose quote says the key fact's names
    ("Norland was ruled no island.", DECREE, 9, None),
    ("In 1747 the king of Osmark signed a decree.", DECREE, -1, None)])
def test_a_fact_is_marked_only_when_its_quotes_say_the_key_fact(statement, quote, key, marked):
    quotes = [{"url": "https://a.edu/x", "quote": quote}]
    [fact], dropped = fact_sheet._apply_rules([_fact("F1", statement, [1], key=key)], quotes,
                                              key_facts=fe.key_facts(TOPIC))
    assert fact.get("key_fact") == marked and not dropped   # for the mark alone: no fact is dropped for it


ORDER = {"title": "The Norland Crown", "key_facts": ["In 1747 the king of Osmark decreed a tax.",
                                                     "Norland is not a land of Osmark."]}


@pytest.mark.parametrize("statement, quote, key, marked", [
    ("The king of Osmark decreed a tax.", "The king of Osmark decreed a tax in spring.", 1, True),
    ("The king of Osmark decreed a tax.", "The king of Osmark never decreed a tax.", 1, False),
    ("The king of Osmark decreed a tax.", "The king of Osmark didn\u2019t say he decreed a tax.", 1, False),
    ("The king of Osmark never decreed a tax.", "The king of Osmark decreed a tax in spring.", 1, False),
    ("The king of Osmark never decreed a tax.", "Nobody saw the king of Osmark when a tax was decreed.", 1, True),
    ("Norland is not a land of Osmark.", "Norland is a land of Osmark.", 2, False),
    ("Norland is a land of Osmark.", "Norland is not a land of Osmark.", 2, False),
    ("Norland is not a land of Osmark.", "Norland is no land of Osmark.", 2, True),
    ("It is not so that the king of Osmark never decreed a tax.", "The king of Osmark decreed a tax.", 1, False),
    ("It is not so that the king of Osmark never decreed a tax.", "The king of Osmark never decreed a tax.", 1, False),
    ("The king of Osmark decreed a tax.", "It is not so that the king of Osmark never decreed a tax.", 1, False),
    ("The king of Osmark decreed a tax.", "The king of Osmark decreed not only a tax but a toll.", 1, True)])
def test_a_denial_is_no_proof_of_what_it_denies(statement, quote, key, marked):
    assert fe.states(statement, [quote], fe.key_facts(ORDER)[key - 1]) is marked


def test_one_quote_that_says_the_same_is_enough_and_one_about_something_else_is_not():
    fact, _ = fe.key_facts(ORDER)
    says, denies = "The king of Osmark decreed a tax.", "The king of Osmark never decreed a tax."
    assert fe.states(says, [denies, says], fact) and fe.states(denies, [says, denies], fact)
    assert not fe.states(denies, [says, "The road was not paved."], fact)


def test_the_end_of_a_big_number_and_a_century_are_no_words_of_a_key_fact():
    [fact] = fe.key_facts({"title": "X", "key_facts": ["It sheltered 20,000 people of Osmark in the 8th century."]})
    assert fact.words == {"shelte", "osmark"} and fact.names == {"osmark"}
    assert not fe.bears_on("Osmark had 7,000 mills in that century.", fact)


def test_the_script_writer_is_told_the_storys_best_facts():
    def fact(fid, key=0, disputed=False, hedge=""):
        return {"id": fid, "statement": "s", "disputed": disputed, "hedge": hedge, "key_fact": key}
    note = fact_sheet.best_facts_note({"facts": [fact("F1"), fact("F2", 3), fact("F3", 1), fact("F4", 2, True, "h"),
                                                 fact("F5", 4, hedge="about")]})
    assert "told for: F3, F2." in note and "payoff" in note and "F1" not in note and "F4" not in note
    assert fact_sheet.best_facts_note({"facts": [fact("F1")]}) == fact_sheet.best_facts_note({}) == ""
    from src.script_engine import ScriptEngine
    assert "fact_sheet.best_facts_note(sheet)" in inspect.getsource(ScriptEngine._generate_with_claude)
