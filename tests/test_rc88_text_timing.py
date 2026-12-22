"""rc88 (video.text_mismatch, 3 times in 2 production runs): on-screen text shown ahead of the narration that says it.

Production, 20 Dec: a card stated the complex's east-west alignment over the opening line ("Rising across ...") while
the alignment was said three beats later. Two paths put a fact on screen before its words:
- the hook frame (card_composition.make_all) took the first short card statement whatever the opening said, and shows
  it before the voice begins; it now takes only a statement the opening sentence says (opening_says);
- a graphic whose best beat another graphic held went to any other beat sharing two points with it, an earlier one
  included (scene_planner.lock_narrative_graphics); it now never goes before the beat that says it most.
Myth cards are timed to their words already (card_composition._myth_timing), chapter cards are headings."""
from src import card_composition, scene_planner as sp
from tests.test_graphic_match import make_graphic


def timed(text, start=0.0, step=0.35):
    return [{"word": w, "start": round(start + k * step, 2), "dur": 0.3} for k, w in enumerate(text.split())]


OPENING = "Rising across Central Java, Indonesia, the temple crowns a hill. The complex aligns straight east to west."


def test_the_hook_claim_must_be_said_by_the_opening_sentence():
    words = timed(OPENING)
    assert not card_composition.opening_says("Aligns east to west", words)       # said in the second sentence
    assert not card_composition.opening_says("The complex aligns east-west", words)
    assert card_composition.opening_says("Crowns a hill in Central Java", words)
    assert card_composition.opening_says("Temple crowned a hill", words)          # the same words, inflected
    assert not card_composition.opening_says("Built in 900", timed("Built around 800, the temple rose."))  # a figure
    assert card_composition.opening_says("Built around 800", timed("Built around 800, the temple rose."))
    assert not card_composition.opening_says("", words)                           # nothing to say: no claim


def test_a_graphic_never_leads_the_beat_that_says_it(tmp_path):
    # A Borobudur-shaped plan: the alignment is said on beat 3, which a timeline that says more holds; beat 1 shares
    # only the region's name with the alignment card.
    align = make_graphic(tmp_path, "graphic_numbers.mp4", {"builder": "numbers", "payload": {
        "stat_cards": [{"value": "East to west", "label": "Complex alignment, Central Java"}]}})
    (tmp_path / "t").mkdir()
    timeline = make_graphic(tmp_path / "t", "graphic_timeline.mp4", {"builder": "timeline", "payload": {
        "timeline": [{"year": 800, "label": "Complex finished, aligned east west"}]}})
    beats = [
        {"start": 0, "end": 3, "text": "Twelve centuries ago, builders raised a mountain of stone."},
        {"start": 3, "end": 6.5, "text": "Rising across Central Java, Indonesia,"},
        {"start": 6.5, "end": 10, "text": "it crowns a hill above the plain."},
        {"start": 10, "end": 14, "text": "Finished around 800, the complex aligns straight east to west."},
    ]
    locked = sp.lock_narrative_graphics(beats, [align, timeline])
    assert locked == {3: timeline}          # before: {1: align, 3: timeline}, the alignment over 'Rising across ...'


def test_a_graphic_still_follows_on_a_later_beat_that_says_it(tmp_path):
    align = make_graphic(tmp_path, "graphic_numbers.mp4", {"builder": "numbers", "payload": {
        "stat_cards": [{"value": "East to west", "label": "Complex alignment"}]}})
    (tmp_path / "t").mkdir()
    timeline = make_graphic(tmp_path / "t", "graphic_timeline.mp4", {"builder": "timeline", "payload": {
        "timeline": [{"year": 800, "label": "Complex finished, aligned east west"}]}})
    beats = [
        {"start": 0, "end": 3, "text": "Twelve centuries ago, builders raised a mountain of stone."},
        {"start": 3, "end": 7, "text": "Finished around 800, the complex aligns straight east to west."},
        {"start": 7, "end": 11, "text": "Its east and west stairs meet the sunrise and the sunset."},
    ]
    assert sp.lock_narrative_graphics(beats, [align, timeline]) == {1: timeline, 2: align}
