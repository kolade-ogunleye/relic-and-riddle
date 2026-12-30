"""
src/voice_prosody.py
====================
Pillar III: Neural TTS Prosody & Directed Narrative Pacing Engine.
Injects dramatic micro-pauses before historical riddles, cadence slowing
for astonishing archaeological measurements, and paragraph boundary resets.
"""

import re
from typing import Optional

from . import sentence_ends


# Archaeological units indicating critical measurements or empirical claims
MEASUREMENT_UNITS = (
    r"(?:nanometers?|microns?|millimeters?|centimeters?|meters?|kilometers?|"
    r"miles?|feet|inches|tons?|metric tons?|megatons?|kilograms?|kg|pounds?|lbs|"
    r"years?|centuries|millennia|degrees?|celsius|fahrenheit|gears?|teeth|columns?)"
)

# Measurement pattern: number (with commas or decimals) followed by unit. Never a number inside a hyphenated token
# ("COVID-19 years": a pause there splits one word; rc-wordtiming review F5)
MEASURE_PATTERN = re.compile(
    rf"(?<![\w-])(\d+(?:,\d+)*(?:\.\d+)?)\s*({MEASUREMENT_UNITS})\b",
    re.IGNORECASE
)

# The first number (and its unit, if it is said twice) and joiner of a range ("145,000 to", "7,000 and", "2 or",
# "4 inches to", "94-"): the figure after it is the range's second number, so no pause goes between them (run #54:
# the break inside "145,000 to 29,000" is where Azure's word timings broke, and a pause there splits one figure in
# two). A sentence's full stop is not part of the number ("2020. And 300 meters" keeps its pause).
RANGE_START = re.compile(
    rf"\d(?:[\d,]*\d)?(?:\.\d+)?\s*(?:{MEASUREMENT_UNITS}\s+)?(?:to|and|or|–|-)\s*$", re.IGNORECASE)

# Riddle and mystery phrase markers
MYSTERY_PHRASES = (
    "could it be",
    "was it truly",
    "who built",
    "why did",
    "how could",
    "no one knows",
    "the answer remains",
    "an impossible puzzle",
    "an inexplicable riddle",
    "remains unanswered",
    "a mystery that persists",
)


_SENTENCES = re.compile(r"([.?!]+[\s\n]+)")   # each sentence, then its end


class VoiceProsody:
    """Pre-processes narration text into prosody-directed speech strings
    for Azure, ElevenLabs, and edge-tts synthesis engines."""

    @classmethod
    def apply_prosody_azure(cls, text: str) -> str:
        """Injects SSML micro-pauses (<break time="..."/>) and subtle rate slows
        for Azure Speech."""
        out = text

        # 1. Micro-pause before astonishing empirical measurements
        # "measuring only 70 nanometers" -> "measuring only <break time=\"200ms\"/> 70 nanometers"
        def _measure_sub(match: re.Match) -> str:
            start = match.start()
            prefix = out[max(0, start - 35):start]
            if (re.search(r'<break\s+time=["\'][^"\']+["\']\s*/>\s*$', prefix) or prefix.rstrip().endswith("...")
                    or RANGE_START.search(prefix)):
                return match.group(0)
            val, unit = match.group(1), match.group(2)
            return f'<break time="200ms"/> {val} {unit}'

        out = MEASURE_PATTERN.sub(_measure_sub, out)

        # 2. Dramatic micro-pause before riddle sentences / questions
        # Insert a 350ms pause before a final rhetorical question or mystery statement
        sentences = sentence_ends.split(out, _SENTENCES)
        processed_sentences = []
        for i in range(0, len(sentences), 2):
            s = sentences[i]
            punct = sentences[i + 1] if i + 1 < len(sentences) else ""

            # Check if sentence is a question or mystery statement
            is_question = "?" in punct or s.strip().endswith("?")
            is_mystery = any(phrase in s.lower() for phrase in MYSTERY_PHRASES)

            if (is_question or is_mystery) and len(s.strip()) > 10:
                s_clean = s.strip()
                if not re.match(r'^<break\s+time=["\'][^"\']+["\']\s*/>', s_clean) and not s_clean.startswith("..."):
                    s = f'<break time="350ms"/> {s_clean}'

            processed_sentences.append(s + punct)

        out = "".join(processed_sentences)

        # Clean up any consecutive break tags
        out = re.sub(r'(<break time=["\']\d+ms["\']/>\s*)+', r'\1', out)
        return out.strip()

    @classmethod
    def apply_prosody_elevenlabs(cls, text: str) -> str:
        """Injects punctuation-based pacing cues (ellipses and em-dashes) for ElevenLabs and edge-tts,
        which natively read '... ' with a 300-400ms reflective breath pause without speaking XML tags."""
        out = text

        # 1. Insert cadence ellipsis before astonishing empirical measurements
        def _measure_sub(match: re.Match) -> str:
            start = match.start()
            prefix = out[max(0, start - 35):start]
            if (prefix.rstrip().endswith("...") or re.search(r'<break\s+time=["\'][^"\']+["\']\s*/>\s*$', prefix)
                    or RANGE_START.search(prefix)):
                return match.group(0)
            val, unit = match.group(1), match.group(2)
            return f"... {val} {unit}"

        out = MEASURE_PATTERN.sub(_measure_sub, out)

        # 2. Dramatic cadence before rhetorical questions / mystery statements
        sentences = sentence_ends.split(out, _SENTENCES)
        processed_sentences = []
        for i in range(0, len(sentences), 2):
            s = sentences[i]
            punct = sentences[i + 1] if i + 1 < len(sentences) else ""

            is_question = "?" in punct or s.strip().endswith("?")
            is_mystery = any(phrase in s.lower() for phrase in MYSTERY_PHRASES)

            if (is_question or is_mystery) and len(s.strip()) > 10:
                # Prepend ellipsis pause if not already present
                s_clean = s.strip()
                if not s_clean.startswith("...") and not re.match(r'^<break\s+time=["\'][^"\']+["\']\s*/>', s_clean):
                    s = f"... {s_clean}"

            processed_sentences.append(s + punct)

        out = "".join(processed_sentences)

        # Clean up multiple consecutive ellipses
        out = re.sub(r'(\.\.\.\s*)+', '... ', out)
        return out.strip()

    @classmethod
    def prepare_speech_text(cls, text: str, provider: str = "azure") -> str:
        """Tailors narration text for the designated TTS engine."""
        prov = (provider or "azure").lower().strip()
        if "elevenlabs" in prov or "edge" in prov:
            return cls.apply_prosody_elevenlabs(text)
        elif "azure" in prov:
            return cls.apply_prosody_azure(text)
        return text
