"""Source-backed scale references shared by rendering and factual review."""
import hashlib
import json
import math
import re
from functools import lru_cache

from .config import DATA_DIR

REFERENCE_FILE = DATA_DIR / "reference_facts.json"


def references():
    return json.loads(REFERENCE_FILE.read_text(encoding="utf-8"))["references"]


# Every reference file a release has shipped, kept whole as <its LF sha256>.json (a copy of the file, LF or CRLF as
# the host's checkout writes it). A fact review records the reference file it was checked against (fact_evidence:
# reference_sha256, the file's bytes as checked out, so CRLF on production). Hazard decision 2026-12-21, narrowed by
# the rc87 review (R1): a run checked against an earlier release's file stays current when a release changes the file
# only while the reference row its fact selected under that file is, fact for fact, the row today's file selects
# (released_row, same_reference); a row corrected, removed or replaced holds the run. Add the file here whenever it
# changes (tests/test_rc87_comparators.py fails until the current file is kept).
HISTORY_DIR = DATA_DIR / "reference_history"
# The fields a reference row states as fact or source (what the checkers and the drawing read); its cut-out ("photo")
# is how it is drawn, not what it states.
FACT_FIELDS = ("id", "label", "feet", "context", "statement", "quote", "source_url")


@lru_cache(maxsize=1)
def _released_files():
    """{sha256 of a shipped file as LF or as CRLF: its references} for every file kept in HISTORY_DIR."""
    out = {}
    for path in sorted(HISTORY_DIR.glob("*.json")) if HISTORY_DIR.is_dir() else []:
        lf = path.read_bytes().replace(b"\r\n", b"\n")
        rows = json.loads(lf.decode("utf-8"))["references"]
        for content in (lf, lf.replace(b"\n", b"\r\n")):
            out[hashlib.sha256(content).hexdigest()] = rows
    return out


def released_references(digest):
    """The references of the shipped reference file whose sha256 (LF or CRLF) is `digest`, or None."""
    return _released_files().get(str(digest or ""))


def same_reference(old, new):
    """Whether two reference rows state the same thing (FACT_FIELDS); None and None are the same."""
    if old is None or new is None:
        return old is None and new is None
    return all(old.get(k) == new.get(k) for k in FACT_FIELDS)


# r4 fixes C: the scale fact's references a run's video check found misread or mislabelled (their ids), never drawn
# again for that run (graphic_repair.exclude_misread_landmarks); every reader of the fact's reference sees the same
EXCLUDED = "excluded_references"
PERSON = "R_US_HEIGHT"
# The person is drawn only up to this many times smaller than the subject, in its own band and as the stand-in where
# no landmark fits (selected_reference); smaller, it does not read as a person on a phone. Lander D2 (r4 fixes C,
# 2026-12-19), measured on the 9:16 render at a 390 pt phone width: the figure stands 150 px (54 pt) at 3x, 112 px
# (41 pt) at 4x, 90 px (32 pt) at 5x and 43 px (16 pt) at 10.4x (the Colossi); a blind read called it a person "at a
# glance" at 4x and "barely" at 5x. The floor is 110 px on the 1080 x 1920 frame (40 pt), so 4x.
PERSON_FALLBACK_MAX_RATIO = 4
# A photo landmark is drawn only up to this many times smaller than the subject (rc87 review R5): its likeness was
# measured on blind reads of the renders (two fresh readers, unlabelled crops) at 90-92 at 196-322 px and at 85 for
# the 209 px 16:9 crop (900 ft, 2.95x, where the pyramid was excluded), against 97-99 from 496 px up. At 2x the
# Statue of Liberty stands about 290 px on 9:16 and 310 px on 16:9 (the drawn height is the plot's height over the
# ratio): past it the next landmark that fits is drawn, or none. The drawn landmarks (the pyramid) and the person keep
# their own rules.
PHOTO_MAX_RATIO = 2
# References kept with their data (and cut-out, and rights record) but never selected. A landmark is active only after
# it passes the likeness gate: a blind viewer names it from unlabelled renders, confidently, at every drawn size.
# r4 fixes C, lander D1 (2026-12-19): the Mount Rushmore head's drawing failed it (the video check read it as a moai on
# run_singing_colossi_of_memnon_1797694835). rc85 comparators (2026-12-20) made it an NPS photo cut-out of Washington's
# head; rc87 (the independent review's blind read, 2026-12-21): named, but at 40-58 % confidence at every size (the
# traced polygon's cut edges, a flat bottom through the collar; a single head loses what makes the carving nameable)
# against 93-96 % for the Statue of Liberty, so it stays out until a cut-out passes.
INACTIVE: frozenset = frozenset({"R_RUSHMORE_HEAD"})

# r4 fixes C, lander ruling on review G5 (2026-12-19): the likeness question asks whether a drawing reads as what is
# drawn, never as words no drawing can show (a nationality, "Great"); the person is never asked (D2 gates it by its
# measured size). A reference without an entry is asked by its label, its bracketed note dropped.
LIKENESS = {"R_LIBERTY": "the Statue of Liberty", "R_PYRAMID": "a pyramid",
            "R_RUSHMORE_HEAD": "George Washington's carved head on Mount Rushmore"}


def likeness_name(ref):
    """What the drawing of `ref` must read as for a viewer, or "" for the person (never asked)."""
    if ref["id"] == PERSON:
        return ""
    return LIKENESS.get(ref["id"]) or re.sub(r"\s*\([^)]*\)", "", str(ref.get("label") or "")).strip()


def excluded(scale_fact):
    """The reference ids the scale fact excludes (EXCLUDED), as a set."""
    return {str(x) for x in ((scale_fact or {}).get(EXCLUDED) or []) if x}


def selected_reference(scale_fact, rows=None):
    """The reference `scale_fact` is drawn against, from today's file or from `rows` (a shipped file's references)."""
    if not scale_fact:
        return None
    feet = scale_fact["value"] * (3.28084 if scale_fact["unit"] == "m" else 1)
    if feet <= 0:
        return None
    # Within 1/3x-3x of the subject, a landmark at least the subject's size first (the subject is measured up against
    # it: a 107 ft temple against the 305 ft Statue of Liberty), the closest by ratio of those; else the closest by
    # ratio. The person only where it reads (PERSON_FALLBACK_MAX_RATIO), and, where no landmark fits, as the stand-in
    # within that ratio; else nothing (the scale graphic is declined). Inactive and excluded references never.
    gone = excluded(scale_fact) | INACTIVE
    pool = [r for r in (references() if rows is None else rows) if r["id"] not in gone]

    def reads(r):
        if r.get("photo") and feet / r["feet"] > PHOTO_MAX_RATIO:
            return False
        return r["id"] != PERSON or feet / r["feet"] <= PERSON_FALLBACK_MAX_RATIO
    inside = [r for r in pool if 1 / 3 <= feet / r["feet"] <= 3 and reads(r)]
    if not inside:
        person = next((r for r in pool if r["id"] == PERSON), None)
        if person and 1 <= feet / person["feet"] <= PERSON_FALLBACK_MAX_RATIO:
            return person
        return None
    taller = [r for r in inside if r["feet"] >= feet]
    return min(taller or inside, key=lambda r: abs(math.log(feet / r["feet"])))


def measurement_text(feet):
    """A size in feet as drawn with its metres: "280 FT (85 M)"; under 20 ft, feet and inches ("5 FT 9 IN (1.75 M)").
    The metres are figures.converted_number's (SYS-R8-1): the fewest decimals within the drawn-figure gate's
    CONVERT_TOL of the feet ("15 FT (4.6 M)"; whole metres drew "5 M", 9 % over)."""
    from .figures import converted_number
    metres = converted_number(feet, "FT", "M")
    if feet >= 20:
        return f"{feet:,.0f} FT ({metres} M)"
    whole, inches = int(feet), round((feet % 1) * 12)
    if inches == 12:                 # review 2 (N6): 11.5 in and over round up into the next foot, never "12 IN"
        whole, inches = whole + 1, 0
    return f"{whole} FT {inches} IN ({metres} M)"


def with_reference_evidence(sheet, payload):
    ref = selected_reference(payload.get("scale_fact"))
    if not ref:
        return sheet
    fact = {"id": ref["id"], "statement": ref["statement"], "disputed": False, "hedge": "",
            "evidence": [{"url": ref["source_url"], "tier": 1, "quote": ref["quote"]}]}
    return {**sheet, "facts": [f for f in sheet["facts"] if f["id"] != fact["id"]] + [fact]}


_HEDGED_BEFORE = re.compile(r"(approximately|about|around|roughly|nearly)\W+(?:\w+\W+){0,3}$", re.IGNORECASE)


def stated_figures(ref, unit):
    """The figures the reference's own statement states in `unit` ("M" or "FT"), each (value, text, hedged) at its
    stated precision: "146.5 metres" -> (146.5, "146.5 M", False); "approximately 481 feet" -> (481.0, "481 FT", True);
    "5 feet 9 inches" -> (5.75, "5 FT 9 IN", ...). A figure is hedged when a hedge word stands just before it (review 2,
    N1: a landmark is drawn as a signed figure, at its signed precision)."""
    text = str((ref or {}).get("statement") or "")
    out = []
    if unit == "M":
        pat = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(?:metres|meters|metre|meter|m)\b", re.IGNORECASE)
        for m in pat.finditer(text):
            num = m.group(1).replace(",", "")
            out.append((float(num), f"{m.group(1)} M", bool(_HEDGED_BEFORE.search(text[:m.start()]))))
        return out
    pat = re.compile(r"(\d[\d,]*)\s*(?:feet|foot|ft)\b(?:\s*(\d+)\s*(?:inches|inch|in)\b)?", re.IGNORECASE)
    for m in pat.finditer(text):
        ft = float(m.group(1).replace(",", ""))
        if m.group(2):
            out.append((ft + int(m.group(2)) / 12, f"{m.group(1)} FT {m.group(2)} IN",
                        bool(_HEDGED_BEFORE.search(text[:m.start()]))))
        else:
            out.append((ft, f"{m.group(1)} FT", bool(_HEDGED_BEFORE.search(text[:m.start()]))))
    return out


def reference_is_rounded(ref):
    """Whether the reference file calls its figure rounded or approximate (its context or its statement): a gap or a
    ratio derived from it is then never exact (review 2, N4)."""
    words = (str((ref or {}).get("context") or "") + " " + str((ref or {}).get("statement") or "")).lower()
    return any(w in words for w in ("rounded", "approximately", "about ", "around "))


def reference_by_label(label):
    """The reference row whose label is `label`, or None."""
    return next((r for r in references() if r["label"] == label), None)


def reference_note(label, max_words=4):
    """A short note on what a landmark's figure measures, from its sourced context (round 4, 2026-11-02): the
    context's first clause in capitals ("Ground to torch tip, including ..." -> "GROUND TO TORCH TIP"), so the
    305 FT is not read as the 151 ft statue alone; "" when there is no context or its first clause is longer than
    `max_words` (a note is never cut mid-clause). Only the reference file's own words."""
    import re
    ref = reference_by_label(label)
    context = str((ref or {}).get("context") or "").strip()
    clause = re.split(r"[,;]|\.(?:\s|$)", context, maxsplit=1)[0].strip()
    if not 2 <= len(clause.split()) <= max_words:   # one word is a cut abbreviation ("U.S."), not a clause
        return ""
    return clause.upper()
