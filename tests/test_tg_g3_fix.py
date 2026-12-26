"""TG-G3 fix round: no handler that drops, replaces, attests or approves a photo, film clip or music track loses the
operator's data or binds a decision to bytes they did not see. Every case drives the real Telegram dispatch path
(TelegramApprovalBot._process_update with the HTTP transport stubbed) and asserts the persisted records and files."""

import hashlib
import json
from types import SimpleNamespace

import pytest
from PIL import Image

from src import credits, image_review
from src.control import make_command_handler
from src.telegram_bot import TelegramApprovalBot
from tests import test_qf172_music_removal as qf172


class Chat:
    """The bot with its HTTP transport recorded: every card it sends or edits, with its buttons."""

    def __init__(self, db, monkeypatch):
        self.bot = TelegramApprovalBot(db=db, bot_token="fixture", chat_id="11", approver_ids={"11"})
        self.cards = []
        self.update = 0

        def post(url, **kwargs):
            data = kwargs.get("data") or kwargs.get("json") or {}
            message_id = data.get("message_id") or len(self.cards) + 100
            text = data.get("text") or data.get("caption")
            if "media" in data:
                media = json.loads(data["media"]) if isinstance(data["media"], str) else data["media"]
                text = media.get("caption")
            if text and "reply_markup" in data:
                markup = data["reply_markup"]
                buttons = json.loads(markup) if isinstance(markup, str) else markup
                self.cards.append((text, buttons.get("inline_keyboard", []), message_id))
            elif text:
                self.cards.append((text, [], message_id))
            return SimpleNamespace(headers={"content-type": "application/json"}, status_code=200, ok=True,
                                   json=lambda: {"ok": True, "result": {"message_id": message_id,
                                                                        "file_path": "clip.mp4",
                                                                        "photo": [{"file_id": "x"}]}})

        monkeypatch.setattr("src.telegram_bot._post", post)

    def type(self, handler, text):
        self.update += 1
        self.bot._process_update({"update_id": self.update, "message": {
            "from": {"id": 11}, "chat": {"id": 11}, "message_id": self.update, "text": text}}, handler)
        self.bot.drain()
        return self.cards[-1] if self.cards else None

    def send_file(self, handler, caption, kind="video"):
        self.update += 1
        self.bot._process_update({"update_id": self.update, "message": {
            "from": {"id": 11}, "chat": {"id": 11}, "message_id": self.update, "caption": caption,
            kind: {"file_id": f"f{self.update}", "file_size": 1000}}}, handler)
        self.bot.drain()
        return self.cards[-1]

    def tap(self, handler, callback, message_id=7):
        self.update += 1
        self.bot._process_update({"update_id": self.update, "callback_query": {
            "id": f"cb{self.update}", "from": {"id": 11}, "data": callback,
            "message": {"message_id": message_id, "chat": {"id": 11}}}}, handler)
        self.bot.drain()
        return self.cards[-1]


def button(card, label):
    found = [b for row in card[1] for b in row if label in b["text"]]
    assert found, f"no {label!r} button on {card[0][:80]!r}: {[b['text'] for row in card[1] for b in row]}"
    return found[0]


# ---------------------------------------------------------------------------------------------------- photos
@pytest.fixture
def pictures(db, tmp_path):
    directory = tmp_path / "01_topic"
    directory.mkdir()
    rows = []
    for i in range(9):
        name = f"tile-{i + 1}.png"
        Image.new("RGB", (48, 36), (i * 24, 30, 90)).save(directory / name)
        rows.append({"file": name, "title": f"Tile {i + 1}", "license": "CC BY 4.0",
                     "source_url": f"https://example.org/photo/{i}", "artist": "Archive"})
    credits.save_credits(directory, {"reviewed": False, "images": rows})
    sent = []

    def send(path, caption, buttons):
        sent.append((path.read_bytes(), caption, buttons))
        return True

    handler = make_command_handler(db, lambda: None, lambda: "", send_photo=send, assets_dir=tmp_path)
    return directory, handler, sent


def _copied(pictures, verb="drop"):
    _, handler, sent = pictures
    handler("photos", "1 review")
    return next(b["copy_text"]["text"] for row in sent[-1][2] for b in row
                if "copy_text" in b and f" {verb} " in b["copy_text"]["text"])


def _verdict(n):
    return image_review.PhotoVerdict(index=n, shows_topic="yes", usable=True, quality=4, depiction="original",
                                     safe=True, reason="the site itself")


def test_background_screening_during_a_telegram_drop_keeps_the_drop_and_its_undo(pictures, db, monkeypatch):
    """S1: a screening that loaded the set before the operator's Drop saved the dropped row back over it, and the
    Drop's Undo then said it was unavailable."""
    directory, handler, sent = pictures
    chat = Chat(db, monkeypatch)
    command = _copied(pictures) + "2"
    dropped = directory / "tile-2.png"
    image = dropped.read_bytes()
    receipts = []

    def verdicts(topic, topic_dir, images, cross_batch=True, subjects=None):
        receipts.append(chat.type(handler, command))   # the operator drops tile 2 while the model is asked
        return {i: _verdict(i) for i in range(1, len(images) + 1)}

    monkeypatch.setattr(image_review, "_verdicts", verdicts)
    screened = image_review.screen_unchecked({"id": "01_topic", "title": "Topic 1"}, directory)
    record = credits.load_credits(directory, include_missing=True)
    assert "Removed 1 photo" in receipts[0][0]
    assert [r["file"] for r in record["images"]] == [f"tile-{i}.png" for i in (1, 3, 4, 5, 6, 7, 8, 9)]
    assert screened == 8
    assert all(r["vision_review"]["shows_topic"] == "yes" for r in record["images"])
    assert not dropped.exists()

    chat.type(handler, "/photos 1 review")   # Undo stays reachable from the reopened set's sheet too
    undo = button(receipts[0], "Undo drop")["callback_data"]
    assert [b["callback_data"] for row in sent[-1][2] for b in row if b["text"] == "Undo drop"] == [undo]
    restored = chat.tap(handler, undo)
    assert "Restored 1 photo" in restored[0]
    assert dropped.read_bytes() == image
    assert [r["file"] for r in credits.load_credits(directory)["images"]].count("tile-2.png") == 1


def test_review_pool_is_not_applied_over_a_drop_made_while_the_model_looked(pictures, db, monkeypatch):
    """The same class: the full vision review replaces the image list, so a Drop made meanwhile stands and the
    review is not applied to a set it did not see."""
    directory, handler, _ = pictures
    chat = Chat(db, monkeypatch)
    command = _copied(pictures) + "3"

    def verdicts(topic, topic_dir, images, cross_batch=True, subjects=None):
        chat.type(handler, command)
        return {i: _verdict(i) for i in range(1, len(images) + 1)}

    monkeypatch.setattr(image_review, "_verdicts", verdicts)
    summary = image_review.review_pool({"id": "01_topic", "title": "Topic 1"}, directory, force=True)
    assert summary["status"].startswith("photo set changed")
    record = credits.load_credits(directory, include_missing=True)
    assert "tile-3.png" not in [r["file"] for r in record["images"]] and not (directory / "tile-3.png").exists()
    assert credits.available_photo_drops(directory)


@pytest.mark.parametrize("sidecar", credits.PHOTO_SIDECARS)
def test_a_stale_drop_is_refused_when_one_sidecar_changes_in_place(pictures, db, monkeypatch, sidecar):
    """S2: the revision binds each sidecar's bytes, not only its name. One existing sidecar is changed in place
    (same name, same length) after the sheet was copied; the copied Drop must be refused and nothing removed."""
    directory, handler, _ = pictures
    chat = Chat(db, monkeypatch)
    for suffix in credits.PHOTO_SIDECARS:
        (directory / f"tile-2.png{suffix}").write_bytes(b"original-" + suffix.encode())
    command = _copied(pictures) + "2"
    before = credits.load_credits(directory, include_missing=True)
    files = {p.name: p.read_bytes() for p in directory.iterdir() if p.is_file() and p.suffix != ".zip"
             and p.name != credits.CONTACT_SHEET}
    target = directory / f"tile-2.png{sidecar}"
    original = target.read_bytes()
    target.write_bytes(original.replace(b"original", b"ORIGINAL"))   # same name, same length, other bytes
    assert len(target.read_bytes()) == len(original)
    files[target.name] = target.read_bytes()

    reply = chat.type(handler, command)
    assert "These photos changed" in reply[0]
    assert credits.load_credits(directory, include_missing=True) == before
    assert {name: (directory / name).read_bytes() for name in files} == files
    assert not list(directory.glob(".photo-drop-*.zip"))


def test_pictures_offers_fetch_and_upload_for_a_topic_without_a_photo_set(db, tmp_path, monkeypatch):
    """S2: a registered topic with no credit ledger opened Pictures to an error; Fetch and Upload were behind it."""
    from src import telegram_images
    # a curated search exists: Fetch can run (without one, the card offers Upload only: TG-G4 review S2-2)
    monkeypatch.setattr(telegram_images, "_image_queries", lambda: {"02_topic": {"queries": ["q"]}})
    handler = make_command_handler(db, lambda: None, lambda: "", assets_dir=tmp_path)
    chat = Chat(db, monkeypatch)
    card = chat.tap(handler, "imagehelp:02_topic")
    assert "Topic 2" in card[0] and "no fetched images" not in card[0]
    callbacks = [b.get("callback_data", "") for row in card[1] for b in row]
    assert any(c.startswith("fetchimages:02_topic") for c in callbacks)
    assert "upload:02_topic" in callbacks
    assert not any(c.startswith("review:") for c in callbacks)   # nothing to review yet
    assert sum(c == "cdash:" for c in callbacks) == 1
    typed = chat.type(handler, "/photos 2")
    assert "Topic 2" in typed[0] and any(b.get("callback_data") == "upload:02_topic" for row in typed[1] for b in row)


# ---------------------------------------------------------------------------------------------------- footage
@pytest.fixture
def clips(db, tmp_path, monkeypatch):
    """Three registered topics, each with a photo set (the earlier receiver required one), the asset root at tmp."""
    import subprocess

    from src import config
    for topic in db.list_all_topics():
        (tmp_path / topic["id"]).mkdir()
        credits.save_credits(tmp_path / topic["id"], {"reviewed": False, "images": []})
    monkeypatch.setattr(config, "ASSETS_DIR", tmp_path)
    real_run = subprocess.run

    def run(cmd, *args, **kwargs):   # ffprobe reads any upload of these fixtures as a video
        if cmd and cmd[0] == "ffprobe":
            return SimpleNamespace(returncode=0, stdout=b"video\n", stderr=b"")
        return real_run(cmd, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", run)
    handler = make_command_handler(db, lambda: None, lambda: "", assets_dir=tmp_path)
    chat = Chat(db, monkeypatch)
    upload = {"content": b"clip-one"}
    chat.bot.download_image = lambda item: upload["content"]
    return tmp_path, handler, chat, upload


def _caption(card):
    return button(card, "Copy the caption")["copy_text"]["text"]


def _clip(root, topic_id):
    folder = root / topic_id / "footage"
    movie, record = folder / "curated_footage.mp4", folder / "curated_footage.json"
    return (movie.read_bytes() if movie.exists() else None,
            json.loads(record.read_text(encoding="utf-8")) if record.exists() else None)


def test_a_saved_footage_caption_keeps_its_topic_after_the_list_is_renumbered(clips, db):
    """S1: the copied caption named the topic by its list number; after an earlier topic left the list, the same
    caption wrote another topic's clip (twice, and nothing could undo it)."""
    root, handler, chat, upload = clips
    db.drop_topic("01_topic")                       # the next topic is now #2 · Topic 2
    caption = _caption(chat.tap(handler, "cfootage:"))
    for blank, value in (("source: URL", "source: https://example.org/clip"), ("author: Name", "author: Ann"),
                         ("licence_url: URL", "licence_url: https://creativecommons.org/licenses/by/4.0/")):
        caption = caption.replace(blank, value)
    with db._conn() as conn:                        # the list is renumbered: Topic 3 is now #2
        conn.execute("DELETE FROM topics WHERE id='01_topic'")
    first = chat.send_file(handler, caption)
    again = chat.send_file(handler, caption)        # the same clip sent twice
    assert "Topic 2" in first[0] and "saved" in first[0]
    assert "nothing changed" in again[0]
    movie, record = _clip(root, "02_topic")
    assert movie == b"clip-one" and record["license"] == "CC BY 4.0"
    from src.footage import recorded_digest   # rc92: behind a mark until the clip is recorded as real
    assert recorded_digest(record) == hashlib.sha256(b"clip-one").hexdigest()
    assert _clip(root, "03_topic") == (None, None)
    undo = button(first, "Undo upload")["callback_data"]
    assert len(undo.encode()) <= 64
    assert "Removed the uploaded clip" in chat.tap(handler, undo)[0]
    assert _clip(root, "02_topic") == (None, None)


def test_a_failed_rights_write_leaves_the_previous_clip_and_licence_together(clips, db, monkeypatch):
    """S1: the movie was replaced before the rights record; when the record could not be written the new bytes sat
    under the previous clip's licence."""
    import pathlib

    from src import atomic_files
    root, handler, chat, upload = clips
    folder = root / "02_topic" / "footage"
    folder.mkdir()
    (folder / "curated_footage.mp4").write_bytes(b"old-clip")
    old = {"provider": "curated", "license": "CC0", "source_url": "https://example.org/old", "artist": "Old"}
    (folder / "curated_footage.json").write_text(json.dumps(old), encoding="utf-8")
    caption = ("/footage 02_topic | source: https://example.org/new | licence: CC BY 4.0 | "
               "licence_url: https://creativecommons.org/licenses/by/4.0/ | author: New")
    upload["content"] = b"new-clip"
    real_write_json, real_write_text = atomic_files.write_json, pathlib.Path.write_text

    def refuse(path, *args, **kwargs):
        if pathlib.Path(path).name == "curated_footage.json":
            raise OSError("rights write unavailable")
        return real_write_json(path, *args, **kwargs)

    monkeypatch.setattr(atomic_files, "write_json", refuse)
    monkeypatch.setattr(pathlib.Path, "write_text", lambda self, *a, **k: (
        refuse(self) if self.name == "curated_footage.json" else real_write_text(self, *a, **k)))
    reply = chat.send_file(handler, caption)
    assert "wasn't saved" in reply[0]
    assert _clip(root, "02_topic") == (b"old-clip", old)
    monkeypatch.setattr(atomic_files, "write_json", real_write_json)
    monkeypatch.setattr(pathlib.Path, "write_text", real_write_text)

    replaced = chat.send_file(handler, caption)
    assert "replaced the topic's earlier clip" in replaced[0]
    assert _clip(root, "02_topic")[0] == b"new-clip"
    assert "Put back the clip" in chat.tap(handler, button(replaced, "Undo upload")["callback_data"])[0]
    assert _clip(root, "02_topic") == (b"old-clip", old)
    pair = {"curated_footage.mp4", "curated_footage.json"}
    assert not [p for p in folder.iterdir() if p.is_file() and p.name not in pair]


def test_footage_ingest_skips_a_clip_whose_record_vouches_for_other_bytes(tmp_path, monkeypatch):
    """The rights record names its clip's bytes; other bytes at that path carry no licence into a video."""
    from src import config, footage, picture_qa
    folder = tmp_path / "t" / "footage"
    folder.mkdir(parents=True)
    (folder / "a.mp4").write_bytes(b"approved")
    (folder / "a.json").write_text(json.dumps({"license": "CC0", "sha256": hashlib.sha256(b"approved").hexdigest(),
                                               "source_url": "https://example.org/a"}), encoding="utf-8")
    (folder / "b.mp4").write_bytes(b"replaced later")
    (folder / "b.json").write_text(json.dumps({"license": "CC0", "sha256": hashlib.sha256(b"approved").hexdigest(),
                                               "source_url": "https://example.org/b"}), encoding="utf-8")
    monkeypatch.setattr(config, "ASSETS_DIR", tmp_path)
    monkeypatch.setattr(footage, "probe", lambda p: {"duration": 9.0, "width": 640, "height": 480})
    monkeypatch.setattr(footage, "make_segment", lambda src, info, out: out.write_bytes(src.read_bytes()) and out)
    monkeypatch.setattr(picture_qa, "ingest_problems", lambda clip: [])
    _, records = footage.get_curated_footage("t", tmp_path / "work")
    assert [r["source_url"] for r in records] == ["https://example.org/a"]


# ---------------------------------------------------------------------------------------------------- archive film
def _film(folder, name, colour):
    clip = folder / f"{name}.mp4"
    clip.write_bytes(f"film {name}".encode())
    clip.with_suffix(".json").write_text(json.dumps({
        "id": name, "title": f"Film {name}", "license": "CC0", "source_url": f"https://example.org/{name}",
        "license_url": "https://creativecommons.org/publicdomain/zero/1.0/", "provider": "Archive"}), encoding="utf-8")
    Image.new("RGB", (80, 60), colour).save(clip.with_suffix(".jpg"))
    return clip


def _snapshot(folder):
    return {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file()}


def test_archive_drop_can_be_undone_from_the_reopened_sheet_after_a_restart(db, tmp_path, monkeypatch):
    """S1: Drop deleted the film's movie, still and rights record; after a restart the reopened sheet offered no
    way back."""
    pending = tmp_path / "01_topic" / "footage" / "pending"
    pending.mkdir(parents=True)
    _film(pending, "01_A", "red")
    _film(pending, "02_B", "blue")
    before = _snapshot(pending)
    chat = Chat(db, monkeypatch)
    handler = make_command_handler(db, lambda: None, lambda: "", assets_dir=tmp_path, send_photo=chat.bot.send_photo)
    sheet = chat.type(handler, "/footage 1")
    drop = button(sheet, "Copy Drop 1")["copy_text"]["text"]
    dropped = chat.type(handler, drop)
    assert "Dropped: Film 01_A" in dropped[0] and not (pending / "01_A.mp4").exists()

    chat = Chat(db, monkeypatch)                      # a restart: a new bot and handler over the same folders
    handler = make_command_handler(db, lambda: None, lambda: "", assets_dir=tmp_path, send_photo=chat.bot.send_photo)
    reopened = chat.type(handler, "/footage 1")
    undo = button(reopened, "Undo drop")
    assert len(undo["text"]) <= 28 and len(undo["callback_data"].encode()) <= 64
    assert sum(b.get("callback_data") == "cdash:" for row in reopened[1] for b in row) == 1
    restored = chat.tap(handler, undo["callback_data"])
    assert "Back on the sheet: Film 01_A" in restored[0]
    assert _snapshot(pending) == before
    decisions = json.loads((pending.parent / "decisions.json").read_text(encoding="utf-8"))
    assert "01_A" not in decisions
    assert "This decision can no longer be undone" in chat.tap(handler, undo["callback_data"])[0]
    assert _snapshot(pending) == before
    use = button(chat.type(handler, "/footage 1"), "Copy Use 1")["copy_text"]["text"]
    chat.type(handler, use)                           # the restored film is a normal candidate again
    record = json.loads((pending.parent / "A.json").read_text(encoding="utf-8"))
    from src.footage import recorded_digest
    assert recorded_digest(record) == hashlib.sha256(b"film 01_A").hexdigest()


# ---------------------------------------------------------------------------------------------------- music
# The music rows' fixtures: a pending library row with its audio, and taps through the real dispatch, recorded.
track, music_tap = qf172.track, qf172.tap


@pytest.mark.parametrize("change", ["other audio", "audio gone", "other rights"])
def test_music_keep_and_remove_decide_only_the_track_the_card_played(track, music_tap, change):
    """S1: Keep approved a different file put at the same path after the card was shown, and approved a track whose
    audio was gone."""
    from src import music
    row, path = track
    _, card = music_tap("mreview:")
    if change == "other audio":
        path.write_bytes(b"ID3 a different recording")
    elif change == "audio gone":
        path.unlink()
    else:
        tracks = music.load_library(False)
        tracks[0]["license"] = "cc-by-nc"
        music.save_library(tracks)
    for label in ("✅ Keep Track", "🗑 Remove Track"):
        text, _ = music_tap(card[label])
        assert "nothing was decided" in text
    pending, = music.load_library(False)
    assert not pending.get("reviewed")
    assert not (music.MUSIC_DIR / ".removed").is_dir() or not list((music.MUSIC_DIR / ".removed").iterdir())
    if change == "other audio":
        assert path.read_bytes() == b"ID3 a different recording"
    if change != "audio gone":
        _, fresh = music_tap("mreview:")           # the new card names the current track and can decide it
        assert fresh["✅ Keep Track"] != card["✅ Keep Track"]
        assert "Kept" in music_tap(fresh["✅ Keep Track"])[0]
        assert music.load_library(False)[0]["reviewed"] is True


def test_music_keep_on_the_second_of_two_legacy_rows_keeps_that_row(track, music_tap):
    """S1: two rows from before review keys shared one path-derived key; Keep on the second card approved the
    first. Each waiting row now gets its own key before its card is shown."""
    from src import music
    row, path = track
    second = dict(row, title="Second Take", source_url="https://example.org/second")
    music.save_library([row, second])
    _, first_card = music_tap("mreview:")
    text, second_card = music_tap(first_card["⏭ Next Track"])
    assert "Second Take" in text
    assert "Kept “Second Take”" in music_tap(second_card["✅ Keep Track"])[0]
    rows = music.load_library(False)
    assert [(t["title"], bool(t.get("reviewed"))) for t in rows] == [("Quiet Strings", False), ("Second Take", True)]
    assert len({t["review_key"] for t in rows}) == 2 and path.is_file()


# ---------------------------------------------------------------------------------------------------- round 2
def _offline_row(directory):
    """A photo whose file this host does not have yet (copied later): its credit must survive every writer."""
    row = {"file": "offline.png", "title": "Held off disk", "license": "CC BY 4.0", "artist": "Archive",
           "source_url": "https://example.org/photo/offline"}
    data = credits.load_credits(directory, include_missing=True)
    data["images"].insert(1, row)
    credits.save_credits(directory, data)
    return row


def _sheet_button(pictures, label):
    _, handler, sent = pictures
    handler("photos", "1 review")
    return next(b for row in sent[-1][2] for b in row if b["text"] == label)


def test_approve_and_a_background_fetch_keep_an_offline_photos_credit(pictures, db, monkeypatch):
    """Approve (a Telegram tap) and the fetcher's pass read only the photos present here and wrote the record back
    without the others: a photo not yet copied to this host lost its credit for good."""
    from scripts import fetch_commons_images as fetch
    directory, handler, _ = pictures
    row = _offline_row(directory)
    chat = Chat(db, monkeypatch)
    approved = chat.tap(handler, _sheet_button(pictures, "✅ Approve")["callback_data"])
    assert "Approved" in approved[0]
    assert row in credits.load_credits(directory, include_missing=True)["images"]
    fetch._fetch_pass({"id": "01_topic", "title": "Topic 1"}, {}, 9, directory.parent)
    assert row in credits.load_credits(directory, include_missing=True)["images"]
    Image.new("RGB", (48, 36), (1, 2, 3)).save(directory / "offline.png")   # the file arrives
    assert "offline.png" in [r["file"] for r in credits.load_credits(directory)["images"]]


def test_a_drop_tapped_during_a_background_fetch_is_refused_not_saved_over(pictures, db, monkeypatch):
    """The fetcher read the record, the operator dropped a photo, and the fetcher's next save put the dropped row
    back without its file. The fetch now holds the pool's writer lock for its pass, and the Drop says so."""
    from scripts import fetch_commons_images as fetch
    from src import photo_pool
    directory, handler, _ = pictures
    chat = Chat(db, monkeypatch)
    command = _copied(pictures) + "2"
    replies, refresh = [], photo_pool.refresh

    def refresh_during_fetch(topic_dir, images):
        if not replies:
            replies.append(chat.type(handler, command))   # the operator's Drop lands mid-fetch
        return refresh(topic_dir, images)

    monkeypatch.setattr(photo_pool, "refresh", refresh_during_fetch)
    fetch._fetch_pass({"id": "01_topic", "title": "Topic 1"}, {}, 9, directory.parent)
    record = [r["file"] for r in credits.load_credits(directory, include_missing=True)["images"]]
    assert sorted(record) == sorted(p.name for p in directory.glob("tile-*.png"))   # every row has its file
    assert "photo fetch or check for this topic is running" in replies[0][0] and "open the set again" in replies[0][0]
    assert (directory / "tile-2.png").is_file()
    monkeypatch.setattr(photo_pool, "refresh", refresh)
    assert "Removed 1 photo" in chat.type(handler, _copied(pictures) + "2")[0]   # after the fetch, it applies


def _tile_number(pictures, name):
    """The number the current sheet shows for a photo file."""
    directory = pictures[0]
    shown = credits.sheet_order(directory, credits.load_credits(directory)["images"])
    return str([row["file"] for row in shown].index(name) + 1)


def test_undoing_two_drops_oldest_first_restores_the_original_order(pictures, db, monkeypatch):
    """Two valid Undo receipts used oldest first put two surviving photos in each other's place."""
    directory, handler, _ = pictures
    chat = Chat(db, monkeypatch)
    original = [r["file"] for r in credits.load_credits(directory)["images"]]
    first = chat.type(handler, _copied(pictures) + _tile_number(pictures, "tile-2.png"))
    second = chat.type(handler, _copied(pictures) + _tile_number(pictures, "tile-4.png"))
    assert "Removed 1 photo" in first[0] and "Removed 1 photo" in second[0]
    for receipt in (first, second):
        assert "Restored 1 photo" in chat.tap(handler, button(receipt, "Undo drop")["callback_data"])[0]
    assert [r["file"] for r in credits.load_credits(directory)["images"]] == original


def test_one_unreadable_photo_does_not_block_its_sheet(pictures, db, monkeypatch):
    """A truncated file raised while the sheet was drawn, and no sheet was sent: the other photos could not be
    reviewed. The sheet is sent with that tile named, and the tile can be dropped."""
    directory, handler, sent = pictures
    chat = Chat(db, monkeypatch)
    (directory / "tile-5.png").write_bytes((directory / "tile-5.png").read_bytes()[:40])   # truncated
    before = len(sent)
    chat.type(handler, "/photos 1 review")
    assert len(sent) == before + 1                     # the sheet went out, naming the bad tile
    # named as /photos names it, never by its file (r5 item 6: a file's number is not its sheet number)
    assert f"Cannot be opened: photo {_tile_number(pictures, 'tile-5.png')}, " in sent[-1][1]
    assert "tile-5.png" not in sent[-1][1]
    with Image.open(directory / credits.CONTACT_SHEET) as drawn:
        assert drawn.size[0] > 0
    number = _tile_number(pictures, "tile-5.png")
    assert "Removed 1 photo" in chat.type(handler, _copied(pictures) + number)[0]
    assert not (directory / "tile-5.png").exists()
    assert len(credits.load_credits(directory)["images"]) == 8


def test_a_music_download_whose_library_write_failed_can_be_retried(tmp_path, monkeypatch):
    """A failed library save left the new audio file and no row; retrying the same download raised
    FileExistsError for good."""
    from src import music
    monkeypatch.setattr(music, "MUSIC_DIR", tmp_path)
    monkeypatch.setattr(music, "LIBRARY", tmp_path / "library.json")
    music.save_library([])
    track = {"file": "epic/new.mp3", "title": "New", "creator": "Ensemble", "license": "cc0", "mood": "epic",
             "source_url": "https://example.org/new", "duration_ms": 60000, "reviewed": False}
    save = music.save_library

    def fail(_):
        raise OSError("library write failed")

    monkeypatch.setattr(music, "save_library", fail)
    with pytest.raises(OSError):
        music.register_download(track, b"ID3 new")
    assert not (tmp_path / "epic" / "new.mp3").exists()
    monkeypatch.setattr(music, "save_library", save)
    assert music.register_download(track, b"ID3 new") is True
    assert [t["file"] for t in music.load_library(False)] == ["epic/new.mp3"]


@pytest.mark.parametrize("shape", ["list", "dict"])
def test_every_pool_reader_reads_a_legacy_list_shaped_record(tmp_path, shape):
    """The record's legacy bare-list shape: load_credits and ai_label found the photo's credit, video QA
    and the scene planner did not (the planner raised on .get). One reader (credits.pool_images) serves them all."""
    from src import ai_label, multi_format, scene_planner, video_qa
    folder = tmp_path / "pool"
    folder.mkdir()
    Image.new("RGB", (48, 36)).save(folder / "a.png")
    row = {"file": "a.png", "title": "A", "license": "CC BY 4.0", "artist": "Archive", "year": 1500,
           "source_url": "https://example.org/a"}
    (folder / "credits.json").write_text(json.dumps([row] if shape == "list" else {"images": [row]}),
                                         encoding="utf-8")
    scene_planner._folder_credits.cache_clear()
    assert credits.load_credits(folder)["images"] == [row]
    assert video_qa._photo_record(folder / "a.png") == row
    assert scene_planner._folder_credits(str(folder)) == (row,)
    assert ai_label._credited(folder / "a.png") and multi_format.photo_credit(folder / "a.png") == row


def _films(db, tmp_path, monkeypatch, *names):
    pending = tmp_path / "01_topic" / "footage" / "pending"
    pending.mkdir(parents=True)
    for i, name in enumerate(names):
        _film(pending, name, (40 * i, 90, 160))
    chat = Chat(db, monkeypatch)
    handler = make_command_handler(db, lambda: None, lambda: "", assets_dir=tmp_path, send_photo=chat.bot.send_photo)
    return pending, chat, handler


def test_a_film_use_can_be_reversed_and_the_reversal_is_logged(db, tmp_path, monkeypatch):
    """A Use could not be taken back. Its Undo puts the film's own files back on the sheet, removes the attestation
    and writes the reversal to the folder's audit log."""
    pending, chat, handler = _films(db, tmp_path, monkeypatch, "01_A", "02_B")
    before = _snapshot(pending)
    chat.type(handler, button(chat.type(handler, "/footage 1"), "Copy Use 1")["copy_text"]["text"])
    assert (pending.parent / "A.mp4").is_file() and (pending.parent / "A.json").is_file()
    undo = button(chat.type(handler, "/footage 1"), "Undo use")
    assert len(undo["text"]) <= 28 and len(undo["callback_data"].encode()) <= 64
    assert "Back on the sheet: Film 01_A" in chat.tap(handler, undo["callback_data"])[0]
    assert _snapshot(pending) == before
    assert not list(pending.parent.glob("A.*"))
    log = [json.loads(line) for line in (pending.parent / "reversals.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [(e["film"], e["reversed"], e["file"]) for e in log] == [("01_A", "use", "A.mp4")]
    assert "01_A" not in json.loads((pending.parent / "decisions.json").read_text(encoding="utf-8"))


def test_a_film_named_like_the_journal_is_used_under_another_name(db, tmp_path, monkeypatch):
    """A fresh film named 01_decisions.mp4 was given decisions.mp4, whose rights record is the journal itself:
    Use failed and every reopen replayed the error."""
    pending, chat, handler = _films(db, tmp_path, monkeypatch, "01_decisions")
    reply = chat.type(handler, button(chat.type(handler, "/footage 1"), "Copy Use 1")["copy_text"]["text"])
    assert "In use: Film 01_decisions" in reply[0]
    journal = json.loads((pending.parent / "decisions.json").read_text(encoding="utf-8"))
    assert journal == {"01_decisions": "used"}
    assert [p.name for p in pending.parent.glob("*.mp4")] == ["decisions-2.mp4"]
    assert "Waiting for you" not in chat.type(handler, "/footage 1")[0]


def test_two_offers_of_one_archive_record_are_each_decided(db, tmp_path, monkeypatch):
    """Two offers sharing an archive ID: after one was used, Use and Drop on the other returned nothing, for good.
    One incomplete record beside a healthy film raised for the whole sheet."""
    pending, chat, handler = _films(db, tmp_path, monkeypatch, "01_A", "02_A")
    record = json.loads((pending / "02_A.json").read_text(encoding="utf-8"))
    (pending / "02_A.json").write_text(json.dumps({**record, "id": "01_A"}), encoding="utf-8")
    chat.type(handler, button(chat.type(handler, "/footage 1"), "Copy Use 1")["copy_text"]["text"])
    dropped = chat.type(handler, button(chat.type(handler, "/footage 1"), "Copy Drop 1")["copy_text"]["text"])
    assert "Dropped: Film 02_A" in dropped[0] and not (pending / "02_A.mp4").exists()
    _film(pending, "03_C", "green")
    _film(pending, "04_D", "white")
    (pending / "03_C.json").write_text(json.dumps({"id": "03_C", "title": "Film 03_C"}), encoding="utf-8")
    sheet = chat.type(handler, "/footage 1")
    assert "held: its record has no license, source_url" in sheet[0]
    labels = [b["text"] for row in sheet[1] for b in row]
    assert "Copy Use 1" not in labels and "Copy Drop 1" in labels and "Copy Use 2" in labels
    assert "In use: Film 04_D" in chat.type(handler, button(sheet, "Copy Use 2")["copy_text"]["text"])[0]


def test_returning_to_the_same_film_page_reuses_the_uploaded_sheet(db, tmp_path, monkeypatch):
    """S3: an identical in-panel film sheet uploaded its bytes again on every return to the page."""
    pending, chat, handler = _films(db, tmp_path, monkeypatch, "01_A", "02_B")
    uploads = []
    post = __import__("src.telegram_bot", fromlist=["_post"])._post

    def counting(url, **kwargs):
        if url.endswith(("sendPhoto", "editMessageMedia")):
            uploads.append((url.rsplit("/", 1)[-1], bool(kwargs.get("files"))))
        return post(url, **kwargs)

    monkeypatch.setattr("src.telegram_bot._post", counting)
    for _ in range(3):
        chat.tap(handler, "filmlist:01_topic")
    assert [u for u in uploads if u[0] == "editMessageMedia"] == [("editMessageMedia", True),
                                                                   ("editMessageMedia", False),
                                                                   ("editMessageMedia", False)]


def test_an_old_music_card_answers_with_the_current_card_ready_to_decide(track, music_tap):
    """A Keep or Remove from a card sent before decisions named their track is refused, and the same answer is the
    track's current card: one tap decides it, never a dead end."""
    from src import music
    row, path = track
    legacy = "mkeep:" + music.track_key(row)            # what a card from the earlier release carries
    text, buttons = music_tap(legacy)
    assert "nothing was decided" in text and "current card is below" in text and "Quiet Strings" in text
    assert not music.load_library(False)[0].get("reviewed")
    assert "Kept “Quiet Strings”" in music_tap(buttons["✅ Keep Track"])[0]
    assert music.load_library(False)[0]["reviewed"] is True and path.is_file()


# ---------------------------------------------------------------------------------------------------- round 3
def _hold(directory, tmp_path, seconds, add_after=None):
    """Another process (a fetch) holds the pool's writer lock; returns it once it does."""
    import subprocess
    import sys
    import time
    from pathlib import Path
    flag = tmp_path / f"held-{time.time_ns()}"
    args = [sys.executable, str(Path(__file__).with_name("pool_holder.py")), str(Path(__file__).resolve().parents[1]),
            str(directory), str(flag), str(seconds)] + ([str(add_after)] if add_after is not None else [])
    proc = subprocess.Popen(args)
    deadline = time.time() + 120
    while not flag.exists() and time.time() < deadline:
        time.sleep(0.05)
    assert flag.exists(), "the holder never got the lock"
    return proc


def _release(proc):
    proc.kill()
    proc.wait()


def test_putting_a_photo_upright_never_undoes_a_drop_made_while_it_downloaded(pictures, db, monkeypatch):
    """R1: put_upright (every run start) read the record, downloaded, and wrote the whole record back: a Drop made
    during the download came back as a row without its file, and its Undo was lost."""
    from src import commons, photo_orientation
    directory, handler, _ = pictures
    data = credits.load_credits(directory)
    for row in data["images"]:
        if row["file"] == "tile-5.png":
            row.update(width=36, height=48, download_url="https://example.org/upright.jpg")   # stored turned over
    credits.save_credits(directory, data)
    chat = Chat(db, monkeypatch)
    command = _copied(pictures) + _tile_number(pictures, "tile-3.png")
    receipts = []

    def download(url, dest, *a, **k):
        receipts.append(chat.type(handler, command))     # the operator drops tile 3 while the photo downloads
        Image.new("RGB", (36, 48), (1, 1, 1)).save(dest)
        return 36, 48

    monkeypatch.setattr(commons, "download_jpeg", download)
    done, still = photo_orientation.put_upright(directory)
    record = credits.load_credits(directory, include_missing=True)["images"]
    assert "Removed 1 photo" in receipts[0][0] and not still and "fetched again upright" in done[0]
    assert not [r["file"] for r in record if not (directory / r["file"]).exists()]   # no row without its file
    assert "tile-5.png" in [r["file"] for r in record] and "tile-3.png" not in [r["file"] for r in record]
    assert "Restored 1 photo" in chat.tap(handler, button(receipts[0], "Undo drop")["callback_data"])[0]


def test_approve_never_approves_photos_a_fetch_added_while_the_tap_waited(pictures, db, monkeypatch, tmp_path):
    """R2: the sheet's digest was compared before approve_set waited for the lock; a fetch that finished during the
    wait was approved unseen."""
    directory, handler, _ = pictures
    chat = Chat(db, monkeypatch)
    approve = _sheet_button(pictures, "✅ Approve")["callback_data"]
    proc = _hold(directory, tmp_path, 2.0, add_after=0.5)    # adds a photo at 0.5 s, releases at 2 s
    reply = chat.tap(handler, approve)
    proc.wait()
    data = credits.load_credits(directory, include_missing=True)
    assert "Images changed since this review" in reply[0] and not data.get("reviewed")
    assert "fetched-new.png" in [r["file"] for r in data["images"]]
    assert any(b["text"] == "← Topic pictures" for row in reply[1] for b in row)


def test_a_busy_approve_says_so_and_keeps_its_way_back(pictures, db, monkeypatch, tmp_path):
    """R7: a busy Approve lost "← Topic pictures"; R4: it says what happens, not "try again shortly"."""
    directory, handler, _ = pictures
    chat = Chat(db, monkeypatch)
    approve = _sheet_button(pictures, "✅ Approve")["callback_data"]
    proc = _hold(directory, tmp_path, 60)
    try:
        reply = chat.tap(handler, approve)
    finally:
        _release(proc)
    assert "Nothing was approved" in reply[0] and "try again" not in reply[0].lower()
    assert any(b["text"] == "← Topic pictures" for row in reply[1] for b in row)
    assert not credits.load_credits(directory).get("reviewed")


def test_a_run_passes_over_a_topic_whose_photos_are_being_fetched(pictures, monkeypatch, tmp_path):
    """R3: PoolBusy escaped ensure_pool and failed the scheduled run's topic selection; a fetch that did not run
    was recorded as made."""
    import importlib

    from src import asset_pipeline
    ap = importlib.reload(asset_pipeline)   # the conftest stubs ensure_pool
    directory, _, _ = pictures
    for f in directory.glob("tile-*"):
        f.unlink()
    credits.save_credits(directory, {"reviewed": False, "images": []})   # a short automatic pool
    monkeypatch.setattr(ap.subprocess, "run",
                        lambda *a, **k: SimpleNamespace(returncode=credits.POOL_BUSY_EXIT, stderr="busy"))
    monkeypatch.setattr(image_review, "review_pool", lambda *a, **k: {"status": "held", "kept": 0})
    skipped = []
    proc = _hold(directory, tmp_path, 60)
    try:
        assert ap.first_ready([{"id": "01_topic", "title": "Topic 1"}], directory.parent, skipped) is None
    finally:
        _release(proc)
    assert "being fetched or checked" in skipped[0][1]
    assert not credits.load_credits(directory).get("pool_fetched_at")   # the failed fetch is not recorded


def test_an_undo_tapped_during_a_fetch_is_kept_and_runs_when_it_ends(pictures, db, monkeypatch, tmp_path):
    """R4: the busy Undo was refused, and behind a fetch longer than its window the drop became permanent."""
    import time
    directory, _, _ = pictures
    said = []
    handler = make_command_handler(db, lambda: None, lambda: "", assets_dir=tmp_path,
                                   send_photo=lambda *a, **k: True, send_message=lambda text, b=None: said.append(text))
    chat = Chat(db, monkeypatch)
    receipt = chat.type(handler, _copied(pictures) + "2")
    undo = button(receipt, "Undo drop")["callback_data"]
    proc = _hold(directory, tmp_path, 60)
    try:
        kept = chat.tap(handler, undo)
        assert "Your Undo is kept" in kept[0] and not (directory / "tile-2.png").exists()
    finally:
        _release(proc)
    deadline = time.time() + 90
    while not said and time.time() < deadline:
        time.sleep(0.2)
    assert said and "Restored 1 photo" in said[0]
    assert (directory / "tile-2.png").is_file()


def test_an_undo_kept_inside_its_window_is_honoured_after_the_window(pictures, db, monkeypatch, tmp_path):
    """R4: a kept Undo survives its window (e.g. the bot restarted before running it): the next tap restores."""
    import time

    directory, handler, _ = pictures
    chat = Chat(db, monkeypatch)
    receipt = chat.type(handler, _copied(pictures) + "2")
    undo = button(receipt, "Undo drop")["callback_data"]
    back = _bot_stops_before_its_kept_undo_runs(monkeypatch)   # its background run never happens here
    proc = _hold(directory, tmp_path, 60)
    try:
        assert "Your Undo is kept" in chat.tap(handler, undo)[0]
    finally:
        _release(proc)
    back()
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 11 * 60)   # the fetch outlasted the window
    restarted = make_command_handler(db, lambda: None, lambda: "", assets_dir=tmp_path)   # the bot's next process
    assert "Restored 1 photo" in chat.tap(restarted, undo)[0]
    assert (directory / "tile-2.png").is_file()


def test_busy_drop_and_keep_say_what_happens(pictures, db, monkeypatch, tmp_path):
    """R4: a copied Drop or Keep is stale once the fetch adds photos: the refusal says to copy a new command."""
    directory, handler, _ = pictures
    chat = Chat(db, monkeypatch)
    drop, keep = _copied(pictures) + "2", _copied(pictures, "keep") + "3"
    proc = _hold(directory, tmp_path, 60)
    try:
        replies = [chat.type(handler, drop), chat.type(handler, keep)]
    finally:
        _release(proc)
    for reply in replies:
        assert "Nothing was changed" in reply[0] and "copy a new command" in reply[0]
        assert "try again" not in reply[0].lower()
        assert any(b["text"] == "Open current set" for row in reply[1] for b in row)
    assert (directory / "tile-2.png").is_file()
    assert not any(r.get("operator_keep") for r in credits.load_credits(directory)["images"])


def test_a_redrawn_cover_is_uploaded_again_not_reused_from_an_older_upload(db, monkeypatch, tmp_path):
    """R5: the S3 reuse sent an older cached file id for a key that names a slot, not the bytes."""
    from src.credits import sha256_file
    chat = Chat(db, monkeypatch)
    uploads = []
    post = __import__("src.telegram_bot", fromlist=["_post"])._post

    def counting(url, **kwargs):
        if url.endswith("editMessageMedia"):
            uploads.append((json.loads(kwargs["data"]["media"])["media"], bool(kwargs.get("files"))))
        return post(url, **kwargs)

    monkeypatch.setattr("src.telegram_bot._post", counting)
    cover = tmp_path / "cover_a.jpg"
    Image.new("RGB", (40, 30), (9, 9, 9)).save(cover)
    db.set_cached_telegram_media("cover:run_x:a", "OLD-FILE-ID")
    Image.new("RGB", (40, 30), (250, 0, 0)).save(cover)       # the cover was redrawn under the same slot
    chat.bot.edit_message_media(5, cover, "Cover", [[]], "cover:run_x:a")
    assert uploads[-1] == ("attach://photo_file", True)
    keyed = f"cover:run_x:a:{sha256_file(cover)}"            # a content key: the same bytes are reused
    db.set_cached_telegram_media(keyed, "SAME-BYTES-ID")
    chat.bot.edit_message_media(5, cover, "Cover", [[]], keyed)
    assert uploads[-1] == ("SAME-BYTES-ID", False)


def test_an_upload_refused_as_busy_leaves_no_file(pictures, db, monkeypatch, tmp_path):
    """R6: the caption upload refused as busy left telegram_<id>.jpg in the pool with no record."""
    import io

    from src import config
    directory, handler, _ = pictures
    monkeypatch.setattr(config, "ASSETS_DIR", directory.parent)
    chat = Chat(db, monkeypatch)
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), (5, 200, 5)).save(buf, "JPEG")
    chat.bot.download_image = lambda item: buf.getvalue()
    before = {p.name for p in directory.iterdir() if p.is_file()}
    caption = ("/photos 1 | source: https://example.org/p | licence: CC BY 4.0 | "
               "licence_url: https://creativecommons.org/licenses/by/4.0/ | author: Someone")
    proc = _hold(directory, tmp_path, 60)
    try:
        chat.update += 1
        chat.bot._process_update({"update_id": chat.update, "message": {
            "from": {"id": 11}, "chat": {"id": 11}, "message_id": chat.update, "caption": caption,
            "photo": [{"file_id": "p1", "file_size": 1000}]}}, handler)
        chat.bot.drain()
    finally:
        _release(proc)
    assert "Nothing was saved" in chat.cards[-1][0]
    assert {p.name for p in directory.iterdir() if p.is_file()} - before == set()


def test_film_undo_buttons_tell_similar_titles_apart(db, tmp_path, monkeypatch):
    """R8: titles were cut to 12 characters, so two "Panorama of…" drops showed the same Undo button."""
    pending, chat, handler = _films(db, tmp_path, monkeypatch, "01_A", "02_B")
    for name, title in (("01_A", "Panorama of Rome 1920"), ("02_B", "Panorama of Rome 1935")):
        record = json.loads((pending / f"{name}.json").read_text(encoding="utf-8"))
        (pending / f"{name}.json").write_text(json.dumps({**record, "title": title}), encoding="utf-8")
    for _ in range(2):
        chat.type(handler, button(chat.type(handler, "/footage 1"), "Copy Drop 1")["copy_text"]["text"])
    sheet = chat.type(handler, "/footage 1")
    labels = [b["text"] for row in sheet[1] for b in row if b["text"].startswith("↩️ Undo")]
    assert len(labels) == 2 and len(set(labels)) == 2 and all(len(label) <= 28 for label in labels)
    assert {label[-4:] for label in labels} == {"1920", "1935"}


def test_the_photo_undo_button_fits_telegram_at_the_longest_topic_reference(tmp_path, monkeypatch):
    """The Undo callback was exactly 64 bytes with a 21-character topic reference; it is now under the limit."""
    from src.db import PipelineDatabase
    long_id = "a_topic_with_a_long_identifier_for_its_reference"
    bank = tmp_path / "bank.json"
    bank.write_text(json.dumps({"topics": [{"id": long_id, "title": "Long", "hook": "h",
                                            "location": {"name": "X", "country": "Y"}}]}), encoding="utf-8")
    db = PipelineDatabase(db_path=tmp_path / "long.db", topic_bank_file=bank)
    assets = tmp_path / "assets"
    directory = assets / long_id
    directory.mkdir(parents=True)
    rows = []
    for i in range(6):
        Image.new("RGB", (48, 36), (i * 30, 30, 90)).save(directory / f"tile-{i + 1}.png")
        rows.append({"file": f"tile-{i + 1}.png", "title": f"Tile {i + 1}", "license": "CC BY 4.0",
                     "source_url": f"https://example.org/l/{i}", "artist": "Archive"})
    credits.save_credits(directory, {"reviewed": False, "images": rows})
    sent = []
    handler = make_command_handler(db, lambda: None, lambda: "", assets_dir=assets,
                                   send_photo=lambda path, caption, buttons, **k: sent.append(buttons) or True)
    chat = Chat(db, monkeypatch)
    chat.type(handler, "/photos 1 review")
    drop = next(b["copy_text"]["text"] for row in sent[-1] for b in row
                if "copy_text" in b and " drop " in b["copy_text"]["text"])
    receipt = chat.type(handler, drop + "2")
    undo = button(receipt, "Undo drop")["callback_data"]
    assert len(undo.split(":", 1)[1].split("@")[0]) == 21 and len(undo.encode()) < 64
    assert "Restored 1 photo" in chat.tap(handler, undo)[0]


@pytest.mark.parametrize("kind", ["film use", "footage upload"])
def test_an_undo_tapped_while_the_topic_is_producing_is_kept_and_runs_after(db, tmp_path, monkeypatch, kind):
    """R4 for film and footage: their Undo was refused while a video of the topic was made ("producing run"), and
    lapsed if the run outlasted its window. It is kept and runs when the run ends, with the outcome said."""
    import time as clock

    from src import control
    monkeypatch.setattr(control, "UNDO_POLL_SECONDS", 0.05)
    said = []
    *_, before = _kept_while_producing(db, tmp_path, monkeypatch, kind, said)   # inside its window, while producing
    assert not said
    real = clock.time
    monkeypatch.setattr(clock, "time", lambda: real() + 11 * 60)   # the run outlasts the Undo window
    with db._conn() as conn:
        conn.execute("UPDATE runs SET status='simulated' WHERE run_id='run_p'")
    deadline = real() + 30
    while not said and real() < deadline:
        clock.sleep(0.05)
    assert said, "the kept Undo never ran"
    if kind == "film use":
        assert "Back on the sheet: Film 01_A" in said[0]
        assert _snapshot(tmp_path / "01_topic" / "footage" / "pending") == before
    else:
        assert "Removed the uploaded clip" in said[0]
        assert not (tmp_path / "01_topic" / "footage" / "curated_footage.mp4").exists()


# ---------------------------------------------------------------------------------------------------- round 4
def _bot_stops_before_its_kept_undo_runs(monkeypatch):
    """The kept Undo's waiter never runs in this process, as when the bot restarts first (its thread dies)."""
    import threading

    from src import control

    class Never:
        def __init__(self, *args, **kwargs):
            pass

        def start(self):
            pass

    monkeypatch.setattr(control, "threading", SimpleNamespace(Thread=Never, Lock=threading.Lock))
    return lambda: monkeypatch.setattr(control, "threading", threading)


def _restart(db, tmp_path, said, **kwargs):
    """A new bot process over the same folders: what main.py runs at its start (handler.resume_kept_undos)."""
    handler = make_command_handler(db, lambda: None, lambda: "", assets_dir=tmp_path,
                                   send_message=lambda text, b=None: said.append((text, b or [])), **kwargs)
    getattr(handler, "resume_kept_undos", lambda: 0)()
    return handler


def _wait_for(said, count=1, seconds=60):
    import time
    deadline = time.time() + seconds
    while len(said) < count and time.time() < deadline:
        time.sleep(0.1)


def _later(monkeypatch, seconds):
    import time
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + seconds)


def _kept_photo_undo(pictures, db, monkeypatch, tmp_path, handler=None):
    """Drop photo 2, then tap its Undo while a fetch holds the set: the Undo is kept."""
    directory, fixture_handler, _ = pictures
    handler = handler or fixture_handler
    chat = Chat(db, monkeypatch)
    undo = button(chat.type(handler, _copied(pictures) + "2"), "Undo drop")["callback_data"]
    proc = _hold(directory, tmp_path, 60)
    try:
        assert "Your Undo is kept" in chat.tap(handler, undo)[0]
    finally:
        _release(proc)
    return chat, undo


def _sheet_undo_buttons(pictures):
    _, handler, sent = pictures
    handler("photos", "1 review")
    return [b["text"] for row in sent[-1][2] for b in row if "Undo" in b["text"]]


def test_a_kept_photo_undo_runs_after_a_restart_and_says_so(pictures, db, monkeypatch, tmp_path):
    """K1: the kept Undo's waiter lived only in the bot process. After a restart nothing ran it and nothing said so,
    though its receipt promised "you are told here when it is done"."""
    directory = pictures[0]
    back = _bot_stops_before_its_kept_undo_runs(monkeypatch)
    _kept_photo_undo(pictures, db, monkeypatch, tmp_path)
    back()
    _later(monkeypatch, 2 * 3600)                  # the bot came back two hours later, past the Undo window
    said = []
    _restart(db, tmp_path, said)
    _wait_for(said)
    assert said, "the kept Undo was never run after the restart"
    assert "Restored 1 photo" in said[0][0]
    assert any(b.get("text") == "Open current set" for row in said[0][1] for b in row)
    assert (directory / "tile-2.png").is_file()
    assert [r["file"] for r in credits.load_credits(directory)["images"]].count("tile-2.png") == 1
    assert not list(directory.glob(".photo-drop-*"))


def test_a_kept_photo_undo_expires_a_day_after_its_window(pictures, db, monkeypatch, tmp_path):
    """K1: the kept Undo never expired: five days later, after further decisions, the old "Undo drop" button was
    still on the sheet and restored the photo."""
    directory = pictures[0]
    back = _bot_stops_before_its_kept_undo_runs(monkeypatch)
    chat, undo = _kept_photo_undo(pictures, db, monkeypatch, tmp_path)
    back()
    _later(monkeypatch, 5 * 24 * 3600)
    assert not _sheet_undo_buttons(pictures)        # the stale button is gone from the reopened sheet
    said = []
    handler = _restart(db, tmp_path, said)
    _wait_for(said)
    assert said and "expired" in said[0][0] and "The drop stands" in said[0][0]
    assert not list(directory.glob(".photo-drop-*"))    # its marker and the photo's archive are gone
    late = chat.tap(handler, undo)
    assert "Restored" not in late[0] and not (directory / "tile-2.png").exists()


def test_a_second_tap_on_a_kept_undo_says_it_is_queued_and_it_runs_once(pictures, db, monkeypatch, tmp_path):
    """A second tap on an Undo already kept said "This drop has already been undone or is unavailable" once the
    first ran, and started a second waiter."""
    directory = pictures[0]
    said = []
    handler = make_command_handler(db, lambda: None, lambda: "", assets_dir=tmp_path, send_photo=lambda *a, **k: True,
                                   send_message=lambda text, b=None: said.append(text))
    chat = Chat(db, monkeypatch)
    undo = button(chat.type(handler, _copied(pictures) + "2"), "Undo drop")["callback_data"]
    proc = _hold(directory, tmp_path, 60)
    try:
        assert "Your Undo is kept" in chat.tap(handler, undo)[0]
        again = chat.tap(handler, undo)
    finally:
        _release(proc)
    assert "Already queued; you'll be told here when it runs." in again[0]
    _wait_for(said)
    import time
    time.sleep(1.5)                                 # a second waiter would have said something by now
    assert len(said) == 1 and "Restored 1 photo" in said[0]
    assert [r["file"] for r in credits.load_credits(directory)["images"]].count("tile-2.png") == 1


@pytest.mark.parametrize("when", ["inside its window", "after its window"])
def test_a_kept_undo_refused_for_good_leaves_no_dead_button_or_leftovers(pictures, db, monkeypatch, tmp_path, when):
    """K3: a kept Undo refused for good (another photo took the name) kept its marker and the dropped photo's
    archive for ever, and the reopened sheet kept a dead "Undo drop" button that repeated the refusal."""
    directory = pictures[0]
    said = []
    handler = make_command_handler(db, lambda: None, lambda: "", assets_dir=tmp_path, send_photo=lambda *a, **k: True,
                                   send_message=lambda text, b=None: said.append(text))
    chat = Chat(db, monkeypatch)
    undo = button(chat.type(handler, _copied(pictures) + "2"), "Undo drop")["callback_data"]
    proc = _hold(directory, tmp_path, 60)
    try:
        assert "Your Undo is kept" in chat.tap(handler, undo)[0]
        Image.new("RGB", (48, 36), (1, 255, 1)).save(directory / "tile-2.png")   # another photo takes the name
        if when == "after its window":
            _later(monkeypatch, 11 * 60)
    finally:
        _release(proc)
    _wait_for(said)
    assert said and "A new photo uses the same filename" in said[0]
    assert not list(directory.glob(".photo-drop-*.undo"))           # no longer owed
    if when == "after its window":
        assert "the drop stands" in said[0] and not list(directory.glob(".photo-drop-*"))
    else:
        assert "dropped photo are preserved" in said[0] and list(directory.glob(".photo-drop-*.zip"))
        _later(monkeypatch, 11 * 60)                                # the receipt lapses with its normal window
    assert not _sheet_undo_buttons(pictures)
    assert "Restored" not in chat.tap(handler, undo)[0]
    assert Image.open(directory / "tile-2.png").getpixel((0, 0)) == (1, 255, 1)   # the new photo is untouched


def _kept_while_producing(db, tmp_path, monkeypatch, kind, said):
    """A film Use or a clip upload, then its Undo tapped inside its window while a video of the topic is made.
    Returns the chat, the handler, the Undo and (for film) the pending folder as it was before the Use."""
    import subprocess

    from src import config
    if kind == "film use":
        pending, chat, _ = _films(db, tmp_path, monkeypatch, "01_A")
        handler = make_command_handler(db, lambda: None, lambda: "", assets_dir=tmp_path,
                                       send_photo=chat.bot.send_photo, send_message=lambda t, b=None: said.append(t))
        before = _snapshot(pending)
        chat.type(handler, button(chat.type(handler, "/footage 1"), "Copy Use 1")["copy_text"]["text"])
        undo = button(chat.type(handler, "/footage 1"), "Undo use")["callback_data"]
    else:
        monkeypatch.setattr(config, "ASSETS_DIR", tmp_path)
        real_run = subprocess.run
        monkeypatch.setattr(subprocess, "run", lambda cmd, *a, **k: SimpleNamespace(returncode=0, stdout=b"video")
                            if cmd and cmd[0] == "ffprobe" else real_run(cmd, *a, **k))
        handler = make_command_handler(db, lambda: None, lambda: "", assets_dir=tmp_path,
                                       send_message=lambda t, b=None: said.append(t))
        chat = Chat(db, monkeypatch)
        chat.bot.download_image = lambda item: b"clip-one"
        caption = ("/footage 01_topic | source: https://example.org/c | licence: CC BY 4.0 | "
                   "licence_url: https://creativecommons.org/licenses/by/4.0/ | author: A")
        undo = button(chat.send_file(handler, caption), "Undo upload")["callback_data"]
        before = None
    now = "2026-12-05T00:00:00Z"
    with db._conn() as conn:
        conn.execute("INSERT INTO runs (run_id, topic_id, status, created_at, updated_at) VALUES (?,?,?,?,?)",
                     ("run_p", "01_topic", "producing", now, now))
    reply = chat.tap(handler, undo)
    assert "Your Undo is kept" in reply[0]
    return chat, handler, undo, before


def _run_ends(db):
    with db._conn() as conn:
        conn.execute("UPDATE runs SET status='simulated' WHERE run_id='run_p'")


def _kept_requests(tmp_path):
    return list((tmp_path / "01_topic" / "footage").rglob("*.requested"))


@pytest.mark.parametrize("kind", ["film use", "footage upload"])
@pytest.mark.parametrize("outcome", ["runs", "expires"])
def test_a_kept_film_or_clip_undo_is_resumed_after_a_restart(db, tmp_path, monkeypatch, kind, outcome):
    """K1 for film and clips: a kept Undo whose waiter died with the bot was never run or reported, and its request
    kept the receipt (and an Undo slot) for ever."""
    from src import control
    monkeypatch.setattr(control, "UNDO_POLL_SECONDS", 0.05)
    back = _bot_stops_before_its_kept_undo_runs(monkeypatch)
    _kept_while_producing(db, tmp_path, monkeypatch, kind, [])
    back()
    said = []
    if outcome == "runs":
        _later(monkeypatch, 2 * 3600)
        _run_ends(db)
    else:
        _later(monkeypatch, 26 * 3600)              # the video is still being made a day after the window
    _restart(db, tmp_path, said)
    _wait_for(said, seconds=30)
    assert said, "the kept Undo was never resumed after the restart"
    if outcome == "runs":
        assert ("Back on the sheet: Film 01_A" if kind == "film use" else "Removed the uploaded clip") in said[0][0]
    else:
        assert "expired" in said[0][0] and "The decision stands" in said[0][0]
        if kind == "film use":
            assert (tmp_path / "01_topic" / "footage" / "A.mp4").is_file()   # the Use stands
            assert not list((tmp_path / "01_topic" / "footage" / "pending" / ".dropped").glob("*.receipt.json"))
        else:
            assert (tmp_path / "01_topic" / "footage" / "curated_footage.mp4").is_file()
            assert not list((tmp_path / "01_topic" / "footage" / ".uploads").glob("*.receipt.json"))
    assert not _kept_requests(tmp_path)


def test_a_kept_clip_undo_refused_for_good_is_no_longer_owed(db, tmp_path, monkeypatch):
    """K3 for clips: a kept Undo refused because the clip changed kept its request, so its receipt and the replaced
    pair never lapsed. A second tap on the kept Undo says it is queued."""
    from src import control
    monkeypatch.setattr(control, "UNDO_POLL_SECONDS", 0.05)
    said = []
    chat, handler, undo, _ = _kept_while_producing(db, tmp_path, monkeypatch, "footage upload", said)
    import html
    assert "Already queued; you'll be told here when it runs." in html.unescape(chat.tap(handler, undo)[0])
    (tmp_path / "01_topic" / "footage" / "curated_footage.mp4").write_bytes(b"another clip")   # changed meanwhile
    _run_ends(db)
    _wait_for(said, seconds=30)
    assert len(said) == 1 and "The clip changed after this upload" in said[0]
    assert not _kept_requests(tmp_path)
    _later(monkeypatch, 11 * 60)
    from src import footage
    footage._upload_receipts(tmp_path / "01_topic" / "footage")                     # what the next upload does
    assert not list((tmp_path / "01_topic" / "footage" / ".uploads").iterdir())


def test_the_bot_resumes_kept_undos_at_each_start():
    """K1: both bot starts in main.py (the supervisor and the scheduler mode) resume the kept Undos."""
    from pathlib import Path
    source = (Path(__file__).resolve().parents[1] / "main.py").read_text(encoding="utf-8")
    assert source.count("handler.resume_kept_undos()") == 2


@pytest.mark.parametrize("ended", ["short search", "failed request", "timed out", "pool busy"])
def test_only_a_search_the_busy_pool_stopped_is_left_unrecorded(pictures, monkeypatch, ended):
    """K2: pool_fetched_at was skipped for every non-zero fetch exit and for a timeout, so a completed short search
    was repeated with PHOTO_POOL_FETCH_PASSES passes at each run start."""
    import importlib
    import subprocess

    from src import asset_pipeline
    ap = importlib.reload(asset_pipeline)   # the conftest stubs ensure_pool
    directory = pictures[0]
    for f in directory.glob("tile-*"):
        f.unlink()
    credits.save_credits(directory, {"reviewed": False, "images": []})

    def fetch(*args, **kwargs):
        if ended == "timed out":
            raise subprocess.TimeoutExpired("fetch", 1)
        code = credits.POOL_BUSY_EXIT if ended == "pool busy" else 2
        return SimpleNamespace(returncode=code, stderr=ended)

    monkeypatch.setattr(ap.subprocess, "run", fetch)
    monkeypatch.setattr(image_review, "review_pool", lambda *a, **k: {"status": "held", "kept": 0})
    ap.ensure_pool({"id": "01_topic", "title": "Topic 1"}, directory.parent)
    stamped = bool(credits.load_credits(directory).get("pool_fetched_at"))
    assert stamped is (ended != "pool busy")


@pytest.mark.parametrize("raised, code", [("busy", 75), ("held", 2)])
def test_the_fetcher_exits_with_its_own_code_only_when_the_pool_was_busy(db, monkeypatch, tmp_path, raised, code):
    """K2: a busy pool (PoolBusy is a ValueError) exited 2 like a held topic, so the run could not tell them apart."""
    import sys

    from scripts import fetch_commons_images as fetch
    from src import config
    topics = tmp_path / "topics"
    topics.mkdir()
    (topics / "image_queries.json").write_text(json.dumps({"01_topic": {"keywords": ["t"], "queries": ["t"]}}))
    monkeypatch.setattr(config, "TOPICS_DIR", topics)
    monkeypatch.setattr(fetch, "TOPICS_DIR", topics)
    monkeypatch.setattr(fetch, "PipelineDatabase", lambda: db)
    monkeypatch.setattr(sys, "argv", ["fetch", "--topic-id", "01_topic", "--out-dir", str(tmp_path)])

    def fetch_topic(*args, **kwargs):
        raise credits.PoolBusy("being fetched") if raised == "busy" else ValueError("no verified subject")

    monkeypatch.setattr(fetch, "fetch_topic", fetch_topic)
    assert fetch.main() == code
    assert credits.POOL_BUSY_EXIT == 75


# ---------------------------------------------------------------------------------------------------- round 4b
@pytest.mark.parametrize("waiter", ["same process", "after a restart"])
def test_a_photo_undo_tapped_while_the_topic_is_producing_is_kept_until_the_run_ends(pictures, db, monkeypatch,
                                                                                    tmp_path, waiter):
    """P1: the guard refused a photo Undo while a video of the topic was made ("This topic is producing"), so a run
    longer than the 10-minute window made the Drop permanent, unchosen. It is kept, waits out the run (as film and
    clip Undos do), then runs hash-checked under the lock, and the outcome is said."""
    import time

    from src import control
    monkeypatch.setattr(control, "UNDO_POLL_SECONDS", 0.05)
    directory = pictures[0]
    said = []
    handler = make_command_handler(db, lambda: None, lambda: "", assets_dir=tmp_path, send_photo=lambda *a, **k: True,
                                   send_message=lambda text, b=None: said.append((text, b or [])))
    chat = Chat(db, monkeypatch)
    undo = button(chat.type(handler, _copied(pictures) + "2"), "Undo drop")["callback_data"]
    now = "2026-12-05T00:00:00Z"
    with db._conn() as conn:
        conn.execute("INSERT INTO runs (run_id, topic_id, status, created_at, updated_at) VALUES (?,?,?,?,?)",
                     ("run_p", "01_topic", "producing", now, now))
    back = _bot_stops_before_its_kept_undo_runs(monkeypatch) if waiter == "after a restart" else (lambda: None)
    reply = chat.tap(handler, undo)                     # inside its window, while the run makes the video
    back()
    assert "your Undo is kept; you'll be told here when it runs" in reply[0]
    assert any(b.get("text") == "Open current set" for row in reply[1] for b in row)
    _later(monkeypatch, 11 * 60)                        # the run outlasts the Undo window
    if waiter == "after a restart":
        said = []
        _restart(db, tmp_path, said)
    time.sleep(1.0)
    assert not said and not (directory / "tile-2.png").exists()   # nothing runs while the video is made
    _run_ends(db)
    _wait_for(said, seconds=30)
    assert said and "Restored 1 photo" in said[0][0]
    assert any(b.get("text") == "Open current set" for row in said[0][1] for b in row)
    assert [r["file"] for r in credits.load_credits(directory)["images"]].count("tile-2.png") == 1
    assert (directory / "tile-2.png").is_file() and not list(directory.glob(".photo-drop-*"))


# ---------------------------------------------------------------------------------------------------- round 4c
def test_a_kept_undo_waiting_out_a_fetch_never_holds_the_topic_lock_a_run_start_needs(pictures, db, monkeypatch,
                                                                                      tmp_path):
    """W1: while a fetch held the pool, the kept Undo's waiter held topic-images:<topic> up to 5 s per try (it waited
    for the pool inside it): 36 of 40 run-start acquisitions (wait 0, main.py) were refused, and a Keep tap answered
    "/keep failed: Publication is in progress" instead of the busy text."""
    import time

    from src.publication_lock import publication_lock
    directory = pictures[0]
    said = []
    handler = make_command_handler(db, lambda: None, lambda: "", assets_dir=tmp_path, send_photo=lambda *a, **k: True,
                                   send_message=lambda text, b=None: said.append(text))
    chat = Chat(db, monkeypatch)
    undo = button(chat.type(handler, _copied(pictures) + "2"), "Undo drop")["callback_data"]
    keep = _copied(pictures, "keep") + "3"
    proc = _hold(directory, tmp_path, 60)
    try:
        assert "Your Undo is kept" in chat.tap(handler, undo)[0]
        acquired = 0
        for _ in range(40):                              # what a run start does (main.py: topic-images, wait 0)
            try:
                with publication_lock(db.db_path, "topic-images:" + directory.name):
                    acquired += 1
            except ValueError:
                pass
            time.sleep(0.25)
        kept = chat.type(handler, keep)
    finally:
        _release(proc)
    assert acquired == 40
    assert "Nothing was changed" in kept[0] and "Publication is in progress" not in kept[0]
    _wait_for(said)
    assert said and "Restored 1 photo" in said[0]
