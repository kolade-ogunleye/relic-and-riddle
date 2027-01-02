"""Reproductions from development Colossi #108. All lookups are local."""

import pytest

from src import check_call, own_quotes, photo_focus, trace_check


LEFT = [0.088, 0.019, 0.244, 0.222]
RIGHT = [0.521, 0.214, 0.599, 0.317]
FOCUS = {"heads": [{"box": x, "name": "colossus"} for x in (LEFT, RIGHT)]}


def test_selected_single_statue_is_not_replaced_by_the_gap_between_two():
    holds = photo_focus.holds(FOCUS, "Egypt, collapsed from the waist up.", chosen=[0.4375, 0, 1, 1])
    assert tuple(holds[0]["box"]) == tuple(RIGHT)
    view = photo_focus.plan((3840, 3840), (1080, 1920), (1800, 200, 3600, 3400),
                            (1.0, 1.025), (0, 0), holds, [LEFT, RIGHT])
    if view:
        for k in ("start", "end"):
            window = [x / 3840 for x in view[k]]
            assert photo_focus._share(RIGHT, window) > 0.999
            assert not photo_focus.shown_cut(LEFT, window)


@pytest.mark.parametrize("chosen", [None, [0.06, 0, 0.6225, 1], [0.26, 0, 0.48, 1]])
def test_pair_stays_together_without_a_unique_selection(chosen):
    assert photo_focus.holds(FOCUS, chosen=chosen)[0]["box"] == (0.088, 0.019, 0.599, 0.317)


@pytest.mark.parametrize(("field", "line"), [
    ("caption", "Local tradition credits Emperor Septimius Severus with rebuilding the northern figure around 199."),
    ("first_comment", "Local tradition says Emperor Septimius Severus had the statue rebuilt around 199."),
    ("description", "The statue was restored in 199."),
    ("caption", "The statue was rebuilt around 199 by the emperor."),
    ("first_comment", "The tower was reconstructed in 199 by artisans."),
    ("description", "They restored the monument in 199 by hand."),
    ("narration_script", "They restored the colossus in about 199."),
])
def test_rebuilding_year_needs_era_across_copy(field, line):
    with pytest.raises(trace_check.FactCheckRefused, match="year 199 needs an era"):
        trace_check.confirm_readings({field: line}, {"facts": []})


@pytest.mark.parametrize("line", [
    "The statue was restored in 199 AD.", "It was rebuilt around AD 199.",
    "The statue was rebuilt around 199 CE.", "The statue was rebuilt around 199 years ago.",
    "They rebuilt around 199 homes.", "They rebuilt 199.", "The statue was rebuilt in 1990.",
    "The team restored the statue in 199.5 hours.", "Restored in 199–210 CE.",
    "They restored the statue and counted around 199.", "The cost of rebuilding was around 199.",
    "They rebuilt the base in 2,500 hours.", "They restored 30 statues, then rebuilt around 4.",
    "The wall was rebuilt in 2 by 4 metre panels.",
    "The tower was rebuilt in 199 days by workers.",
    "The statue was restored in 199 CE by the emperor.",
    "The statue was restored in 199 BCE by the emperor.",
])
def test_repair_date_preserves_counts_ranges_and_supported_dates(line):
    trace_check.confirm_readings({"caption": line}, {"facts": []})


@pytest.mark.parametrize("retry_valid", [True, False])
def test_missing_evidence_retry_identifies_the_omission_and_still_requires_support(monkeypatch, retry_valid):
    prompts = []
    quote = {"url": "https://example.org/stone", "quote": "The statue was made of stone."}
    claims = [own_quotes.Claim(str(i), "The statue was made of stone.", [quote]) for i in range(15)]

    def ask(system, prompt, schema, **kwargs):
        prompts.append(prompt)
        ids = [1] if retry_valid and len(prompts) == 2 and "previous" in prompt.lower() else []
        return schema(claims=[own_quotes.Judged(id=str(i + 1), quote_ids=ids, verdict="fits")
                              for i in range(15)])

    monkeypatch.setattr(own_quotes, "ask", ask)
    result = own_quotes.settle(claims, check_call.Purse(1.0, 60.0), [])
    assert len(prompts) == 2
    assert "previous" in prompts[1].lower() and "quote_ids" in prompts[1]
    assert len(result) == 15
    assert {r.result for r in result.values()} == {own_quotes.FITS if retry_valid else own_quotes.NOT_CHECKED}
