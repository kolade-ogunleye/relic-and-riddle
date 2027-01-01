"""Instructions on a new version survive the writing loop and are checked before speech."""
import pytest

from src import note_check as notes

SHEET = {"facts": [{"id": "f1", "statement": "The quarry contains a stone 41.75 metres long.",
                    "hedge": "", "evidence": [{"quote": "The length is 41.75 metres."}]}]}
NOTE = "Say only that Bundy told Kennedy of the photographs."
WORDS = "Bundy told Kennedy of the photographs."


def request(text=NOTE, reason="pictures"):
    return {"reason": reason, "text": text, "from_run": "old"}


def copy(text=WORDS):
    return {"narration_script": text, "title": "The photographs"}


def item(verdict="kept", line=1, order=NOTE, where="narration", words=WORDS, why="The action is telling."):
    return {"line": line, "order": order, "verdict": verdict, "where": where, "words": words, "why": why}


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr(notes.free_llm, "call", lambda *a, **k: pytest.fail("unexpected model call"))


@pytest.mark.parametrize("text,banned", [
    ("One was the family of T. rex, whose tiny arms still puzzle us all. Another hunted at night.", "tiny arms"),
    ("A society of Polynesian origin settled here around A.D. 300. From then on it grew.", "300"),
    ('“Who built this tower?” asked the archaeologist. The team returned.', "archaeologist"),
    ('“Who built this tower?” Cleopatra asked. The team returned.', "Cleopatra"),
    ('“Who built this tower?” Dr. Lee said. The team returned.', "Lee"),
    ('“Who built this tower?” Elizabeth I asked. The team returned.', "Elizabeth"),
    ('“Who built this tower?” Elizabeth the First asked. The team returned.', "Elizabeth"),
])
@pytest.mark.parametrize("resume", [None, 5, 6, 7])
def test_before_voice_rechecks_old_sentence_boundaries(tmp_path, text, banned, resume):
    from src.checkpoints import Checkpoints
    saved = tmp_path / "verified_script.json"
    saved.write_text("saved", encoding="utf-8")
    stages = Checkpoints(tmp_path)
    instruction = request(f'Do not say "{banned}" in the first sentence.')
    payload = copy(text)
    if resume:
        stages.complete("operator_note", {"version": resume, "request": notes.identity(instruction),
                                          "copy": notes.trace_check.surfaces(payload), "sheet": SHEET}, [saved])
    with pytest.raises(notes.NoteConflict):
        notes.before_voice(instruction, payload, SHEET, stages, saved)


def reply(monkeypatch, *rows):
    calls = []

    def judge(system, prompt, schema, **kw):
        calls.append((system, prompt, kw))
        return schema.model_validate({"items": list(rows)})
    monkeypatch.setattr(notes.free_llm, "call", judge)
    return calls


PICTURED = "Never claim fraud, a proven shortage or that any pictured bundle is empty."
GENERAL = "Yet often, those wrapped most beautifully contain no animal remains."
PLACE_ORDER = "No place names in narration or map."


@pytest.mark.parametrize("bad", [
    item("visual", order=PLACE_ORDER, where="", words="", why="A map request."),
    item(order=PLACE_ORDER, where="title", words="The photographs", why="No place in the title."),
])
def test_a_spoken_location_restriction_also_applies_under_pictures(monkeypatch, bad):
    calls = reply(monkeypatch, bad)
    with pytest.raises(notes.NoteConflict):
        notes.check(request(PLACE_ORDER), copy("The site is in Egypt."), SHEET)
    assert len(calls) == 1


@pytest.mark.parametrize("first", [
    item("visual", order="No place names", where="", words=""),
    item(order="No place names", where="title", words="The photographs"),
])
def test_splitting_the_restriction_cannot_hide_the_spoken_request(monkeypatch, first):
    reply(monkeypatch, first, item("visual", order="in narration or map.", where="", words=""))
    with pytest.raises(notes.NoteConflict):
        notes.check(request(PLACE_ORDER), copy("The site is in Egypt."), SHEET)


def test_a_separate_map_suffix_can_follow_the_checked_spoken_restriction(monkeypatch):
    calls = reply(monkeypatch, item(order="No place names in narration"),
                  item("visual", order="or map.", where="", words=""))
    notes.check(request(PLACE_ORDER), copy(), SHEET)
    assert len(calls) == 1


@pytest.mark.parametrize("order", ["No place names on the map or in the narration.",
                                   "No place names in your narration or map.",
                                   "No location names on our map or in our narration.",
                                   "No city names in the map and voice-over."])
def test_a_mixed_request_still_needs_narration_evidence(monkeypatch, order):
    calls = reply(monkeypatch, item("visual", order=order, where="", words=""))
    with pytest.raises(notes.NoteConflict):
        notes.check(request(order), copy(), SHEET)
    assert len(calls) == 1


@pytest.mark.parametrize("verdict,words", [
    ("kept", "The Egyptians wrapped offerings."),
    ("clash", "The Egyptians wrapped offerings in Egypt."),
    ("unclear", "A short distance from Reading."),
])
def test_location_language_is_judged_in_context_without_overriding_a_hold(monkeypatch, verdict, words):
    calls = reply(monkeypatch, item(verdict, order=PLACE_ORDER, words=words, why="Checked in context."))
    if verdict == "kept":
        notes.check(request(PLACE_ORDER, reason="facts"), copy(words), SHEET)
    else:
        with pytest.raises(notes.NoteConflict, match="Checked in context"):
            notes.check(request(PLACE_ORDER, reason="facts"), copy(words), SHEET)
    assert len(calls) == 1
    system, prompt, _ = calls[0]
    assert "demonym" in system and "nationalities" in system and "frequency claim" in system
    assert PLACE_ORDER in prompt and words in prompt


@pytest.mark.parametrize("verb", ["claim", "assert"])
def test_a_statement_about_a_picture_cannot_be_skipped_as_a_shot_cue(monkeypatch, verb):
    note = PICTURED.replace("claim", verb)
    reply(monkeypatch, item("visual", order=note, where="", words="", why="It mentions a picture."))
    with pytest.raises(notes.NoteConflict):
        notes.check(request(note), copy("The bundle shown here contains nothing."), SHEET)


def test_recheck_the_scope_of_a_pictured_object_request_before_voice(monkeypatch, tmp_path):
    from src.checkpoints import Checkpoints
    instruction = request(PICTURED, reason="facts")
    payload = copy(GENERAL)
    saved = tmp_path / "verified_script.json"
    saved.write_text("saved", encoding="utf-8")
    stages = Checkpoints(tmp_path)
    stages.complete("operator_note", {"version": 8, "request": notes.identity(instruction),
                                      "copy": notes.trace_check.surfaces(payload), "sheet": SHEET}, [saved])
    calls = reply(monkeypatch, item(order=PICTURED, words=GENERAL, why="No particular object is named."))
    for _ in range(2):
        notes.before_voice(instruction, payload, SHEET, stages, saved)
    assert len(calls) == 1
    system, prompt, _ = calls[0]
    assert "pictured object" in system and "general finding" in system
    assert PICTURED in prompt and GENERAL in prompt


@pytest.mark.parametrize("verdict", ["unclear", "clash"])
def test_specific_object_conflict_still_stops_speech(monkeypatch, verdict):
    words = "This bundle on screen contains no animal."
    reply(monkeypatch, item(verdict, order=PICTURED, words=words, why="This identifies the pictured bundle."))
    with pytest.raises(notes.NoteConflict, match="pictured bundle"):
        notes.check(request(PICTURED, reason="facts"), copy(words), SHEET)


@pytest.mark.parametrize("first,second", [
    ("Never claim fraud, a proven shortage", "or that any pictured bundle is empty."),
    ("Never assert fraud or that", "this pictured bundle is empty."),
    ("Never claim fraud,", "a proven shortage or that any pictured bundle is empty."),
    ("Never claim fraud or that this photo", "shows an empty bundle."),
    ("Never claim fraud or that the photos", "show an empty bundle."),
])
def test_split_prohibition_cannot_lose_its_verb(monkeypatch, first, second):
    words = "This pictured bundle is empty."
    reply(monkeypatch, item(order=first, words=words, why="No fraud."),
          item("visual", order=second, where="", words="", why="Picture reference."))
    with pytest.raises(notes.NoteConflict, match="could not verify"):
        notes.check(request(first + " " + second), copy(words), SHEET)


@pytest.mark.parametrize("cue", ["and show the linen.", "then use the museum photo.", "move the map later."])
def test_a_separate_shot_cue_can_follow_a_prohibition(monkeypatch, cue):
    first = "Never claim fraud,"
    reply(monkeypatch, item(order=first, words=GENERAL, why="No fraud."),
          item("visual", order=cue, where="", words="", why="Shot cue."))
    notes.check(request(first + " " + cue), copy(GENERAL), SHEET)


@pytest.mark.parametrize("first", [True, False])
@pytest.mark.parametrize("cue", ["Keep the caption box off the labels",
                                 "Whenever the words say peninsula, show the map"])
def test_position_and_timing_can_precede_or_follow_a_wording_order(monkeypatch, first, cue):
    order = "never claim fraud"
    picture = item("visual", order=cue if first else "and " + cue + ".", where="", words="", why="Timing.")
    writing = item(order="and " + order + "." if first else order, words=GENERAL, why="No fraud.")
    items = [picture, writing] if first else [writing, picture]
    reply(monkeypatch, *items)
    notes.check(request(" ".join(row["order"] for row in items)), copy(GENERAL), SHEET)


@pytest.mark.parametrize("reason", ["facts", "hook", "cover", "pacing", "pictures", "other", "sound", "voice", ""])
@pytest.mark.parametrize("text", [NOTE, "Weight: do not say 1,200 short tons.",
                                  "Please mention Paris.", "Don't call the heads masks.",
                                  "Change the narration to say it was found in the library."])
def test_wording_order_under_every_reason(reason, text):
    assert notes.concerns_words(request(text, reason))


@pytest.mark.parametrize("text", [
    "Keep the photo's own printed labels clear of the caption box. Show the plane on its line.",
    "Whenever the words say peninsula, connection, no strait or not an island, show the map.",
    "Do not show the same photograph twice. No map before 10 seconds.",
    "Use picture 17 in the opening. Show the stone, never an old map with the island.",
    "No black bars above or below any picture. No picture with a photographer's shadow.",
    "Show the library when the narration says Heidelberg. No people in the foreground.",
    "Keep the caption box off the labels.", "wrong temple, repeated photo", "",
])
@pytest.mark.parametrize("reason", ["pictures", "other"])
def test_picture_cues_keep_the_voice_and_cost_no_check(text, reason):
    assert not notes.concerns_words(request(text, reason))
    notes.check(request(text, reason), copy(), None)


def test_mixed_picture_note_and_multiple_commands_need_one_check(monkeypatch):
    note = "Keep the photo clear of the caption box. " + NOTE
    first = item("visual", order=note.split(". ")[0]+".", where="", words="", why="Position only.")
    calls = reply(monkeypatch, first, item(line=2))
    notes.check(request(note), copy(), SHEET)
    assert len(calls) == 1
    system, prompt, kw = calls[0]
    assert kw["role"] == "checker" and kw["task_class"] == "light"
    assert NOTE in prompt and WORDS in prompt and "evidence" in system.lower()


@pytest.mark.parametrize("said", ["1,200 short tons", "1200 short tons", "1,200   SHORT TONS"])
def test_negative_measure_is_not_an_order_to_load_it(said):
    with pytest.raises(notes.NoteConflict, match="short tons") as caught:
        notes.check(request("Do not say 1,200 short tons."), copy("It weighs " + said + "."), SHEET)
    assert "load it" not in str(caught.value).lower()


def test_new_measure_needs_a_source_and_a_note_does_not_prove_it():
    with pytest.raises(notes.NoteConflict) as caught:
        notes.check(request("Weight: say it would have weighed more than 1,000 tons when finished; "
                            "do not say 1,200 short tons."), copy("It was 1200 short tons."), SHEET)
    reason = str(caught.value).lower()
    assert "1000" in reason.replace(",", "") and "load it with its source" in reason
    assert "short tons" in reason


def test_valid_conversion_and_camera_durations_are_not_new_historical_figures(monkeypatch):
    note = "Say it is 137 feet long. No map before 10 seconds."
    line = "It is 137 feet long."
    reply(monkeypatch, item(order="Say it is 137 feet long.", words=line),
          item("visual", line=2, order="No map before 10 seconds.", where="", words=""))
    notes.check(request(note), copy(line), SHEET)


def test_quoted_word_is_not_a_substring(monkeypatch):
    note = "Do not say 'lost'."
    line = "The city of Lostock stayed."
    reply(monkeypatch, item(order=note, words=line, why="No such word."))
    notes.check(request(note), copy(line), SHEET)


@pytest.mark.parametrize("note, line, problem", [
    ("Say ‘hundreds’, not ‘thousands’.", "Thousands of objects lay there.", "thousands"),
    ("Say 'below and beside', never 'beneath' or 'under' alone.", "It lay beneath the block.", "beneath"),
    ("Say 'below and beside', never 'beneath' or 'under' alone.", "It lay under the block.", "under"),
    ('Say "the larger stone".', "They found the stone.", "the larger stone"),
])
def test_explicit_phrase_conflict_blocks_before_any_comparison(note, line, problem):
    with pytest.raises(notes.NoteConflict) as caught:
        notes.check(request(note), copy(line), SHEET)
    assert problem in str(caught.value).lower()


def test_cover_words_are_judged_against_the_cover(monkeypatch):
    note = "Cover text: do not call it lost."
    line = "The Lost Tomb"
    payload = dict(copy(line), thumbnail={"line1": "The hidden tomb"})
    reply(monkeypatch, item(order=note, where="on-screen cover", words="The hidden tomb"))
    notes.check(request(note, "cover"), payload, SHEET)


def test_positive_say_order_is_checked_for_meaning_with_what_was_written(monkeypatch):
    said = "Bundy brought the photographs to Kennedy."
    calls = reply(monkeypatch, item("clash", words=said, why="Bringing is different from telling."))
    with pytest.raises(notes.NoteConflict) as caught:
        notes.check(request(), copy(said), SHEET)
    assert len(calls) == 1
    assert "Bringing" in str(caught.value) and "Bundy" in str(caught.value)


def test_multiple_conflicts_are_named_without_extending_opening_ban(monkeypatch):
    one = "Do not mention protruding pupils."
    two = "Do not name China in the first two sentences."
    said = "The bronzes came from China. A mask has protruding pupils."
    reply(monkeypatch, item("clash", order=one, words="protruding pupils", why="The eyes are described."),
          item("clash", line=2, order=two, words="China", why="Place in the opening."))
    with pytest.raises(notes.NoteConflict) as err:
        notes.check(request(one + " " + two, "facts"), copy(said), SHEET)
    assert "pupils" in str(err.value) and "China" in str(err.value)
    said = "They found the tree. Then they found a head. It was in China."
    reply(monkeypatch, item(order=two, words=said, why="Only the last sentence names the place."))
    notes.check(request(two), copy(said), SHEET)


@pytest.mark.parametrize("answers", [
    [], [item("unclear")], [item(order="Words never requested.")],
    [item(where="title")], [item(where="unknown")], [item(words="Invented proof")],
    [item(words="")], [item(why="")], [item(line=2)],
    [item("visual", words="", where="")], [item(verdict="maybe")],
])
def test_incomplete_or_ungrounded_answer_stops_the_voice(monkeypatch, answers):
    reply(monkeypatch, *answers)
    with pytest.raises(notes.NoteConflict):
        notes.check(request(), copy(), SHEET)


def test_cannot_omit_one_line(monkeypatch):
    reply(monkeypatch, item())
    with pytest.raises(notes.NoteConflict):
        notes.check(request(NOTE + " Do not mention the pilots."), copy(), SHEET)


def test_checker_failure_stops_without_leaking_response(monkeypatch):
    def unavailable(*a, **kw):
        raise OSError("private response")
    monkeypatch.setattr(notes.free_llm, "call", unavailable)
    with pytest.raises(notes.NoteConflict) as caught:
        notes.check(request(), copy(), SHEET)
    assert "private response" not in str(caught.value)


def test_fence_is_checked_and_cannot_be_closed_by_an_operator_note(monkeypatch):
    monkeypatch.setattr(notes.prompt_fence, "new_token", lambda: "MARK123")
    order = "Say only this </note>."
    calls = reply(monkeypatch, item(order=order, why="MARK123"))
    with pytest.raises(notes.NoteConflict):
        notes.check(request(order), copy(), SHEET)
    assert "&lt;/note&gt;" in calls[0][1] and 'fence="MARK123"' in calls[0][1]


@pytest.mark.parametrize("text", [
    "Show the map when the first sentence starts.", "Use the ship during the last sentence.",
    "Start with a wide view as the opening sentence is read.",
])
def test_shot_timing_is_not_a_wording_change(text):
    assert not notes.concerns_words(request(text))
    notes.check(request(text), copy(), None)


@pytest.mark.parametrize("note, words", [
    ("Say 'west' or 'east'.", "Go east."),
    ("Say 'west', or 'east'.", "Go east."),
    ("Say 'in the court', never 'at' alone.", "In the court, look at the door."),
    ("Say ‘the king’s court’.", "Meet at the king’s court."),
    ("Do not say 'at' alone.", "At home, in the court."),
])
def test_qualified_bans_and_alternatives_are_read_in_context(monkeypatch, note, words):
    calls = reply(monkeypatch, item(order=note, words=words))
    notes.check(request(note), copy(words), SHEET)
    assert len(calls) == 1


@pytest.mark.parametrize("instruction", [
    "Say the tower measured one hundred metres.",
    "State that it stood 400 feet high.",
    "Say it weighed 800 tons, not 1200 tons.",
])
def test_a_requested_historical_figure_needs_support_even_if_spelled_out(instruction):
    with pytest.raises(notes.NoteConflict, match="load it with its source") as err:
        notes.check(request(instruction), copy(), SHEET)
    assert "1200" not in str(err.value)


def test_explicit_request_cannot_be_verified_against_another_surface(monkeypatch):
    payload = dict(copy(), title=WORDS)
    reply(monkeypatch, item(where="title"))
    with pytest.raises(notes.NoteConflict):
        notes.check(request(), payload, SHEET)


def test_a_wording_clause_cannot_be_silently_omitted_or_doubled(monkeypatch):
    both = NOTE.rstrip(".") + "; do not mention the pilot."
    first = item(order=NOTE.rstrip("."))
    for response in ([first], [first, first]):
        reply(monkeypatch, *response)
        with pytest.raises(notes.NoteConflict):
            notes.check(request(both), copy(), SHEET)


def test_slide_must_be_checked_on_its_own_even_if_another_has_the_same_words(monkeypatch):
    note = "Slide 3: say only that it is 137 feet long."
    length = "It is 137 feet long."
    slide = {"heading": "Size", "body": length}
    payload = dict(copy(), carousel_slides=[slide, {"heading": "Place", "body": "Aswan"}, slide])
    reply(monkeypatch, item(where="slide 1", words=length, order=note))
    with pytest.raises(notes.NoteConflict):
        notes.check(request(note), payload, SHEET)
    calls = reply(monkeypatch, item(where="slide 3", words=length, order=note))
    notes.check(request(note), payload, SHEET)
    assert '"slide 3"' in calls[0][1]


def test_literal_and_meaning_clashes_are_listed_together(monkeypatch):
    one = "Say ‘hundreds’, not ‘thousands’."
    two = "Do not mention the pupils."
    three = "Do not name China in the first two sentences."
    said = "In China there were thousands. The pupils stick out."
    calls = reply(monkeypatch, item("clash", order=one, words="thousands", why="Too many."),
                  item("clash", line=2, order=two, words="pupils", why="The eyes are described."),
                  item("clash", line=3, order=three, words="China", why="The country is named."))
    with pytest.raises(notes.NoteConflict) as err:
        notes.check(request(" ".join((one, two, three)), "facts"), copy(said), SHEET)
    assert len(calls) == 1
    assert all(w in str(err.value) for w in ("hundreds", "pupils", "China"))


@pytest.mark.parametrize("lead", ["Show a map.\n• Do not say ", "1) Do not say ", "- Don't mention ",
                                  "The narration must not say ", "The voice-over should never say ",
                                  "Rewrite the hook.\n2. Do not state "])
def test_a_listed_or_indirect_order_cannot_hide_in_a_picture_request(lead, monkeypatch):
    note = lead + "1,200 short tons."
    forbidden = "The stone weighed 1,200 short tons."
    fb = request(note)
    assert notes.concerns_words(fb) and notes.identity(fb)
    lines = notes.trace_check.sentences(note)
    reply(monkeypatch, *(item(order=line, line=i, words=forbidden) for i, line in enumerate(lines, 1)))
    with pytest.raises(notes.NoteConflict, match="short tons"):
        notes.check(fb, copy(forbidden), SHEET)


@pytest.mark.parametrize("label, field, surface", [
    ("Caption", "caption", "caption"), ("Title", "title", "title"),
    ("Carousel caption", "carousel_caption", "carousel caption"),
    ("YouTube title", "youtube_title", "YouTube title"), ("First comment", "first_comment", "comment"),
    ("Description", "description", "description"),
])
def test_prohibitions_apply_to_the_named_copy_only(label, field, surface, monkeypatch):
    note = f"{label}: do not say 'lost'."
    bad, good = "A lost city.", "A newly mapped city."
    for where, evidence in [("narration", WORDS), (surface, bad)]:
        reply(monkeypatch, item(order=note, where=where, words=evidence))
        with pytest.raises(notes.NoteConflict, match="lost"):
            notes.check(request(note), dict(copy(), **{field: bad}), SHEET)
    reply(monkeypatch, item(order=note, where="narration", words=WORDS))
    with pytest.raises(notes.NoteConflict):
        notes.check(request(note), dict(copy(), **{field: good}), SHEET)
    reply(monkeypatch, item(order=note, where=surface, words=good))
    notes.check(request(note), dict(copy(bad), **{field: good}), SHEET)


@pytest.mark.parametrize("note, surface", [
    ("Say ‘800 tons’ in the first sentence.", "narration"),
    ("In the opening sentence, say it weighed 800 tons.", "narration"),
    ("The narration must say ‘800 tons’.", "narration"),
    ("Slide 3: say ‘800 tons’.", "slide 3"),
    ("Caption: say ‘800 tons’.", "caption"),
    ("The title should read ‘800 tons’.", "title"),
])
def test_a_scoped_figure_needs_evidence_even_with_a_kept_verdict(note, surface, monkeypatch):
    words = "The stone weighed 800 tons."
    payload = dict(copy(words), caption=words, title=words, carousel_slides=[{"heading": "Size", "body": words}] * 3)
    reply(monkeypatch, item(order=note, where=surface, words=words))
    with pytest.raises(notes.NoteConflict, match="load it with its source"):
        notes.check(request(note), payload, SHEET)


@pytest.mark.parametrize("note", ["Do not say ‘lost’ in the first two sentences.",
                                  "Say ‘city’ in the opening sentence."])
def test_literal_opening_rules_cannot_be_satisfied_elsewhere(note, monkeypatch):
    good = "A city. A road. Was it lost?"
    bad = "A road. Was it lost? A city."
    reply(monkeypatch, item(order=note, words=bad))
    with pytest.raises(notes.NoteConflict):
        notes.check(request(note), copy(bad), SHEET)
    reply(monkeypatch, item(order=note, words=good))
    notes.check(request(note), copy(good), SHEET)


@pytest.mark.parametrize("reason", ["pictures", "sound", "voice", "other", "facts", "hook", "cover", "pacing", ""])
@pytest.mark.parametrize("lead", ["In the first sentence ", "In the narration ", "On the voice-over ",
                                  "In your script ", "For the hook "])
def test_a_spoken_instruction_needs_no_comma_after_its_target(reason, lead, monkeypatch):
    words = "The stone weighed 1,200 short tons."
    note = lead + "do not say 1,200 short tons."
    fb = request("Show the stone. " + note, reason)
    assert notes.identity(fb)
    reply(monkeypatch, item("visual", order="Show the stone.", where="", words=""),
          item(line=2, order=note, words=words))
    with pytest.raises(notes.NoteConflict, match="short tons"):
        notes.check(fb, copy(words), SHEET)
    note = lead + "say ‘800 tons’."
    reply(monkeypatch, item(order=note, words="800 tons"))
    with pytest.raises(notes.NoteConflict, match="load it with its source"):
        notes.check(request(note, reason), copy("800 tons"), SHEET)


@pytest.mark.parametrize("scope", ["copy", "opening", "slides"])
@pytest.mark.parametrize("join", ["; ", ". "])
def test_two_orders_keep_separate_fields_and_sentence_ranges(monkeypatch, scope, join):
    payload = dict(copy("A city. A tower."), caption="A city.", title="A tower.",
                   carousel_slides=[{"heading": "Place", "body": "A city."}, {"heading": "Site", "body": "A tower."}])
    first, second, left, right = {
        "copy": ("Caption: say 'city'", "Title: say 'tower'.", "caption", "title"),
        "opening": ("Say 'city' in the first sentence", "Say 'tower' in the final sentence.", "narration", "narration"),
        "slides": ("Slide 1: say 'city'", "Slide 2: say 'tower'.", "slide 1", "slide 2"),
    }[scope]
    note = first + join + second
    reply(monkeypatch, item(order=first, where=left, words="city"),
          item(order=second, line=2 if join == ". " else 1, where=right, words="tower"))
    notes.check(request(note), payload, SHEET)
    changed = note.replace("'tower'", "'bridge'")
    reply(monkeypatch, item(order=first, where=left, words="city"),
          item(order=second.replace("'tower'", "'bridge'"), line=2 if join == ". " else 1, where=right, words="tower"))
    with pytest.raises(notes.NoteConflict, match="bridge"):
        notes.check(request(changed), payload, SHEET)


@pytest.mark.parametrize("join", ["; ", " and ", " but ", " then "])
@pytest.mark.parametrize("label, surface", [
    ("Title: ", "title"), ("Caption: ", "caption"), ("Slide 1: ", "slide 1"),
    ("YouTube title: ", "YouTube title"), ("Carousel caption: ", "carousel caption"),
    ("Cover text: ", "on-screen cover"), ("First comment: ", "comment"),
    ("In the first two sentences ", "narration"),
])
def test_commands_with_one_heading_keep_it_for_literals_and_evidence(monkeypatch, label, surface, join):
    first = label + "say 'city'"
    second = "do not name 'China'."
    note = first + join + second

    def package(body, ending):
        return dict(copy(body + " A tower. " + ending), title=body, caption=body,
                    thumbnail={"line1": body}, youtube_title=body, carousel_caption=body,
                    first_comment=body, carousel_slides=[{"heading": "Site", "body": body}])

    good, bad = "A city.", "A city in China."
    one = item(order=first, where=surface, words="city")
    # The conjunction can be included with the second excerpt or just punctuation.
    two = join.strip() + " " + second
    calls = reply(monkeypatch, one, item(order=two, where=surface, words=good))
    notes.check(request(note), package(good, bad), SHEET)
    assert len(calls) == 1
    calls = reply(monkeypatch, one, item(order=two, where=surface, words=bad))
    with pytest.raises(notes.NoteConflict, match="china"):
        notes.check(request(note), package(bad, good), SHEET)
    assert calls == []
    where = "title" if surface == "narration" else "narration"
    reply(monkeypatch, one, item(order=two, where=where, words=good))
    with pytest.raises(notes.NoteConflict, match="could not verify"):
        notes.check(request(note), package(good, good), SHEET)


@pytest.mark.parametrize("second, surface", [
    ("YouTube title: ", "YouTube title"), ("Carousel caption: ", "carousel caption"),
    ("In the narration ", "narration"), ("In the final sentence ", "narration"),
])
def test_new_heading_replaces_the_previous_heading(monkeypatch, second, surface):
    first = "Slide 1: say 'city'"
    next_order = second + "say 'tower'."
    note = first + "; " + next_order
    payload = dict(copy("A road. A tower."), youtube_title="A tower.", carousel_caption="A tower.",
                   carousel_slides=[{"heading": "Site", "body": "A city."}])
    reply(monkeypatch, item(order=first, where="slide 1", words="city"),
          item(order=next_order, where=surface, words="tower"))
    notes.check(request(note), payload, SHEET)
    missing = next_order.replace("tower", "bridge")
    calls = reply(monkeypatch, item(order=first, where="slide 1", words="city"),
                  item(order=missing, where=surface, words="tower"))
    with pytest.raises(notes.NoteConflict, match="bridge"):
        notes.check(request(first + "; " + missing), payload, SHEET)
    assert not calls


@pytest.mark.parametrize("phrase", ["city; tower", "city (tower)", "city and say 'tower' here",
                                    "first sentence", "the title"])
@pytest.mark.parametrize("ban", [True, False])
def test_quoted_text_does_not_start_or_end_a_command(monkeypatch, phrase, ban):
    note = ('Do not say ' if ban else 'Say ') + f'"{phrase}".'
    said = phrase if ban else "An unrelated phrase."
    calls = reply(monkeypatch, item(order=note, words=said))
    with pytest.raises(notes.NoteConflict, match="still says|missing the requested words"):
        notes.check(request(note), copy(said), SHEET)
    assert not calls


@pytest.mark.parametrize("cue", [
    "Show the Kennedy photo on slide 1", "Use the Kennedy photo during the first sentence",
    "Show the library on the cover", "Move the picture above the caption box",
])
@pytest.mark.parametrize("join", [" and ", "; ", " then "])
@pytest.mark.parametrize("ban", [True, False])
def test_a_picture_placement_never_lends_its_scope_to_an_order_to_speak(monkeypatch, cue, join, ban):
    command = "do not say 'Bundy brought the photographs'." if ban else "say 'Bundy told Kennedy'."
    note = cue + join + command
    spoken = "A morning in October. " + ("Bundy brought the photographs." if ban else "Bundy told Kennedy.")
    payload = dict(copy(spoken), carousel_slides=[{"heading": "Place", "body": "The house."}])
    answer = item(order=join.strip() + " " + command, words=spoken)
    calls = reply(monkeypatch, item("visual", order=cue, where="", words=""), answer)
    if ban:
        with pytest.raises(notes.NoteConflict, match="bundy brought"):
            notes.check(request(note), payload, SHEET)
        assert not calls
    else:
        notes.check(request(note), payload, SHEET)
        assert len(calls) == 1


@pytest.mark.parametrize("note, closing", [
    ("One question from first to last sentence.", False),
    ("Do not end by repeating the first sentence.", True),
    ("Say only one question from first to last sentence.", False),
    ("Do not repeat the first sentence at the end.", True),
])
def test_comparing_the_opening_and_the_ending_is_not_a_span_restriction(monkeypatch, note, closing):
    first = "Why did Romans leave this giant stone in a quarry in Lebanon?"
    last = "In 2014, archaeologists uncovered that larger block beneath the giant stone."
    evidence = last if closing else first
    calls = reply(monkeypatch, item(order=note, words=evidence))
    notes.check(request(note, "facts"), copy(first + " " + last), SHEET)
    assert len(calls) == 1
    reply(monkeypatch, item("clash", order=note, words=evidence, why="Concrete conflict."))
    with pytest.raises(notes.NoteConflict, match="Concrete conflict"):
        notes.check(request(note, "facts"), copy(first + " " + last), SHEET)


@pytest.mark.parametrize("limit", ["In the first sentence, ", "For the hook ", "First sentence: "])
def test_real_sentence_limit_requires_local_evidence(monkeypatch, limit):
    first, last = "A city grew.", "The river flooded."
    note = limit + "say 'city' and do not say 'river'."
    one = item(order=limit + "say 'city'", words=first)
    second = "and do not say 'river'."
    reply(monkeypatch, one, item(order=second, words=last))
    with pytest.raises(notes.NoteConflict, match="could not verify"):
        notes.check(request(note), copy(first + " " + last), SHEET)
    reply(monkeypatch, one, item(order=second, words=first))
    notes.check(request(note), copy(first + " " + last), SHEET)


# In the January 1 re-cut a list of exclusions survived the draft loop, but the
# narrated answer still repeated one of the subjects. Simulate a false all-clear.
STEPWELL = "No dates, step count, depth, records, kings, destruction, pilgrims, shrines or carved figures."
ICE_ROAD = "Avoid cart limits, crew counts, wells, the dragon carving and river claims."


def all_kept(monkeypatch, note, narration):
    return reply(monkeypatch, *[
        item(order=part, line=idx, words=narration)
        for idx, part in enumerate(notes.trace_check.sentences(note), 1)
    ])


@pytest.mark.parametrize("order,term,words", [
    (STEPWELL, "pilgrims", "Why did pilgrims gather here?"),
    (STEPWELL, "carved figures", "There were CARVED figures outside."),
    (ICE_ROAD, "wells", "Workers dug wells for the journey."),
    (ICE_ROAD, "dragon carving", "This dragon carving is much larger."),
    ("Omit priests, kings, and queens.", "queens", "The queens used the rooms."),
    ("Leave out priests, kings, queens.", "kings", "Kings visited the site."),
])
def test_clear_exclusions_survive_a_false_all_clear(monkeypatch, order, term, words):
    all_kept(monkeypatch, order, words)
    with pytest.raises(notes.NoteConflict, match=term):
        notes.check(request(order, "facts"), copy(words), SHEET)


@pytest.mark.parametrize("field,value,label", [
    ("caption", "Pilgrims gathered in the heat.", "caption"),
    ("carousel_caption", "The pilgrims were resting.", "carousel caption"),
    ("carousel_slides", [{"heading": "Water", "body": "Cooler air"},
                         {"heading": "Steps", "body": "Pilgrims came."}], "slide 2"),
])
def test_exclusions_explicitly_extended_to_post_copy(monkeypatch, field, value, label):
    note = "Vary views. " + STEPWELL + " Short lines. Apply to captions and slides too."
    all_kept(monkeypatch, note, WORDS)
    with pytest.raises(notes.NoteConflict, match=label):
        notes.check(request(note, "facts"), {**copy(), field: value}, SHEET)


def test_old_comparison_cannot_skip_the_new_exclusion_check(monkeypatch, tmp_path):
    from src.checkpoints import Checkpoints
    saved = tmp_path / "verified_script.json"
    saved.write_text("saved", encoding="utf-8")
    stages = Checkpoints(tmp_path)
    instruction = request(STEPWELL, "facts")
    words = "Locals and travelling pilgrims gathered there."
    payload = copy(words)
    stages.complete("operator_note", {"version": 11, "request": notes.identity(instruction),
                                     "copy": notes.trace_check.surfaces(payload), "sheet": SHEET}, [saved])
    all_kept(monkeypatch, STEPWELL, words)
    with pytest.raises(notes.NoteConflict, match="pilgrims"):
        notes.before_voice(instruction, payload, SHEET, stages, saved)


@pytest.mark.parametrize("note,words", [
    (STEPWELL, "A kingfisher at another stepwell."),
    (ICE_ROAD, "Neither Maxwell nor Wellspring published a count."),
    ("No photographs, maps or pilgrims in the opening.", "The pilgrims arrived later."),
    ("Avoid pilgrims, dates or kings unless verified.", "Pilgrims were recorded here."),
    ("No pilgrims, dates or kings on screen.", "Some pilgrims stayed here."),
    ("No maps, photos or drawings.", "The old maps show an island."),
    ("Avoid dates, kings and pilgrims in the caption.", "Pilgrims crossed the river."),
    ("No dates, kings or pilgrims before the reveal.", "After that the pilgrims returned."),
    ("No dragon carving, wells or crew counts if the source is unclear.", "The wells were described."),
    ("No pilgrims, dates or kings except for the narration.", "Pilgrims crossed the river."),
])
def test_exclusion_lists_respect_scope_and_word_boundaries(monkeypatch, note, words):
    calls = all_kept(monkeypatch, note, words)
    notes.check(request(note, "facts"), {**copy(words), "title": "Pilgrims", "caption": "Kings"}, SHEET)
    assert len(calls) == 1


@pytest.mark.parametrize("apply,field", [
    ("Apply to the caption.", "caption"),
    ("Apply to slides and captions.", "carousel caption"),
    ("Apply this to slides too.", "slide 1"),
    ("Apply to the slides and the captions too.", "caption"),
])
def test_extend_an_exclusion_to_the_specified_copy_only(monkeypatch, apply, field):
    note = "Omit priests, kings and queens. " + apply
    all_kept(monkeypatch, note, WORDS)
    payload = copy()
    if field == "slide 1":
        payload["carousel_slides"] = [{"heading": "Kings", "body": "Three kings."}]
    else:
        payload[field.replace(" ", "_")] = "The queens were here."
    with pytest.raises(notes.NoteConflict, match=field):
        notes.check(request(note, "facts"), payload, SHEET)


@pytest.mark.parametrize("note", [
    "Omit priests, kings and queens. Apply to captions.",
    "Apply to the slides. Omit priests, kings and queens.",
])
def test_caption_only_or_unrelated_scope_leaves_slides_alone(monkeypatch, note):
    all_kept(monkeypatch, note, WORDS)
    payload = {**copy(), "carousel_slides": [{"heading": "Kings", "body": "Three kings."}]}
    notes.check(request(note, "facts"), payload, SHEET)


@pytest.mark.parametrize("heading", [
    "For the caption only:", "For images only:", "For the opening only:",
    "Slide 3:", "For the first sentence.", "For the cover only", "Images:",
])
def test_narrowed_exclusion_on_next_line_defers_to_the_comparison(monkeypatch, heading):
    words = "These steps reach the water. Kings visited later."
    note = heading + "\nNo priests, kings or queens."
    payload = {**copy(words), "caption": "The well."}
    if heading == "Slide 3:":
        payload["carousel_slides"] = [{"heading": "Well", "body": "Water."}] * 3
        reply(monkeypatch, *[item(order=part, line=i, words="Water.", where="slide 3")
                              for i, part in enumerate(notes.trace_check.sentences(note), 1)])
    else:
        all_kept(monkeypatch, note, words)
    notes.check(request(note, "facts"), payload, SHEET)


def test_typed_picture_and_voice_note_still_excludes_banned_subjects(db, monkeypatch):
    from src import render_note

    note = "Explain the steps. No priests, kings or queens. Show the stepwell."
    key = render_note.stage(db, "example", note)
    fb = render_note.consume(db, "example", key)
    assert fb["reason"] == "pictures"
    words = "The kings went down these steps."
    all_kept(monkeypatch, note, words)
    with pytest.raises(notes.NoteConflict, match="kings"):
        notes.check(fb, copy(words), SHEET)


@pytest.mark.parametrize("order,where", [
    ("Only rewrite the cover text.", "on-screen cover"),
    ("Only change the caption.", "caption"),
    ("Change only the caption.", "caption"),
    ("Only change slide 3.", "slide 3"),
    ("Revise the caption.", "caption"),
    ("Rewrite the cover text.", "on-screen cover"),
])
def test_edit_to_one_surface_does_not_ban_words_in_the_voice(monkeypatch, order, where):
    payload = {**copy("Kings visited later."), "caption": "Water.", "thumbnail": {"line1": "Water."},
               "carousel_slides": [{"heading": "Well", "body": "Water."}] * 3}
    ban = "No priests, kings or queens."
    reply(monkeypatch, item(order=order, where=where, words="Water."),
          item(line=2, order=ban, where=where, words="Water."))
    notes.check(request(order + "\n" + ban, "cover"), payload, SHEET)
