"""An operator's direction is a choice of bytes for a sentence. It is never approval."""

import json
from io import BytesIO

import pytest
from PIL import Image
from test_rc93_pictures import a_row

from src import config, improve, photo_directions as directions, picture_set, telegram_images
from src.credits import load_credits, save_credits, sha256_file
from src.image_upload import ImageUpload

LINE = "The pilot behind those photographs was Air Force Major Richard Heyser."
OTHER = "On October 28, the Soviets agreed to remove the missiles from Cuba."
NOTE = f"Use photo 2 for “{LINE}”"


def _picture(n):
    buffer = BytesIO()
    Image.new("RGB", (108, 192), (5, 120, n)).save(buffer, "PNG")
    return buffer.getvalue()


@pytest.fixture
def pool(tmp_path, db, monkeypatch):
    topic = db.list_all_topics()[0]["id"]
    root = tmp_path / "assets"
    folder = root / topic
    folder.mkdir(parents=True)
    monkeypatch.setattr(config, "ASSETS_DIR", root)
    rows = []
    for n in range(3):
        path = folder / f"renamed_{9 - n}.png"
        path.write_bytes(_picture(n))
        rows.append(a_row(path.name, relevance=15 - n))
    save_credits(folder, {"reviewed": True, "reviewed_by": "operator", "images": rows})
    monkeypatch.setattr(telegram_images, "write_contact_sheet", lambda *a: None)
    return folder


def test_gap_upload_survives_restart_but_does_not_grant_permission(pool, db, tmp_path):
    wizard = ImageUpload(db, tmp_path / "staging", pool.parent)
    request = f'1 for "{LINE}"'
    state = wizard.begin(55, 11, request, 42)
    assert state["for_line"] == LINE
    wizard.file(55, 11, _picture(8), state["id"])
    resumed = ImageUpload(db, tmp_path / "staging", pool.parent)
    for ref in (f'1 for "{OTHER}"', f'2 for "{LINE}"'):
        with pytest.raises(ValueError, match="Finish or cancel"):
            resumed.begin(55, 11, ref, 124)
    assert resumed.begin(55, 11, "1", 125)["for_line"] == LINE
    for value in ("https://example.org/source", "CC BY 4.0", "https://creativecommons.org/licenses/by/4.0/",
                  "Photographer"):
        result = resumed.answer(55, 11, value)
    assert result["stage"] == "complete"
    credits = load_credits(pool)
    assert not credits["reviewed"]
    path, = pool.glob("telegram_*.png")
    assert credits["sent_for"] == [{"topic": pool.name, "sha256": sha256_file(path), "sentence": LINE}]
    with pytest.raises(ValueError, match="chosen picture"):
        directions.selected(pool.name, [OTHER, LINE], {})
    uploaded = next(row for row in credits["images"] if row["file"] == path.name)
    uploaded["vision_review"] = a_row(path.name)["vision_review"]
    uploaded["relevance"] = 18
    credits["reviewed"] = True
    save_credits(pool, credits)
    assert directions.selected(pool.name, [OTHER, LINE], {}) == {LINE: path}
    assert directions.selected(pool.name, [OTHER, LINE.replace("Heyser", "Smith")], {}) == {}


def test_number_is_read_when_the_operator_types_not_when_the_worker_runs(pool, db, monkeypatch):
    monkeypatch.setattr(db, "get_run", lambda run_id: {"topic_id": pool.name})
    monkeypatch.setattr(improve, "record", lambda *a, **kw: None)
    before = (pool / "credits.json").read_bytes()
    photo = picture_set.pictures(pool)[1].path
    improve.record_reason(db, "reel", "pictures", "regenerate", NOTE)
    feedback = improve.operator_feedback(db, "reel")
    assert directions.selected(pool.name, [LINE, OTHER], feedback) == {LINE: photo}
    assert (pool / "credits.json").read_bytes() == before
    credits = load_credits(pool)
    row = next(r for r in credits["images"] if r["file"] == photo.name)
    row["relevance"] = 100
    new = pool / "renumbered.png"
    photo.rename(new)
    row["file"] = new.name
    credits["images"].remove(row)
    credits["images"].insert(0, row)
    save_credits(pool, credits)
    assert picture_set.pictures(pool)[1].path != new
    improve.record_reason(db, "reel", "pictures", "regenerate", NOTE + "\nKeep the opening.")
    more = improve.operator_feedback(db, "reel")
    assert more[directions.FIELD] == feedback[directions.FIELD]
    assert directions.selected(pool.name, [OTHER, LINE], more) == {LINE: new}
    assert directions.selected(pool.name, [LINE], {}) == {}
    improve.record_reason(db, "reel", "pictures", "rejected", NOTE)
    assert directions.FIELD not in improve.operator_feedback(db, "reel")


@pytest.mark.parametrize("problem", ["changed", "off", "unchecked", "licence", "duplicate", "edited text",
                                     "two lines", "topic", "corrupt", "wrong number", "two pictures", "no receipt"])
def test_stale_ambiguous_or_unapproved_choices_cannot_claim_a_match(pool, problem):
    text = {"wrong number": NOTE.replace("2", "99"),
            "two pictures": NOTE + "\n" + NOTE.replace("2", "1")}.get(problem, NOTE)
    saved = directions.capture(pool.name, text)
    assert saved
    fb = {directions.FIELD: saved, "text": text}
    lines = [LINE]
    data = load_credits(pool)
    p = picture_set.pictures(pool, data)[1]
    if problem == "changed":
        p.path.write_bytes(_picture(22))
    elif problem == "duplicate":
        picture_set.pictures(pool, data)[0].path.write_bytes(p.path.read_bytes())
    elif problem == "off":
        picture_set.switch(pool, p.token, False)
    elif problem == "unchecked":
        data["reviewed"] = False
        save_credits(pool, data)
    elif problem == "licence":
        # The numbered sheet is a view. Change the source record behind it.
        next(row for row in data["images"] if row["file"] == p.path.name).update(
            license="CC BY-SA 4.0", attribution_required=True)
        save_credits(pool, data)
        assert picture_set.pictures(pool)[1].state == "barred"
    elif problem == "edited text":
        lines = [LINE.replace("was", "was not")]
    elif problem == "two lines":
        lines *= 2
    elif problem == "corrupt":
        fb[directions.FIELD] = "true"
    elif problem == "topic":
        wrong = json.loads(saved)
        wrong[0]["topic"] = "another"
        fb[directions.FIELD] = json.dumps(wrong)
    elif problem == "no receipt":
        del fb[directions.FIELD]
    with pytest.raises(ValueError, match="chosen picture"):
        directions.selected(pool.name, lines, fb)


@pytest.mark.parametrize("note", ["Do not " + NOTE, "Can we use photo 2?", "Photo 2 is wrong.",
                                  "Use photo 2 for something else.", "He said " + NOTE, "Use photo 2 for line 4."])
def test_a_description_question_or_unresolved_number_never_invents_a_binding(pool, note):
    assert directions.capture(pool.name, note) == ""
    assert directions.selected(pool.name, [LINE], {"text": note}) == {}


def test_explicit_choice_overrides_an_upload_only_for_that_version(pool):
    photo, second, _ = picture_set.pictures(pool)
    data = load_credits(pool)
    directions.attach(data, pool, photo.path, LINE)
    save_credits(pool, data)
    fb = {directions.FIELD: directions.capture(pool.name, NOTE)}
    assert directions.selected(pool.name, [LINE], fb) == {LINE: second.path}
    assert directions.selected(pool.name, [LINE], {}) == {LINE: photo.path}
    assert directions.upload_target(f'~123 for “{OTHER}”') == ("~123", OTHER)
    with pytest.raises(ValueError):
        directions.upload_target("1 for the new subject")


@pytest.mark.parametrize("button", ["Hook / story", "Same again, no reason", "In my words"])
def test_choice_is_frozen_on_typing_across_reopening_and_late_taps(pool, db, tmp_path, monkeypatch, button):
    from tests.test_rc86_a5_reason_note import _open, say
    from tests.test_ui01e_review_panel import callback_for, make_bot, tap

    bot, fake, mid, key = _open(db, tmp_path, monkeypatch, "new-shot", "New version")
    assert db.get_run("new-shot")["topic_id"] == pool.name
    chosen = picture_set.pictures(pool)[1].path
    assert say(bot, NOTE) == []
    data = load_credits(pool)
    row = next(r for r in data["images"] if r["file"] == chosen.name)
    data["images"].remove(row)
    row["relevance"] = 99
    data["images"].insert(0, row)
    save_credits(pool, data)
    assert picture_set.pictures(pool)[1].path != chosen
    again, _ = make_bot(db, monkeypatch, fake)
    assert say(again, "Please keep the other shots.", 902) == []
    assert tap(again, callback_for(fake, mid, button), mid) == "regenerate"
    feedback = improve.operator_feedback(db, "new-shot")
    assert feedback["text"] == NOTE + "\nPlease keep the other shots."
    assert directions.selected(pool.name, [LINE], feedback) == {LINE: chosen}


def test_legacy_number_saved_without_a_digest_cannot_be_resolved_on_tap(pool, db, tmp_path, monkeypatch):
    from src.review_panel import NOTE as field
    from tests.test_rc86_a5_reason_note import _open
    from tests.test_ui01e_review_panel import callback_for, tap

    bot, fake, mid, key = _open(db, tmp_path, monkeypatch, "old-shot", "New version")
    db.set_setting(field + "old-shot", json.dumps(
        {"run": "old-shot", "revision": bot.review.view()["revision"], "text": NOTE}))
    assert tap(bot, callback_for(fake, mid, "Same again, no reason"), mid) == "regenerate"
    with pytest.raises(ValueError, match="chosen picture"):
        directions.selected(pool.name, [LINE], improve.operator_feedback(db, "old-shot"))


def test_removing_an_instruction_also_removes_its_saved_receipt(pool, db):
    from types import SimpleNamespace

    from main import PipelineCoordinator

    db.create_run("reel", pool.name)
    improve.record_reason(db, "reel", "pictures", "regenerate", NOTE)
    prev = improve.operator_feedback(db, "reel")
    worker = SimpleNamespace(db=db, _operator_feedback={**prev, "from_run": "reel", "previous": "preserved"})
    improve.record_reason(db, "reel", "pictures", "regenerate", "Just keep the picture.")
    updated = PipelineCoordinator._feedback(worker)
    assert updated["previous"] == "preserved" and updated["text"] == "Just keep the picture."
    assert directions.selected(pool.name, [LINE], updated) == {}
    assert directions.FIELD not in updated
    with pytest.raises(ValueError, match="chosen picture"):
        directions.selected(pool.name, [LINE], {**prev, "text": NOTE.replace("2", "3")})


def test_invalid_number_can_be_replaced_but_cannot_be_renewed_by_adding_words(pool, db):
    db.create_run("reel", pool.name)
    for n in (91, 1, 92, 3):
        note = NOTE.replace("2", str(n))
        improve.record_reason(db, "reel", "pictures", "regenerate", note)
        if n > 3:
            improve.record_reason(db, "reel", "pictures", "regenerate", note + "\nKeep the others.")
            with pytest.raises(ValueError, match="chosen picture"):
                directions.selected(pool.name, [LINE], improve.operator_feedback(db, "reel"))
        else:
            expect = picture_set.pictures(pool)[n - 1].path
            assert directions.selected(pool.name, [LINE], improve.operator_feedback(db, "reel")) == {LINE: expect}


@pytest.mark.parametrize("stamp", ["source_sha256", "sha256", "vision_review"])
def test_an_earlier_approval_cannot_be_used_for_different_bytes(pool, stamp):
    chosen = picture_set.pictures(pool)[1].path
    data = load_credits(pool)
    row = next(r for r in data["images"] if r["file"] == chosen.name)
    if stamp == "vision_review":
        row[stamp]["sha256"] = sha256_file(chosen)
    else:
        row[stamp] = sha256_file(chosen)
    save_credits(pool, data)
    assert directions.selected(pool.name, [LINE], {directions.FIELD: directions.capture(pool.name, NOTE)})
    chosen.write_bytes(_picture(55))
    with pytest.raises(ValueError, match="chosen picture"):
        directions.selected(pool.name, [LINE], {directions.FIELD: directions.capture(pool.name, NOTE)})


def test_retry_after_an_interrupted_author_answer_completes_one_upload(pool, db, tmp_path, monkeypatch):
    def interrupted(*a):
        raise InterruptedError("after credits")

    wizard = ImageUpload(db, tmp_path / "staging", pool.parent)
    state = wizard.begin(55, 11, f'1 for "{LINE}"', 42)
    wizard.file(55, 11, _picture(82), state["id"])
    for field in ("https://example.org/file", "CC BY 4.0", "https://creativecommons.org/licenses/by/4.0/"):
        wizard.answer(55, 11, field)
    monkeypatch.setattr(wizard, "cancel", interrupted)
    with pytest.raises(InterruptedError):
        wizard.answer(55, 11, "Photographer")
    before = load_credits(pool)
    assert len(before["images"]) == 4 and not before["reviewed"]
    new = ImageUpload(db, tmp_path / "staging", pool.parent)
    assert new.answer(55, 11, "Photographer")["stage"] == "complete"
    assert load_credits(pool) == before
    path, = pool.glob("telegram_*.png")
    assert before[directions.SENT] == [directions.request(pool, path, LINE)]


def test_first_render_and_resume_keep_the_photo_selected_before_the_queue_changed(pool, db):
    from src import render_note

    chosen = picture_set.pictures(pool)[1].path
    key = render_note.stage(db, pool.name, NOTE)
    data = load_credits(pool)
    row = next(r for r in data["images"] if r["file"] == chosen.name)
    data["images"].remove(row)
    row["relevance"] = 99
    data["images"].insert(0, row)
    save_credits(pool, data)
    assert picture_set.pictures(pool)[1].path != chosen
    feedback = render_note.consume(db, pool.name, key)
    assert feedback["text"] == NOTE
    assert directions.selected(pool.name, [LINE], feedback) == {LINE: chosen}
    assert render_note.consume(db, pool.name, key) is None
    db.create_run("mine", pool.name)
    for setting, value in render_note.settings("mine", pool.name, feedback).items():
        db.set_setting(setting, value)
    resumed = render_note.for_run(db, "mine")
    assert directions.selected(pool.name, [LINE], resumed) == {LINE: chosen}
    assert directions.selected(pool.name, [LINE], {}) == {}


@pytest.mark.parametrize("damage", ["author", "pixels", "lost id", "changed id", "owner", "own work"])
def test_a_replayed_upload_cannot_overwrite_a_changed_submission(pool, db, tmp_path, monkeypatch, damage):
    def interrupted(*a):
        raise InterruptedError("after credits")

    wizard = ImageUpload(db, tmp_path / "staging", pool.parent)
    state = wizard.begin(55, 11, f'1 for "{LINE}"', 42)
    wizard.file(55, 11, _picture(44), state["id"])
    for field in ("https://example.org/file", "CC BY 4.0", "https://creativecommons.org/licenses/by/4.0/"):
        wizard.answer(55, 11, field)
    monkeypatch.setattr(wizard, "cancel", interrupted)
    with pytest.raises(InterruptedError):
        wizard.answer(55, 11, "Photographer")
    if damage == "pixels":
        next(pool.glob("telegram_*.png")).write_bytes(_picture(45))
    if damage not in ("author", "pixels"):
        data = load_credits(pool)
        row = next(r for r in data["images"] if r.get("wizard_id"))
        if damage == "lost id":
            del row["wizard_id"]
        elif damage == "changed id":
            row["wizard_id"] = "b" * 32
        elif damage == "owner":
            row["uploaded_by"] = "23"
        elif damage == "own work":
            row["own_work"] = True
        save_credits(pool, data)
    files = {p.name: p.read_bytes() for p in pool.glob("*") if p.is_file()}
    new = ImageUpload(db, tmp_path / "staging", pool.parent)
    with pytest.raises(ValueError):
        new.answer(55, 11, "Another photographer" if damage == "author" else "Photographer")
    assert files == {p.name: p.read_bytes() for p in pool.glob("*") if p.is_file()}


@pytest.mark.parametrize("damage", ["topic", "number", "sentence", "empty", "missing", "duplicate"])
def test_appending_to_a_damaged_photo_note_never_selects_the_new_occupant(pool, damage):
    first = json.loads(directions.capture(pool.name, NOTE))
    old_path = picture_set.pictures(pool)[1].path
    data = load_credits(pool)
    chosen = next(r for r in data["images"] if r["file"] == old_path.name)
    data["images"].remove(chosen)
    chosen["relevance"] = 99
    data["images"].insert(0, chosen)
    save_credits(pool, data)
    assert picture_set.pictures(pool)[1].path != old_path
    if damage == "empty":
        first = []
    elif damage == "missing":
        first = [{}]
    elif damage == "duplicate":
        first *= 2
    else:
        first[0][damage] = {"topic": "elsewhere", "number": 3, "sentence": OTHER}[damage]
    revised = NOTE + "\nKeep the opening."
    bad = directions.extend(pool.name, revised, {"text": NOTE, directions.FIELD: json.dumps(first)})
    with pytest.raises(ValueError, match="chosen picture"):
        directions.selected(pool.name, [LINE], {"text": revised, directions.FIELD: bad})


@pytest.mark.parametrize("conflict", ["vision", "hash"])
def test_conflicting_rows_cannot_approve_each_others_picture(pool, conflict):
    data = load_credits(pool)
    name = picture_set.pictures(pool)[1].path.name
    row = next(r for r in data["images"] if r["file"] == name)
    data["images"].append(json.loads(json.dumps(row)))
    if conflict == "vision":
        row["vision_review"]["usable"] = False
    else:
        row["source_sha256"] = "0" * 64
    save_credits(pool, data)
    numbers = [p.number for p in picture_set.pictures(pool) if p.path.name == name]
    assert len(numbers) == 2
    for n in numbers:
        note = NOTE.replace("photo 2", f"photo {n}")
        with pytest.raises(ValueError, match="chosen picture"):
            held = {"text": note, directions.FIELD: directions.capture(pool.name, note)}
            directions.selected(pool.name, [LINE], held)


@pytest.mark.parametrize("start", ["Pin photo 2", "Photo #2", "Please place image 2"])
def test_photo_only_orders_including_quotes_are_not_an_instruction_to_rewrite(pool, db, start):
    from src import note_check, render_note

    text = f'{start} for “Say the word twice.”'
    for more in ("", "\nChange the opening sentence to start with Cuba."):
        ticket = render_note.stage(db, pool.name, text + more)
        kept = render_note.consume(db, pool.name, ticket)
        assert kept["reason"] == "pictures"
        assert note_check.concerns_words(kept) == bool(more)
        with note_check.writing(kept):
            assert note_check.wording() == more.strip()
        assert directions.selected(pool.name, ["Say the word twice."], kept)


def test_starting_fresh_after_undo_does_not_reuse_the_rejection_note(pool, db, tmp_path, monkeypatch):
    from tests.test_rc86_a5_reason_note import _open
    from tests.test_ui01e_review_panel import callback_for, tap

    bot, fake, mid, _ = _open(db, tmp_path, monkeypatch, "new-shot", "New version")
    improve.record_reason(db, "new-shot", "pictures", "rejected", NOTE)
    assert tap(bot, callback_for(fake, mid, "Same again, no reason"), mid) == "regenerate"
    fresh = improve.operator_feedback(db, "new-shot")
    assert fresh["decision"] == "regenerate" and not fresh.get("text")
    assert not improve.waiting_for_words(fresh)
    assert directions.selected(pool.name, [LINE], fresh) == {}


@pytest.mark.parametrize("interruption", ["off", "before state cleared", "lost staged file", "edited rights"])
def test_restarting_a_completed_upload_cannot_revive_an_excluded_picture(pool, db, tmp_path, monkeypatch, interruption):
    wizard = ImageUpload(db, tmp_path / "staging", pool.parent)
    state = wizard.begin(55, 11, f'1 for "{LINE}"', 42)
    wizard.file(55, 11, _picture(101), state["id"])
    for field in ("https://example.org/file", "CC BY 4.0", "https://creativecommons.org/licenses/by/4.0/"):
        wizard.answer(55, 11, field)

    def interrupted(*a):
        raise InterruptedError("immediately before clearing the upload")

    method = "save" if interruption == "before state cleared" else "cancel"
    monkeypatch.setattr(wizard, method, interrupted)
    with pytest.raises(InterruptedError):
        wizard.answer(55, 11, "Photographer")
    path, = pool.glob("telegram_*.png")
    new = ImageUpload(db, tmp_path / "staging", pool.parent)
    if interruption == "off":
        picture_set.switch(pool, next(pic.token for pic in picture_set.pictures(pool) if pic.path == path), False)
    elif interruption == "lost staged file":
        (tmp_path / "staging" / (state["id"] + ".image")).unlink()
    elif interruption == "edited rights":
        changed = load_credits(pool)
        next(r for r in changed["images"] if r["file"] == path.name)["artist"] = "Another photographer"
        save_credits(pool, changed)
    before = load_credits(pool)
    if interruption == "before state cleared":
        assert new.answer(55, 11, "Photographer")["stage"] == "complete"
    else:
        with pytest.raises(ValueError):
            new.answer(55, 11, "Photographer")
        if interruption == "lost staged file":
            assert new.begin(55, 11, "1", 43)["stage"] == "file"
    assert before == load_credits(pool) and list(pool.glob("telegram_*.png")) == [path]


@pytest.mark.parametrize(("left", "right"), [("“", "”"), ('"', '"')])
@pytest.mark.parametrize("between", [" and ", " then ", ". ", "; "])
def test_a_second_quoted_instruction_cannot_be_swallowed_by_the_photo_label(pool, db, left, right, between):
    from src import note_check, render_note

    veto = f"Do not say {left}Corona satellite{right}."
    phrase = f"{left}{LINE}{right}{between}{veto}"
    mixed = f"Use photo 2 for {phrase}"
    kept = render_note.consume(db, pool.name, render_note.stage(db, pool.name, mixed))
    assert note_check.concerns_words(kept)
    with note_check.writing(kept):
        assert veto in note_check.wording()
    assert not directions.capture(pool.name, mixed)
    with pytest.raises(ValueError):
        directions.upload_target(f"1 for {phrase}")


def test_a_new_photo_number_does_not_change_the_spoken_part_of_a_mixed_note(pool, db):
    from src import note_check, render_note

    def with_photo(n):
        text = NOTE.replace("photo 2", f"photo {n}") + '\nDo not say “Corona satellite”.'
        return render_note.consume(db, pool.name, render_note.stage(db, pool.name, text))

    first, other = with_photo(2), with_photo(1)
    assert note_check.identity(first) and note_check.identity(first) == note_check.identity(other)
    assert directions.selected(pool.name, [LINE], first) != directions.selected(pool.name, [LINE], other)
    note_check.unchanged(other, note_check.identity(first))
    with pytest.raises(note_check.NoteConflict):
        note_check.unchanged({**first, "text": first["text"].replace("satellite", "photo")}, note_check.identity(first))


@pytest.mark.parametrize("label", ['He said “Stop.”', 'He said "Go now."'])
def test_a_quotation_inside_one_photo_label_survives(pool, label):
    text = f'Use photo 2 for “{label}”'
    feedback = {"text": text, directions.FIELD: directions.capture(pool.name, text)}
    expected = picture_set.pictures(pool)[1].path
    assert directions.selected(pool.name, [label], feedback) == {label: expected}
    assert directions.upload_target(f'1 for “{label}”') == ("1", label)


@pytest.mark.parametrize("more", ["", "\nKeep the other pictures."])
def test_a_fresh_typed_choice_after_undo_does_not_extend_the_old_rejection(pool, db, tmp_path, monkeypatch, more):
    from tests.test_rc86_a5_reason_note import _open, say
    from tests.test_ui01e_review_panel import callback_for, tap

    bot, fake, mid, _ = _open(db, tmp_path, monkeypatch, "new-shot", "New version")
    improve.record_reason(db, "new-shot", "pictures", "rejected", NOTE)
    tap(bot, callback_for(fake, mid, "In my words"), mid)
    say(bot, NOTE + more)
    new = improve.operator_feedback(db, "new-shot")
    assert new["decision"] == "regenerate" and new["text"] == NOTE + more
    assert directions.selected(pool.name, [LINE], new) == {LINE: picture_set.pictures(pool)[1].path}
