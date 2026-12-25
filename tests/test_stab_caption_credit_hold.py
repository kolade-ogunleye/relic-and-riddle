"""Stability (production, 2026-12-18): an approved episode was refused at its posting slot with "a licence credit is
missing from the text to be posted", though its stored caption carried every credit and the release gate had passed.

The posting clean-up (bait_check.strip_bait, through publishable.envelope_metadata) removes the pipeline's own closing
line (script_engine.SHARE_FALLBACK, a share and follow ask). When a credit line or the share-alike notice sat on the
line directly below it, the cut went on past the line break and took that line's opening emoji, so the credit no
longer read as one; and the release gate read the caption before the clean-up, so it passed what the slot refused.

  - a cut never leaves its line: every other line (credit, licence notice, hashtags, blank) is posted byte for byte
  - the release gate reads the credits in the text as it is posted (the publisher's own chain), so a credit any
    clean-up step loses holds the run at its review, with the reason the slot would give

The captions are written here in the layout a render leaves (one credit line a licence, a blank line, the notice
that the photos were adapted), with made-up files and authors. Offline: no model call, no network.
"""

import json
from pathlib import Path

import pytest

from src import bait_check, publishable
from src.bait_check import strip_bait
from src.script_engine import SHARE_FALLBACK

BODY = ("Beneath the old town a stair goes down eighteen levels. 🏛️\n\n"
        "Each level was cut by hand. Each was sealed with a rolling stone door.\n\n"
        "Would you go down to the lowest level?")
TAGS = "#History #Archaeology #AncientWorld"
NOTICE = ("🎬 Our edit of the pictures: CC BY-SA 4.0, sound not included: "
          "https://creativecommons.org/licenses/by-sa/4.0/")
BY_LINE = ("📷 CC BY 4.0 https://creativecommons.org/licenses/by/4.0 | Ann Lee: “File:Vault stair.jpg” "
           "https://commons.wikimedia.org/?curid=101 | “File:Stone door.jpg” https://commons.wikimedia.org/?curid=102")
SA_LINE = ("📷 CC BY-SA 4.0 https://creativecommons.org/licenses/by-sa/4.0 | Sam Roe: “File:Lower hall.jpg” "
           "https://commons.wikimedia.org/?curid=103")
ADAPTED = "🎬 Photos adapted for this video: cropped, with motion and text added."
PHOTOS_FIRST = BY_LINE + "\n" + SA_LINE + "\n" + NOTICE + "\n\n" + ADAPTED
NOTICE_FIRST = NOTICE + "\n" + BY_LINE + "\n" + SA_LINE + "\n\n" + ADAPTED

# The closing line directly above a credit line; directly above the share-alike notice; with the hashtags between.
# Each with the caption as it must be posted: the same bytes without the closing line.
ABOVE_A_CREDIT = BODY + "\n\n" + SHARE_FALLBACK + "\n" + PHOTOS_FIRST
ABOVE_THE_NOTICE = BODY + "\n\n" + SHARE_FALLBACK + "\n" + NOTICE_FIRST
HASHTAGS_BETWEEN = BODY + "\n\n" + SHARE_FALLBACK + "\n\n" + TAGS + "\n\n" + NOTICE_FIRST
LAYOUTS = [(ABOVE_A_CREDIT, BODY + "\n\n" + PHOTOS_FIRST), (ABOVE_THE_NOTICE, BODY + "\n\n" + NOTICE_FIRST),
           (HASHTAGS_BETWEEN, BODY + "\n\n" + TAGS + "\n\n" + NOTICE_FIRST)]
LAYOUT_IDS = ["above a credit line", "above the share-alike notice", "hashtags between"]

# The photos those lines credit, as a provenance ledger records them, each with its Commons page id.
PHOTOS = [
    ({"artist": "Ann Lee", "title": "File:Vault stair.jpg", "license": "CC BY 4.0", "attribution_required": True,
      "source_url": "https://commons.wikimedia.org/wiki/File:Vault_stair.jpg",
      "license_url": "https://creativecommons.org/licenses/by/4.0"}, 101),
    ({"artist": "Ann Lee", "title": "File:Stone door.jpg", "license": "CC BY 4.0", "attribution_required": True,
      "source_url": "https://commons.wikimedia.org/wiki/File:Stone_door.jpg",
      "license_url": "https://creativecommons.org/licenses/by/4.0"}, 102),
    ({"artist": "Sam Roe", "title": "File:Lower hall.jpg", "license": "CC BY-SA 4.0", "attribution_required": True,
      "source_url": "https://commons.wikimedia.org/wiki/File:Lower_hall.jpg",
      "license_url": "https://creativecommons.org/licenses/by-sa/4.0"}, 103),
]


def test_the_notices_written_here_are_the_pipelines_own():
    from src.credits import ADAPTED_NOTICE, SHARE_ALIKE_NOTICE
    assert (NOTICE, ADAPTED) == (SHARE_ALIKE_NOTICE, ADAPTED_NOTICE)
    assert [f.kind for f in bait_check.bait_findings(SHARE_FALLBACK)]   # the closing line is an ask on a Reel


# ---------------------------------------------------------------- 1: a cut never leaves its line

@pytest.mark.parametrize("caption, expected", LAYOUTS, ids=LAYOUT_IDS)
def test_the_closing_line_is_removed_and_the_line_below_it_is_posted_whole(caption, expected):
    out, left = strip_bait(caption)
    assert out == expected and left == []
    for line in (NOTICE, BY_LINE, SA_LINE, ADAPTED):   # each credit is still a line of its own
        assert line in out.split("\n"), line


def test_an_ask_that_ends_a_line_with_an_emoji_does_not_take_the_next_lines_emoji():
    caption = "A stair goes down eighteen levels. Tell us in the comments! 💬\n" + PHOTOS_FIRST
    assert strip_bait(caption) == ("A stair goes down eighteen levels.\n" + PHOTOS_FIRST, [])


def test_a_cut_changes_no_other_line_by_one_byte():
    """Doubled and trailing spaces, a run of blank lines and a closing line break on the other lines are not the
    cut's to tidy: only the line with the ask changes (here it goes whole)."""
    lines = ["A stair goes down  eighteen levels. ", "", "", "", SHARE_FALLBACK,
             "📷 CC BY 4.0 https://creativecommons.org/licenses/by/4.0 | Ann Lee: “File:Two  spaces.jpg” "
             "https://commons.wikimedia.org/?curid=104  ", " #History  #Archaeology", "", "", ADAPTED + " ", ""]
    out, left = strip_bait("\n".join(lines))
    assert out.split("\n") == [line for line in lines if line != SHARE_FALLBACK] and left == []


def test_a_caption_with_no_bait_is_unchanged_byte_for_byte():
    untidy = "A stair goes down  eighteen levels. \n\n\n" + BY_LINE + "  \n " + TAGS + "\n\n\n" + ADAPTED + " \n"
    for caption in (BODY + "\n\n" + TAGS + "\n\n" + NOTICE_FIRST, untidy):
        assert strip_bait(caption) == (caption, [])


def test_an_ask_that_leads_into_a_question_still_becomes_the_question():
    assert strip_bait("Tell us in the comments: who built it?") == ("Who built it?", [])
    caption = BODY + "\n\nTell us in the comments: who built it?\n" + PHOTOS_FIRST
    assert strip_bait(caption) == (BODY + "\n\nWho built it?\n" + PHOTOS_FIRST, [])


# ---------------------------------------------------------------- 2: the gate reads the text that is posted

def _run(folder, caption):
    """A run folder as a render leaves it: a provenance ledger for the three photos and their recorded page ids. No
    video: the media checks fail on their own; the credit check is the one read."""
    from src.credits import SOURCE_LINKS_FILE, sha256_file
    master = folder / "master.mp4"
    master.write_bytes(b"not a video")
    assets = []
    for i, (record, _) in enumerate(PHOTOS):
        photo = folder / f"photo_{i}.jpg"
        photo.write_bytes(bytes([i]) * 16)
        assets.append({**record, "path": photo.name, "sha256": sha256_file(photo), "rights_status": "verified"})
    (folder / SOURCE_LINKS_FILE).write_text(
        json.dumps({"page_ids": {record["source_url"]: page for record, page in PHOTOS}}), encoding="utf-8")
    (folder / "provenance.json").write_text(json.dumps({
        "status": "recorded", "issues": [], "master_video": {"path": master.name, "sha256": sha256_file(master)},
        "assets_count": len(assets), "assets": assets}), encoding="utf-8")
    payload = {"caption": caption, "description": "", "delivery_profile": "reel", "title": "The stair under the town",
               "hashtags": TAGS.split(), "topic_id": "t1"}
    return {"run_id": folder.name, "topic_id": "t1", "master_video_path": str(master), "script_payload": payload}


def _licence_credits(run):
    from src.release import write_release_report
    check = next(c for c in write_release_report(run)["checks"] if c["name"] == "licence_credits")
    return check["status"], " ".join(check["detail"]) if isinstance(check["detail"], list) else check["detail"]


def _envelope(db, monkeypatch, run):
    from src import ai_label
    from src.publisher import MetaPublisher
    monkeypatch.setattr(ai_label, "assess_video", lambda *a, **k: {"on": False, "reasons": []})
    master = Path(run["master_video_path"])
    return MetaPublisher(db=db, publishers=[]).build_envelope(run["run_id"], master, master, master,
                                                              run["script_payload"])


@pytest.mark.parametrize("caption", [c for c, _ in LAYOUTS], ids=LAYOUT_IDS)
def test_a_caption_the_gate_passes_is_posted_at_its_slot_with_every_credit(caption, tmp_path, db, monkeypatch):
    """The layout production refused at its slot: the gate passes it, and so does the slot, on the same strings."""
    run = _run(tmp_path, caption)
    status, detail = _licence_credits(run)
    assert status == "pass" and detail.startswith("All 5 required credit(s) are complete"), detail
    meta = _envelope(db, monkeypatch, run)["metadata"]   # raises when the text to be posted lacks a credit
    posted = meta["caption"].split("\n")
    assert SHARE_FALLBACK not in meta["caption"]
    assert all(line in posted for line in (NOTICE, BY_LINE, SA_LINE, ADAPTED))
    # what the gate read is what the publisher checks at the slot, string for string
    assert publishable.envelope_credit_texts(run["script_payload"]) == publishable.credit_texts(meta)


def test_the_gate_holds_a_run_whose_credit_the_posting_clean_up_loses(tmp_path, db, monkeypatch):
    """Whatever clean-up step loses a credit (here the bait removal is made to take one line's 📷, as it did), the
    run is held at its review with the reason its slot would give, not approved and then refused."""
    from src.release import ReleaseBlocked
    run = _run(tmp_path, HASHTAGS_BETWEEN)
    assert _licence_credits(run)[0] == "pass"
    real = bait_check.strip_bait

    def lossy(text, *args, **kwargs):
        out, left = real(text, *args, **kwargs)
        return out.replace(SA_LINE, SA_LINE.removeprefix("📷 ")), left

    monkeypatch.setattr(bait_check, "strip_bait", lossy)
    assert SA_LINE in run["script_payload"]["caption"].split("\n")   # the stored caption still carries it
    status, detail = _licence_credits(run)
    assert status == "fail", detail
    lead = "A licence credit is missing from the text to be posted: "
    # the reason names the clean-up, not the copy's age (next release, item (28))
    assert detail.startswith(lead) and "1 of 5 required credit(s) are in the reviewed copy but not in the text to be " \
        "posted" in detail and "clean-up before posting" in detail, detail
    assert "File:Lower hall.jpg" in detail, detail
    with pytest.raises(ReleaseBlocked, match="Not posted: a licence credit is missing from the text to be") as slot:
        _envelope(db, monkeypatch, run)
    assert detail.removeprefix(lead) in str(slot.value)   # the same reason, at review time


def test_a_crlf_caption_keeps_its_line_endings_where_the_cut_is():
    """A caption written with CRLF keeps CRLF on the line a sentence was cut from (review nit 3): the cut line no
    longer loses its CR while every other line keeps one."""
    text = "A stair goes down. Tell us in the comments!\r\nIt is old.\r\n" + NOTICE + "\r\n"
    out, _ = strip_bait(text)
    assert out == "A stair goes down.\r\nIt is old.\r\n" + NOTICE + "\r\n"


def test_an_envelope_with_no_tags_record_is_built():
    """A payload whose tags are stored as null builds its envelope (review nit 5): the release gate's posted-text
    check cannot fail with a TypeError where the stored-copy check passed."""
    meta = publishable.envelope_metadata({"title": "", "caption": "A stair goes down.", "tags": None}, None)
    assert meta["tags"] == []
