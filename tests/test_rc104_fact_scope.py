"""N21. A repeated regional production estimate survived both checks. All providers are offline here."""
import copy
import json
from itertools import permutations

import pytest

from src import fact_scope, fact_sheet, trace_check
from src.models import DraftFact

SITE = "Las Médulas"
BAD = "Las Médulas yielded an estimated five million Roman pounds of gold over 250 years."
REGIONAL = "Pliny reported 20,000 Roman pounds of gold annually for Asturia, Gallaecia and Lusitania combined."
LOCAL = "One estimate puts the output of Las Médulas at 5 to 7 tonnes of gold."
SOURCE = "https://example.org/history"


def sheet_for(text, topic="other", quote=None):
    return {"topic_id": topic, "facts": [
        {"id": "F1", "statement": text, "kind": "number", "hedge": "", "disputed": False,
         "evidence": [{"url": SOURCE, "tier": 1, "quote": quote or text}]}]}


@pytest.fixture
def agreeable(monkeypatch):
    """Both models would accept the claim, citing a real fact and quote ID."""
    calls = []

    def yes(system, prompt, schema, **kwargs):
        calls.append(prompt)
        claim = dict(claim="The mine produced gold.", where="narration", note="quoted")
        if schema is trace_check.TraceReport:
            return schema(claims=[dict(**claim, verdict="traced", fact_ids=["F1"])])
        assert schema is trace_check.EvidenceReport
        return schema(claims=[dict(**claim, verdict="hedged_ok", quote_ids=[1])])

    monkeypatch.setattr(trace_check.claude_first, "on", lambda: False)
    monkeypatch.setattr(trace_check, "gemini_checker_available", lambda: False)
    monkeypatch.setattr(trace_check.free_llm, "call", yes)
    return calls


def rules(text, quote):
    draft = DraftFact(id="F1", statement=text, kind="number", quote_ids=[1], disputed=True, hedge="One estimate")
    return fact_sheet._apply_rules([draft], [{"url": SOURCE, "quote": quote, "tier": 1}], auto_hedge=True)


def test_a_repeating_source_and_a_hedge_cannot_reinstate_the_claim():
    kept, dropped = rules(BAD, BAD)
    assert not kept and "33.78" in dict(dropped)["F1"]


MUMMIES = "empty_animal_mummies"
REPLACEMENT = "Animal mummies replaced bronze statues as offerings because they were a cheaper alternative."
COEXISTENCE = "Some bronze statues held animal mummies."


def test_a_more_popular_offering_does_not_prove_the_older_one_disappeared():
    quote = "Animal mummies became the most popular offering."
    kept, dropped = rules(REPLACEMENT, quote)
    assert not kept and "coexisted" in dict(dropped)["F1"]
    cached = sheet_for(REPLACEMENT, MUMMIES, quote)
    cached["facts"].append(dict(cached["facts"][0], id="F2", statement=COEXISTENCE))
    safe = fact_scope.filtered(cached, {})
    assert [f["id"] for f in safe["facts"]] == ["F2"]
    assert len(cached["facts"]) == 2


@pytest.mark.parametrize("payload", [
    {"narration_script": "Cheaper than bronze statues, animal mummies replaced them as offerings."},
    {"caption": "In ancient Egypt, " + REPLACEMENT.lower()},
    {"carousel_slides": [{"heading": "Cheaper than bronze", "body":
                          "Animal mummies replaced bronze statues as offerings because they were cheaper."}]},
    {"title": "Animal mummies replaced bronze statuettes"},
    {"first_comment": "Votive bronzes were replaced by animal mummies."},
    {"carousel_caption": "Animal mummies took the place of bronze figures."},
    {"description": "Bronze statues gave way to\nanimal mummies."},
])
def test_unsupported_bronze_claim_stops_on_each_surface(payload):
    with pytest.raises(trace_check.FactCheckRefused, match="coexisted"):
        trace_check.confirm_readings(payload, sheet_for(COEXISTENCE, MUMMIES))


@pytest.mark.parametrize("line", [
    COEXISTENCE,
    "Animal mummies became more popular than bronze statues.",
    "Animal mummies did not replace bronze statues.",
    "Bronze statuettes were never replaced by animal mummies.",
    "A curator replaced bronze statues in the display of animal mummies.",
    "Worn linen wrappings on animal mummies were replaced by conservators.",
])
def test_bronzes_and_animal_mummies_can_still_be_discussed_together(line):
    assert not fact_scope.held(line, fact_scope.applicable(MUMMIES))
    trace_check.confirm_readings({"caption": line}, sheet_for(COEXISTENCE, MUMMIES))


@pytest.mark.parametrize("quote", [
    "Every year, Dr. Gray recorded that four provinces together yielded 32,000 tonnes of copper.",
    "Every year, four provinces together yielded, according to Prof. Lee, 32,000 tonnes of copper.",
])
def test_a_title_cannot_separate_an_annual_figure_from_its_provinces(quote):
    assert fact_scope.narrowed("One quarry yielded 32,000 tonnes of copper each year.", [quote])
    assert not fact_scope.narrowed("Four provinces together yielded 32,000 tonnes of copper per year.", [quote])


@pytest.mark.parametrize("boundary", [". ", ".” ", "\n", ".", ".”"])
def test_separate_claims_do_not_share_a_reporting_period(boundary):
    quote = f"The four provinces met together each year{boundary}One quarry supplied 32,000 tonnes."
    assert not fact_scope.narrowed("One quarry supplied 32,000 tonnes.", [quote])
    group = "The four provinces together supplied 32,000 tonnes each year."
    assert fact_scope.narrowed(quote, [group])
    with pytest.raises(trace_check.FactCheckRefused, match="annual estimate"):
        trace_check.confirm_readings({"caption": quote}, sheet_for(group))


@pytest.mark.parametrize("boundary", ["supplied ", "32,000 ", "tonnes "])
def test_wrapped_quantity_and_annual_phrase_still_belong_to_one_fact(boundary):
    group = "The four provinces together supplied 32,000 tonnes each year."
    quarry = "One quarry supplied 32,000 tonnes each year."
    wrapped = group.replace(boundary, boundary.rstrip() + "\n")
    single = quarry.replace(boundary, boundary.rstrip() + "\n")
    assert rules(wrapped, group)[0] and not rules(single, group)[0]
    assert not fact_scope.narrowed(group, [wrapped]) and fact_scope.narrowed(quarry, [wrapped])
    trace_check.confirm_readings({"caption": wrapped}, sheet_for(group))
    with pytest.raises(trace_check.FactCheckRefused, match="annual estimate"):
        trace_check.confirm_readings({"caption": single}, sheet_for(group))


@pytest.mark.parametrize("figure", ["32,000\nMETRIC TONS", "32,000\nMetric tons", "thirty-two\nTHOUSAND tonnes",
                                    "32,000 metric\nTONS", "32,000\nTONNES", "THIRTY-TWO THOUSAND\nTONNES"])
def test_wrapped_units_and_multipliers_in_drafts_caches_and_public_copy(figure):
    group = "The four provinces together supplied 32,000 tonnes each year."
    claim = f"One quarry supplied {figure} each year."
    assert not rules(claim, group)[0]
    assert fact_scope.filtered(sheet_for(claim, quote=group), {})["facts"] == []
    with pytest.raises(trace_check.FactCheckRefused, match="annual estimate"):
        trace_check.confirm_readings({"caption": claim}, sheet_for(group))
    assert not fact_scope.narrowed(group.replace("32,000 tonnes", figure), [group])


@pytest.mark.parametrize("annual", ["per\nYEAR", "each\nYEAR", "a\nYear"])
def test_a_wrapped_year_keeps_the_reporting_period(annual):
    group = "The four provinces together supplied 32,000 tonnes each year."
    wrapped = group.replace("each year", annual)
    assert rules(wrapped, group)[0]
    assert fact_scope.narrowed("One quarry supplied 32,000 tonnes.", [wrapped])
    trace_check.confirm_readings({"caption": wrapped}, sheet_for(group))


def test_capitalized_card_lines_keep_the_group_with_its_quantity():
    group = "Four provinces together supplied 32,000 tonnes each year."
    wrapped = "Four provinces together\nSUPPLIED 32,000 TONNES EACH YEAR."
    assert not fact_scope.narrowed(wrapped, [group])
    assert fact_scope.narrowed("One quarry supplied 32,000 tonnes.", [wrapped])


@pytest.mark.parametrize("subject", ["2 quarries", "two quarries", "One quarry"])
def test_a_numbered_subject_on_its_own_line_keeps_its_own_period(subject):
    line = f"{subject} supplied 32,000 tonnes."
    text = f"The four provinces met together each year\n{line}"
    group = "The four provinces together supplied 32,000 tonnes each year."
    assert fact_scope.narrowed(text, [group])
    assert not fact_scope.narrowed(line, [text])


def test_each_refused_quantity_names_the_offending_sentence_without_the_captions_preamble():
    group = "The four provinces together supplied 32,000 tonnes each year."
    first, second = "One quarry supplied 32,000 tonnes.", "Two quarries supplied 32,000 tonnes."
    payload = {"caption": "A different detail. " * 15 + first + " " + second}
    failure = trace_check._scope_failure(payload, sheet_for(group), trace_check.surfaces(payload))
    assert failure and [item["claim"] for item in failure.items] == [first, second]


def test_a_site_exclusion_keeps_its_specific_reason_without_double_counting_the_same_quantity():
    group = "Three regions together yielded 20,000 pounds of gold each year."
    text = "Las Médulas yielded 20,000 pounds of gold each year."
    payload = {"caption": text}
    failure = trace_check._scope_failure(payload, sheet_for(group), trace_check.surfaces(payload))
    assert failure and len(failure.items) == 1
    assert failure.items[0]["claim"] == text and "33.78" in failure.items[0]["why"]


@pytest.mark.parametrize("field", [
    "narration_script", "title", "youtube_title", "description", "first_comment", "carousel_caption", "caption",
])
def test_a_public_line_cannot_borrow_the_previous_lines_geography_or_period(field):
    group = "The four provinces together supplied 32,000 tonnes each year."
    copy = "The four provinces met together each year\nOne quarry supplied 32,000 tonnes."
    with pytest.raises(trace_check.FactCheckRefused, match="annual estimate"):
        trace_check.confirm_readings({field: copy}, sheet_for(group))
    with pytest.raises(trace_check.FactCheckRefused, match="annual estimate"):
        trace_check.confirm_readings({field: "A quarry supplied 32,000\ntonnes."}, sheet_for(group))


@pytest.mark.parametrize("claim", [
    "One quarry yielded about 32,000 tonnes annually.",
    "The three regions together yielded about 32,000 tonnes.",
])
def test_figure_keeps_both_its_population_and_period_even_on_other_topics(claim):
    source = "The three regions together yielded 32,000 tonnes a year."
    assert not rules(claim, source)[0]
    assert rules(source, source)[0]
    assert rules(claim, claim)[0]


def test_narrowing_the_number_in_a_later_caption_is_also_refused(agreeable):
    source = "The four provinces together yielded 32,000 tonnes a year."
    sheet = sheet_for(source)
    payload = {"caption": "The quarry alone yielded thirty-two thousand tonnes a year."}
    assert not trace_check.check(payload, sheet)[0]
    assert trace_check.evidence_check(payload, sheet)[0] == "fail"
    assert not agreeable
    unrelated = "A bridge weighed 32,000 pounds."
    assert rules(unrelated, source + " " + unrelated)[0]


@pytest.mark.parametrize("verify", ["trace", "evidence", "retained"])
def test_early_year_needs_an_era_even_when_the_source_also_omits_it(agreeable, verify):
    # Test episode 105. The timeline's AD label cannot supply what neither narration nor quote said.
    line = "The last reliable report of singing dates to 196."
    sheet = sheet_for("The statue cracked in 27 BC. The last recorded mention dates to the year 196.",
                      quote="The statue cracked in 27 BC. The last report dates from 196.")
    payload = {"narration_script": "The statue cracked in 27 BC. " + line,
               "timeline": [{"year": 196, "label": "Last reliable report of singing"}]}
    if verify == "retained":
        with pytest.raises(trace_check.FactCheckRefused, match="era"):
            trace_check.confirm_readings(payload, sheet)
    else:
        fn = trace_check.check if verify == "trace" else trace_check.evidence_check
        status, _, _, note = fn(payload, sheet)
        assert status == (False if verify == "trace" else "fail")
        assert isinstance(note, trace_check.EditorialHold)
        assert note.items[0]["claim"] == line and "era" in note.items[0]["why"]
    assert not agreeable


@pytest.mark.parametrize("line", [
    "The inscription dates from the year 73.", "They dated the statue to AD 196. The base dates to 97.",
    "The temple was dated to about 832, according to the survey.", "It dates back to 42.",
    "A set of inscriptions dates to 196.", "This list of kings dates to 73.",
    "A collection of possible epitaphs dates to 108.",
    "The cut stone dates to 196.", "A narrow passage dates to 73.",
    "The quarry was reduced in size but the temple dates to 196.",
])
def test_an_early_date_needs_its_own_era(line):
    with pytest.raises(trace_check.FactCheckRefused, match="era"):
        trace_check.confirm_readings({"narration_script": line}, sheet_for(line))


@pytest.mark.parametrize("line", [
    "The report dates to AD 196.", "The report dates to 196 CE.", "The text dates to 27 B.C.",
    "It dates to 196–198 BC.", "It dates from 196 to 198 CE.", "It dates to 196 years ago.",
    "The tablets date back to 2,400 BC.", "It dates to 1960.", "It dates to 2.4 million years ago.",
    "They reduced the number of possible dates to 3.", "There were 196 figures in the yearbook.",
    "They narrowed the possible dates to 3.", "They reduced the possible dates to 3.",
    "They cut the list of dates to 4.", "They narrowed the dates to 2.",
    "They reduced the number of proposed construction dates to 3.",
    "They narrowed the list of possible eruption dates to 2.",
    "Scientists narrowed possible construction dates to 3.",
    "They cut the number of possible start dates to 2.",
])
def test_era_check_preserves_qualified_years_counts_and_ranges(line):
    trace_check.confirm_readings({"narration_script": line}, sheet_for(line))


@pytest.mark.parametrize("adjective", [
    "possible", "proposed", "likely", "potential", "candidate", "available", "plausible", "remaining",
])
@pytest.mark.parametrize("action", ["narrowed", "reduced", "cut", "limited", "whittled down"])
def test_counting_dates_without_an_article_is_not_a_year(adjective, action):
    line = f"They {action} {adjective} dates to 3."
    trace_check.confirm_readings({"narration_script": line}, sheet_for(line))


def test_fixing_an_unrelated_published_caption_does_not_recheck_a_spoken_year(agreeable):
    sheet = sheet_for("This inscription dates to 196.")
    payload = {"caption": "A carved inscription.", "narration_script": "This inscription dates to 196."}
    edit = [("caption", payload["caption"])]
    assert trace_check.check(payload, sheet, only=edit, alone=True)[0]
    assert trace_check.evidence_check(payload, sheet, only=edit, alone=True)[0] == "pass"
    assert agreeable


@pytest.mark.parametrize("surface,fields", [
    ("narration", {"narration_script": BAD}),
    ("caption", {"caption": "An estimated 5,000,000 lb of gold."}),
    ("comment", {"first_comment": "Could 60,000 workers have done it?"}),
    ("title", {"title": "Sixty thousand miners"}),
    ("YouTube title", {"youtube_title": "5 million Roman pounds of gold"}),
    ("description", {"description": "They worked here for two hundred and fifty years."}),
    ("on-screen cover", {"thumbnail": {"line1": "60,000", "line2": "WORKERS"}}),
    ("slide", {"carousel_slides": [{"heading": "5 MILLION", "body": "Roman pounds of gold"}]}),
    ("carousel caption", {"carousel_caption": "20,000 pounds of gold a year at this mine."}),
    ("graphic", {"stat_cards": [{"value": "60K", "label": "MINERS"}]}),
    ("graphic", {"card_copy": ["250 years of mining"]}),
])
def test_stop_before_either_model_even_on_a_renamed_topic(agreeable, surface, fields):
    payload = {"narration_script": "At Las Medulas, miners used water.", **fields}
    sheet = sheet_for(BAD)
    for check, refusal in ((trace_check.check, False), (trace_check.evidence_check, "fail")):
        status, score, _, notes = check(payload, sheet)
        assert status == refusal and score == 0 and isinstance(notes, trace_check.Findings)
        assert any(item["where"] == surface for item in notes.items)
    assert not agreeable


def test_cached_sheet_and_its_cards_are_filtered_without_mutating_the_signed_input():
    sheet = sheet_for("The mine produced 5 million Roman pounds.", "ruina_montium")
    sheet["facts"].extend({**sheet_for(LOCAL)["facts"][0], "id": f"F{i}"} for i in range(2, 12))
    sheet["cards"] = {"counts": [{"fact_id": "F1"}, {"fact_id": "F2"}]}
    saved = copy.deepcopy(sheet)
    topic = {"id": "ruina_montium"}
    for kept in (fact_sheet.used_sheet(topic["id"], topic, sheet), fact_sheet.on_subject(sheet, topic)):
        assert kept and len(kept["facts"]) == 10
        assert kept["cards"]["counts"] == [{"fact_id": "F2"}]
        assert "33.78" in kept["dropped"][-1]["reason"]
    assert sheet == saved


def test_retained_copy_and_fresh_act_checked_but_a_correction_stays_scoped(agreeable):
    sheet = sheet_for(LOCAL, "las_medulas")
    payload = {"narration_script": BAD, "caption": LOCAL}
    with pytest.raises(trace_check.FactCheckRefused, match="33.78"):
        trace_check.confirm_readings(payload, sheet)
    assert not trace_check.trace_act(BAD, sheet, 1)[0]
    assert not trace_check.check(payload, sheet, only=[("caption", LOCAL)])[0]
    assert not agreeable
    assert trace_check.check(payload, sheet, only=[("caption", LOCAL)], alone=True)[0]
    assert trace_check.evidence_check(payload, sheet, only=[("caption", LOCAL)], alone=True)[0] == "pass"


@pytest.mark.parametrize("text,topic", [
    (LOCAL, "las_medulas"), (REGIONAL, "ruina_montium"),
    ("Miners brought the mountains down by undermining them with large quantities of water.", "ruina_montium"),
    ("The project moved 5 million cubic metres of rock.", "las_medulas"),
    ("60,000 visitors went to see the gold mine.", "las_medulas"),
    ("60,000 workers built it over 250 years.", "another_topic"),
])
def test_accurately_scoped_or_unrelated_figures_reach_both_checkers(agreeable, text, topic):
    payload = {"narration_script": text}
    sheet = sheet_for(text, topic)
    assert trace_check.check(payload, sheet)[0]
    assert trace_check.evidence_check(payload, sheet)[0] == "pass"
    assert len(agreeable) == 2


def test_region_order_is_immaterial_and_total_cannot_be_assigned_to_each(agreeable):
    sheet = sheet_for(REGIONAL, "las_medulas")
    for a, b, c in permutations(["Asturia", "Gallaecia", "Lusitania"]):
        claim = f"{a}, {b} and {c} together yielded 20,000 Roman pounds of gold each year."
        trace_check.confirm_readings({"caption": claim}, sheet)
    trace_check.confirm_readings(
        {"caption": "Pliny reported 20,000 Roman pounds a year for three regions, not for this mine."}, sheet)
    for bad in ("Each of the three regions yielded 20,000 Roman pounds per year.",
                "Las Médulas employed an estimated workforce of 60,000.",
                "The mine used a labour force of sixty thousand."):
        with pytest.raises(trace_check.FactCheckRefused):
            trace_check.confirm_readings({"caption": bad}, sheet)


def test_the_matching_figure_must_name_the_same_group_and_describe_the_same_quantity():
    source = "The four provinces together yielded 32,000 tonnes a year. A bridge weighed 32,000 tonnes."
    for bad in ("Two provinces together yielded 32,000 tonnes a year.",
                "This quarry mined 32,000 tonnes a year and sold it across four provinces.",
                "One quarry yielded about 32,000 tonnes annually."):
        assert not rules(bad, source)[0]
    assert rules("A bridge weighed 32,000 tonnes.", source)[0]
    assert rules("All four provinces together yielded 32,000 tonnes annually.", source)[0]


def test_a_rejected_cached_claim_remains_blocked_when_only_its_evidence_was_filtered(monkeypatch):
    bad = "One quarry yielded about 32,000 tonnes annually."
    sheet = sheet_for(bad, quote="The four provinces together yielded 32,000 tonnes a year.")
    sheet["facts"].extend({**sheet_for("A ship sailed.")["facts"][0], "id": f"F{i}"} for i in range(2, 7))
    topic = {"id": "other"}
    monkeypatch.setattr(fact_sheet, "load", lambda *a, **k: sheet)
    monkeypatch.setattr("src.script_library.reuses", lambda *_: True)
    assert fact_sheet.needs_research(topic)
    sheet["facts"].append({**sheet_for("A jetty.")["facts"][0], "id": "F7"})
    assert not fact_sheet.needs_research(topic)
    used = fact_sheet.used_sheet("other", topic, sheet)
    assert len(used["facts"]) == 6 and "32,000" not in fact_sheet.as_prompt(used)
    with pytest.raises(trace_check.FactCheckRefused):
        trace_check.confirm_readings({"caption": bad}, used)


def test_deterministic_refusals_are_final_and_never_attributed_to_a_provider(monkeypatch, tmp_path, agreeable):
    from src import fact_evidence, second_check

    sheet = tmp_path / "facts.json"
    sheet.write_text(json.dumps(sheet_for(BAD)), encoding="utf-8")
    payload = {"narration_script": BAD}
    monkeypatch.setattr(fact_evidence, "recheck_sheet", lambda _: sheet)
    monkeypatch.setattr(fact_evidence, "recheck_record", lambda *args, **kw: (args[2], kw["notes"]))
    passed, reason = fact_evidence.run_recheck(payload, "old")
    assert not passed and "33.78" in reason
    monkeypatch.setattr(second_check, "key_missing", lambda: "")
    monkeypatch.setattr(fact_evidence, "checker_run", lambda *a: dict(model=a[2], passed=a[3], summary=a[5]))
    assert second_check.make_up(payload, tmp_path) == second_check.FAILED
    assert second_check.made_by(tmp_path) == "editorial hold"
    assert "33.78" in second_check.why_failed(tmp_path)
    assert not agreeable


def test_an_explicit_correction_and_a_separate_direct_source_are_not_conflicts():
    explicit = ("Pliny's figure of 20,000 Roman pounds a year refers to three regions combined, "
                "not to Las Médulas alone.")
    trace_check.confirm_readings({"caption": explicit}, sheet_for(REGIONAL))
    regional = "The four provinces together yielded 32,000 tonnes a year."
    direct = "One quarry yielded 32,000 tonnes a year."
    for period in ("each year", "annually", "per year"):
        assert rules(direct.replace("a year", period), regional + " " + direct)[0]
    for claim in ("One quarry yielded 32,000 tonnes a year, more than the four provinces combined.",
                  "One quarry yielded 32,000 tonnes a year compared with the four provinces combined.",
                  "Each of the four provinces yielded 32,000 tonnes a year."):
        assert not rules(claim, regional)[0]


def test_a_regional_figure_is_collective_and_units_stay_distinct():
    sheet = sheet_for(REGIONAL, "las_medulas")
    trace_check.confirm_readings(
        {"caption": "Pliny recorded a combined output of 20,000 Roman pounds of gold across three regions each year."},
        sheet)
    wrong = "Pliny wrote that Asturia, Gallaecia and Lusitania each yielded 20,000 Roman pounds of gold per year."
    with pytest.raises(trace_check.FactCheckRefused):
        trace_check.confirm_readings({"caption": wrong}, sheet)
    comparison = "Pliny put the annual yield of Las Médulas at 20,000 Roman pounds, as much as three regions combined."
    with pytest.raises(trace_check.FactCheckRefused):
        trace_check.confirm_readings({"caption": comparison}, sheet)
    trace_check.confirm_readings({"caption": "Roman miners used 60,000 cubic metres of water."}, sheet)
    assert not rules("One quarry yielded 32.5 tonnes a year.",
                     "The four provinces together yielded 32.5 tonnes a year.")[0]
    with pytest.raises(trace_check.FactCheckRefused):
        trace_check.confirm_readings({"caption": "Workers at the mine numbered sixty thousand."}, sheet)
    trace_check.confirm_readings({"caption": "The object is 1,250 years old."}, sheet)
    regional = "The four provinces together yielded 32,000 metric tons a year."
    assert not rules("One quarry extracted 32,000 tonnes per year for buyers across four provinces.", regional)[0]
    assert rules("The bridge weighed 32,000 tonnes.", regional + " A bridge weighed 32,000 tonnes.")[0]


@pytest.mark.parametrize("source", [
    "The four provinces together yielded more than 32,000 tonnes a year.",
    "Annual production was 32,000 tonnes of copper across four provinces.",
    "The four provinces together mined 32,000 tonnes of copper per year.",
])
def test_both_orders_of_annual_output_keep_their_scope(source):
    assert not rules("A quarry yielded 32,000 tonnes a year.", source)[0]
    assert rules(source, source)[0]
    if "copper" in source:
        assert rules("The four provinces together yielded 32,000 tonnes of copper per year.", source)[0]
        assert rules("Annual production was 32,000 tonnes of copper across four provinces.", source)[0]


def test_recheck_notice_does_not_report_provider_use_for_a_local_hold(tmp_path, monkeypatch, db):
    import main
    from src import fact_evidence

    coord = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    coord.db = db
    monkeypatch.setattr(coord, "_approved_fingerprint", lambda _: "old")
    monkeypatch.setattr(fact_evidence, "fact_review_problem", lambda _: "drift")
    monkeypatch.setattr(fact_evidence, "drift_only", lambda _: True)
    monkeypatch.setattr(fact_evidence, "run_recheck", lambda *a: {
        "passed": False, "editorial_hold": True, "notes": "Wrong <place> for this figure"})
    monkeypatch.setattr(trace_check, "checker_models", lambda: pytest.fail("no model was asked"))
    messages = []
    monkeypatch.setattr(main, "_notice", lambda _, text, **kw: messages.append(text))
    monkeypatch.setattr(db, "run_label", lambda _: "Test")
    coord._recheck_facts({"run_id": "run_x", "master_video_path": str(tmp_path / "master.mp4")})
    assert len(messages) == 1 and "Wrong &lt;place&gt;" in messages[0]
    assert "paid" not in messages[0] and "free tier" not in messages[0]
