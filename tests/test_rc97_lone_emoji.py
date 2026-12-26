"""rc97: no caption has a line of only an emoji.

Production, 2026-12-26: a caption's first sentence was taken out and its emoji stayed, a line of its own, so the caption
opened on it and the short captions read "<name>: <emoji>". The topic here is made up."""
import pytest

from src import platform_copy, short_caption
from src.platform_copy import without_lone_emoji
from src.script_engine import ScriptPackage, normalize_copy, without_blocked_sentences

BODY = "Bones tell of settlers from the coast. They came by sea."


@pytest.mark.parametrize("text, said", [
    (f"🏔️\n{BODY}\n\n#Tarn", "Bones tell of settlers from the coast. 🏔️ They came by sea.\n\n#Tarn"),
    ("🏔️\n\nWho built it?\n#Tarn", "Who built it? 🏔️\n#Tarn"),
    ("⭐🏔️\nSt. Paul stood here. It rained.", "St. Paul stood here. ⭐🏔️ It rained."),   # never inside an abbreviation
    ("The town kept a secret.\n🏔️\nIts walls stand.", "The town kept a secret. 🏔️\nIts walls stand."),
    ("The town kept a secret.\n\n🏔️\n\n#Tarn\n📷 Ann Lee, CC BY 4.0",
     "The town kept a secret. 🏔️\n\n#Tarn\n📷 Ann Lee, CC BY 4.0"),
    ("🏔️\nBones tell of settlers.🦴", "Bones tell of settlers.🦴"),                       # it has its own
    ("🏔️\n" + "a" * 124 + ".", "a" * 124 + "."),                                         # no room before "more"
])
def test_a_lone_emoji_goes_to_a_sentence_or_away(text, said):
    assert without_lone_emoji(text) == said
    assert without_lone_emoji(said) == said


@pytest.mark.parametrize("text", ["", "🏔️", "🏔️\n#Tarn", f"🏔️ {BODY}", f"{BODY} 🏔️\n\n\nOdd  spacing kept.\n#Tarn",
                                  "1902\nThe year it was found."])
def test_any_other_text_is_returned_as_it_is(text):
    assert without_lone_emoji(text) == text


@pytest.fixture
def written(curated_payload):
    return ScriptPackage.model_validate({k: v for k, v in curated_payload.items() if k in ScriptPackage.model_fields})


def test_a_draft_s_captions_and_every_platform_s_text_are_free_of_it(written):
    tags = "\n\n#Tarn #Hill #History"
    package = normalize_copy(written.model_copy(update={
        "caption": f"🏔️\n{BODY}{tags}", "carousel_caption": f"🦴\n{BODY}{tags}"}))
    assert package.caption.startswith("Bones tell of settlers from the coast. 🏔️")
    assert package.carousel_caption.startswith("Bones tell of settlers from the coast. 🦴")
    for text in platform_copy.platform_captions(package.caption, "Tarn Hallow").values():
        assert not any(platform_copy.only_emoji(line) for line in text.splitlines())


def test_the_short_captions_of_a_kept_payload_do_not_open_on_it():
    """A review made before this release holds the line in its payload: its short texts are made again without it."""
    subject = short_caption.Subject("Tarn Hallow", ("tarn", "hallow"), ("tarn", "hallow"))
    for make in (short_caption.reel_texts("A hill town", tiktok=True), short_caption.carousel_texts):
        made = short_caption.fit(f"🏔️\n{BODY}\n\nWhat drew them here?\n\n#Tarn", ["#Tarn", "#Hill", "#History"],
                                 short_caption.Credit(), "", make, subject=subject)
        for label, text in made.texts.items():
            assert "Tarn Hallow: 🏔️" not in text and "coast. 🏔️" in text, label
            assert not any(platform_copy.only_emoji(line) for line in text.splitlines()), label


def test_a_blocked_sentence_takes_its_emoji_with_it(curated_payload):
    claim = "The town was pulled up from the bottom of a lake."
    lines = curated_payload["caption"].split("\n")
    payload = dict(curated_payload, caption="\n".join([lines[0], "", f"{claim} 🏔️", *lines[1:]]))
    out = without_blocked_sentences(payload, f"1 blocking claim(s): '{claim}' (caption; untraced: no fact)")
    assert claim not in out["caption"] and "🏔️" not in out["caption"]


def test_an_edit_text_is_saved_without_the_line(db, tmp_path, monkeypatch):
    import main
    from tests import test_rc87_edit_text_scope as rc87
    review = rc87.review.__wrapped__(db, tmp_path, monkeypatch)
    rc87._strict_checkers(monkeypatch, [])
    main.PipelineCoordinator.edit_copy(review, "review", {"caption": "🏔️\nThe slabs line the plaza.\n\n#History"})
    assert db.get_run("review")["script_payload"]["caption"].startswith("The slabs line the plaza. 🏔️\n")
