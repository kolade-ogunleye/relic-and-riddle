"""Picture planning uses the complete spoken sentence, including cuts across a boundary."""

import json

import pytest

from src import picture_coverage as pc


def save(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")


def script(root, lines, *, voice="", verified=True):
    if verified:
        save(root / "verified_script.json", {"narration_script": " ".join(lines)})
    save(root / "picture_lines.json", {"verdicts": [{"sentence": line, "visual": pc.NAMED_SUBJECT}
                                                   for line in lines]})
    save(root / "words.json", [{"word": w} for w in (voice or " ".join(lines)).split()])


def verdict(root, text, span=None):
    beat = {"text": text}
    if span is not None:
        beat["word_span"] = span
    return pc.beat_verdicts(root, [beat])[0]


def test_the_later_occurrence_of_the_same_fragment_gets_its_own_sentence(tmp_path):
    lines = ["On the stone a star was drawn.", "On the stone a crack appeared."]
    script(tmp_path, lines)
    assert verdict(tmp_path, "On the stone", [7, 10])["sentence"] == lines[1]
    assert verdict(tmp_path, "On the stone", [0, 3])["sentence"] == lines[0]
    assert verdict(tmp_path, "On the stone") is None


def test_a_cut_combines_both_complete_sentences_and_the_stricter_visual(tmp_path):
    lines = ["How long was it?", "A red star pointed to the crack."]
    script(tmp_path, lines)
    save(tmp_path / "picture_lines.json", {"verdicts": [
        {"sentence": lines[0], "visual": pc.ABSTRACT, "placement": {"by": "word_position"}},
        {"sentence": lines[1], "visual": pc.NAMED_SUBJECT, "protected": True}]})
    result = verdict(tmp_path, "was it? A red star", [2, 7])
    assert result["sentence"] == " ".join(lines)
    assert result["visual"] == pc.NAMED_SUBJECT and result["protected"]
    assert "placement" not in result
    assert pc.beat_sentences(tmp_path, [{"text": "was it? A red star", "word_span": [2, 7]}]) == [None]


@pytest.mark.parametrize("span", [[0, 2], [-2, 6], [False, 1], [0, 19], [3], [3, 3], "3-4", []])
def test_a_corrupt_or_disagreeing_span_is_never_replaced_by_a_text_guess(tmp_path, span):
    script(tmp_path, ["A stone beneath the surface."])
    assert verdict(tmp_path, "the surface.", span) is None


def test_pronunciation_can_locate_the_line_but_cannot_allow_a_reconstruction(tmp_path):
    line = "The monarch was King Ferdinand VI."
    voice = "The monarch was King Ferdinand the Sixth."
    script(tmp_path, [line], voice=voice)
    beat = {"text": "the Sixth.", "word_span": [5, 7]}
    assert pc.beat_verdicts(tmp_path, [beat])[0]["sentence"] == line
    assert pc.beat_sentences(tmp_path, [beat]) == [None]


def test_when_the_record_is_stale_the_verified_script_supplies_the_text_only(tmp_path):
    script(tmp_path, ["A mask has round eyes."])
    save(tmp_path / "picture_lines.json", {"verdicts": [
        {"sentence": "A head has round eyes.", "visual": pc.ABSTRACT, "protected": True}]})
    selected = verdict(tmp_path, "has round eyes.", [2, 5])
    assert selected["sentence"] == "A mask has round eyes."
    assert selected.get("visual") != pc.ABSTRACT and not selected.get("protected")


@pytest.mark.parametrize("data", [None, {}, {"narration_script": 1}, {"narration_script": ""}])
def test_a_damaged_verified_script_does_not_grant_the_old_record_authority(tmp_path, data):
    script(tmp_path, ["A new mask is found."])
    save(tmp_path / "verified_script.json", data)
    assert verdict(tmp_path, "mask", [2, 3]) is None


def test_unambiguous_legacy_text_is_matched_by_whole_words_only(tmp_path):
    script(tmp_path, ["The stone below it.", "The one with a star."], verified=False)
    assert verdict(tmp_path, "one")["sentence"] == "The one with a star."
    assert verdict(tmp_path, "one with a star and a crack") is None
    assert verdict(tmp_path, "stone below")["sentence"] == "The stone below it."


def test_no_timeline_cannot_turn_a_stale_span_into_a_valid_placement(tmp_path):
    script(tmp_path, ["A new mask is found."])
    (tmp_path / "words.json").unlink()
    assert verdict(tmp_path, "mask", [2, 3]) is None
    assert verdict(tmp_path, "mask")["sentence"] == "A new mask is found."


def test_malformed_records_cannot_shift_sentence_positions_without_a_script(tmp_path):
    script(tmp_path, ["One mask.", "One head."], verified=False)
    save(tmp_path / "picture_lines.json", {"verdicts": ["broken", {"sentence": "One head."}]})
    assert verdict(tmp_path, "head.", [3, 4]) is None


@pytest.mark.parametrize("lines,voice,fragment,span", [
    (["They painted the tower.", "The tower fell."], "They painted. The tower fell.", "The tower", [2, 4]),
    (["The old tower rose over the city.", "A palace survived."], "The old tower collapsed in a storm.",
     "The old tower", [0, 3]),
    (["The tower fell."], "A bridge collapsed. The tower fell.", "The tower fell.", [3, 6]),
    (["The site is 20 feet wide."], "The site is 40 feet wide.", "The site is", [0, 3]),
])
def test_unrelated_or_ambiguous_timing_cannot_grant_a_match_or_reconstruction(tmp_path, lines, voice, fragment, span):
    script(tmp_path, lines, voice=voice)
    beat = {"text": fragment, "word_span": span}
    assert pc.placed_verdicts(tmp_path, [beat]) == [None]
    assert pc.beat_verdicts(tmp_path, [beat]) == [None]


def test_a_cut_keeps_a_concrete_visual_even_when_an_older_record_omitted_the_field(tmp_path):
    lines = ["How long?", "A red star marks the spot."]
    script(tmp_path, lines)
    save(tmp_path / "picture_lines.json", {"verdicts": [
        {"sentence": lines[0], "visual": pc.ABSTRACT, "kind": "abstract"},
        {"sentence": lines[1], "kind": "unshown"}]})
    assert verdict(tmp_path, "long? A red", [1, 4])["visual"] == pc.NAMED_SUBJECT


def test_script_only_and_old_records_cannot_supply_card_photos(tmp_path):
    from src import scene_planner
    from tests.test_rc104_card_backdrop import photo

    image = photo(tmp_path, "tower.jpg")
    save(tmp_path / "verified_script.json", {"narration_script": "Another wall stands 13 feet tall."})
    save(tmp_path / "picture_lines.json", {"photos": [{"file": image.name}],
                                           "verdicts": [{"sentence": "The tower stands 13 feet tall.",
                                                         "kind": "shown", "photo": 1}]})
    assert scene_planner.card_ground(tmp_path, "stands 13 feet", [image], []) is None


@pytest.mark.parametrize("nr", ["12 m", "12", "1962", "12 ft", "12 in", "10 cm", "20 000", "12 kg"])
def test_repeated_measurement_straddling_a_cut_cannot_borrow_permission(tmp_path, nr):
    lines = [f"The original arch measured {nr}.", f"{nr} survive."]
    script(tmp_path, lines, voice=f"The original arch measured {nr} survive.")
    beat = {"text": nr, "word_span": [4, 4 + len(nr.split())]}
    assert pc.beat_verdicts(tmp_path, [beat]) == [None]
    assert pc.placed_verdicts(tmp_path, [beat]) == [None]
    script(tmp_path, lines)
    assert pc.beat_verdicts(tmp_path, [beat])[0]["sentence"] == lines[0]
    script(tmp_path, [lines[0], "Some stones survive."], voice="The original arch measured. Some stones survive.")
    assert verdict(tmp_path, "stones survive.", [5, 7])["sentence"] == "Some stones survive."


@pytest.mark.parametrize("lines,fragment", [
    (["Communities used it from around 4000 B.C. to 2500 B.C.", "Inside the room a niche echoes."], "4000 B.C."),
    (["A Polynesian society settled here around A.D. 300.", "From then on, shrines appeared."], "300."),
    (["In 340 B.C.E. a tomb was dug.", "It is still there."], "340 B.C.E."),
    (["The ship sank in 40 C.E.", "Divers found it."], "40 C.E."),
    (["No.", "The tower stood."], "No."),
    (["The pot dates to 400 B.C.", "300 years later it was gone."], "400 B.C."),
    (["“Who built this?” Dr. Lee asked.", "The dig resumed."], "“Who built this?”"),
    (["“Who built this?” Elizabeth the First asked.", "The dig resumed."], "Elizabeth"),
])
def test_the_cut_and_the_editor_share_complete_sentences(tmp_path, lines, fragment):
    from src import prevoice_lines, script_edits

    narration = " ".join(lines)
    assert prevoice_lines.sentences(narration) == script_edits.sentences(narration) == lines
    script(tmp_path, lines)
    assert verdict(tmp_path, fragment)["sentence"] == lines[0]
