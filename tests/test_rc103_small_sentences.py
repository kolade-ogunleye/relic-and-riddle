"""rc103: a name with a full stop is no sentence's end. Production, 28 December 2026: a narration with "T. rex" was cut
after "T." in the subtitles ("ONE WAS THE FAMILY OF T" / "REX, WHOSE ...") and in the source check, which then judged
"rex's tiny arms ..." as a sentence of its own. One rule for every reader (src/sentence_ends.py)."""
import re
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parent.parent / "src"
SAID = "One was the family of T. rex, whose tiny arms still puzzle us all. The other family hunted along rivers."
WHOLE = ["One was the family of T. rex, whose tiny arms still puzzle us all.", "The other family hunted along rivers."]


@pytest.mark.parametrize("text", [
    "The H. L. Hunley sank|J. P. Morgan paid for it",
    "It was built by one John T.|Next came the rest",
    "At St. Paul's, Dr. No saw Mt. Fuji c. 1200 and ca. 900 vs. approx. 40 men|No. 5 was last",
    "He said no.|Then he left",
    "It fell in 210 B.C.|Rome burned in A.D. 79 at 5 a.m.|The U.S. Navy came",
    "It rose 3.5 m.|Workers cheered|It was 40 ft. across",
    "Under Elizabeth I.|Parliament met|I. M. Pei drew it|He took vitamin C.|Sailors knew",
    "The 3. dynasty ruled|In 1200.|40 ships sailed|Martin Luther King Jr. spoke",
    "Was it real?|T. rex was|E. coli and C. elegans were",
    "William T. Sherman came in Dec. 1864|On Fleet St.|The crowd grew",
])
def test_only_a_real_end_ends_a_sentence(text):
    from src.sentence_ends import split
    parts = [p if p[-1] in ".?!" else p + "." for p in text.split("|")]
    assert split(" ".join(parts)) == parts


def test_every_reader_reads_the_same_sentences():
    from src import (
        fb_text_post,
        fewer_shots,
        footage,
        free_evidence,
        illustration_elements,
        prevoice_lines,
        script_edits,
        script_engine,
        short_caption,
        storyboard,
        trace_check,
    )
    for read in (script_engine._split_sentences, script_edits.sentences, prevoice_lines.sentences,
                 trace_check.sentences, short_caption.sentences, storyboard._split_narration_sentences,
                 footage._sentences, free_evidence.sentences, illustration_elements.sentences, fb_text_post._sentences):
        assert read(SAID) == WHOLE, read.__module__
    assert script_engine._first_sentence(SAID) == WHOLE[0]
    at = fewer_shots._sentences([{"word": w} for w in SAID.split()])
    assert at[-1] == 1 and at.count(0) == len(WHOLE[0].split())


def test_no_reader_cuts_at_every_full_stop_again():
    """A new splitter goes through sentence_ends."""
    plain = re.compile(r"""re\.split\(r?["']\(*\(\?<=\[[.;:!?…]+\]\)""")
    assert [p.name for p in SRC.glob("*.py") if plain.search(p.read_text(encoding="utf-8"))] == []


def test_the_source_check_asks_about_whole_sentences():
    from src import source_warn
    payload = {"narration_script": SAID, "title": "Two families", "thumbnail": {}, "caption": SAID,
               "carousel_slides": [
                   {"heading": "Tiny Arms", "body": "The arms of T. rex were a metre long. Nobody knows why."}]}
    texts = [u.text for u in source_warn.units(payload)]
    assert WHOLE[0] in texts and "The arms of T. rex were a metre long." in texts
    assert not [t for t in texts if t.startswith("rex") or t.endswith(" T.")]


def test_the_narrator_takes_no_breath_inside_the_name():
    from src.voice_prosody import VoiceProsody
    said = VoiceProsody.apply_prosody_elevenlabs("It was old. Why did T. rex keep such tiny arms?")
    assert "T. rex" in said and "... Why did" in said


def words(text):
    out, t = [], 0.0
    for w in text.split():
        out.append({"word": w, "start": round(t, 3), "dur": 0.3})
        t += 0.36 + (0.3 if w[-1] in ".," and len(w) > 2 else 0)
    return out


@pytest.mark.parametrize("wide", [False, True])
@pytest.mark.parametrize("text, name", [
    (SAID, "T. rex,"),
    ("The crew of the H. L. Hunley never came back to the harbour.", "H. L. Hunley"),
    ("The money came from J. P. Morgan and his bank that year.", "J. P. Morgan"),
    ("They carried the stones up to St. Catherine and prayed there.", "St. Catherine")])
def test_a_name_stays_in_one_caption(text, name, wide):
    from src.video_composer import caption_phrases
    bursts = [" ".join(w["word"] for w in p) for p in caption_phrases(words(text), widescreen=wide)]
    assert any(name in b for b in bursts), bursts
    assert " ".join(bursts) == text


def test_a_name_stays_in_one_cue_of_the_sidecar():
    from src.video_composer import partition_sidecar_cues
    lines = [line for _, _, cue in partition_sidecar_cues(words(SAID)) for line in cue.split("\n")]
    assert any("T. rex," in line for line in lines), lines


def test_a_real_end_after_an_initial_still_starts_a_caption():
    from src.video_composer import caption_phrases
    said = "It was all found by one John T. Next came the long winter of the great dig."
    bursts = [[w["word"] for w in p] for p in caption_phrases(words(said))]
    assert any(b[-1] == "T." for b in bursts) and any(b[0] == "Next" for b in bursts)


def test_no_line_of_a_card_or_slide_parts_the_name():
    from src.line_policy import keep_together
    assert {3, 6, 7} <= keep_together("ARMS OF T. REX AND H. L. HUNLEY".split())
