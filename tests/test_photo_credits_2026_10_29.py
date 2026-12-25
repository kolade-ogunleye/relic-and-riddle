"""What a picture that must credit its photo on itself says (a Facebook photo card), and credits name the author, not
the artist field's notice (design review, 2026-10-29).

credits.asset_attribution printed the artist field whole: Derinkuyu photo 18's
(development assets/derinkuyu_underground_city/credits.json, quoted verbatim below) is nine sentences."""
import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from src import credits
from src.multi_format import frame_credit

MORODER = ("This Photo was taken by Wolfgang Moroder.  \n\nFeel free to use my photos, but please mention me as "
           "the author and send me a  message. \n\n\n\nThis image is not in the public domain. "
           "Please respect the copyright "
           "protection. It may only be used according to the rules mentioned here. This specifically excludes use in "
           "social media, if applicable terms of the licenses listed here are not appropriate.\n\n\n\nPlease do not "
           "upload an updated image here without consultation with the Author. The author would like to make "
           "corrections only at his own source. This ensures that the changes are preserved.Please if you think that "
           "any changes should be required, please inform the author.Otherwise you can upload a new image with a new "
           "name. Please use one of the templates derivative or extract.")
BY_SA = {"title": "File:Rolling stone door Derinkuyu.jpg", "artist": MORODER, "license": "CC BY-SA 3.0",
         "license_url": "https://creativecommons.org/licenses/by-sa/3.0", "attribution_required": True,
         "source_url": "https://commons.wikimedia.org/wiki/File:Rolling_stone_door_Derinkuyu.jpg",
         "categories": ["Underground City of Derinkuyu", "Photos by Moroder", "User:Moroder/Taken with Nikon D800"]}
CC0 = {"title": "File:Marble.jpg", "artist": "Gary Todd from Xinzheng, China", "license": "CC0",
       "source_url": "https://commons.wikimedia.org/wiki/File:Marble.jpg", "attribution_required": False}
SLIDE = {"kicker": "EIGHTEEN STOREYS DOWN", "line1": "A CITY", "line2": "UNDER THE FIELDS",
         "body": "Stone doors a metre wide rolled shut from the inside, sealing whole families below."}
POLL = {"question": "Shelter or prison?", "options": ["A shelter", "A prison"]}


# ---------------------------------------------------------------- the author's name

@pytest.mark.parametrize("artist, name", [
    (MORODER, "Wolfgang Moroder"),                                             # Derinkuyu 18
    ("Nevit Dilmen (talk)", "Nevit Dilmen"),                                   # a Commons signature
    ("User:Kleuske", "Kleuske"),
    ("https://commons.wikimedia.org/wiki/User:Hamelin_de_Guettelet", "Hamelin de Guettelet"),
    ("Unknown artistUnknown artist", credits.AUTHOR_AT_SOURCE),                               # two spans run together
    ('<a href="//commons.wikimedia.org/wiki/User:Foo_Bar">Foo Bar</a>', "Foo Bar"),
    ("Photo by J. R. Smith", "J. R. Smith"),
    ("© 2012 Jane Doe, all rights reserved", "Jane Doe"),
    ("Copyright Jane Doe 2010", "Jane Doe"),
    ("I would appreciate being notified. Please credit me.", credits.AUTHOR_AT_SOURCE),       # notices name no one
    ("Please respect the copyright protection.", credits.AUTHOR_AT_SOURCE),
    ("taken by me", credits.AUTHOR_AT_SOURCE),
])
def test_the_author_is_the_name_the_field_states(artist, name):
    assert credits.author_name({"artist": artist}) == name


@pytest.mark.parametrize("artist", [  # plain names on development assets: printed exactly as before
    "Marc Ryckaert (MJJR)", "German Archaeological Institute, photo E. Kücük.", "Jimmyoneill at English Wikipedia",
    "Warren LeMay from Cullowhee, NC, United States", "Николай Максимович", "SentinelHub", "Y.Shishido",
])
def test_a_plain_name_is_kept_as_written(artist):
    assert credits.author_name({"artist": artist}) == artist


def test_when_no_name_is_stated_the_recorded_uploader_is_used_and_nothing_is_invented():
    phrase = "Picture taken by the author"
    assert credits.author_name({"artist": phrase}) == credits.AUTHOR_AT_SOURCE
    assert credits.author_name({"artist": phrase, "categories": ["User:Abc/Gallery"]}) == "Abc"
    unsure = credits.AUTHOR_AT_SOURCE
    assert credits.author_name({"artist": phrase, "categories": ["User:Abc/x", "User:Xyz/y"]}) == unsure  # two: unsure
    assert credits.author_name({"artist": phrase, "uploaded_by": "8728071488"}) == unsure  # a Telegram id
    assert credits.author_name({"artist": phrase, "uploaded_by": "Omok"}) == "Omok"


def test_the_moroder_credit_line_names_him_and_carries_none_of_his_notice():
    line = credits.asset_attribution(BY_SA)
    assert line.startswith("📷 Wolfgang Moroder | File:Rolling stone door Derinkuyu.jpg | CC BY-SA 3.0 | https://")
    assert "Feel free" not in line and "social media" not in line and len(line.splitlines()) == 1
    assert credits.is_attribution_line(line)
    assert "Wolfgang Moroder (CC BY-SA 3.0)" in credits.caption_credit_line({"images": [BY_SA]})
    # a plain field gives the credit line it gave before
    plain = dict(BY_SA, artist="Marc Ryckaert (MJJR)")
    assert credits.asset_attribution(plain).startswith("📷 Marc Ryckaert (MJJR) | ")


def test_every_development_artist_field_gives_a_short_one_line_name():
    root = Path(__file__).resolve().parent.parent / "assets"
    seen = 0
    for f in root.glob("*/credits.json"):
        data = json.loads(f.read_text(encoding="utf-8"))
        for entry in data if isinstance(data, list) else data.get("images", []):
            name = credits.author_name(entry)
            assert name and "\n" not in name and len(name) <= credits.AUTHOR_MAX, (f, entry.get("artist"))
            seen += 1
    if not seen:
        pytest.skip("no development assets in this checkout")


# ---------------------------------------------------------------- a picture's own credit

def _topic(tmp_path, entry, name="p.jpg", colour=None):
    folder = tmp_path / "topic"
    folder.mkdir(exist_ok=True)
    photo = folder / name
    if colour:
        Image.new("RGB", (1200, 2000), colour).save(photo)
    else:
        rng = np.random.default_rng(7)
        Image.fromarray((rng.random((2000, 1200, 3)) * 120 + 60).astype("uint8")).save(photo)
    path = folder / "credits.json"
    data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {"reviewed": True, "images": []}
    if entry is not None:
        data["images"].append(dict(entry, file=name))
    path.write_text(json.dumps(data), encoding="utf-8")
    return photo


def test_what_each_licence_asks_the_frame_to_say(tmp_path):
    sa = frame_credit(_topic(tmp_path, BY_SA, "sa.jpg"))
    assert sa["required"] and sa["share_alike"] and sa["author"] == "Wolfgang Moroder"
    # QF-126c (operator, 2026-11-14: "follow the best practice"): title, author, source, licence and its address
    # the title without "File:" and ".jpg", the page's address without its scheme (both from the record above)
    title, page = BY_SA["title"][len("File:"):-len(".jpg")], BY_SA["source_url"][len("https://"):]
    assert sa["lines"] == [(f"Photo: “{title}” by Wolfgang Moroder · {page} · CC BY-SA 3.0 "
                            "creativecommons.org/licenses/by-sa/3.0 · adapted: cropped, with text added"),
                           "This frame: CC BY-SA 4.0 · creativecommons.org/licenses/by-sa/4.0"]
    by = frame_credit(_topic(tmp_path, dict(BY_SA, artist="Arian Zwegers", license="CC BY 2.0",
                                            license_url="https://creativecommons.org/licenses/by/2.0/"), "by.jpg"))
    assert by["lines"] == [(f"Photo: “{title}” by Arian Zwegers · {page} · CC BY 2.0 "
                            "creativecommons.org/licenses/by/2.0 · adapted: cropped, with text added")]
    # Openverse leaves attribution_required unset: a CC BY licence still asks for it
    assert frame_credit(_topic(tmp_path, dict(BY_SA, attribution_required=None), "ov.jpg"))["required"]
    assert not frame_credit(_topic(tmp_path, CC0, "cc0.jpg"))["required"]
    assert not frame_credit(_topic(tmp_path, dict(CC0, license="Public domain"), "pd.jpg"))["required"]
    assert not frame_credit(_topic(tmp_path, None, "map.jpg"))["required"]   # our own graphic: no credits entry
