"""A topic's pictures switched by tapping (rc93, step 5): the switch stands under its picture and belongs to it,
whatever a search or another process does to the set; questions are asked one at a time; one list instead of three."""

import json
from itertools import count

import pytest
from PIL import Image
from test_ui01e_review_panel import a_review, answers, caption, deliver, make_bot
from test_ui01e_review_panel import clean_chat as clean_chat

from src import config, control, picture_card, picture_set, review_card
from src.credits import load_credits, save_credits
from src.telegram_images import review_digest, topic_ref


def a_row(name, **more):
    return {
        "file": name,
        "title": f"File:Picture {name}",
        "artist": "A. Person",
        "license": "CC0",
        "license_url": "https://creativecommons.org/publicdomain/zero/1.0/",
        "source_url": f"https://commons.wikimedia.org/wiki/File:{name}",
        "attribution_required": False,
        "relevance": 5,
        "vision_review": {
            "shows_topic": "yes",
            "usable": True,
            "safe": True,
            "duplicate_of": None,
            "reason": f"It shows {name}.",
            "people_prominent": False,
        },
        **more,
    }


@pytest.fixture
def topic(db, tmp_path, monkeypatch):
    """The first topic, with twelve good pictures of which two show people, one of a doubtful licence and one weak
    one."""
    monkeypatch.setattr(config, "ASSETS_DIR", tmp_path / "assets")
    t = db.list_all_topics()[0]
    folder = tmp_path / "assets" / t["id"]
    folder.mkdir(parents=True)
    rows = []
    for n in range(1, 15):
        name = f"{n:02d}_commons.jpg"
        im = Image.effect_noise((90, 72), 40 + 12 * n).convert("RGB")  # each its own picture
        im.paste((n * 17 % 255, n * 53 % 255, n * 91 % 255), (n * 3, n * 2, 60, 60))
        im.save(folder / name)
        row = a_row(name, relevance=20 - n)
        if n in (11, 12):
            row["vision_review"]["people_prominent"] = True
        if n == 13:
            row.update(
                license="CC BY 4.0",
                license_url="https://creativecommons.org/licenses/by/4.0/",
                artist="Unknown",
                attribution_required=True,
            )
        if n == 14:
            row["vision_review"]["usable"] = False
        rows.append(row)
    save_credits(folder, {"reviewed": False, "images": rows})
    return t, folder


@pytest.fixture
def page(db, topic, monkeypatch):
    bot, fake = make_bot(db, monkeypatch)
    monkeypatch.setattr("src.telegram_images.fetch_hold", lambda t: "")
    ref = topic_ref(topic[0]["id"])
    assert bot.pictures.open(ref)
    return bot, fake, ref


def shown(bot, fake):
    return int(bot.db.get_setting("telegram_dashboard_id"))


def buttons(bot, fake):
    m = fake.messages[shown(bot, fake)]
    return [
        b for block in json.loads(m["rich_message"])["blocks"] if block["type"] == "buttons" for b in block["buttons"]
    ]


def rows(bot, fake):
    return [b for row in fake.rows(shown(bot, fake)) for b in row]


_TAPS = count()


def tap(bot, data):
    bot.pictures.tap({"id": f"q{next(_TAPS)}", "data": data, "message": {"message_id": 1}})


def states(folder):
    return {p.row["file"]: p.state for p in picture_set.pictures(folder)}


def under(bot, fake, folder, file):
    """The button that stands under this picture."""
    mine = next(p.token for p in picture_set.pictures(folder) if p.row["file"] == file)
    return next(b for b in buttons(bot, fake) if f":{mine}" in b["callback_data"])


def test_each_picture_has_its_switch_under_it_two_side_by_side(page, topic):
    bot, fake, ref = page
    blocks = json.loads(fake.messages[shown(bot, fake)]["rich_message"])["blocks"]
    at = next(i for i, b in enumerate(blocks) if b["type"] == "collage")
    assert [b["type"] for b in blocks[at : at + 8]] == ["collage", "buttons"] * 4
    listed = picture_set.pictures(topic[1])
    assert [b["callback_data"].split(":")[2] for b in buttons(bot, fake)] == [p.token for p in listed[:8]]
    numbers = [
        fake.files[p["photo"]["media"]] if isinstance(p.get("photo"), dict) else None
        for b in blocks
        if b["type"] == "collage"
        for p in b["blocks"]
    ]
    assert len(numbers) == 8 and len({bytes(n) for n in numbers if n}) in (0, 8)
    text = caption(fake, shown(bot, fake))
    assert (
        "10 used · a video needs 9 at minimum · page 1 of 2" in text
        and "2 show people of today" in text
        and "doubtful licence" in text
    )
    assert all(
        len(b["text"]) <= 28 and len(b["callback_data"].encode()) <= 64
        for b in buttons(bot, fake) + rows(bot, fake)
        if "callback_data" in b
    )
    live = [m for m in fake.messages.values() if m["kind"] in ("sendPhoto", "sendMediaGroup")]
    assert not live  # what was sent to be shown is removed


def test_a_tap_switches_one_picture_and_the_next_puts_it_back_in_its_place(page, topic):
    bot, fake, ref = page
    before = [p.row["file"] for p in picture_set.pictures(topic[1])]
    uploads = len(fake.uploads)
    for files in (["03_commons.jpg"], ["03_commons.jpg", "05_commons.jpg", "04_commons.jpg"]):
        for f in files:
            tap(bot, under(bot, fake, topic[1], f)["callback_data"])
        assert under(bot, fake, topic[1], files[-1])["text"].endswith("· not used")
        assert [p.row["file"] for p in picture_set.pictures(topic[1])] == before  # every number stays
        assert (topic[1] / files[-1]).is_file()
        for f in files:
            tap(bot, under(bot, fake, topic[1], f)["callback_data"])
        assert [r["file"] for r in load_credits(topic[1])["images"]] == [f"{n:02d}_commons.jpg" for n in range(1, 15)]
    assert len(fake.uploads) == uploads  # a switch sends no picture again
    assert answers(fake)[-1] == "4 is used now"


@pytest.mark.parametrize("change", ["added", "renamed", "gone", "replaced"])
def test_a_search_that_changes_the_set_never_makes_a_button_switch_another_picture(page, topic, change):
    bot, fake, ref = page
    folder = topic[1]
    button = under(bot, fake, folder, "03_commons.jpg")["callback_data"]
    data, bytes_ = load_credits(folder), (folder / "03_commons.jpg").read_bytes()
    # better ones come first: every number moves
    if change == "added":
        for n in (21, 22):
            Image.effect_noise((90, 72), 90 + n).convert("RGB").save(folder / f"{n}_commons.jpg")
            data["images"].insert(0, a_row(f"{n}_commons.jpg", relevance=90))
    elif change == "renamed":  # its file name is another picture's now
        (folder / "09_commons.jpg").replace(folder / "tmp.jpg")
        (folder / "03_commons.jpg").replace(folder / "09_commons.jpg")
        (folder / "tmp.jpg").replace(folder / "03_commons.jpg")
    elif change == "gone":
        data["images"] = [r for r in data["images"] if r["file"] != "03_commons.jpg"]
        (folder / "03_commons.jpg").unlink()
    else:
        Image.effect_noise((90, 72), 99).convert("RGB").save(folder / "03_commons.jpg")
    save_credits(folder, data)
    was = {(folder / f).read_bytes(): s for f, s in states(folder).items()}
    tap(bot, button)
    now = {(folder / f).read_bytes(): s for f, s in states(folder).items()}
    changed = [b for b in now if now[b] != was[b]]
    if change in ("gone", "replaced"):
        assert changed == [] and answers(fake)[-1] == picture_set.GONE
    else:
        assert changed == [bytes_] and now[bytes_] == "off"


def test_questions_come_one_at_a_time_and_a_doubtful_licence_is_never_used(page, topic):
    bot, fake, ref = page
    folder = topic[1]
    assert next(b for b in rows(bot, fake) if b.get("style") == "primary")["text"] == "Answer 3 questions ▶"
    tap(bot, f"v2.ask:{ref}")
    text = caption(fake, shown(bot, fake))
    assert "question 1 of 3" in text and "People of today stand out" in text and "CC0" in text
    use = next(b for b in rows(bot, fake) if b["text"] == "✓ Use it")
    tap(bot, use["callback_data"])
    assert states(folder)["11_commons.jpg"] == "used" and "question 1 of 2" in caption(fake, shown(bot, fake))
    tap(bot, next(b for b in rows(bot, fake) if b["text"] == "✕ Leave it out")["callback_data"])
    assert states(folder)["12_commons.jpg"] == "off"
    text = caption(fake, shown(bot, fake))
    assert "Its licence is not in order" in text and "Author unknown" in text
    assert "✓ Use it" not in [b["text"] for b in rows(bot, fake)] and any(b.get("url") for b in rows(bot, fake))
    doubt = next(p.token for p in picture_set.pictures(folder) if p.row["file"] == "13_commons.jpg")
    tap(bot, f"v2.say:{ref}:{doubt}:use")  # a made-up answer is refused too
    assert states(folder)["13_commons.jpg"] == "licence" and "licence" in answers(fake)[-1]
    tap(bot, next(b for b in rows(bot, fake) if b["text"] == "✕ Leave it out")["callback_data"])
    # all answered
    assert "page 1 of 2" in caption(fake, shown(bot, fake)) or "page 2 of 2" in caption(fake, shown(bot, fake))


def test_use_these_takes_the_set_as_it_was_shown_and_leaves_open_questions_out(page, topic):
    bot, fake, ref = page
    folder = topic[1]
    take = next(b for b in rows(bot, fake) if b["text"] == "Use these 10 pictures")["callback_data"]
    data = load_credits(folder)
    Image.effect_noise((90, 72), 77).convert("RGB").save(folder / "30_commons.jpg")
    save_credits(folder, {**data, "images": [*data["images"], a_row("30_commons.jpg")]})  # one comes between
    tap(bot, take)
    assert load_credits(folder)["reviewed"] is False and "Look at it once more" in answers(fake)[-1]
    take = next(b for b in rows(bot, fake) if b["text"] == "Use these 11 pictures")["callback_data"]
    tap(bot, take)
    data = load_credits(folder)
    assert (
        data["reviewed"] is True and data["reviewed_by"] == "operator" and answers(fake)[-1] == "In use: 11 pictures."
    )
    assert states(folder)["11_commons.jpg"] == states(folder)["12_commons.jpg"] == "off"
    assert "✅ In use" in caption(fake, shown(bot, fake)) and "✅ In use · 11 pictures" in [
        b["text"] for b in rows(bot, fake)
    ]


def test_too_few_says_how_many_and_nothing_is_approved(page, topic):
    bot, fake, ref = page
    for n in range(1, 4):
        tap(bot, under(bot, fake, topic[1], f"{n:02d}_commons.jpg")["callback_data"])
    texts = [b["text"] for b in rows(bot, fake)]
    assert "2 too few" in texts and "🔎 Find 2 more" in texts and not any(t.startswith("Use these") for t in texts)
    tap(bot, f"v2.use:{ref}@{review_digest(topic[1])}")
    assert load_credits(topic[1])["reviewed"] is False and "too few" in answers(fake)[-1]


def test_the_page_says_what_view_each_picture_shows_and_a_tap_corrects_it(page, topic):
    """rc104: a general view goes under a sentence no picture shows; which picture is one could not be seen."""
    bot, fake, ref = page
    data = load_credits(topic[1])
    data["images"][0]["vision_review"]["reason"] = "Wide view of the whole site from outside."
    save_credits(topic[1], data)
    door = next(b for b in rows(bot, fake) if b["text"] == "👁 What each shows")
    tap(bot, door["callback_data"])
    assert under(bot, fake, topic[1], "01_commons.jpg")["text"] == "1 · the whole"
    second = under(bot, fake, topic[1], "02_commons.jpg")
    assert second["text"] == "2 · not known" and "What each picture shows" in caption(fake, shown(bot, fake))
    tap(bot, second["callback_data"])
    assert "2 shows the whole now" in answers(fake)[-1]
    assert under(bot, fake, topic[1], "02_commons.jpg")["text"] == "✎ 2 · the whole"   # still on this page
    tap(bot, under(bot, fake, topic[1], "02_commons.jpg")["callback_data"])
    assert under(bot, fake, topic[1], "02_commons.jpg")["text"] == "✎ 2 · inside"
    old = second["callback_data"]
    for bad in (old, old.rsplit(":", 1)[0], old.rsplit(":", 1)[0] + ":", old.rsplit(":", 1)[0] + ":bad"):
        tap(bot, bad)
        assert "Nothing was changed" in answers(fake)[-1]
        assert under(bot, fake, topic[1], "02_commons.jpg")["text"] == "✎ 2 · inside"
    assert states(topic[1])["02_commons.jpg"] == "used"   # the set is as it was
    tap(bot, next(b for b in rows(bot, fake) if b["text"] == "▦ On or off")["callback_data"])
    assert under(bot, fake, topic[1], "02_commons.jpg")["text"] == "✓ 2 · used"


def test_your_word_counts_over_the_checks_and_a_weak_picture_can_be_used(page, topic):
    bot, fake, ref = page
    tap(bot, f"v2.pics:{ref}:1")
    weak = under(bot, fake, topic[1], "14_commons.jpg")
    assert weak["text"] == "✕ 14 · not used"
    tap(bot, weak["callback_data"])
    # the page stays
    assert states(topic[1])["14_commons.jpg"] == "used" and "page 2 of 2" in caption(fake, shown(bot, fake))
    assert under(bot, fake, topic[1], "14_commons.jpg")["text"] == "✓ 14 · used"


def test_a_step_back_leaves_out_what_was_switched_off_and_can_bring_it_back(page, topic):
    """rc92 reads the same record: what is off is no picture of its set, and stands on its page of dropped ones."""
    bot, fake, ref = page
    tap(bot, under(bot, fake, topic[1], "03_commons.jpg")["callback_data"])
    data = load_credits(topic[1])
    assert "03_commons.jpg" not in [r["file"] for r in data["images"]]
    [row] = [r for r in data["rejected_by_review"] if r["file"] == "03_commons.jpg"]
    assert not row.get("operator_drop") and (topic[1] / row["file"]).is_file()  # what its review_dropped lists


def test_while_a_video_of_the_topic_is_made_nothing_changes(page, topic, db):
    bot, fake, ref = page
    button = under(bot, fake, topic[1], "03_commons.jpg")["callback_data"]
    db.create_run("making", topic[0]["id"])
    db.update_run("making", "producing")
    tap(bot, button)
    assert states(topic[1])["03_commons.jpg"] == "used" and answers(fake)[-1] == picture_card.MAKING
    assert "🎬 A video is being made" in [b["text"] for b in rows(bot, fake)]


def test_the_numbers_are_the_ones_every_other_message_uses(page, topic, monkeypatch):
    from src.photo_orientation import sheet_name

    bot, fake, ref = page
    tap(bot, under(bot, fake, topic[1], "02_commons.jpg")["callback_data"])
    for p in picture_set.pictures(topic[1])[:8]:
        assert sheet_name(topic[1], p.row).startswith(f"photo {p.number}, ")


def test_typed_numbers_still_work_and_mean_the_page_as_you_saw_it(page, topic, db):
    bot, fake, ref = page
    folder = topic[1]
    handler = control.make_command_handler(
        db, lambda: None, lambda *a, **k: "", assets_dir=folder.parent, pictures=bot.pictures.open
    )
    reply, _ = handler("photos", "1 drop 8 9")
    assert "Removed 2 photos" in reply and not {"08_commons.jpg", "09_commons.jpg"} & set(states(folder))
    before = states(folder)
    # the numbers moved: the page is shown first
    assert handler("photos", "1 drop 3") == ""
    assert states(folder) == before and "Look here, then send it again" in caption(fake, shown(bot, fake))
    reply, _ = handler("photos", "1 drop 3")
    assert "Removed 1 photo" in reply
    bot.pictures.open(ref)
    weak = next(p.number for p in picture_set.pictures(folder) if p.row["file"] == "14_commons.jpg")
    assert "Kept 1 photo" in handler("photos", f"1 keep {weak}")[0] and states(folder)["14_commons.jpg"] == "used"


@pytest.mark.parametrize(
    "old",
    ["imagehelp:{r}", "review:{r}", "restore:{r}", "imgcancel:{r}@abc", "imgok:{r}@abc", "imagepick:0", "reviewpick:2"],
)
def test_a_button_of_an_earlier_release_opens_the_page_and_changes_nothing(page, topic, db, old):
    bot, fake, ref = page
    before = json.dumps(load_credits(topic[1]), sort_keys=True)
    mid = fake._keep("sendMessage", {"text": "an old card"})["message_id"]
    handler = control.make_command_handler(
        db, lambda: None, lambda *a, **k: "", assets_dir=topic[1].parent, pictures=bot.pictures.open
    )
    bot._process_update(
        {
            "update_id": 5,
            "callback_query": {
                "id": "o",
                "data": old.format(r=ref),
                "from": {"id": 7},
                "message": {"message_id": mid, "chat": {"id": 100}},
            },
        },
        handler,
    )
    assert json.dumps(load_credits(topic[1]), sort_keys=True) == before
    text = caption(fake, shown(bot, fake))
    assert "🖼 <b>Pictures</b>" in text if old.endswith(("0", "2")) else "a video needs 9" in text
    if old.startswith("imgok"):
        assert "Nothing was approved" in caption(fake, shown(bot, fake))


def test_one_list_names_the_topics_that_need_you_and_any_other(page, topic, db):
    bot, fake, ref = page
    text, rows_ = control.picture_list(db, topic[1].parent)
    assert "<b>For you</b>" in text and "1 waits for you" in text and "<b>Too few pictures yet</b>" in text
    assert "look through 14, 2 ask you" in text and "none yet" in text
    assert {"text": "1", "callback_data": f"v2.pics:{ref}"} in [b for row in rows_ for b in row]
    tap(bot, next(b for b in rows(bot, fake) if b["text"].startswith("Use these"))["callback_data"])
    text, rows_ = control.picture_list(db, topic[1].parent)
    assert f"<b>1</b>. {topic[0]['title']}" not in text
    text, rows_ = control.picture_list(db, topic[1].parent, "all")
    assert f"<b>1</b>. {topic[0]['title']} · ✅ 10 in use" in text


def test_the_page_and_an_open_review_take_each_others_place(db, tmp_path, topic, monkeypatch):
    bot, fake = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, "rv")
    board = deliver(bot, db, root, payload, "rv")
    assert bot.pictures.open(topic_ref(topic[0]["id"]))
    assert board in fake.deleted and not bot.review.message() and buttons(bot, fake)
    assert db.get_approval("rv")["telegram_message_id"] is None
    bot.review.open("rv")
    # the pinned card, the review, its video
    assert len(fake.messages) == 3 and "Run #" in caption(fake, bot.review.message())


def test_a_picture_nobody_can_open_is_said_and_can_still_be_switched_off(page, topic):
    bot, fake, ref = page
    (topic[1] / "02_commons.jpg").write_bytes(b"not a picture")
    assert bot.pictures.open(ref)
    assert "Picture 2 could not be shown" in caption(fake, shown(bot, fake))
    tap(bot, under(bot, fake, topic[1], "02_commons.jpg")["callback_data"])
    assert states(topic[1])["02_commons.jpg"] == "off"


def test_nothing_offers_to_copy_a_command_for_a_picture(page):
    bot, fake, ref = page
    copied = [b["copy_text"]["text"] for b in rows(bot, fake) if "copy_text" in b]
    assert not [c for c in copied if "drop" in c or "keep" in c or "restore" in c]
    assert review_card.size(json.loads(fake.messages[shown(bot, fake)]["rich_message"])["blocks"])[2] <= 50


# ------------------------------------------------------------------ the independent review, 25 December
def test_a_second_tap_on_the_same_switch_changes_nothing(page, topic):
    bot, fake, ref = page
    button = under(bot, fake, topic[1], "03_commons.jpg")["callback_data"]
    tap(bot, button)
    assert states(topic[1])["03_commons.jpg"] == "off"
    tap(bot, button)                                                    # a slow phone, or another device
    assert states(topic[1])["03_commons.jpg"] == "off" and "not used now" in answers(fake)[-1]
    tap(bot, under(bot, fake, topic[1], "03_commons.jpg")["callback_data"])
    assert states(topic[1])["03_commons.jpg"] == "used"


@pytest.mark.parametrize("others", [9, 8])
def test_people_nobody_was_asked_about_stay_out_of_an_automatic_video_unless_it_needs_them(page, topic, monkeypatch,
                                                                                          others):
    from src import control
    from src.image_review import review_pool
    from src.visual_engine import VisualEngine
    bot, fake, ref = page
    t, folder = topic
    data = load_credits(folder)
    good = [r for r in data["images"] if r["vision_review"].get("usable") and "BY" not in r["license"]]
    asked = [r for r in good if r["vision_review"].get("people_prominent")]
    plain = [r for r in good if r not in asked][:others]
    save_credits(folder, {**data, "images": plain + asked})
    assert review_pool(t, folder)["status"] == "approved"
    engine = VisualEngine(folder.parent)
    taken = {p.name for p in engine.get_scene_sequence(t)}
    names, plain_names = {r["file"] for r in asked}, {r["file"] for r in plain}
    bot.pictures.open(ref)
    said = caption(fake, shown(bot, fake))
    assert "In use" in said and "people of today" in said and f"{others} used" in said
    if others == 9:
        assert taken == plain_names                                     # the words are true
        assert names <= {p.name for p in engine.reserve_sequence(t)}    # only where a picture would be shown twice
        assert "only if the others run short" in said and control.picture_line(folder, t)[1].startswith("✅ 9 in use")
    else:
        assert taken == plain_names | names                             # a topic that could be made stays one
        assert "8 of 9" in said and "an automatic video takes them" in said
        assert control.picture_line(folder, t)[1].startswith("✅ 10 in use")


def test_how_many_pictures_a_video_needs_is_said_in_one_place(page, topic, monkeypatch):
    from src import control, picture_card, picture_set
    bot, fake, ref = page
    for module in (picture_card, picture_set):
        monkeypatch.setattr(module, "required_photos", lambda beats=None: 20)
    monkeypatch.setattr("src.image_review.required_photos", lambda beats=None: 20)
    bot.pictures.open(ref)
    assert "a video needs 20" in caption(fake, shown(bot, fake))
    assert "of 20" in control.picture_line(topic[1], topic[0])[1]


def test_the_page_a_typed_command_opened_is_not_written_over(page, topic, db):
    """rc96 walk on Telegram: /photos and a topic drew its page, and "Done." was written over it at once."""
    bot, fake, _ = page
    handler = control.make_command_handler(
        db, lambda: None, lambda *a, **k: "", assets_dir=topic[1].parent, pictures=bot.pictures.open
    )
    bot._process_update({"update_id": 901, "message": {
        "message_id": 901, "text": "/photos 1", "chat": {"id": 100}, "from": {"id": 7, "username": "op"},
        "date": int(bot.review.clock())}}, handler)
    bot.drain()
    now = fake.messages[shown(bot, fake)]
    assert "Done." not in json.dumps(now) and any("v2.pic" in b.get("callback_data", "") for b in buttons(bot, fake))
