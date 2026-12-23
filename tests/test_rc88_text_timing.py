"""rc88 (video.text_mismatch, 3 times in 2 production runs): on-screen text shown ahead of the narration that says it.

Production, 20 Dec: a card stated the complex's east-west alignment over the opening line ("Rising across ...") while
the alignment was said three beats later. "THE COMPLEX ALIGNS STRAIGHT EAST TO WEST" is over both of the hook frame's
limits (30 characters, 6 words), so it was most plausibly a beat graphic (the render is not available): one whose
best beat another graphic held went to any other beat sharing two points with it, an earlier one included
(scene_planner.lock_narrative_graphics); it now never goes before the beat that says it most. Myth cards are timed
to their words already (card_composition._myth_timing), chapter cards are headings; the hook frame is a designed
pre-roll (QF-25) and is left as it is (review round 1)."""
from src import scene_planner as sp
from tests.test_graphic_match import make_graphic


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
