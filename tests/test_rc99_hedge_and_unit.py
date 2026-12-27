"""rc99 (production, 27 December 2026): a figure said in two units has one hedge, which stands before the first.

A finished Reel was refused at the release gate: its captions show the narration's own words "at least 380 square miles,
or 1,000 square kilometers", and the second unit was read as a figure of its own that had lost its hedge."""
import json

import pytest

from src import figure_gate

SAID = "It covered at least 380 square miles, or 1,000 square kilometers. Some 500 temples stood in 1296."


def faults(tmp_path, drawn, narration=SAID):
    """The gate on a run whose captions show `drawn` (what each caption burst says, in order)."""
    (tmp_path / "t_master_captions.contrast.json").write_text(json.dumps({"clip": "captions", "elements": [
        {"name": f"caption {n}", "text": text} for n, text in enumerate(drawn)]}), encoding="utf-8")
    return figure_gate.check_run(tmp_path, {"narration_script": narration})["faults"]


@pytest.mark.parametrize("drawn, narration", [
    (["It covered at least", "380 square miles", "or 1,000 square kilometers"], SAID),
    (["It covered at least", "380 square miles", "1,000 square kilometers"],
     SAID.replace(", or 1,000 square kilometers", " (1,000 square kilometers)"))])
def test_the_second_unit_of_a_hedged_figure_has_its_hedge(tmp_path, drawn, narration):
    assert faults(tmp_path, drawn, narration) == []


@pytest.mark.parametrize("drawn, refused", [
    (["It covered 380 square miles", "or 1,000 square kilometers"], "380 SQ MI"),          # the hedge itself is gone
    (["It covered at least 380 square miles", "or 1,500 square kilometers"], "1,500 SQ KM"),   # no conversion
    (["It covered at least 380 square miles", "and 1,000 square kilometers"], "1,000 SQ KM"),  # another figure
    (["It covered at least 380 square miles", "or 984 square kilometers"], "984"),         # true, and never signed
    (["It covered at least 380 square miles", "or 1,010 square kilometers"], "1,010"),
    (["It covered at least 386 square miles", "or 1,000 square kilometers"], "386"),
    (["1,000 square kilometers"], "1,000 SQ KM"),                                          # alone it has none
    (["It covered at least 380 square miles", "or 900 temples"], "900")])
def test_any_other_figure_without_its_hedge_stays_refused(tmp_path, drawn, refused):
    found = faults(tmp_path, drawn)
    assert len(found) == 1 and refused in found[0]
