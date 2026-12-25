"""rc92 (2026-12-25): "This video is licensed CC BY-SA 4.0" promised the voice, music and effects too, which our
providers' terms do not let us offer. The post, the credits page and the short line now offer our edit of the pictures
alone; what was approved with the earlier sentence is recognised and posts as it was; and a share-alike photo is taken
only where the pool has too few others that show the topic."""
import json

import pytest

from src import config, credits, publishable, publisher
from src.credits import EARLIER_SHARE_ALIKE_NOTICE as EARLIER
from src.credits import SHARE_ALIKE_NOTICE as NOTICE
from src.credits import add_provenance_attributions, required_credits
from tests import test_rc91_credits_page as rc91
from tests.test_rc91_credits_page import (
    CAPTION,
    PAGE,
    PHOTOS,
    _approved,
    _credit,
    _envelope,
    _fit,
    _ledger,
    _publish,
    _serve,
)

page_on, web, stone = rc91.page_on, rc91.web, rc91.stone   # its fixtures
NOT_ALIKE = [PHOTOS[0], PHOTOS[1], PHOTOS[3]]


def test_the_sentence_offers_our_edit_and_not_the_sound():
    assert NOTICE == ("🎬 Our edit of the pictures: CC BY-SA 4.0, sound not included: "
                      "https://creativecommons.org/licenses/by-sa/4.0/")
    assert "video is licensed" not in NOTICE


@pytest.mark.parametrize("notice", [NOTICE, EARLIER])
def test_both_sentences_are_the_pipelines_own_wherever_lines_are_read(notice):
    from src.bait_check import strip_bait
    from src.content_ledger import caption_body
    from src.figure_gate import is_credit_line as figures_skip
    from src.platform_copy import split_caption
    from src.publishable import retag
    text = f"The words.\n\n#A\n\n{notice}"
    assert credits.is_attribution_line(notice) and credits.is_credit_line(notice) and figures_skip(notice)
    assert credits.keep_attribution(text, "New words.") == f"New words.\n\n{notice}"
    assert credits.split_attribution(text)[1] == [notice] and credits.without_credit_lines(text) == "The words.\n\n#A"
    assert split_caption(text)[0] == ["The words."] and retag(text, ["#A"]).endswith(notice)
    assert strip_bait(text)[0] == text and notice not in caption_body(text)


def test_writing_the_credits_replaces_the_earlier_sentence_once_and_nothing_else(tmp_path):
    data = _ledger(tmp_path)
    ledger = tmp_path / "provenance.json"
    now = add_provenance_attributions({"caption": "A.", "description": "B."}, ledger)
    before = {k: v.replace(NOTICE, EARLIER) for k, v in now.items()}
    assert EARLIER in before["caption"] and EARLIER in before["description"]
    assert add_provenance_attributions(dict(before), ledger) == now
    both = {"caption": before["caption"] + "\n\n" + NOTICE, "description": now["description"]}
    again = add_provenance_attributions(both, ledger)["caption"]
    assert again.count(NOTICE) == 1 and EARLIER not in again
    assert next(i for i in required_credits(data) if i["kind"] == "share_alike")["line"] == NOTICE


# ------------------------------------------------------------------------------------------------ the release gate
def _gate(stone, monkeypatch, caption, **run):
    """The gate's own check on a real ledger; everything about the video itself is left out. `caption`, or its text."""
    from src import release
    db, run_dir, payload = stone
    monkeypatch.setattr(release, "verify_provenance_integrity", lambda ledger: True)
    monkeypatch.setattr(release, "provenance_problems", lambda ledger: {"problems": [], "missing_intermediates": 0})
    row = {**db.get_run("run_stone"), "script_payload": {**payload, "caption": caption}, **run}
    report = release.write_release_report(row)
    return next(c for c in report["checks"] if c["name"] == "share_alike_licence")


def test_the_gate_asks_for_the_new_sentence_and_keeps_what_was_approved(stone, monkeypatch):
    _, _, payload = stone
    earlier = payload["caption"].replace(NOTICE, EARLIER)
    assert _gate(stone, monkeypatch, payload["caption"])["status"] == "pass"
    waiting = _gate(stone, monkeypatch, earlier)
    assert waiting["status"] == "fail" and NOTICE in waiting["detail"] and "promised the sound" in waiting["detail"]
    assert _gate(stone, monkeypatch, "No sentence.")["status"] == "fail"
    for status in ("approved", "scheduled", "published"):
        assert _gate(stone, monkeypatch, earlier, status=status)["status"] == "pass", status
    card = {publishable.APPROVED_COPY: {"reel.caption": earlier}}
    assert _gate(stone, monkeypatch, earlier, **card)["status"] == "pass"
    assert _gate(stone, monkeypatch, "No sentence.", status="scheduled")["status"] == "fail"


def test_a_post_approved_with_the_earlier_sentence_goes_out_word_for_word(stone, monkeypatch):
    db, run_dir, payload = stone
    earlier = {**payload, "caption": payload["caption"].replace(NOTICE, EARLIER)}
    db.update_run("run_stone", "pending_approval", script_payload=earlier)
    from src.telegram_state import put, review_fingerprint
    put(db, "review-media", "run_stone", review_fingerprint(db, "run_stone"))
    _, _, _, record = _approved((db, run_dir, earlier), monkeypatch)
    fields = publisher.reel_fields(_envelope(db, run_dir, earlier)["metadata"])
    assert EARLIER in fields["caption"] and NOTICE not in fields["caption"]
    assert (fields["caption"], fields["facebook_caption"]) == (
        record["copy"]["reel.caption"], record["copy"]["reel.facebook_caption"])


# ------------------------------------------------------------------------------------------------ the credits page
WORDS = ("Our edit of the pictures in this video (crops, movement, layout, maps and text) is licensed CC BY-SA 4.0. "
         "The slides of its picture posts are licensed the same way. Each photo and clip keeps its own licence, listed "
         "below. The voice, music and sound effects are not covered by this licence and keep their own terms. Our name "
         "and logo are not covered either.")


def test_the_page_says_what_is_offered_and_is_checked_by_its_words(page_on, tmp_path):
    import re
    data = _ledger(tmp_path)
    text = page_on.page_html({"title": "S", "versions": [page_on.record_of("run_a", tmp_path)]})
    assert WORDS in " ".join(re.sub(r"<[^>]+>", "", text).split())
    assert "video and picture posts are licensed" not in text
    required = required_credits(data, tmp_path)
    assert not page_on.Page.read("a", text, "run_a").missing(required)
    for wrong in (text.replace("sound effects are not covered", "sound effects are covered"),
                  re.sub(r"<p>Our edit.*?</p>", '<p>This episode\'s video and picture posts are licensed <a href="'
                         'https://creativecommons.org/licenses/by-sa/4.0/">CC BY-SA 4.0</a>.</p>', text)):
        assert wrong != text
        assert [i["kind"] for i in page_on.Page.read("a", wrong, "run_a").missing(required)] == ["share_alike"]
    _ledger(tmp_path, NOT_ALIKE)
    assert "Our edit" not in page_on.page_html({"title": "S", "versions": [page_on.record_of("run_a", tmp_path)]})


# ------------------------------------------------------------------------------------------------ the short line
def test_the_line_names_the_licence_of_our_edit_only_with_a_share_alike_picture():
    from src.credits import is_short_credit_line
    line = _credit().line(None, PAGE)
    assert line == f"📷 Ann Lee, Kim Oh, Sam Roe (CC BY / BY-SA, cropped; picture edit BY-SA 4.0). Credits: {PAGE}"
    assert "picture edit" not in _credit(NOT_ALIKE).line(None, PAGE)
    assert all(is_short_credit_line(x) for x in (line, _credit(NOT_ALIKE).line(None, PAGE)))
    assert not _fit(CAPTION, _credit()).over


@pytest.mark.parametrize("said", [True, False])
def test_a_line_without_the_words_posts_only_where_it_was_approved_so(stone, web, page_on, monkeypatch, said):
    """A card approved before the line had the words posts as approved; one made since is refused without them."""
    db, run_dir, payload, record = _approved(stone, monkeypatch)
    _publish(page_on, db)
    _serve(web, page_on)
    assert record["short_copy"][publishable.OUR_EDIT_SAID] is True
    copy = {k: v.replace("; picture edit BY-SA 4.0", "") for k, v in record["short_copy"]["copy"].items()}
    assert copy != record["short_copy"]["copy"]
    short = {k: v for k, v in record["short_copy"].items() if said or k != publishable.OUR_EDIT_SAID}
    publishable.save_record(db, "run_stone", {**record, "short_copy": {**short, "copy": copy}})
    env = json.loads(json.dumps(_envelope(db, run_dir, payload)))
    assert env["credits"]["form"] == ("full" if said else "short")
    if not said:
        assert publisher.reel_fields(env["metadata"])["caption"] == copy["reel.caption"]
        assert publishable.on_page_of(env, run_dir).has_line(copy["reel.caption"])


# ---------------------------------------------------------------------------------------------- which photos are taken
def _pool(folder, alike, free, context=0, kept=()):
    rows = []
    for n in range(alike + free + context):
        licence = "CC BY-SA 4.0" if n < alike else "CC BY 4.0"
        verdict = {"shows_topic": "yes" if n < alike + free else "partly", "usable": True, "safe": True}
        rows.append({"file": f"{n:02d}_commons.jpg", "license": licence, "vision_review": verdict,
                     **({"operator_keep": True} if n in kept else {})})
    folder.mkdir(exist_ok=True)
    (folder / "credits.json").write_text(json.dumps({"reviewed": True, "images": rows}), encoding="utf-8")
    return [folder / r["file"] for r in rows]


@pytest.mark.parametrize("alike, free, context, kept, left", [
    (4, 9, 2, (), 0), (4, 12, 0, (), 0),        # enough others show the topic: none
    (4, 7, 2, (), 2), (9, 2, 0, (), 7),         # only as many as make up nine
    (2, 5, 0, (), 2),                           # never fewer photos than there were, short of nine
    (4, 9, 0, (1,), 1)])                        # one you kept stays
def test_a_share_alike_photo_is_taken_only_where_too_few_others_show_the_topic(tmp_path, monkeypatch, alike, free,
                                                                               context, kept, left):
    from src.image_review import open_first
    monkeypatch.setattr(config, "IMAGES_ALLOW_SHARE_ALIKE", True)
    paths = _pool(tmp_path / "topic", alike, free, context, kept)
    out = open_first(paths, tmp_path / "topic")
    taken = [p for p in out if int(p.name[:2]) < alike]
    assert len(taken) == left and len(out) >= min(9, len(paths)) and set(out) <= set(paths)
    assert int(out[0].name[:2]) >= alike or 0 in kept or kept                          # an open one leads
    assert open_first(paths[alike:], tmp_path / "topic") == paths[alike:]              # none share-alike: as given
