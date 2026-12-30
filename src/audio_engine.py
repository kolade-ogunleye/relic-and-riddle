"""
src/audio_engine.py
===================
Narration and ambient bed.
1. Voice, best first, with word timings from each provider:
     ElevenLabs (character timestamps) -> Azure Speech (word-boundary events) -> edge-tts.
   Real (non-dry) runs use only a provider and tier recorded as commercially licensed
   (src/voice_licence.py, QF-127): ElevenLabs on a paid plan, or Azure Speech on a paid tier the
   operator declared (AZURE_SPEECH_TIER). Azure's free F0 tier and edge-tts voice dry runs only.
   With no licensed voice the run is held (NoLicensedVoice) and nothing is posted.
2. Word timings for the kinetic karaoke captions.
3. Ambient bed: 55 Hz + 82.5 Hz drone with diegetic hammer (t=0) and stone-door SFX.
Final mixing, ducking and loudness mastering happen in src/video_composer.py.
"""

import asyncio
import base64
import contextlib
import contextvars
import difflib
import html
import logging
import os
import re
import subprocess
import time
from pathlib import Path
from typing import List, Dict, Any, Optional, Tuple

import edge_tts
import numpy as np
import requests
import soundfile as sf

from . import sfx_palette, voice_licence
from .llm import ProviderUnavailable
from .foley_engine import FoleyEngine
from .stem_composer import StemComposer
from .voice_prosody import VoiceProsody
from .config import (
    AZURE_SPEECH_KEY,
    AZURE_SPEECH_REGION,
    AZURE_SPEECH_TIER,
    NARRATOR_VOICE,
    NARRATOR_RATE,
    NARRATOR_PITCH,
    DATA_DIR,
    ELEVENLABS_API_KEY,
    ELEVENLABS_FALLBACK_FORMAT,
    ELEVENLABS_BASIC_FALLBACK_FORMAT,
    ELEVENLABS_FALLBACK_FORMAT_TIERS,
    ELEVENLABS_FALLBACK_MODEL,
    ELEVENLABS_MODEL,
    ELEVENLABS_OUTPUT_FORMAT,
    ELEVENLABS_SEED,
    ELEVENLABS_SPEED,
    ELEVENLABS_VOICE_ID,
    VOICE_PREFER,
    SFX_BUS_CEILING_DBFS,
    SFX_DIR,
    SFX_PEAK_DBFS,
    is_configured,
)

log = logging.getLogger(__name__)

Words = List[Dict[str, Any]]

COMMON_START_WORDS = {
    "When", "Where", "Why", "How", "Although", "Because", "Before", "After",
    "If", "Then", "So", "And", "But", "Or", "As", "While", "Since", "Until",
    "Unless", "Though", "Whether", "Yesterday", "Today", "Tomorrow", "Now",
    "Soon", "Here", "There", "Perhaps", "Maybe", "Surely", "Actually", "Indeed",
    "Suddenly", "Finally", "Eventually", "Meanwhile", "What", "Who", "Whom",
    "Which", "That", "This", "These", "Those", "Every", "Each", "All", "Both",
    "Either", "Neither", "Once", "Twice", "Still", "Yet", "Already", "Just",
    "Even", "Only", "Almost", "Always", "Never", "Sometimes", "Often", "Well",
    "Yes", "No", "Like", "Unlike", "Plus", "Minus",
}

ROMAN_REGAL_MAP = {
    "I": "the First",
    "II": "the Second",
    "III": "the Third",
    "IV": "the Fourth",
    "V": "the Fifth",
    "VI": "the Sixth",
    "VII": "the Seventh",
    "VIII": "the Eighth",
    "IX": "the Ninth",
    "X": "the Tenth",
    "XI": "the Eleventh",
    "XII": "the Twelfth",
    "XIII": "the Thirteenth",
    "XIV": "the Fourteenth",
    "XV": "the Fifteenth",
    "XVI": "the Sixteenth",
}


def strip_asides(text: str) -> str:
    """`text` without bracketed asides, as the voice says it: a unit conversion ("200 feet (60 meters) deep" ->
    "200 feet deep") or any other, nested ones whole ("a (b (c) d) e" -> "a e"); a stray bracket is dropped.
    The narration's own text is stripped the same way (script_engine.spoken_narration)."""
    out = re.sub(r"\s*\(\s*(?:or\s+)?\d+(?:\.\d+)?\s*(?:meters?|m|km|kilometers?|feet|ft|miles?|tons?|kg)\s*\)", "",
                 text, flags=re.IGNORECASE)
    while True:
        inner = re.sub(r"\s*\([^()]*\)", "", out)
        if inner == out:
            break
        out = inner
    return out.replace("(", "").replace(")", "")


def normalize_speech_text(text: str) -> str:
    """Pre-TTS text normalization for natural speech rendering.
    Expands regal Roman numerals (e.g. 'King Krishna I' -> 'King Krishna the First')
    to prevent TTS engines from pronouncing 'I' as the letter / pronoun /aɪ/.
    """
    def _replace_roman(match):
        preceding = match.group(1)
        numeral = match.group(2)
        last_word = preceding.split()[-1]
        if numeral == "I" and last_word in COMMON_START_WORDS:
            return match.group(0)  # pronoun 'I' after conjunction/adverb
        spoken = ROMAN_REGAL_MAP.get(numeral, numeral)
        return f"{preceding} {spoken}"

    # Pre-substitute War/World War Roman numerals before generic regal regex
    pre = re.sub(r"\b(World War|War)\s+I\b", r"\1 One", text)
    pre = re.sub(r"\b(World War|War)\s+II\b", r"\1 Two", pre)
    # Cleanly strip redundant parenthetical unit conversions to avoid awkward TTS cadence pauses
    # e.g. "200 feet (60 meters) deep" -> "200 feet deep"
    # e.g. "85 meters (280 ft)" -> "85 meters"
    pre = strip_asides(pre)
    pattern = re.compile(r"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)\s+(I|II|III|IV|V|VI|VII|VIII|IX|X|XI|XII|XIII|XIV|XV|XVI)\b")
    normalized = pattern.sub(_replace_roman, pre)
    return normalized


def rate_with_speed(base: str, speed: float) -> str:
    """An edge-tts/Azure prosody rate ("-2%") made `speed` times faster ("+4%" for 1.06)."""
    import re
    m = re.fullmatch(r"\s*([+-]?\d+(?:\.\d+)?)%\s*", base or "0%")
    pct = (1 + (float(m.group(1)) if m else 0.0) / 100) * speed - 1
    return f"{round(pct * 100):+d}%"


def measure_spoken_seconds(text: str, speed: float = 1.0) -> Optional[float]:
    """How long the narration runs when spoken: one edge-tts pass of exactly what the voiceover will
    say (normalized text, narrator voice, rate and pitch), measured like the real voiceover. The
    voice is deterministic, so this is a measurement, not an estimate. None if it can't be made."""
    import tempfile

    tmp = Path(tempfile.mkdtemp(prefix="spoken_len_")) / "probe.mp3"
    try:
        norm = normalize_speech_text(text)
        prosody_text = VoiceProsody.prepare_speech_text(norm, "edge-tts")
        c = edge_tts.Communicate(prosody_text, NARRATOR_VOICE, rate=rate_with_speed(NARRATOR_RATE, speed),
                                 pitch=NARRATOR_PITCH)
        asyncio.run(asyncio.wait_for(c.save(str(tmp)), timeout=60))  # a stalled service must not hang the stage
        return AudioEngine.get_duration(tmp)
    except Exception as e:  # offline or the service is down: the post-voiceover check still guards
        log.warning("Could not measure the narration's spoken length (%s).", e)
        return None
    finally:
        try:
            tmp.unlink(missing_ok=True)
            tmp.parent.rmdir()
        except OSError:
            pass


PACE_FILE = DATA_DIR / "voice_pace.json"

# QF-08: the voiceover is PCM in a WAV file, so the voice is encoded once (AAC in the master). Runs made before keep
# their MP3 take (a paid take is never thrown away); a new take is always the WAV.
VOICEOVER_FILE = "voiceover.wav"
LEGACY_VOICEOVER_FILES = ("voiceover.mp3",)


def voiceover_file(run_dir) -> Path:
    """The run's voiceover: the WAV, else a take made before QF-08 (MP3), else where a new take is written."""
    run_dir = Path(run_dir)
    for name in (VOICEOVER_FILE, *LEGACY_VOICEOVER_FILES):
        if (run_dir / name).is_file():
            return run_dir / name
    return run_dir / VOICEOVER_FILE


def rights_file(audio_path) -> Path:
    """The rights record beside an audio file (audio_provenance names it so)."""
    audio_path = Path(audio_path)
    return audio_path.with_name(audio_path.name + ".rights.json")


def write_pcm_wav(path, pcm: bytes, rate: int, channels: int = 1) -> None:
    """Raw 16-bit little-endian PCM (what ElevenLabs' pcm_* formats return) written as a WAV file, as it is."""
    import wave
    whole = len(pcm) - len(pcm) % (2 * channels)
    with wave.open(str(path), "wb") as out:
        out.setnchannels(channels)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(pcm[:whole])


def decode_to_wav(source, path) -> None:
    """An encoded take (an MP3 fallback format, or edge-tts in dry runs) decoded once to 16-bit PCM WAV at its own rate."""
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(source), "-map", "0:a:0", "-c:a", "pcm_s16le", "-ac", "1",
                    str(path)], check=True, timeout=120)


def write_voice_wav(path, audio: bytes, fmt: str) -> None:
    """A provider's audio written as the WAV voiceover: PCM as it came (pcm_<rate>), a RIFF file as it is, anything
    encoded decoded once."""
    path = Path(path)
    if audio[:4] == b"RIFF":
        path.write_bytes(audio)
        return
    m = re.fullmatch(r"pcm_(\d+)", fmt or "")
    if m:
        write_pcm_wav(path, audio, int(m.group(1)))
        return
    source = path.with_name(path.name + ".src")
    try:
        source.write_bytes(audio)
        decode_to_wav(source, path)
    finally:
        source.unlink(missing_ok=True)


def spoken_only(words: Words) -> Words:
    """Timed words with something to say: a punctuation-only token ("...", "—" from a pacing cue or the provider's
    alignment) never becomes a caption burst or cue (QF-08)."""
    return [w for w in words if re.search(r"\w", str(w.get("word", "")))]


def voice_key(provider: str, voice: str, model: str = "") -> str:
    return ":".join(p for p in (provider, voice, model) if p)


def production_voice_key() -> str:
    """The voice a real run will use first (VOICE_PREFER), for its measured pace."""
    if VOICE_PREFER == "elevenlabs" and is_configured(ELEVENLABS_API_KEY):
        return voice_key("elevenlabs", ELEVENLABS_VOICE_ID, ELEVENLABS_MODEL)
    return voice_key("azure", NARRATOR_VOICE)


def provider_order() -> tuple[str, str]:
    """The paid/licensed providers in the order a narration tries them (VOICE_PREFER); edge-tts comes last, in test
    runs only. One order for the voice stage (generate_narration) and the pace the script is judged at
    (AudioEngine.run_voice_key)."""
    return ("azure", "elevenlabs") if VOICE_PREFER == "azure" else ("elevenlabs", "azure")


# The voice this run will narrate with (AudioEngine.run_voice_key), set for the run's duration (main, run_voice): the
# script's spoken length is judged at that voice's pace. Dev, 2026-12-09 (run_roman_dodecahedra_1796846242): judged at
# production's ElevenLabs pace (one take, 1.0291) while the dry run voiced on Azure (0.99-1.00), a 90-word script was
# passed at 42.38 s and read 41.14 s, under the 42 s minimum.
_run_voice: contextvars.ContextVar[str | None] = contextvars.ContextVar("run_voice", default=None)


@contextlib.contextmanager
def run_voice(key: str | None):
    """Judges every spoken length inside the block at `key`'s pace (None: production_voice_key)."""
    token = _run_voice.set(key)
    try:
        yield key
    finally:
        _run_voice.reset(token)


def judged_voice_key() -> str:
    """The voice whose pace a script's spoken length is judged at: this run's (run_voice), else production's (a check
    made outside a run, such as a review sweep)."""
    return _run_voice.get() or production_voice_key()


def honours_speed(provider_or_key: str) -> bool:
    """Whether a voice reads at the rate it is asked for. Azure and Edge do, natively. Production's ElevenLabs
    model ignores its speed setting (a take asked to be 5% faster read 1% slower, 2026-10-25), and a finished
    take is never time-stretched: the operator heard the 4% stretch as awkward (2026-10-25). So an ElevenLabs
    narration must fit the time limit as written."""
    return not str(provider_or_key).startswith("elevenlabs")


def record_pace(key: str, measured: float, actual: float) -> None:
    """Remembers how a real voice's length compares with the free measurement (the last PACE_KEPT takes)."""
    import json
    if measured <= 0 or actual <= 0:
        return
    try:
        data = json.loads(PACE_FILE.read_text(encoding="utf-8")) if PACE_FILE.exists() else {}
    except (OSError, ValueError):
        data = {}
    data[key] = (data.get(key, []) + [round(actual / measured, 4)])[-PACE_KEPT:]
    PACE_FILE.write_text(json.dumps(data, indent=1), encoding="utf-8")


def calibrate_pace(provider: str, voice: str, text: str, actual_seconds: float, speed: float = 1.0) -> None:
    """After a real voiceover: record its length against the free measurement of the same text, at the
    same speed (a voiceover read faster would otherwise teach a false, faster pace)."""
    if provider == "edge-tts":
        return  # the measurement itself
    key = voice_key("elevenlabs", voice, ELEVENLABS_MODEL) if provider == "elevenlabs" else voice_key(provider, voice)
    try:
        measured = measure_spoken_seconds(text, speed=speed)
        if measured:
            record_pace(key, measured, actual_seconds)
    except Exception as e:  # calibration must never fail a run
        log.warning("Could not record the voice pace: %s", e)


PACE_CONFIDENT_SAMPLES = 5  # takes measured before the median is trusted
PACE_KEPT = 20              # takes remembered a voice
PACE_RATIO_TAKES = 10       # the latest takes pace_ratio (the voice stage's own pace) reads
PACE_BAND_SAMPLES = 10      # takes before the length window is planned on PACE_BAND_PERCENTILES, not the extremes
PACE_BAND_PERCENTILES = (15, 85)
PACE_OWN_SAMPLES = 3  # a voice's own takes before its pace stands on its own (a new voice borrows the slowest known)


def _ratios(key: str) -> Tuple[List[float], List[float]]:
    """(this voice's recorded takes, those of the provider's other voices), as real/measured length ratios: an Azure
    voice honours its speed and reads unlike ElevenLabs, so a new voice borrows only from its own provider."""
    import json
    try:
        data = json.loads(PACE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return [], []
    own = [r for r in data.get(key, []) if isinstance(r, (int, float))]
    provider = key.split(":", 1)[0]
    others = [r for k, v in data.items() if k != key and k.split(":", 1)[0] == provider
              for r in (v or []) if isinstance(r, (int, float))]
    return own, others


def _with_prior(own: List[float], others: List[float]) -> List[float]:
    """A voice with fewer than PACE_OWN_SAMPLES takes of its own is planned with every voice's takes too, so
    a new narrator starts no faster than the slowest one measured: a voice changed in .env had no history and was
    planned at the measurement's pace, and its first take could run over (operator, 2026-10-27)."""
    return own if len(own) >= PACE_OWN_SAMPLES else own + others


# A provider's pace window is trusted from PACE_TRUSTED_SAMPLES takes (own and borrowed, _with_prior); with fewer it is
# widened around their median by the spread that provider's takes have shown (dev, 2026-12-09: production_voice_key's
# ElevenLabs voice had ONE take, 1.0291, so its window had no width and a 90-word script passed at the floor):
# - ElevenLabs: +-6%, two standard deviations of production's takes: its 24 distinct takes (2026-10-24 to 11-06, the
#   read-only production export) against the measurement of their own scripts ran 0.949-1.057, mean 0.9956, median
#   0.9964, sd 0.0285 (2 sd = 5.7%); takes of one script ran 0.997-1.100 (2026-10-25), 4.9% either side of their
#   middle. Dev's two ElevenLabs takes: 1.0248 (104 words, 47.20 s) and 0.930 (94 words, 39.44 s,
#   run_toxic_rivers_first_emperor_1796853806, after one recorded take of 1.0291): a voice can sit outside any window
#   built on one take, which is why a short take is extended (main._extend_short_take) and its pace recorded.
# - Azure: +-2%. Dev's 35 distinct Azure takes (output/run_*, review B1209-L1 F2; voice_pace.json keeps the last 20)
#   ran 0.956-1.018, sd 0.0132: +-2% is 1.5 sd either side of one take.
# - edge-tts is the measurement voice itself (deterministic): no width. Another provider gets the widest known.
PACE_TRUSTED_SAMPLES = 3
PACE_UNTRUSTED_SPREAD = {"elevenlabs": 0.06, "azure": 0.02, "edge-tts": 0.0}


def pace_range(key: str) -> Tuple[float, float]:
    """(fastest, slowest) real/measured ratio for planning both ends of the length window. ElevenLabs' takes of one
    script vary by about 10% (production 2026-10-25: 0.997-1.100), so a script is checked against its slowest take
    for the ceiling and its fastest for the minimum: planning only for the slowest let a 93-word script read 41.1 s
    against 42. A voice that honours its speed setting (Azure) is planned at pace_ratio for the ceiling (a long take
    is read faster) and at its fastest take for the minimum (dev 2026-12-09: Azure's takes ran 0.99-1.00, and a script
    judged at a single pace read 41.14 s). Fewer than PACE_TRUSTED_SAMPLES takes: widened (PACE_UNTRUSTED_SPREAD)."""
    import statistics
    ratios = _with_prior(*_ratios(key))
    if len(ratios) < PACE_TRUSTED_SAMPLES:
        spread = PACE_UNTRUSTED_SPREAD.get(key.split(":", 1)[0], max(PACE_UNTRUSTED_SPREAD.values()))
        middle = statistics.median(ratios) if ratios else 1.0
        fast, slow = min(ratios + [middle * (1 - spread)]), max(ratios + [middle * (1 + spread)])
        return round(fast, 4), round(slow, 4)
    if len(ratios) >= PACE_BAND_SAMPLES:
        # The takes between PACE_BAND_PERCENTILES (operator, rc72; review: the middle half made a low-edge script
        # read short on about a quarter of takes, each a paid re-read): planned for the fastest and slowest take
        # ever recorded, the window was narrow enough to cost rewrites. Expected: a script at the window's low edge
        # reads short on at most ~15% of takes (read again once); one at the high edge runs past the plan on at most
        # ~15%, kept up to VOICE_DURATION_CEILING, and the release gate checks the master (RELEASE_DURATION_MAX).
        fast, slow = (round(float(np.percentile(ratios, q)), 4) for q in PACE_BAND_PERCENTILES)
    else:
        fast, slow = min(ratios), max(ratios)
    if honours_speed(key):   # the ceiling at the pace the voice stage plans a faster read with
        slow = pace_ratio(key)
        fast = min(fast, slow)
    return fast, slow


def pace_ratio(key: str) -> float:
    """Real/measured length ratio for this voice; 1.0 until it has been measured. The median once there are
    PACE_CONFIDENT_SAMPLES takes; before that the slowest take seen, so a script is planned for the slow end
    (production's ElevenLabs narrator had two takes, 1.018 and 1.075, and the median let a draft through
    that read 3% too long, 2026-10-25). A voice that cannot be read faster (honours_speed) is always planned
    for its slowest recent take: no speed-up is left to absorb a slow one."""
    import statistics
    own, others = _ratios(key)
    own = own[-PACE_RATIO_TAKES:]   # as before the history grew to PACE_KEPT: this safety net is unchanged
    ratios = _with_prior(own, others)
    if not ratios:
        return 1.0
    if not honours_speed(key) or len(own) < PACE_CONFIDENT_SAMPLES:
        return max(ratios)
    return statistics.median(own)


def split_boundary(text: str, start: float, dur: float) -> Words:
    """Azure can report "In 1963" as one word boundary; captions need single words, so the
    time is shared out by character count."""
    parts = text.split()
    total = sum(len(p) for p in parts) or 1
    out: Words = []
    for p in parts:
        share = dur * len(p) / total
        out.append({"word": p, "start": start, "dur": max(0.05, share)})
        start += share
    return out


def strip_ssml_tags(text: str) -> str:
    """Strips XML/SSML tags (e.g. <break time="200ms"/>) to obtain clean words for caption timing."""
    return re.sub(r"<[^>]+>", "", text)


def escape_ssml_preserving_tags(text: str) -> str:
    """Escapes XML entities in narration text while preserving valid SSML pacing tags (e.g. <break time="200ms"/>)."""
    parts = re.split(r"(<[^>]+>)", text)
    out = []
    for part in parts:
        if re.match(r"^<(?:break\s+time=\"\d+m?s\"|/?[a-z]+(?:\s+[a-z]+=\"[^\"]*\")*)\s*/?>$", part, re.IGNORECASE):
            out.append(part)
        else:
            out.append(html.escape(part))
    return "".join(out)


def _anchored(ssml: str, text: str, offset: int, length: int) -> bool:
    """Whether a boundary's offset and length point at its own first word in the SSML (entities decoded): only then
    is the offset trusted to clip by. Azure documents the offset as "the character position in the input text or
    SSML"; how it counts an entity (&#x27; for an apostrophe) is not documented, so an offset that does not land on
    the word (or is -1) is not used (rc-wordtiming review F2)."""
    if offset < 0 or length <= 0 or not text.split():
        return False
    span = html.unescape(strip_ssml_tags(ssml[offset:offset + length])).split()
    return span[:1] == text.split()[:1]


def clip_boundaries(ssml: str, boundaries: list[tuple[str, float, float, int, int]]) -> Words:
    """Azure's word boundaries (text, start s, duration s, text offset and word length in the SSML), split into
    words. An anchored boundary (_anchored) keeps only the words before the next anchored boundary's offset: one may
    not claim text a later boundary reports (run #54: a boundary whose text ran from "to" in "145,000 to 29,000" to
    the end of the script, 28 words squashed into 0.26 s, and the tail then came again with its real timings). Tags
    in between are not words. A boundary that is not anchored (offset -1: Azure reports it for the word before a
    <break>, with the rest of the script as its text, runs #54 and #57) keeps its words up to where the next
    boundary's first word begins in its text; when that word is not in it, it is left whole and the 1:1 check
    decides on it."""
    sure = [_anchored(ssml, text, offset, length) for text, _, _, offset, length in boundaries]
    words: Words = []
    unclipped = 0
    for i, (text, start, dur, offset, _) in enumerate(boundaries):
        later = next((b[3] for b, ok in zip(boundaries[i + 1:], sure[i + 1:], strict=True) if ok and b[3] > offset),
                     None)
        if sure[i] and later is not None:
            room = len(strip_ssml_tags(ssml[offset:later]).split())
            text = " ".join(text.split()[:max(1, room)])
        elif not sure[i] and len(text.split()) > 1:
            following = next((b[0] for b in boundaries[i + 1:] if re.search(r"\w", b[0])), "")
            text, clipped = _clip_to_next(text, following)
            unclipped += not clipped
        words.extend(split_boundary(text, start, dur))
    if unclipped:
        log.warning("%d of %d Azure word boundaries do not point at their word and could not be clipped.",
                    unclipped, len(boundaries))
    return words


def _clip_to_next(text: str, following: str) -> tuple[str, bool]:
    """An unanchored boundary's words before the first place the next boundary's first word begins (compared
    without punctuation or case, never at its own first word); (text, False) when that word is not in it."""
    def bare(s: str) -> str:
        return re.sub(r"[^\w]", "", s.lower())
    parts = text.split()
    first = bare((following.split() or [""])[0])
    if first:
        for k in range(1, len(parts)):
            if bare(parts[k]) == first:
                return " ".join(parts[:k]), True
    return text, False


class WordTimingError(RuntimeError):
    """The voice's word timings do not fit the script: they are never written as words.json."""


def _clock(seconds: float) -> str:
    return f"{int(seconds // 60)}:{seconds % 60:05.2f}"


def align_words_with_script(script_text: str, timed_words: Words) -> Words:
    """The script's spoken tokens, each with the timing of the voice's word in its place (so punctuation and casing
    are the script's). The timed words must map 1:1 onto the tokens (a word the voice reports in another form keeps
    its place), with starts that never go back in time and a positive duration each. Anything else (a word timed
    twice, a word never timed) raises WordTimingError, naming where they part: a corrupt timeline is never captioned
    (run #54: 119 timed words for 93 script words drew the last two sentences twice, first as sub-frame flashes)."""
    timed = spoken_only(timed_words)
    if not script_text:
        return timed
    tokens = [t for t in strip_ssml_tags(normalize_speech_text(script_text)).split() if re.search(r"\w", t)]

    def bare(s: str) -> str:
        return re.sub(r"[^\w]", "", s.lower())
    said = [bare(t) for t in tokens]
    timed = _join_compounds(said, timed, bare)
    ops = difflib.SequenceMatcher(None, said, [bare(w.get("word", "")) for w in timed], autojunk=False).get_opcodes()
    off = next((op for op in ops if op[2] - op[1] != op[4] - op[3]), None)
    if off:
        _, i1, i2, j1, j2 = off
        k, extra = i1, (j2 - j1) - (i2 - i1)
        if extra > 0 and [bare(w.get("word", "")) for w in timed[j1:j1 + extra]] == said[max(0, i1 - extra):i1]:
            k = i1 - extra   # the words came twice: they part where the first copy begins (run #54: "to 29,000")
        at = {a: b for _, a1, a2, b1, b2 in ops if a2 - a1 == b2 - b1 for a, b in zip(range(a1, a2), range(b1, b2),
                                                                                    strict=True)}
        pos = max(0, k - 1)
        t = timed[at[pos]]["start"] if pos in at else timed[min(j1, len(timed) - 1)]["start"] if timed else 0.0
        raise WordTimingError(f"{len(timed)} words timed for {len(tokens)} script words: they part at {_clock(t)}, "
                              f"around \"{' '.join(tokens[pos:pos + 2])}\"")
    out = [dict(w, word=t) for t, w in zip(tokens, timed, strict=True)]
    for k, w in enumerate(out):
        if not w.get("dur", 0) > 0 or (k and w["start"] < out[k - 1]["start"]):
            raise WordTimingError(f"the word timings are broken at {_clock(w['start'])}, around "
                                  f"\"{' '.join(x['word'] for x in out[max(0, k - 1):k + 1])}\" (a word with no "
                                  "duration, or out of time order)")
    return out


def _join_compounds(said: list[str], timed: Words, bare) -> Words:
    """Timed words a voice split out of one script word ("Arab–Byzantine" timed as "Arab" and "Byzantine": Azure and
    edge-tts both do, run #57) joined back into one, from the first part's start to the last part's end. Only inside
    a stretch where the script and the timed words differ in count (difflib): there, a run of timed words that,
    compared without punctuation, makes up exactly the script word at its place is joined, and any other word pairs
    1:1 as a word the voice says in another form. A stretch that does not come out even is left as timed, so the 1:1
    check names where they part (review of cc5d6faa: findings 1 and 2)."""
    heard = [bare(w.get("word", "")) for w in timed]
    out: Words = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, said, heard, autojunk=False).get_opcodes():
        if i2 - i1 == j2 - j1 or tag == "delete":
            out.extend(timed[j1:j2])
            continue
        block: Words = []
        i, j = i1, j1
        while i < i2 and j < j2:
            joined, k = "", j
            while k < j2 and len(joined) < len(said[i]) and said[i].startswith(joined + heard[k]):
                joined += heard[k]
                k += 1
            if k - j > 1 and joined == said[i]:
                first, last = timed[j], timed[k - 1]
                block.append(dict(first, word=" ".join(w.get("word", "") for w in timed[j:k]),
                                  dur=max(first.get("dur", 0), last["start"] + last.get("dur", 0) - first["start"])))
                j = k
            else:
                block.append(timed[j])
                j += 1
            i += 1
        out.extend(block if (i, j) == (i2, j2) else timed[j1:j2])
    return out


class NoLicensedVoice(RuntimeError):
    """No commercially licensed voice is available for a real run."""


class BrokenTimingsHeld(NoLicensedVoice):
    """A real run held because the licensed voice's word timings came back broken (it is held like NoLicensedVoice,
    and says this cause, not a licence: rc-wordtiming review F3)."""


class VoiceUnreachable(ProviderUnavailable):
    """A real run whose licensed voice service did not answer (a broken or reset connection, a timeout), every try:
    a provider outage, never a missing licence. The run stops as any outage does (rc104: production's run 103 was held
    for a person by one ChunkedEncodingError): its topic waits for this run, which goes on by itself."""


# What the network did, never what the service said: only these are asked again, and only these are an outage. An
# answer with a status (401, 402, 429, a refusal) is the service's own word and is taken at once.
NETWORK_ERRORS = (requests.ConnectionError, requests.Timeout, requests.exceptions.ChunkedEncodingError)
VOICE_TRY_PAUSES = (5.0, 20.0)   # seconds before the second and the third try: three tries in all


def _voice_interrupted(error: BaseException) -> bool:
    """A broken error body does not erase a refusal that already reached us."""
    status = getattr(getattr(error, "response", None), "status_code", None)
    return isinstance(error, NETWORK_ERRORS) and not (isinstance(status, int) and status >= 400)


def _voice_option_rejected(response: requests.Response) -> str:
    """Allow QF-08's alternative settings only when the service identifies an unsupported option.

    HTTP 400, 403 and 422 can also be final refusals, including exhausted quota.
    """
    if response.status_code not in (400, 403, 422):
        return ""
    try:
        data = response.json()
    except ValueError:
        data = response.text
    detail = data.get("detail", data) if isinstance(data, dict) else data
    if isinstance(detail, list) and len(detail) == 1:
        detail = detail[0]
    if isinstance(detail, str):
        detail = {"message": detail}
    if not isinstance(detail, dict):
        return ""
    # An unrelated status or code (e.g. quota_exceeded) wins over any option hint.
    reasons = {str(obj[key]).strip().lower().replace(" ", "_")
               for obj in (data, detail) if isinstance(obj, dict)
               for key in ("status", "code") if obj.get(key)}
    if not reasons:
        message = str(detail.get("msg") or detail.get("message") or "").strip().rstrip(".")
        reasons = {message.lower().replace(" ", "_")}
    if reasons <= {"output_format_not_allowed", "invalid_output_format", "unsupported_output_format"}:
        return "format"
    if reasons <= {"model_not_found", "unsupported_model", "invalid_model", "invalid_voice_settings"}:
        return "model"
    return ""


BROKEN_TIMINGS = "the voice's word timings came back broken twice; a new take is needed"
TIMING_RETRIES_PER_STAGE = 1   # a broken take is made again once per voice stage, across every call (review F7)


class AudioEngine:
    def __init__(
        self,
        voice: str = NARRATOR_VOICE,
        rate: str = NARRATOR_RATE,
        pitch: str = NARRATOR_PITCH,
        eleven_key: Optional[str] = None,
        eleven_voice: Optional[str] = None,
        azure_key: Optional[str] = None,
        azure_region: Optional[str] = None,
        azure_tier: str | None = None,
    ):
        self.voice = voice
        self.last_sfx_sources: List[Dict[str, Any]] = []
        self.last_whoosh_times: list[float] = []   # the transition whooshes of the last bed (s)
        self.last_music_endings: list[dict[str, Any]] = []   # the composed endings found in the last bed's music
        self.rate = rate
        self.speed = 1.0  # set per narration (generate_narration): a long one is spoken slightly faster
        self.pitch = pitch
        self.eleven_key = eleven_key if eleven_key is not None else ELEVENLABS_API_KEY
        self.eleven_voice = eleven_voice if eleven_voice is not None else ELEVENLABS_VOICE_ID
        self.azure_key = azure_key if azure_key is not None else AZURE_SPEECH_KEY
        self.azure_region = azure_region if azure_region is not None else AZURE_SPEECH_REGION
        # The declared pricing tier of the Speech resource (QF-127): F0 unless the operator declared a paid one.
        self.azure_tier = azure_tier if azure_tier is not None else AZURE_SPEECH_TIER

    @staticmethod
    def eleven_payload(text: str, model: str, speed: float = 1.0) -> Dict[str, Any]:
        """Request body for one model: style and speaker boost exist only on the v2 models."""
        # ElevenLabs accepts speed 0.7-1.2.
        # QF-08: stability 0.65 (steadier narration from take to take) and a fixed seed.
        settings: Dict[str, Any] = {"stability": 0.65, "similarity_boost": 0.85,
                                    "speed": round(min(1.2, ELEVENLABS_SPEED * speed), 3)}
        if model.startswith(("eleven_multilingual_v2", "eleven_monolingual")):
            settings.update(style=0.35, use_speaker_boost=True)
        return {"text": text, "model_id": model, "voice_settings": settings, "seed": ELEVENLABS_SEED}

    eleven_tier: str | None = None   # the subscription's tier, read by generate_narration before a take
    last_output_format: str = ""       # the format the last ElevenLabs take came in
    pause = staticmethod(time.sleep)   # between two tries of a request the network broke (tests pass their own)
    quota_unreached = False            # the last voice_quota call got no answer from the network

    def _ask_elevenlabs(self, url: str, text: str, model: str):
        """One take asked of ElevenLabs, asked again after each of VOICE_TRY_PAUSES when the network broke it
        (NETWORK_ERRORS); the last try's error is raised. An answer, whatever its status, is never asked twice."""
        for wait in (*VOICE_TRY_PAUSES, None):
            try:
                return requests.post(url, headers={"xi-api-key": self.eleven_key},
                                     json=self.eleven_payload(text, model, self.speed), timeout=120)
            except NETWORK_ERRORS as e:
                if wait is None or not _voice_interrupted(e):
                    raise
                log.warning("ElevenLabs did not answer (%s); asking again in %.0f s.", type(e).__name__, wait)
                self.pause(wait)

    def eleven_formats(self) -> list[str]:
        """The output formats to ask ElevenLabs for, in order (QF-08). A plan known not to offer
        ELEVENLABS_OUTPUT_FORMAT (ELEVENLABS_FALLBACK_FORMAT_TIERS, e.g. Creator: 44.1 kHz PCM and above is Pro) gets
        the plan-safe ELEVENLABS_FALLBACK_FORMAT only. Free/Starter use the basic
        fallback; any other or unknown plan tries preferred, Creator, then basic."""
        tier = str(self.eleven_tier or "").strip().lower()
        if tier in {"free", "starter"}:
            return [ELEVENLABS_BASIC_FALLBACK_FORMAT]
        if tier and tier in ELEVENLABS_FALLBACK_FORMAT_TIERS:
            return [ELEVENLABS_FALLBACK_FORMAT]
        return list(dict.fromkeys([ELEVENLABS_OUTPUT_FORMAT, ELEVENLABS_FALLBACK_FORMAT,
                                   ELEVENLABS_BASIC_FALLBACK_FORMAT]))

    def _generate_elevenlabs(self, text: str, output_path: Path) -> Words:
        # QF-08: PCM where the plan allows (ELEVENLABS_OUTPUT_FORMAT), else the plan-safe ELEVENLABS_FALLBACK_FORMAT;
        # basic plans retain 128 kbps MP3 rather than losing voice bandwidth.
        base = f"https://api.elevenlabs.io/v1/text-to-speech/{self.eleven_voice}/with-timestamps"
        has_fallback_model = bool(ELEVENLABS_FALLBACK_MODEL and ELEVENLABS_FALLBACK_MODEL != ELEVENLABS_MODEL)
        resp, fmt = None, ELEVENLABS_OUTPUT_FORMAT
        previous_format = fmt
        for fmt in self.eleven_formats():
            if resp is not None:
                log.warning("ElevenLabs rejected output_format %s (HTTP %d; the plan may not offer it); using %s.",
                            previous_format, resp.status_code, fmt)
            previous_format = fmt
            url = f"{base}?output_format={fmt}"
            resp = self._ask_elevenlabs(url, text, ELEVENLABS_MODEL)
            option = _voice_option_rejected(resp)
            if has_fallback_model and (option == "model" or (option == "format" and resp.status_code in (400, 422))):
                # The model may not support timestamped output (or these settings).
                log.warning("ElevenLabs %s rejected the request (HTTP %d); using %s.", ELEVENLABS_MODEL,
                            resp.status_code, ELEVENLABS_FALLBACK_MODEL)
                resp = self._ask_elevenlabs(url, text, ELEVENLABS_FALLBACK_MODEL)
                option = _voice_option_rejected(resp)
            if option != "format":
                break
        self.last_output_format = fmt
        resp.raise_for_status()
        data = resp.json()

        alignment = data.get("alignment") or {}
        chars = alignment.get("characters") or []
        starts = alignment.get("character_start_times_seconds") or []
        ends = alignment.get("character_end_times_seconds") or []
        if not chars or len(chars) != len(starts) or len(chars) != len(ends):
            raise ValueError("ElevenLabs response is missing usable character alignment.")

        write_voice_wav(output_path, base64.b64decode(data["audio_base64"]), fmt)

        words: Words = []
        cur: List[str] = []
        w_start = 0.0
        for i, ch in enumerate(chars + [" "]):
            if ch.strip():
                if not cur:
                    w_start = starts[i]
                cur.append(ch)
            elif cur:
                words.append({"word": "".join(cur), "start": w_start, "dur": max(0.05, ends[i - 1] - w_start)})
                cur = []
        return words

    async def _generate_edge_tts(self, text: str, output_path: Path) -> Words:
        """edge-tts streams MP3 only: the stream is saved beside the voiceover, decoded once to the WAV (dry runs)."""
        output_path = Path(output_path)
        stream_path = output_path.with_name(output_path.name + ".edge.mp3")
        try:
            return await self._edge_tts_take(text, stream_path, output_path)
        finally:
            stream_path.unlink(missing_ok=True)

    async def _edge_tts_take(self, text: str, stream_path: Path, wav_path: Path) -> Words:
        output_path = stream_path
        last_err = None
        for attempt in range(1, 6):
            try:
                if output_path.exists():
                    try:
                        output_path.unlink()
                    except Exception:
                        pass
                c = edge_tts.Communicate(text, self.voice, rate=rate_with_speed(self.rate, self.speed), pitch=self.pitch,
                                         boundary="WordBoundary")
                words: Words = []
                with open(output_path, "wb") as f:
                    async for chunk in c.stream():
                        if chunk["type"] == "audio":
                            f.write(chunk["data"])
                        elif chunk["type"] == "WordBoundary":
                            words.extend(split_boundary(
                                chunk["text"],
                                chunk["offset"] / 10_000_000.0,
                                chunk["duration"] / 10_000_000.0,
                            ))
                if words and output_path.exists() and os.path.getsize(output_path) > 500:
                    words.sort(key=lambda w: w["start"])
                    decode_to_wav(output_path, wav_path)
                    return words
            except Exception as e:
                last_err = e
                backoff = attempt * 2.0
                log.warning("edge-tts attempt %d failed (%s); retrying in %.1fs with fresh connection...", attempt, e, backoff)
                await asyncio.sleep(backoff)
        raise RuntimeError(f"edge-tts failed after 5 attempts: {last_err}")

    def _generate_azure(self, text: str, output_path: Path) -> Words:
        """Azure Speech via the official SDK; word timings from word-boundary events."""

        import azure.cognitiveservices.speech as speechsdk

        cfg = speechsdk.SpeechConfig(subscription=self.azure_key, region=self.azure_region)
        cfg.set_speech_synthesis_output_format(speechsdk.SpeechSynthesisOutputFormat.Riff48Khz16BitMonoPcm)  # QF-08: PCM
        cfg.set_property(speechsdk.PropertyId.SpeechServiceResponse_RequestWordBoundary, "true")
        synth = speechsdk.SpeechSynthesizer(speech_config=cfg, audio_config=None)
        boundaries: list[tuple[str, float, float, int, int]] = []

        def on_boundary(evt):
            if evt.boundary_type == speechsdk.SpeechSynthesisBoundaryType.Word:
                boundaries.append((evt.text, evt.audio_offset / 10_000_000.0, max(0.05, evt.duration.total_seconds()),
                                   evt.text_offset, evt.word_length))

        synth.synthesis_word_boundary.connect(on_boundary)
        escaped_text = escape_ssml_preserving_tags(text)
        ssml = (f'<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="en-US">'
                f'<voice name="{self.voice}"><prosody rate="{rate_with_speed(self.rate, self.speed)}" pitch="{self.pitch}">'
                f"{escaped_text}</prosody></voice></speak>")
        result = synth.speak_ssml_async(ssml).get()
        if result.reason != speechsdk.ResultReason.SynthesizingAudioCompleted:
            details = getattr(result, "cancellation_details", None)
            raise RuntimeError(f"Azure Speech failed: {result.reason} {getattr(details, 'error_details', '')}")
        write_voice_wav(output_path, bytes(result.audio_data), "pcm_48000")  # a RIFF file already: written as it is
        words = clip_boundaries(ssml, boundaries)
        words.sort(key=lambda w: w["start"])
        return words

    # Set after each narration: which provider and tier voiced it, whether that is commercially licensed
    # (voice_licence's record for the provider and tier, QF-127) and why a better provider was skipped.
    last_provider: str = ""
    last_tier: str = ""
    last_plan_status: str | None = None   # ElevenLabs' subscription status at the take; None when none was read
    last_licence_basis: str = ""

    @staticmethod
    def preferred_provider(allow_paid: bool) -> str:
        """The provider this run would try first: ElevenLabs when preferred, configured and allowed to spend;
        otherwise Azure. A carried-over voiceover from any other provider is re-made (2026-10-24: with
        ELEVENLABS_IN_DRY_RUNS switched on, a remake must not keep the Azure voice of its predecessor)."""
        if allow_paid and VOICE_PREFER == "elevenlabs" and is_configured(ELEVENLABS_API_KEY):
            return "elevenlabs"
        return "azure"

    def run_voice_key(self, allow_paid: bool, licensed_only: bool = False) -> str:
        """The voice key (as calibrate_pace records it) of the provider generate_narration will try first with these
        settings: the providers in provider_order, ElevenLabs only when configured and allowed to spend, Azure only
        when configured (and licensed, when licensed_only), else edge-tts (the measurement voice itself). Only what is
        known without a network call: an ElevenLabs plan read at the take (licence, balance) can still route the take
        to Azure, and the take's own length then decides (main: short-take recovery)."""
        for provider in provider_order():
            if provider == "elevenlabs" and allow_paid and is_configured(self.eleven_key):
                return voice_key("elevenlabs", self.eleven_voice, ELEVENLABS_MODEL)
            if (provider == "azure" and is_configured(self.azure_key) and is_configured(self.azure_region)
                    and (not licensed_only or self.azure_licensed())):
                return voice_key("azure", self.voice)
        return voice_key("edge-tts", self.voice)
    last_licensed: bool = False
    fallback_reason: str = ""
    # Takes made again for broken word timings in this voice stage: the caller sets 0 when the stage begins, so the
    # short-take recovery take (main._extend_short_take) cannot buy a second one (review F7). Recorded in voice.json.
    timing_retries: int = 0

    def azure_licensed(self) -> bool:
        """Azure Speech output is licensed only on a paid tier the operator declared (never because a key is set)."""
        return voice_licence.licensed("azure", self.azure_tier)

    def _voiced_by(self, provider: str, tier: Any, status: Any = None) -> None:
        """Records who voiced the take: the provider, its tier (for ElevenLabs also the subscription's status,
        when its API gave one) and their recorded licence status."""
        self.last_provider = provider
        self.last_tier = tier.strip().lower() if isinstance(tier, str) else ""
        self.last_plan_status = status.strip().lower() if isinstance(status, str) else None
        self.last_licensed, self.last_licence_basis = voice_licence.licence(provider, tier, status)

    @staticmethod
    def _record_voice_usage(provider: str, tier: Any, characters: int, output_path: Path) -> None:
        """Record TTS characters and estimated cost into media_usage under stage='voice'."""
        try:
            from .db import PipelineDatabase
            from .run_cost import voice_cost_usd

            norm_tier = tier.strip().lower() if isinstance(tier, str) else None
            cost = voice_cost_usd(provider, characters, norm_tier)
            PipelineDatabase().record_media_usage(
                provider,
                Path(output_path).name,
                cost,
                stage="voice",
                units=int(characters),
            )
        except Exception as e:  # accounting must never break voice synthesis
            log.warning("Could not record voice usage: %s", e)

    def generate_narration(self, text: str, output_path: Path, licensed_only: bool = False,
                           allow_paid: bool = True, speed: float = 1.0) -> Words:
        """licensed_only (real runs): skip unlicensed voices; raise NoLicensedVoice if none is left.
        allow_paid=False (dry runs): don't spend ElevenLabs credits. speed: spoken this much faster
        (script_engine.fit_speed: a narration slightly over the limit)."""
        self.speed = speed
        orig_text = text
        text = normalize_speech_text(text)
        self.fallback_reason = ""
        reasons: List[str] = []

        broken: list[str] = []   # providers whose word timings came back broken
        unreached: list[str] = []   # licensed providers the network did not reach, every try

        def timed(take) -> Words:
            """A take's words on the script (align_words_with_script). A take whose timings do not fit the script is
            made once more, at most TIMING_RETRIES_PER_STAGE times in the voice stage; then it fails, so no corrupt
            words.json is written."""
            try:
                return align_words_with_script(orig_text, take())
            except WordTimingError as e:
                if self.timing_retries >= TIMING_RETRIES_PER_STAGE:
                    raise
                self.timing_retries += 1
                log.warning("The voiceover's word timings do not fit the script (%s); voicing it once more.", e)
            return align_words_with_script(orig_text, take())

        def _try_elevenlabs():
            if not is_configured(self.eleven_key):
                return None
            if not allow_paid:  # a test run on the free voice by design, not a fallback
                return None
            quota = self.voice_quota()
            for wait in VOICE_TRY_PAUSES if licensed_only else ():   # a plan the network hid is read again
                if quota is not None or not self.quota_unreached:
                    break
                self.pause(wait)
                quota = self.voice_quota()
            licensed, basis = voice_licence.elevenlabs_licence(quota)   # plan name and status against the table
            self.eleven_tier = (quota or {}).get("tier")   # picks the output format the plan offers (QF-08)
            plan_status = (quota or {}).get("status") if "status" in (quota or {}) else None
            has_quota_nums = bool(quota and "limit" in quota and "used" in quota)
            remaining = (quota["limit"] - quota["used"]) if has_quota_nums else None
            if licensed_only and not licensed:
                plan = self.eleven_tier.strip().lower() if isinstance(self.eleven_tier, str) else ""
                # "Free plan" only when ElevenLabs said so. A plan that could not be read (the call failed, or it
                # named none), one the table does not know and one not paid for now are each said as they are (QF-127)
                reasons.append("ElevenLabs is on the Free plan (no commercial licence)" if plan == "free" else basis)
                if quota is None and self.quota_unreached:
                    unreached.append("ElevenLabs")
                return None
            if has_quota_nums and remaining is not None and remaining < len(text):
                reasons.append(f"ElevenLabs balance exhausted ({remaining} chars left; need {len(text)})")
                log.warning("ElevenLabs character balance exhausted (%d chars left; need %d); routing to next voice provider.", remaining, len(text))
                return None
            try:
                log.info("Synthesizing voiceover via ElevenLabs (%s)...", self.eleven_voice)
                eleven_text = VoiceProsody.apply_prosody_elevenlabs(text)

                def take():
                    made = self._generate_elevenlabs(eleven_text, output_path)
                    self._record_voice_usage("elevenlabs", self.eleven_tier, len(eleven_text), output_path)
                    return made
                words = timed(take)
                self._voiced_by("elevenlabs", self.eleven_tier, plan_status)
                return words
            except Exception as e:
                status = getattr(getattr(e, "response", None), "status_code", None)
                if isinstance(e, WordTimingError):
                    broken.append("ElevenLabs")
                if _voice_interrupted(e):
                    unreached.append("ElevenLabs")
                reasons.append(f"ElevenLabs failed (HTTP {status})" if status else
                               f"ElevenLabs failed ({e if isinstance(e, WordTimingError) else type(e).__name__})")
                log.warning("ElevenLabs failed (%s); trying the next voice.", e)
                return None

        def _try_azure():
            if not (is_configured(self.azure_key) and is_configured(self.azure_region)):
                return None
            if licensed_only and not self.azure_licensed():   # QF-127: a configured key is not a licence
                reasons.append(voice_licence.licence("azure", self.azure_tier)[1])
                return None
            try:
                log.info("Synthesizing voiceover via Azure Speech (%s)...", self.voice)
                azure_text = VoiceProsody.apply_prosody_azure(text)

                def take():
                    made = self._generate_azure(azure_text, output_path)
                    if not made:
                        raise RuntimeError("Azure Speech returned no word boundaries")
                    self._record_voice_usage("azure", self.azure_tier, len(strip_ssml_tags(text)), output_path)
                    return made
                words = timed(take)
                self._voiced_by("azure", self.azure_tier)
                self.fallback_reason = "; ".join(reasons)
                return words
            except Exception as e:
                if isinstance(e, WordTimingError):
                    broken.append("Azure Speech")
                reasons.append(f"Azure Speech failed ({e})"[:200])
                log.warning("Azure Speech failed (%s); trying the next voice.", e)
                return None

        # Order providers by VOICE_PREFER ("azure" first vs "elevenlabs" first); a real run skips an unlicensed one
        tries = {"azure": _try_azure, "elevenlabs": _try_elevenlabs}
        for provider_fn in (tries[p] for p in provider_order()):
            res = provider_fn()
            if res is not None:
                return res

        self.fallback_reason = "; ".join(reasons)
        if licensed_only and broken:   # held for the timings, not for a licence (review F3)
            raise BrokenTimingsHeld(f"{BROKEN_TIMINGS} ({'; '.join(reasons)})")
        if licensed_only and unreached:   # an outage, not a licence: the run goes on by itself (rc104)
            raise VoiceUnreachable(f"{unreached[0]} did not answer in {len(VOICE_TRY_PAUSES) + 1} tries, and no other "
                                   f"licensed voice is set up ({self.fallback_reason}).", providers=tuple(unreached))
        if licensed_only:
            raise NoLicensedVoice("No commercially licensed voice is available: "
                                  + (self.fallback_reason or "set up ElevenLabs on a paid plan") + ".")

        log.info("Synthesizing voiceover via edge-tts (%s; test runs only)...", self.voice)
        edge_text = VoiceProsody.prepare_speech_text(text, "edge-tts")

        def edge_take():
            made = asyncio.run(self._generate_edge_tts(edge_text, output_path))
            if not made:
                raise RuntimeError("edge-tts returned no word boundaries; captions cannot be timed.")
            self._record_voice_usage("edge-tts", "", len(strip_ssml_tags(edge_text)), output_path)
            return made
        words = timed(edge_take)
        self._voiced_by("edge-tts", "")
        return words

    def voice_quota(self) -> Optional[Dict[str, Any]]:
        """ElevenLabs character quota for this billing period, or None if unavailable."""
        self.quota_unreached = False
        if not is_configured(self.eleven_key):
            return None
        try:
            r = requests.get("https://api.elevenlabs.io/v1/user/subscription",
                             headers={"xi-api-key": self.eleven_key}, timeout=20)
            r.raise_for_status()
            j = r.json()
            # tier: a free-form plan name ("starter"); status: trialing, active, incomplete, past_due, free or
            # free_disabled (ElevenLabs API reference, GET /v1/user/subscription). Both are kept as text, trimmed
            # and lower case; an answer with no status is "not reported", which is not a paid state (QF-127).
            tier, status = j.get("tier"), j.get("status")
            return {"tier": tier.strip().lower() if isinstance(tier, str) else None,
                    "status": (status.strip().lower() if isinstance(status, str) else "") or "not reported",
                    "used": int(j.get("character_count") or 0),
                    "limit": int(j.get("character_limit") or 0), "resets": j.get("next_character_count_reset_unix")}
        except Exception as e:
            self.quota_unreached = _voice_interrupted(e)
            log.warning("Could not read ElevenLabs quota: %s", e)
            return None

    @staticmethod
    def get_duration(audio_path: Path) -> float:
        cmd = ["ffprobe", "-v", "error", "-show_entries", "format=duration",
               "-of", "default=noprint_wrappers=1:nokey=1", str(audio_path)]
        return float(subprocess.check_output(cmd, timeout=60).decode().strip())

    # Sound effects play only where the narration says the action or thing they depict (first
    # matching word, whole words only: substrings put an ocean under "research").
    # Tuple format: (words, gain, optional_procedural_synth_name)
    # One palette (src/sfx_palette.py) for the cues, the plan and the generator: {name: (keywords, gain, synth)}.
    SFX_CUES = sfx_palette.cues()
    # Continuous setting layers: the cavern wind for a story told under the ground, and from 2026-10-25 the
    # desert, the sea and the mountains, each only when the narration names that setting.
    SETTING_LAYERS = sfx_palette.layers()
    # The revelation hit is for an actual finding.
    REVELATION_WORDS = {"discovered", "discovering", "rediscovered", "rediscovering", "uncovered", "revealed",
                        "unearthed", "secret", "impossible"}

    @staticmethod
    def _spoken(w: Dict[str, Any]) -> set:
        return set(re.findall(r"[a-z]+", str(w.get("word", "")).lower()))

    @classmethod
    def sfx_cue_times(cls, words: Optional[Words]) -> Dict[str, float]:
        """Start time of each sound effect: the first word that names what it depicts."""
        cues: Dict[str, float] = {}
        for name, (keywords, *_rest) in cls.SFX_CUES.items():
            t = next((float(w.get("start", 0.0)) for w in words or [] if cls._spoken(w) & set(keywords)), None)
            if t is not None:
                cues[name] = t
        return cues

    @classmethod
    def setting_layer(cls, words: Optional[Words]) -> Optional[str]:
        """The continuous texture for the setting the narration names first (a story told under the ground
        gets the cavern draft wherever else it goes), or None: a story told nowhere in particular gets no layer."""
        counts: Dict[str, int] = {}
        first: Dict[str, int] = {}
        for i, w in enumerate(words or []):
            spoken = cls._spoken(w)
            for name, layer_words in cls.SETTING_LAYERS.items():
                if spoken & set(layer_words):
                    counts[name] = counts.get(name, 0) + 1
                    first.setdefault(name, i)
        # The setting named most: one "cave" does not put a cliff temple underground (measured on six narrations,
        # 2026-10-25); the layer words themselves leave out passing words such as "sand", which put a story told
        # at sea in the desert.
        if not counts:
            return None
        return min(counts, key=lambda n: (-counts[n], first[n]))

    # A setting layer sits this far under the music bed: present under the score, never competing with it
    # (the narration ducks both further). The earlier cavern draft sat 25 dB under it, which is silence.
    LAYER_DB_BELOW_MUSIC = 14.0

    @staticmethod
    def licensed(name: str) -> bool:
        """Whether a recording with intact rights evidence exists for `name`."""
        from .audio_provenance import sfx_rights
        path = SFX_DIR / name
        return path.exists() and sfx_rights(path) is not None

    @classmethod
    def revelation_time(cls, words: Optional[Words]) -> Optional[float]:
        return next((float(w.get("start", 0.0)) for w in words or [] if cls._spoken(w) & cls.REVELATION_WORDS), None)

    # Transition whooshes (QF-05, 2026-11-05): one fired at every pause or sentence end 3.5 s apart, 5-7 in a Reel
    # and about 30 in a 16:9 programme with no act cues, where the picture did not cut. Now a whoosh lands only on a
    # scene cut, the cut nearest an act transition or a planned reveal, at most TRANSITION_WHOOSH_MAX in a programme
    # (one per act transition where there are more), TRANSITION_WHOOSH_DB under the level it had.
    TRANSITION_WHOOSH_MAX = 2
    TRANSITION_WHOOSH_DB = -6.0
    TRANSITION_WHOOSH_SNAP = 1.0      # s: an act start or a reveal takes the scene cut at most this far from it
    TRANSITION_WHOOSH_MIN_GAP = 2.5   # s between two whooshes (sound_plan.MIN_GAP_SECONDS for effects)
    TRANSITION_WHOOSH_EDGE = 0.5      # s: none this close to the start, the end or the end card (it has its own)

    @classmethod
    def transition_whoosh_times(cls, duration: float, scene_cuts: list[float] | None = None,
                                sound_plan: dict[str, Any] | None = None, words: Words | None = None,
                                act_cues: list[float] | None = None,
                                end_card_at: float | None = None) -> list[float]:
        """Where the bed's transition whooshes go (s, ascending). The anchors, in priority: the act transitions
        (`act_cues`), then the reveals (the sound plan's; with no plan, the narration's first revelation word,
        revelation_time). With `scene_cuts` each anchor takes the cut nearest it within TRANSITION_WHOOSH_SNAP,
        and an anchor with no cut that close gets no whoosh; with scene_cuts None (the cuts are not known) an act
        cue or a planned reveal is used as it is and a word-list revelation is not. At most TRANSITION_WHOOSH_MAX
        (or one per act cue, where there are more), TRANSITION_WHOOSH_MIN_GAP apart."""
        if sound_plan:
            reveals = [float(m["t"]) for m in sound_plan.get("moments", []) if m.get("kind") == "reveal"]
        else:
            first = cls.revelation_time(words)
            reveals = [first] if first is not None and scene_cuts is not None else []
        acts = sorted(float(t) for t in act_cues or [])
        anchors = acts + sorted(reveals)
        cuts = None if scene_cuts is None else sorted(float(c) for c in scene_cuts)
        limit = max(cls.TRANSITION_WHOOSH_MAX, len(acts))
        last = min(float(duration), float(end_card_at) if end_card_at is not None else float(duration))
        chosen: list[float] = []
        for a in anchors:
            if len(chosen) >= limit:
                break
            if cuts is not None:
                near = min(cuts, key=lambda c: abs(c - a), default=None)
                if near is None or abs(near - a) > cls.TRANSITION_WHOOSH_SNAP:
                    continue
                a = near
            if not cls.TRANSITION_WHOOSH_EDGE <= a <= last - cls.TRANSITION_WHOOSH_EDGE:
                continue
            if any(abs(a - c) < cls.TRANSITION_WHOOSH_MIN_GAP for c in chosen):
                continue
            chosen.append(round(a, 3))
        return sorted(chosen)

    MUSIC_RMS = 0.05  # bed level for music (about -26 dBFS); the mix ducks it further under speech
    # The end card's sound (src/end_card.py), relative to the music bed. With no narration to duck it the music
    # would come up to its full bed level, louder than it sat under the voice; END_CARD_MUSIC_DB is the starting
    # level, and the composer then measures the card in the mastered programme and sets it 6 LU under the narrated
    # body (VideoComposer.end_card_level). The whoosh opens the card and the bell lands with the sheen.
    END_CARD_MUSIC_DB = -7.5
    # The whoosh's and the bell's peaks against SFX_PEAK_DBFS, moved with END_CARD_MUSIC_DB (QF-06, 2026-11-05: they
    # were set by RMS, 2.5 dB under and 2 dB over the held music; these are the same levels for the licensed
    # recordings, now set by peak like every other effect).
    END_CARD_WHOOSH_DB = 7.5
    END_CARD_BELL_DB = 12.3
    END_CARD_FADE_OUT = 1.2   # s: the music resolves over the card's last moments
    LOOP_BRIDGE_EDGE = 0.05   # s: the micro-fade at each end of a bed that ends on the Reel's loop bridge (no click)
    # The loop bridge's starting music level: the bed as it was, no drop (the -7.5 dB card drop left a 1 s bridge
    # 12.8 dB under its target, past the composer's +/-12 dB correction, 2026-11-03 review). The composer still
    # measures the bridge and sets it END_CARD_BELOW_BODY_LU under the body.
    LOOP_BRIDGE_MUSIC_DB = 0.0

    @staticmethod
    def ends_on_loop_bridge(duration: float, end_card_at: Optional[float]) -> bool:
        """Whether a bed of `duration` seconds with its tail from `end_card_at` is a Reel's loop bridge (2026-11-03:
        the Reel's ending, end_card.LOOP_SECONDS) rather than the full end card (end_card.SECONDS, the 16:9 end
        screen's length): a tail shorter than the card."""
        from .end_card import SECONDS
        return end_card_at is not None and duration - float(end_card_at) < SECONDS

    def _end_card_sound(self, bed: np.ndarray, at: float, sr: int, bridge: bool = False) -> None:
        """The end card's sound mixed into `bed` in place: the music held under the programme from `at`, a soft
        whoosh as the card opens, the bell as its sheen crosses, and a short fade so the ring ends with the card.
        The bell is a recording with rights evidence or nothing (no synthesized stand-in).
        `bridge` (the Reel's loop bridge, 2026-11-03): the music is held at LOOP_BRIDGE_MUSIC_DB and runs to the seam with
        only a LOOP_BRIDGE_EDGE micro-fade, so the sound loops with the picture; no whoosh and no bell (both were
        timed for the 2.9 s card: the bell at BELL_AT falls after a 1 s bridge has ended)."""
        from .end_card import BELL_AT, WHOOSH_AT
        total = len(bed)
        i0 = int(at * sr)
        if i0 >= total:
            return
        ramp = min(int(0.3 * sr), total - i0)
        level = 10 ** ((self.LOOP_BRIDGE_MUSIC_DB if bridge else self.END_CARD_MUSIC_DB) / 20)
        bed[i0:i0 + ramp] *= np.linspace(1.0, level, ramp)[:, None]
        bed[i0 + ramp:] *= level
        if bridge:
            return   # the bed's own LOOP_BRIDGE_EDGE micro-fade ends it (generate_ambient_bed)
        def at_level(audio: np.ndarray, db: float) -> np.ndarray:   # db: its peak against SFX_PEAK_DBFS, with the drop
            return audio * (level * 10 ** (db / 20))
        whoosh = at_level(self._mix_effect("sfx_whoosh.wav", self._synth_transition_whoosh(duration_sec=0.45, sr=sr), sr),
                          self.END_CARD_WHOOSH_DB)
        w0 = max(0, int((at + WHOOSH_AT - 0.15) * sr))
        n = max(0, min(len(whoosh), total - w0))
        bed[w0:w0 + n] += whoosh[:n]
        if self.licensed("sfx_bell_toll.wav"):
            bell = at_level(self._mix_effect("sfx_bell_toll.wav", np.full((1, 2), 0.1, dtype=np.float32), sr),
                            self.END_CARD_BELL_DB)
            b0 = int((at + BELL_AT) * sr)
            n = max(0, min(len(bell), total - b0))
            bed[b0:b0 + n] += bell[:n]
        tail = min(int(0.5 * sr), total - i0)
        if tail > 0:
            bed[total - tail:] *= np.linspace(1.0, 0.0, tail)[:, None]

    @staticmethod
    def _synth_gear_ratchet(duration_sec: float = 0.8, sr: int = 48000) -> np.ndarray:
        """Procedural Foley: Clockwork bronze gear ratchet and interlocking wheel clicks."""
        n = int(duration_sec * sr)
        out = np.zeros((n, 2), dtype=np.float32)
        clicks = [0.05, 0.18, 0.32, 0.48, 0.62]
        rng = np.random.default_rng(404)
        for i, c_t in enumerate(clicks):
            c_idx = int(c_t * sr)
            c_dur = int(0.04 * sr)
            if c_idx + c_dur <= n:
                tau = np.arange(c_dur) / sr
                decay = np.exp(-tau / 0.008)
                freq = 2400.0 + (i % 3) * 350.0
                click = (np.sin(2 * np.pi * freq * tau) + 0.4 * rng.standard_normal(c_dur)) * decay * 0.12
                pan_l = 0.4 + 0.1 * i
                pan_r = 1.0 - pan_l
                out[c_idx:c_idx + c_dur, 0] += (click * pan_l).astype(np.float32)
                out[c_idx:c_idx + c_dur, 1] += (click * pan_r).astype(np.float32)
        return out

    @staticmethod
    def _synth_water_surge(duration_sec: float = 2.0, sr: int = 48000) -> np.ndarray:
        """Procedural Foley: Submerged ocean swell and deep undersea water wash."""
        n = int(duration_sec * sr)
        t = np.arange(n) / sr
        rng = np.random.default_rng(505)
        noise_l = rng.standard_normal(n)
        noise_r = rng.standard_normal(n)
        brown_l = np.cumsum(noise_l)
        brown_l -= np.mean(brown_l)
        brown_l /= max(1e-6, np.max(np.abs(brown_l)))
        brown_r = np.cumsum(noise_r)
        brown_r -= np.mean(brown_r)
        brown_r /= max(1e-6, np.max(np.abs(brown_r)))
        env = (np.sin(np.pi * t / duration_sec)) ** 2
        sub = np.sin(2 * np.pi * 55.0 * t) * env * 0.08
        surge_l = (brown_l * 0.10 + sub) * env
        surge_r = (brown_r * 0.10 + sub) * env
        return np.column_stack((surge_l, surge_r)).astype(np.float32)

    @staticmethod
    def _synth_chisel_strike(duration_sec: float = 1.0, sr: int = 48000) -> np.ndarray:
        """Procedural Foley: Acoustic stone chisel strike with resonant masonry ping."""
        n = int(duration_sec * sr)
        t = np.arange(n) / sr
        rng = np.random.default_rng(606)
        noise = rng.standard_normal(n)
        env_transient = np.exp(-t / 0.02) * (1.0 - np.exp(-t / 0.002))
        env_ring = np.exp(-t / 0.25)
        impact = noise * env_transient * 0.15
        ring = np.sin(2 * np.pi * 1450.0 * t) * env_ring * 0.08
        chisel = impact + ring
        return np.column_stack((chisel, chisel)).astype(np.float32)

    # The impact (QF-06, 2026-11-05): a 45-46 Hz tone until then, which a phone speaker cannot play. Its body is now
    # IMPACT_BODY_HZ (falling to it from IMPACT_BODY_DROP above), with a 1-3 kHz transient on the attack; the licensed
    # braam recording, all of it under 80 Hz, stays under the body as its sub-bass weight, IMPACT_SUB_DB down.
    IMPACT_BODY_HZ = 110.0
    IMPACT_BODY_DROP = 1.35
    IMPACT_TRANSIENT_HZ = (1000.0, 3000.0)
    IMPACT_TRANSIENT_LEVEL = 0.8   # the transient's peak against the body's
    IMPACT_SUB_DB = -15.0          # dB: the recording's peak under the body's
    IMPACT_EFFECTS = frozenset({"sfx_impact_braam.wav"})   # the hits layered on the synthesized body (_impact)

    @classmethod
    def _synth_sub_bass_braam(cls, duration_sec: float = 2.0, sr: int = 48000, f0: float | None = None) -> np.ndarray:
        """Triple-stem foley stem 1: the opening, revelation and act-transition impact. A body at f0 (IMPACT_BODY_HZ),
        falling to it from IMPACT_BODY_DROP x f0 over the first 0.1 s, saturated for its upper harmonics, and a
        band-limited noise transient (IMPACT_TRANSIENT_HZ) on the attack."""
        f0 = cls.IMPACT_BODY_HZ if f0 is None else float(f0)
        n = int(duration_sec * sr)
        t = np.arange(n) / sr
        pitch_env = f0 * (1.0 + (cls.IMPACT_BODY_DROP - 1.0) * np.exp(-t / 0.08))
        phase = 2 * np.pi * np.cumsum(pitch_env) / sr
        amp_env = (1.0 - np.exp(-t / 0.004)) * np.exp(-t / 0.45)
        body = np.tanh(1.6 * np.sin(phase)) * amp_env
        lo, hi = cls.IMPACT_TRANSIENT_HZ
        spectrum = np.fft.rfft(np.random.default_rng(707).standard_normal(n))
        freq = np.fft.rfftfreq(n, 1 / sr)
        spectrum[(freq < lo) | (freq > hi)] = 0.0
        crack = np.fft.irfft(spectrum, n) * (1.0 - np.exp(-t / 0.0007)) * np.exp(-t / 0.018)
        crack *= cls.IMPACT_TRANSIENT_LEVEL / (float(np.max(np.abs(crack))) or 1.0)
        braam = (body + crack) * 0.16
        shift = int(0.002 * sr)
        left = braam
        right = np.roll(braam, shift)
        return np.column_stack((left, right))

    @staticmethod
    def _synth_cavern_draft(total_samples: int, sr: int = 48000) -> np.ndarray:
        """Triple-stem foley stem 2: Whistling cavern draft winds through subterranean shafts."""
        rng = np.random.default_rng(101)
        white_l = rng.standard_normal(total_samples)
        white_r = rng.standard_normal(total_samples)
        brown_l = np.cumsum(white_l)
        brown_l -= np.mean(brown_l)
        brown_l /= max(1e-6, np.max(np.abs(brown_l)))
        brown_r = np.cumsum(white_r)
        brown_r -= np.mean(brown_r)
        brown_r /= max(1e-6, np.max(np.abs(brown_r)))
        t = np.arange(total_samples) / sr
        lfo = 0.5 + 0.5 * np.sin(2 * np.pi * 0.20 * t)
        draft_l = brown_l * lfo * 0.012
        draft_r = brown_r * (1.0 - lfo) * 0.012
        return np.column_stack((draft_l, draft_r))

    @staticmethod
    def _synth_stone_grind(duration_sec: float = 1.8, sr: int = 48000) -> np.ndarray:
        """Triple-stem foley stem 3: Procedural stone-on-stone friction rumble and scrape."""
        n = int(duration_sec * sr)
        t = np.arange(n) / sr
        rng = np.random.default_rng(202)
        noise = rng.standard_normal(n)
        env = (1.0 - np.exp(-t / 0.08)) * np.exp(-t / 0.65)
        rumble = np.sin(2 * np.pi * 85.0 * t) * (1.0 + 0.5 * noise) * env * 0.10
        return np.column_stack((rumble, rumble))

    @staticmethod
    def _synth_transition_whoosh(duration_sec: float = 0.45, sr: int = 48000) -> np.ndarray:
        """Procedural Foley: Cinematic transition whoosh with resonant downward sweep (600 -> 120 Hz) and dynamic stereo pan."""
        n = int(duration_sec * sr)
        rng = np.random.default_rng(303)
        noise = rng.standard_normal(n)
        freq_sweep = np.linspace(600.0, 120.0, n)
        phase = 2 * np.pi * np.cumsum(freq_sweep) / sr
        sweep = np.sin(phase)
        env = (np.sin(np.pi * np.linspace(0, 1, n))) ** 2
        whoosh = (sweep * 0.45 + noise * 0.55) * env * 0.08
        pan_l = np.linspace(0.8, 0.2, n)
        pan_r = np.linspace(0.2, 0.8, n)
        return np.column_stack((whoosh * pan_l, whoosh * pan_r))

    @staticmethod
    def _decode(path: Path, sr: int) -> np.ndarray:
        """Any audio file -> stereo float32 at `sr` (via ffmpeg)."""
        out = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-f", "f32le", "-ac", "2", "-ar", str(sr), "-"],
                             capture_output=True, check=True, timeout=120).stdout
        return np.frombuffer(out, dtype=np.float32).reshape(-1, 2).copy()

    def _effect(self, name: str, synth: np.ndarray, sr: int, loop_to: Optional[int] = None) -> np.ndarray:
        """The licensed recording `name` from data/sfx when its rights record checks out, at the
        loudness of the synthesized `synth` it replaces (so the mix balance is unchanged);
        otherwise `synth`. Every recording used is listed in last_sfx_sources for the bed's evidence."""
        from .audio_provenance import sfx_rights
        path = SFX_DIR / name
        record = sfx_rights(path) if path.exists() else None
        if record is None:
            return synth
        audio = self._decode(path, sr)
        if loop_to:
            audio = self._loop_with_crossfade(audio, loop_to, xfade_samples=int(0.5 * sr))
        target = float(np.sqrt(np.mean(np.square(synth)))) if synth.size else 0.0
        level = float(np.sqrt(np.mean(np.square(audio)))) or 1.0
        if name not in {s["name"] for s in self.last_sfx_sources}:
            self.last_sfx_sources.append({"name": name, "path": str(path.resolve()), "sha256": record["sha256"],
                                          "provider": record.get("provider")})
        return audio * (target / level)

    @staticmethod
    def peak_normalised(audio: np.ndarray, peak_db: float) -> np.ndarray:
        """`audio` scaled so that its peak is `peak_db` dBFS (silence unchanged)."""
        peak = float(np.max(np.abs(audio))) if audio.size else 0.0
        return audio * (10 ** (peak_db / 20) / peak) if peak > 0 else audio

    def _impact(self, name: str, synth: np.ndarray, sr: int) -> np.ndarray:
        """The hit: the synthesized body and transient `synth`, with the licensed recording `name` (when its
        evidence checks out) IMPACT_SUB_DB under it as the sub-bass weight, the shorter padded to the longer."""
        recording = self._effect(name, synth, sr)
        if recording is synth:
            return synth
        hit = np.zeros((max(len(synth), len(recording)), 2))
        hit[:len(synth)] += self.peak_normalised(synth, 0.0)
        hit[:len(recording)] += self.peak_normalised(recording, self.IMPACT_SUB_DB)
        return hit

    def _mix_effect(self, name: str, synth: np.ndarray, sr: int, room: str | None = None) -> np.ndarray:
        """The one-shot effect `name` as it enters the bed, before its cue gain: the licensed recording or its
        stand-in (_effect; an impact on its synthesized body, _impact), through the category's filter and the
        `room`'s reverb when one is given, at SFX_PEAK_DBFS peak."""
        effect = self._impact(name, synth, sr) if name in self.IMPACT_EFFECTS else self._effect(name, synth, sr)
        if room is not None:
            category = FoleyEngine.get_category(name)
            effect = FoleyEngine.apply_environment_reverb(FoleyEngine.apply_spectral_filter(effect, category, sr=sr),
                                                          room, wet=0.20, sr=sr)
        return self.peak_normalised(effect, SFX_PEAK_DBFS)

    BUS_LOOKAHEAD = 0.005   # s: the bed bus limiter reaches each peak's gain over this before it
    BUS_RELEASE = 0.12      # s: and recovers with this time constant after it

    @classmethod
    def limit_bus(cls, bed: np.ndarray, sr: int, ceiling_db: float = SFX_BUS_CEILING_DBFS) -> np.ndarray:
        """The bed bus through a look-ahead peak limiter: no sample over `ceiling_db` dBFS. The gain is worked out on
        1 ms blocks (each block takes the lowest gain of itself and its neighbours, so the gain interpolated between
        block centres never exceeds what a sample needs), reaches each block's gain linearly over BUS_LOOKAHEAD
        before it and recovers exponentially over BUS_RELEASE. A bed under the ceiling is returned unchanged."""
        ceiling = 10 ** (ceiling_db / 20)
        level = np.max(np.abs(bed), axis=1) if bed.ndim == 2 else np.abs(bed)
        if not level.size or float(level.max()) <= ceiling:
            return bed
        blk = max(1, int(0.001 * sr))
        nb = -(-len(level) // blk)
        padded = np.zeros(nb * blk)
        padded[:len(level)] = level
        need = np.minimum(1.0, ceiling / np.maximum(padded.reshape(nb, blk).max(axis=1), 1e-12))
        need = np.minimum(need, np.minimum(np.r_[need[1:], 1.0], np.r_[1.0, need[:-1]]))
        look = max(1, round(cls.BUS_LOOKAHEAD * sr / blk))
        ahead = np.lib.stride_tricks.sliding_window_view(np.r_[need, np.ones(look)], look + 1).min(axis=1)[:nb]
        ramp = np.convolve(np.r_[np.full(look, ahead[0]), ahead], np.ones(look + 1) / (look + 1), mode="valid")[:nb]
        keep = float(np.exp(-1.0 / max(1.0, cls.BUS_RELEASE * sr / blk)))
        gain = np.empty(nb)
        g = 1.0
        for k in range(nb):
            g = min(float(ramp[k]), 1.0 - (1.0 - g) * keep)
            gain[k] = g
        per_sample = np.interp(np.arange(len(level)), (np.arange(nb) + 0.5) * blk, gain)
        return bed * (per_sample[:, None] if bed.ndim == 2 else per_sample)

    @staticmethod
    def _loop_with_crossfade(audio: np.ndarray, target_samples: int, xfade_samples: int = 48000 * 3) -> np.ndarray:
        """Seamlessly loops audio to target_samples with overlap-add crossfade, eliminating hard seams."""
        if len(audio) >= target_samples:
            return audio[:target_samples].copy()
        xfade_samples = min(xfade_samples, max(1, len(audio) // 4))
        fade_out = np.linspace(1.0, 0.0, xfade_samples)[:, None]
        fade_in = np.linspace(0.0, 1.0, xfade_samples)[:, None]
        buf = audio.copy()
        while len(buf) < target_samples:
            tail = buf[-xfade_samples:] * fade_out + audio[:xfade_samples] * fade_in
            buf = np.vstack([buf[:-xfade_samples], tail, audio[xfade_samples:]])
        return buf[:target_samples].copy()

    # A track's composed ending (2026-12-13). All six Eleven Music scores on disk fall 12 dB under their own median
    # level 5.0-6.6 s before their end and never come back (-49 to -77 dB at the bed's end), and build up over their
    # first 2-10 s; a score is only ~1 s longer than its bed, so the bed had no music under the last 3-4 s of
    # narration and in the loop bridge (bridge at -47.9 to -70.0 LUFS; audio_dropout blocked 2 of the 6 runs).
    COMPOSED_ENDING_STEP = 0.5   # s: the RMS step the track's level is read on
    COMPOSED_ENDING_DB = 12.0    # a track whose last step is this far under its median level ends on a fade
    SOUNDING_DB = 6.0            # the music counts as sounding within this of the median level

    @classmethod
    def _past_composed_ending(cls, audio: np.ndarray, need: int, sr: int,
                              xfade_sec: float = 3.0) -> tuple[np.ndarray, dict[str, float] | None]:
        """`audio` for a bed that takes its first `need` samples, with a composed ending that falls inside them
        dropped, and what was done (None: nothing). The ending is found by measurement, whatever the source: the
        track's last COMPOSED_ENDING_STEP is COMPOSED_ENDING_DB under the median step, and the ending is everything
        after the last step within SOUNDING_DB of that median (a quiet intro or middle is never an ending: only what
        follows the last sounding step is). The track then crossfades (as _loop_with_crossfade does, over
        `xfade_sec`) into a loop of its sounding part, first sounding step to last, so the fill does not start on
        the fade-in either (looped from sample 0 the music's last 2 s were still 9-20 dB under its median on 4 of
        the 6 scores). A track with no such ending, or whose ending the bed does not reach, is returned as it is. With
        under four crossfades of sounding music (_loop_with_crossfade shortens its crossfade below that) the track
        is returned as it is too, with "trimmed_s" 0.0. `audio` is (samples, channels), as _decode returns it."""
        step = int(cls.COMPOSED_ENDING_STEP * sr)
        steps = len(audio) // step
        if not steps:
            return audio, None
        level = np.sqrt(np.mean(np.square(audio[:steps * step].reshape(steps, -1), dtype=np.float64), axis=1))
        median = float(np.median(level))
        if not median > 0 or level[-1] >= median * 10 ** (-cls.COMPOSED_ENDING_DB / 20):
            return audio, None
        sounding = np.flatnonzero(level >= median * 10 ** (-cls.SOUNDING_DB / 20))
        start, cut = int(sounding[0]) * step, (int(sounding[-1]) + 1) * step
        if cut >= need:
            return audio, None
        xfade = int(xfade_sec * sr)
        done = {"trimmed_s": 0.0, "ending_from_s": round(cut / sr, 2), "loop_from_s": round(start / sr, 2),
                "loop_needs_s": 4 * xfade_sec}
        if cut - start < 4 * xfade:
            return audio, done
        fill = cls._loop_with_crossfade(audio[start:cut], need - cut + xfade, xfade)
        fade_out = np.linspace(1.0, 0.0, xfade)[:, None]
        seam = audio[cut - xfade:cut] * fade_out + fill[:xfade] * (1.0 - fade_out)
        done["trimmed_s"] = round((len(audio) - cut) / sr, 2)
        return np.vstack([audio[:cut - xfade], seam, fill[xfade:]]), done

    @classmethod
    def _sequence_movements(cls, tracks_audio: List[np.ndarray], target_samples: int, sr: int, xfade_sec: float = 3.0) -> np.ndarray:
        """Sequences multiple musical movements with smooth 3-second overlap-add crossfades."""
        if not tracks_audio:
            raise ValueError("No audio tracks provided for sequencing")
        if len(tracks_audio) == 1:
            return cls._loop_with_crossfade(tracks_audio[0], target_samples, int(xfade_sec * sr))

        n_tracks = len(tracks_audio)
        xfade_samples = int(xfade_sec * sr)
        seg_samples = target_samples // n_tracks + xfade_samples
        segments = [cls._loop_with_crossfade(a, seg_samples, xfade_samples) for a in tracks_audio]

        fade_out = np.linspace(1.0, 0.0, xfade_samples)[:, None]
        fade_in = np.linspace(0.0, 1.0, xfade_samples)[:, None]

        buf = segments[0]
        for next_seg in segments[1:]:
            actual_xfade = min(xfade_samples, len(buf), len(next_seg))
            fo = fade_out[:actual_xfade]
            fi = fade_in[:actual_xfade]
            tail = buf[-actual_xfade:] * fo + next_seg[:actual_xfade] * fi
            buf = np.vstack([buf[:-actual_xfade], tail, next_seg[actual_xfade:]])

        return buf[:target_samples].copy()

    def generate_ambient_bed(self, duration: float, output_path: Path, words: Optional[Words] = None, sr: int = 48000,
                             music_path: Optional[Path] = None, music_paths: Optional[List[Path]] = None,
                             cue_timestamps: Optional[List[float]] = None, loop_seamless: bool = False,
                             sound_plan: Optional[Dict[str, Any]] = None, end_card_at: Optional[float] = None,
                             scene_cuts: list[float] | None = None) -> Path:
        """Music (if given, with seamless crossfades/movements) or a synthesized drone, plus narration SFX and act boundary risers.
        scene_cuts: the picture's cut times (s), from the scene plan the render uses; the transition whooshes land
        only on them (transition_whoosh_times). None: not known, so a whoosh falls only on an act cue or a planned
        reveal itself.
        end_card_at: where the Reel's end card starts (src/end_card.py); the bed then runs on under the card and
        carries its sound. A tail shorter than the card is the Reel's loop bridge (ends_on_loop_bridge, 2026-11-03):
        the bed then has loop_seamless edges, so the music runs through the seam instead of fading out."""
        total = int(sr * duration)
        self.last_sfx_sources = []  # licensed effect recordings mixed into this bed
        self.last_music_endings = []  # the composed endings found in this bed's music (_past_composed_ending)
        # A Reel that ends on the loop bridge loops its sound too: the seamless edges below, not a fade to silence.
        bridge = self.ends_on_loop_bridge(duration, end_card_at)
        loop_seamless = loop_seamless or bridge
        valid_paths = [Path(p) for p in (music_paths or []) if Path(p).exists()]
        if not valid_paths and music_path is not None and Path(music_path).exists():
            valid_paths = [Path(music_path)]

        if valid_paths:
            # Each track's composed ending is dropped where its part of the bed reaches it (_past_composed_ending):
            # _sequence_movements takes one track's first `total` samples, or total // n + the 3 s crossfade of each
            # of n movements, so any movement's fade-out would otherwise sound as a hole before the next (or at the
            # bed's end). The bed's own designed edges below are unchanged.
            need = total if len(valid_paths) == 1 else total // len(valid_paths) + int(3.0 * sr)
            tracks_audio = []
            for p in valid_paths:
                audio, done = self._decode(p, sr), None
                try:
                    audio, done = self._past_composed_ending(audio, need, sr, xfade_sec=3.0)
                except Exception as e:   # the measurement never fails a render: the track as it was before it
                    log.warning("Music ending not measured for %s (%s). The bed is built as before.", p.name,
                                type(e).__name__)
                tracks_audio.append(audio)
                if done and done["trimmed_s"]:
                    log.info("Music ending trimmed, by measurement: %s fades out from %.1f s, so its last %.1f s are "
                             "dropped and the bed runs on into the track from %.1f s.", p.name, done["ending_from_s"],
                             done["trimmed_s"], done["loop_from_s"])
                elif done:
                    log.info("Music ending kept: %s fades out from %.1f s, but its sounding part (from %.1f s) is "
                             "under the %.0f s the crossfade loop needs. The bed is built as before.", p.name,
                             done["ending_from_s"], done["loop_from_s"], done["loop_needs_s"])
                if done:
                    self.last_music_endings.append({"name": p.name, **done})
            bed = self._sequence_movements(tracks_audio, total, sr, xfade_sec=3.0).copy()
            rms = float(np.sqrt(np.mean(bed ** 2))) or 1.0
            bed *= self.MUSIC_RMS / rms
            if loop_seamless:
                # Seamless loop: maintain audio energy without a 2.5s fade to silence at the tail.
                # A 50ms micro-fade prevents boundary clicks while keeping audio momentum continuous.
                micro = min(int(self.LOOP_BRIDGE_EDGE * sr), total // 4)
                if micro:
                    bed[:micro] *= np.linspace(0.0, 1.0, micro)[:, None]
                    bed[-micro:] *= np.linspace(1.0, 0.0, micro)[:, None]
            else:
                fout_s = self.END_CARD_FADE_OUT if end_card_at is not None else 2.5   # under a card: resolves late
                fin, fout = min(int(1.0 * sr), total // 4), min(int(fout_s * sr), total // 4)
                bed[:fin] *= np.linspace(0.0, 1.0, fin)[:, None]
                bed[-fout:] *= np.linspace(1.0, 0.0, fout)[:, None]
        else:
            t = np.arange(total) / sr
            drone = 0.24 * np.sin(2 * np.pi * 55.0 * t) + 0.16 * np.sin(2 * np.pi * 82.5 * t)
            fade = min(int(0.05 * sr), total // 2)  # no click at the loop point
            if fade:
                ramp = np.linspace(0.0, 1.0, fade)
                drone[:fade] *= ramp
                drone[-fade:] *= ramp[::-1]
            bed = np.column_stack((drone, drone)) * 0.22

        # Music follows the story's moments via Linkwitz-Riley 4-stem adaptive scoring:
        # Pre-reveal rhythm choke (-18 dB), sub-bass punch, and melodic swell.
        if sound_plan:
            moments = sound_plan.get("moments", [])
            bed = StemComposer.apply_adaptive_scoring(bed, moments, sr=sr, target_rms=self.MUSIC_RMS if valid_paths else None)

        # Triple-stem foley stem 2: one continuous setting layer. The cavern draft for a story told underground
        # (synthesized if no recording exists); the desert, sea or mountain wind for one told there, from the
        # licensed recording only (a synthesized draft is a cavern, not a desert: without the recording, no layer).
        layer = self.setting_layer(words)
        if layer and (layer == "sfx_cavern_wind.wav" or self.licensed(layer)):
            texture = self._effect(layer, self._synth_cavern_draft(total, sr), sr, loop_to=total)
            level = float(np.sqrt(np.mean(np.square(texture)))) or 1.0
            texture = texture * (self.MUSIC_RMS * 10 ** (-self.LAYER_DB_BELOW_MUSIC / 20) / level)
            fin_d, fout_d = min(int(1.0 * sr), total // 4), min(int(2.0 * sr), total // 4)
            if fin_d and fout_d:
                texture[:fin_d] *= np.linspace(0.0, 1.0, fin_d)[:, None]
                texture[-fout_d:] *= np.linspace(1.0, 0.0, fout_d)[:, None]
            bed += texture

        # Procedural Foley: Opening hook reveal impact at ~0.15s
        if total > int(0.20 * sr):
            hook_braam = self._mix_effect("sfx_impact_braam.wav", self._synth_sub_bass_braam(duration_sec=1.5, sr=sr), sr)
            hook_start = int(0.15 * sr)
            n_h = min(len(hook_braam), total - hook_start)
            if n_h > 0:
                bed[hook_start:hook_start + n_h] += hook_braam[:n_h] * 0.70

        if cue_timestamps:
            for cue_t in cue_timestamps:
                if 0 < cue_t < duration - 1.0:
                    cue_idx = int(cue_t * sr)
                    cue_len = int(1.5 * sr)
                    n = min(cue_len, total - cue_idx)
                    if n > 0:
                        freq = np.linspace(40.0, 85.0, n)
                        phase = 2 * np.pi * np.cumsum(freq) / sr
                        env = np.sin(np.pi * np.linspace(0, 1, n)) ** 2
                        riser = 0.08 * np.sin(phase) * env
                        bed[cue_idx:cue_idx + n, 0] += riser
                        bed[cue_idx:cue_idx + n, 1] += riser
                    # Triple-stem foley stem 1: Cinematic revelation sub-bass braam impact
                    braam = self._mix_effect("sfx_impact_braam.wav", self._synth_sub_bass_braam(duration_sec=2.0, sr=sr), sr)
                    n_b = min(len(braam), total - cue_idx)
                    if n_b > 0:
                        bed[cue_idx:cue_idx + n_b] += braam[:n_b]

        # Transition whooshes: only on a scene cut, for an act transition or a planned reveal (transition_whoosh_times)
        self.last_whoosh_times = self.transition_whoosh_times(duration, scene_cuts=scene_cuts, sound_plan=sound_plan,
                                                              words=words, act_cues=cue_timestamps,
                                                              end_card_at=end_card_at)
        whoosh_gain = 10 ** (self.TRANSITION_WHOOSH_DB / 20)
        for t_trans in self.last_whoosh_times:
            w_start = max(0, int((t_trans - 0.15) * sr))
            whoosh = self._mix_effect("sfx_whoosh.wav", self._synth_transition_whoosh(duration_sec=0.45, sr=sr), sr)
            n_w = min(len(whoosh), total - w_start)
            if n_w > 0:
                bed[w_start:w_start + n_w] += whoosh[:n_w] * whoosh_gain

        # Triple-stem foley: one sub-bass hit on the story's first real revelation
        if sound_plan:  # the planned reveal (None if the plan has none: no hit is better than a wrong one)
            cue_t = next((m["t"] for m in sound_plan.get("moments", []) if m.get("kind") == "reveal"), None)
        else:
            cue_t = self.revelation_time(words)
        if cue_t is not None and 0 < cue_t < duration - 1.0:
            cue_idx = int(cue_t * sr)
            braam = self._mix_effect("sfx_impact_braam.wav", self._synth_sub_bass_braam(duration_sec=1.8, sr=sr), sr)
            n_b = min(len(braam), total - cue_idx)
            if n_b > 0:
                bed[cue_idx:cue_idx + n_b] += braam[:n_b] * 0.75

        # Determine spatial environment acoustic convolution
        env_name = "underground" if layer == "sfx_cavern_wind.wav" else (
            "submerged" if layer == "sfx_sea_waves.wav" else (
                "desert" if layer == "sfx_desert_wind.wav" else (
                    "open_air" if layer == "sfx_mountain_wind.wav" else "dry"
                )
            )
        )

        planned = {}
        for m in (sound_plan or {}).get("moments", []):
            if m.get("effect") and m["effect"] in self.SFX_CUES:
                planned.setdefault(m["effect"], m["t"])
        cues_to_render = planned if sound_plan else self.sfx_cue_times(words)

        for name, cue in cues_to_render.items():
            cue_spec = self.SFX_CUES[name]
            gain = cue_spec[1]
            synth_func = cue_spec[2] if len(cue_spec) > 2 else "_synth_stone_grind"
            synth_sfx = getattr(self, synth_func, self._synth_stone_grind)(sr=sr)
            if synth_sfx.ndim == 1:
                synth_sfx = np.column_stack((synth_sfx, synth_sfx))
            # The licensed recording if present, else synthesized; the category's filter and the room's reverb; by peak
            effect_conv = self._mix_effect(name, synth_sfx, sr, room=env_name)

            i0 = int(cue * sr)
            n = max(0, min(len(effect_conv), total - i0))
            bed[i0:i0 + n] += effect_conv[:n] * (gain * 0.40)

        if end_card_at is not None:
            self._end_card_sound(bed, float(end_card_at), sr, bridge=bridge)

        bed = self.limit_bus(bed, sr)   # the bed bus limited on its own, before the narration is mixed in (QF-06)
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        sf.write(str(output_path), np.clip(bed, -1.0, 1.0), sr)
        log.info("Ambient bed (%.2fs, %s) -> %s", duration,
                 f"{len(valid_paths)} music movement(s)" if valid_paths else "drone", Path(output_path).name)
        return Path(output_path)
