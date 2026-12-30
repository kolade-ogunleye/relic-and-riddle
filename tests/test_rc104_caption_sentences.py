"""Keep full stops inside names in video captions and cards, including the production T. rex example."""
import pytest

SAID = "One was the family of T. rex, whose tiny arms still puzzle us all. The other family hunted along rivers."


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
    "Built C. 1200 by masons|It stood in Ur C. 1200",
    "They took vitamin C.|1200 sailors left|They opened chamber C.|1200 coins fell out",
    "MAUSOLEUM AT UR C. 1200|THE SECOND TOMB",
    "William T. Sherman came in Dec. 1864|On Fleet St.|The crowd grew",
])
def test_only_a_real_end_ends_a_sentence(text):
    from src.sentence_ends import split
    parts = [p if p[-1] in ".?!" else p + "." for p in text.split("|")]
    assert split(" ".join(parts)) == parts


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


@pytest.mark.parametrize("line", [
    "Built C. 1200 by masons.",
    "The mausoleum at Ur C. 1200 was rediscovered.",
    "THE MAUSOLEUM AT UR C. 1200 WAS REDISCOVERED.",
])
def test_circa_before_a_year_after_a_capitalised_word(line):
    from src.line_policy import keep_together
    from src.video_composer import caption_phrases, partition_sidecar_cues
    tokens = line.split()
    timed = [{"word": w, "start": i * .43, "dur": .36} for i, w in enumerate(tokens)]
    for wide in (False, True):
        groups = [" ".join(w["word"] for w in g) for g in caption_phrases(timed, widescreen=wide)]
        assert any("C. 1200" in group for group in groups), groups
    lines = [part for _, _, cue in partition_sidecar_cues(timed) for part in cue.splitlines()]
    assert any("C. 1200" in part for part in lines), lines
    assert tokens.index("1200") in keep_together(tokens)


@pytest.mark.parametrize("line,year", [
    ("Desert settlements flourished around A.D. 1200 in North America.", "1200"),
    ("Their settlement was founded around A.D. 560 and survived for centuries.", "560"),
])
def test_dotted_era_prefix_stays_with_year_without_binding_a_trailing_era(line, year):
    from src.sentence_ends import joined
    from src.video_composer import caption_phrases, partition_sidecar_cues
    tokens = line.split()
    timed = [{"word": w, "start": i * .43, "dur": .36} for i, w in enumerate(tokens)]
    pair = "A.D. " + year
    assert tokens.index("A.D.") in joined(tokens)
    for wide in (False, True):
        groups = [" ".join(w["word"] for w in g) for g in caption_phrases(timed, widescreen=wide)]
        assert any(pair in group for group in groups), groups
    lines = [part for _, _, cue in partition_sidecar_cues(timed) for part in cue.splitlines()]
    assert any(pair in part for part in lines), lines
    assert not joined("4000 B.C. to 2500 B.C. Next came Rome.".split())


def test_a_fast_name_followed_by_a_sentence_is_not_a_single_word_cue():
    from src.video_composer import partition_sidecar_cues
    said = "Small arms yet they weighed about a fifth of a T. rex. Instead, the jaws mattered more."
    times = [0, .4, .8, .99, 1.3, 1.44, 1.72, 1.92, 2.12, 2.24, 2.40, 2.56, 3.44, 4.16, 4.36, 4.9, 5.4]
    tokens = said.split()
    timed = [{"word": t, "start": a, "dur": b - a} for t, a, b in
             zip(tokens, times, times[1:] + [5.9], strict=True)]
    cues = partition_sidecar_cues(timed)
    assert any("T. rex." in cue for _, _, cue in cues)
    assert all(b - a >= .999 for a, b, _ in cues)
    assert " ".join(" ".join(t.split()) for _, _, t in cues) == said
