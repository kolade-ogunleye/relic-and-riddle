"""Archive film rights follow the photographed sheet through editing, resending and concurrent decisions."""
import hashlib
import json
import re
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace

import pytest
from PIL import Image

from src.control import make_command_handler
from src.telegram_bot import TelegramApprovalBot
from src.telegram_commands import normalise_command


def candidate(folder, name, colour):
    clip = folder / f"{name}.mp4"
    clip.write_bytes(name.encode())
    clip.with_suffix(".json").write_text(json.dumps({
        "id": name, "title": name, "license": "CC0", "source_url": f"https://example.org/{name}",
        "license_url": "https://creativecommons.org/publicdomain/zero/1.0/", "provider": "Archive",
    }), encoding="utf-8")
    Image.new("RGB", (80, 60), colour).save(clip.with_suffix(".jpg"))
    return clip


@pytest.fixture
def films(db, tmp_path, monkeypatch):
    topic = db.list_all_topics()[0]
    pending = tmp_path / topic["id"] / "footage" / "pending"
    pending.mkdir(parents=True)
    candidate(pending, "A", "red")
    candidate(pending, "B", "blue")
    bot = TelegramApprovalBot(db=db, bot_token="fixture", chat_id="11", approver_ids={"11"})
    deliveries = []

    def post(url, **kwargs):
        method = url.rsplit("/", 1)[-1]
        data = kwargs.get("data") or kwargs.get("json") or {}
        result = True
        if method in {"sendPhoto", "editMessageMedia"}:
            media = json.loads(data["media"]) if "media" in data else data
            files = kwargs.get("files")
            photo = hashlib.sha256(next(iter(files.values())).read()).hexdigest() if files else media["photo"]
            buttons = json.loads(data["reply_markup"])["inline_keyboard"]
            deliveries.append((media["caption"], buttons, photo, bool(files), method, data.get("message_id")))
            result = {"message_id": data.get("message_id") or len(deliveries), "photo": [{"file_id": photo}]}
        return SimpleNamespace(headers={"content-type": "application/json"}, status_code=200, ok=True,
                               json=lambda: {"ok": True, "result": result})

    monkeypatch.setattr("src.telegram_bot._post", post)
    handle = make_command_handler(db, lambda: None, lambda: "", assets_dir=tmp_path, send_photo=bot.send_photo)

    def submit(command):
        if command.startswith("/"):
            verb, _, args = command[1:].partition(" ")
        else:
            verb, _, args = command.partition(":")
        reply = handle(*normalise_command(verb, args))
        if reply:
            text, buttons = reply
            return text, buttons, None, False
        return deliveries[-1]

    def tap(callback):
        bot._process_update({"update_id": 41, "callback_query": {
            "id": "page", "from": {"id": 11}, "data": callback,
            "message": {"message_id": 7, "chat": {"id": 11}, "photo": [{"file_id": deliveries[-1][2]}]}}},
            handle)
        bot.drain()
        return deliveries[-1]

    return pending, submit, tap


def choice(panel, verb, n=1):
    for row in panel[1]:
        for button in row:
            if button["text"] == f"Copy {verb.title()} {n}":
                return button["copy_text"]["text"]
    # Earlier sheets invited the operator to send a bare number.
    return f"/footage 1 {verb} {n}"


def used(pending):
    return {json.loads(p.with_suffix(".json").read_text(encoding="utf-8"))["id"]
            for p in pending.parent.glob("*.mp4")}


def test_replaying_use_only_attests_the_pictured_film(films):
    pending, submit, _ = films
    panel = submit("/footage 1")
    assert "worldwide rights basis" in panel[0] and "CC0" in panel[0]
    use = choice(panel, "use")
    first = submit(use)
    again = submit(use)
    assert used(pending) == {"A"} and (pending / "B.mp4").is_file()
    record = json.loads((pending.parent / "A.json").read_text(encoding="utf-8"))
    assert record["worldwide_basis"]["kind"] == "archive-film-operator-approved"
    assert record["worldwide_basis"]["sheet_revision"] == use.split("@")[-1].split(".")[0]
    assert "✅ In use: A" in re.sub(r"<[^>]+>", "", first[0]) and "current film sheet" in again[0]
    assert choice(again, "use") != use
    assert all(len(b["text"]) <= 28 and len(b.get("callback_data", "").encode()) <= 64 for row in panel[1] for b in row)
    assert sum(b.get("callback_data") == "cdash:" for row in panel[1] for b in row) == 1


@pytest.mark.parametrize("replace_both", [False, True])
def test_replacing_candidates_at_the_same_count_uploads_the_new_stills(films, replace_both):
    pending, submit, _ = films
    first = submit("/footage 1")
    same = submit("/footage 1")
    assert first[3] and not same[3] and first[2] == same[2]
    for path in pending.glob("A.*"):
        path.unlink()
    candidate(pending, "C", "green")
    if replace_both:
        for path in pending.glob("B.*"):
            path.unlink()
        candidate(pending, "D", "orange")
    shown = ("C", "D") if replace_both else ("B", "C")
    new = submit("/footage 1")
    assert new[3] and new[2] != first[2]
    assert all(f">{film}</b>" in new[0] for film in shown)
    submit(choice(first, "use"))
    assert used(pending) == set()
    submit(choice(new, "use"))
    assert used(pending) == {shown[0]}


@pytest.mark.parametrize("change", ["licence", "film", "still"])
def test_same_id_with_changed_evidence_invalidates_use_and_drop(films, change):
    pending, submit, _ = films
    original = submit("/footage 1")
    if change == "licence":
        path = pending / "A.json"
        record = json.loads(path.read_text(encoding="utf-8"))
        record["license_url"] = "https://example.org/revised-licence"
        path.write_text(json.dumps(record), encoding="utf-8")
    elif change == "film":
        (pending / "A.mp4").write_bytes(b"X")
    else:
        Image.new("RGB", (80, 60), "orange").save(pending / "A.jpg")
    for verb in ("use", "drop"):
        current = submit(choice(original, verb))
        assert "current film sheet" in current[0]
        assert (pending / "A.mp4").exists() and used(pending) == set()
    if change == "licence":
        assert any(b.get("url") == "https://example.org/revised-licence" for row in current[1] for b in row)
    submit(choice(current, "drop"))
    assert not (pending / "A.mp4").exists() and (pending / "B.mp4").exists()


@pytest.mark.parametrize("verb", ["use", "drop"])
def test_unversioned_commands_reopen_the_current_choices(films, verb):
    pending, submit, _ = films
    submit("/footage 1")
    bare = f"/footage 1 {verb} 1"
    current = submit(bare)
    assert used(pending) == set() and (pending / "A.mp4").exists()
    assert "current film sheet" in current[0] and choice(current, verb) != bare


def test_two_simultaneous_uses_consume_only_one_choice(films):
    pending, submit, _ = films
    use = choice(submit("/footage 1"), "use")
    barrier = Barrier(2)

    def submit_together():
        barrier.wait(timeout=10)
        submit(use)

    with ThreadPoolExecutor(max_workers=2) as pool:
        attempts = [pool.submit(submit_together) for _ in range(2)]
        for attempt in attempts:
            attempt.result(timeout=20)
    assert used(pending) == {"A"} and (pending / "B.mp4").is_file()


@pytest.mark.parametrize("duplicate_archive_id", [False, True])
def test_an_edited_verb_or_film_number_cannot_transfer_the_choice(films, duplicate_archive_id):
    pending, submit, _ = films
    if duplicate_archive_id:
        sidecar = pending / "B.json"
        record = json.loads(sidecar.read_text(encoding="utf-8"))
        sidecar.write_text(json.dumps({**record, "id": "A"}), encoding="utf-8")
    panel = submit("/footage 1")
    use = choice(panel, "use")
    for changed in (use.replace(" use 1", " use 2"), use.replace(" use ", " drop ")):
        assert "current film sheet" in submit(changed)[0]
    assert used(pending) == set() and sorted(p.stem for p in pending.glob("*.mp4")) == ["A", "B"]


def test_the_choice_still_finds_its_original_topic_after_renumbering(films, db, monkeypatch):
    pending, submit, _ = films
    panel = submit("/footage 1")
    topics = db.list_all_topics()
    monkeypatch.setattr(db, "list_all_topics", lambda: list(reversed(topics)))
    submit(choice(panel, "use"))
    assert used(pending) == {"A"}


def test_last_page_keeps_both_films_and_rights_actions_visible_in_its_media_card(films):
    pending, submit, tap = films
    candidate(pending, "C", "green")
    candidate(pending, "D", "orange")
    (pending / "C.jpg").unlink()
    for identifier in ("C", "D"):
        path = pending / f"{identifier}.json"
        record = json.loads(path.read_text(encoding="utf-8"))
        record["title"] = identifier + " & <🏛> " * 80
        record["license_url"] += "x" * 800
        path.write_text(json.dumps(record), encoding="utf-8")
    first = submit("/footage 1")
    next_page = next(b["callback_data"] for row in first[1] for b in row if b["text"] == "▶")
    last = tap(next_page)
    assert last[4:] == ("editMessageMedia", 7) and last[2] != first[2]
    assert len(last[0].encode("utf-16-le")) // 2 <= 1024
    assert all(text in last[0] for text in ("3–4 of 4", "Record C", "Record D", "no still", "worldwide rights basis"))
    labels = {b["text"] for row in last[1] for b in row}
    assert {"Film 3 source", "Film 3 licence", "Copy Use 3", "Film 4 licence", "Copy Use 4", "◀"} <= labels
    assert "Copy Use 1" not in labels and "▶" not in labels
    assert any(b.get("url", "").endswith("x" * 800) for row in last[1] for b in row)
    submit(choice(last, "use", 4))
    assert used(pending) == {"D"}


def test_interrupted_approval_resumes_the_recorded_attestation_without_replacing_a_clip(films, monkeypatch):
    from src import archive_film
    pending, submit, _ = films
    existing = candidate(pending.parent, "A", "yellow")
    existing.write_bytes(b"already in use")
    existing_rights = existing.with_suffix(".json").read_bytes()
    use = choice(submit("/footage 1"), "use")
    real_rename = type(existing).rename

    def interrupt(path, target):
        if path == pending / "A.mp4":
            raise OSError("interrupted movie move")
        return real_rename(path, target)

    with monkeypatch.context() as fault:
        fault.setattr(type(existing), "rename", interrupt)
        with pytest.raises(OSError, match="interrupted movie move"):
            submit(use)
    journal = json.loads((pending.parent / archive_film.DECISIONS).read_text(encoding="utf-8"))
    expected_basis = journal["A"]["record"]["worldwide_basis"]
    assert "current film sheet" in submit(use)[0]
    assert existing.read_bytes() == b"already in use" and existing.with_suffix(".json").read_bytes() == existing_rights
    receipts = [json.loads(p.read_text(encoding="utf-8")) for p in pending.parent.glob("*.json")]
    assert [r["worldwide_basis"] for r in receipts if "worldwide_basis" in r] == [expected_basis]
    assert (pending / "B.mp4").exists()
