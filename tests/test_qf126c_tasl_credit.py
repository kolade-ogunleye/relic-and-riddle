"""QF-126c (operator, 2026-11-14: "follow the best practice"): the credit drawn on a picture follows Creative Commons'
recommended attribution (TASL): the title where the record supplies one, the author, the source (the address of
the photo's page, as text: a picture has no link; the shortest official one, the page by its Commons page id when the
run knows it), the licence's name and address, and the note of what was changed.
Built for Story frames (retired 2026-12-24); the Facebook photo card draws it today.

Before: "Photo: <author> · <licence> · adapted: ..." and the licence's address, no title and no source.
"""
import itertools
import json

import numpy as np
from PIL import Image

import main
from src import multi_format, typography
from src.multi_format import frame_credit

PAGE = "https://commons.wikimedia.org/wiki/File:Nasca_-_Colibri_-_kolib%C5%99%C3%ADk_-_panoramio.jpg"
BY = {"title": "File:Nasca - Colibri - kolibřík - panoramio.jpg", "artist": "Pavel Špindler", "license": "CC BY 3.0",
      "license_url": "https://creativecommons.org/licenses/by/3.0", "source_url": PAGE, "attribution_required": True}
PD = {"title": "File:Plain test photo.jpg", "artist": "Test", "license": "Public domain",   # a synthetic record
      "source_url": "https://commons.wikimedia.org/wiki/File:Plain_test_photo.jpg", "attribution_required": False}


def _topic(tmp_path, entry, name, colour=None):
    folder = tmp_path / "topic"
    folder.mkdir(exist_ok=True)
    photo = folder / name
    if colour:
        Image.new("RGB", (1200, 2000), colour).save(photo)
    else:
        rng = np.random.default_rng(len(name))
        Image.fromarray((rng.random((2000, 1200, 3)) * 120 + 60).astype("uint8")).save(photo)
    path = folder / "credits.json"
    data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {"reviewed": True, "images": []}
    data["images"].append(dict(entry, file=name))
    path.write_text(json.dumps(data), encoding="utf-8")
    return photo


def test_the_frame_names_title_author_source_licence_and_its_address_and_the_change(tmp_path):
    text = " ".join(frame_credit(_topic(tmp_path, BY, "by.jpg"))["lines"])
    assert "“Nasca - Colibri - kolibřík - panoramio”" in text            # the title, without "File:" and ".jpg"
    assert "by Pavel Špindler" in text                                   # the author
    # the source as text, the address a browser shows (no scheme, the escapes as the letters they stand for)
    assert "commons.wikimedia.org/wiki/File:Nasca_-_Colibri_-_kolibřík_-_panoramio.jpg" in text
    assert "CC BY 3.0 creativecommons.org/licenses/by/3.0" in text        # the licence's name and its address
    assert "adapted: cropped, with text added" in text                    # what was changed
    order = [text.index(x) for x in ("“Nasca", "Pavel", "commons.wikimedia.org", "CC BY 3.0", "adapted")]
    assert order == sorted(order)                                         # in TASL order


def test_the_lookup_for_page_ids_is_made_for_the_credited_photos_and_recorded_for_the_run(tmp_path, monkeypatch):
    """The carousel's credit lines read the run's page ids at their slot, days later, with no lookup then: the run
    records them while it is packaged (the Story step did, until Stories were retired)."""
    photo, pd = _topic(tmp_path, BY, "by.jpg"), _topic(tmp_path, PD, "pd.jpg")
    run = tmp_path / "run"
    asked = []

    def lookup(urls):
        asked.append(sorted(urls))
        return {PAGE: 7311552}
    monkeypatch.setattr("src.credits.short_link_lookup", lambda: lookup)
    assert main.note_photo_pages(run, [photo, pd, photo, tmp_path / "clip.mp4"]) == 1
    assert asked == [[PAGE]]                                    # only the photo that asks for a credit, once
    assert json.loads((run / "source_links.json").read_text(encoding="utf-8")) == {"page_ids": {PAGE: 7311552}}
    monkeypatch.setattr("src.credits.short_link_lookup", lambda: None)   # CREDIT_SHORT_SOURCE_LINKS off
    assert main.note_photo_pages(tmp_path / "off", [photo]) == 0 and not (tmp_path / "off").exists()


def test_an_address_wider_than_the_line_is_broken_only_where_a_printed_address_may_be():
    from PIL import ImageDraw

    from src import brand
    d = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    font = typography.get_font(brand.DATA_FONT, multi_format.FRAME_CREDIT_PX, weight=500)
    address = "commons.wikimedia.org/wiki/File:Nasca_-_Colibri_-_kolibřík_-_panoramio_aerial_view_of_the_figure.jpg"
    drawn = multi_format._credit_wrap(d, address, font, 600)
    assert len(drawn) > 1 and "".join(drawn) == address
    assert all(typography.text_size(d, ln, font)[0] <= 600 for ln in drawn)
    for before, after in itertools.pairwise(drawn):            # after a "/", or before "_", "-", "." or "?"
        assert before.endswith("/") or after[0] in "_-.?", (before, after)
    short = "commons.wikimedia.org/?curid=7311552"              # an address that fits is never broken
    assert multi_format._credit_wrap(d, short, font, 600) == [short]



# ---------------------------------------------------------------- review 1: thin lines

def test_a_short_thin_credit_line_at_the_floor_is_drawn_and_measured():
    # Review 1, blocking 1: at 22 px a line holding only a name ("by Pinakpani") of IBM Plex Mono 500 has ~2 px
    # strokes and no eroded interior; plan_text raised TypeError there, and the frame (and the run's packaging) failed
    from src import brand
    from src.typography import get_font
    font = get_font(brand.DATA_FONT, 22, weight=500)
    for colour in ((250, 250, 250), (128, 128, 128), (30, 30, 30)):   # the frame's scrim comes first on a real photo
        canvas = Image.new("RGB", (1080, 240), colour)
        raised = None
        try:
            _, plates = multi_format.frame_credit_plates(canvas, 84, 60, 29, ["by Pinakpani", "Argenberg"], font,
                                                         brand.STONE_LT)
        except TypeError as e:
            raised = e
        assert raised is None, raised
        assert all(p.contrast is not None for p in plates)       # measured on its drawn colour
