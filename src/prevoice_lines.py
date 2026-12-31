"""
src/prevoice_lines.py
=====================
Each narration sentence against the photos the video can show, before the paid voice (audit 2026-10-28).

Production's Roman concrete x3 (2026-10-26) narrated "modern concrete / infrastructure" when no licensed photo
showed it; the voice was already recorded, so the line could only be flagged after the render. Here one light,
text-only call reads the verified sentences beside the descriptions of the video's approved photos (their archive
captions and the photo review's reasons, from the topic's credits.json) and says for each sentence: "shown" (a
photo shows what it names), "abstract" (an idea, number or question our graphics or any topic photo carry) or
"unshown" (it names something to see that no photo shows). The caller sends the unshown sentences back to the
writer once, through the same revision path as any fact-check rewrite. Nothing here decides alone: no verdict
(the check is off, or the model could not run) means the script goes on as verified.

Per-line visual plan (2026-11-02, src/picture_coverage.py): each sentence also gets its planned visual class,
"named_subject" (it needs a real photo of that very thing), "kind_of_thing" (a photo of the same kind and period is
honest) or "abstract" (a number, time, comparison or question: a graphic or any topic photo). Only an unshown
named-subject line goes back to the writer (needs_rewrite): a kind-of-thing line is left to the render's fallback
cascade. It goes back once (decommission 2026-12-08: a second round never ran in a recorded run); nothing blocks alone
when the check cannot run.
"""

import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel

from . import commons, config, sentence_ends
from .checkpoints import fingerprint
from .llm import task as llm_task
from .reconstruction import ReconstructionAssessment, prompt_fields

log = logging.getLogger(__name__)

VERSION = 6            # specific subjects and events inside questions, dates and comparisons
# Older records are reusable only where the stricter visual requirement cannot affect them (needs_new_plan).
RECONSTRUCTION_ONLY_VERSIONS = (4, 5)
# The structured fields of a reconstruction answer (QF-60b); a record whose reconstruction verdict lacks them (a
# VERSION 4 record, or one of VERSION 5 written before the fields were asked for) is asked again for them alone.
RECONSTRUCTION_FIELDS = ("reconstruction", "reconstruction_kind", "reconstruction_cause",
                         "reconstruction_subject_words", "reconstruction_reason")
STAGE = "picture_lines"
RECORD_FILE = "picture_lines.json"
NOTE_LABEL = "🖼 Lines no photo shows"
POOL_MAX = 24          # image_review.MAX_PHOTOS: the pool a video can draw on
PHOTOS_LEAD = "The photos: "           # in the writer's brief, before the photos' descriptions (revision_note)


class LineVerdict(ReconstructionAssessment):
    index: int                                        # 1-based, as numbered in the request
    kind: Literal["shown", "abstract", "generable", "unshown"]
    photo: Optional[int] = None                       # the photo that shows it, for "shown"
    modality: Optional[Literal["historical_scene", "technical_schematic", "modern_scientific"]] = None
    # The planned visual class (src/picture_coverage.VISUAL_CLASSES); None when the answer leaves it out.
    visual: Literal["named_subject", "kind_of_thing", "abstract"] | None = None
    reason: str = ""                                  # one short sentence


class LineReport(BaseModel):
    lines: List[LineVerdict]


SYSTEM = """You check the narration of a short, fact-checked history documentary against the licensed photos its video can show, before the narration is recorded. You get the numbered sentences and a description of every photo. For each sentence answer:
- "shown": it names something that can be seen (a place, building, object, material, person, event or process) and one of the photos shows that very thing; give the photo's number.
- "abstract": there is no particular thing to see, only an idea, feeling, duration or conclusion. A question, number, comparison or date that names a visible object, event or feature is never abstract. A general picture of the topic cannot show a specific action.
- "generable": it names an unphotographed historical scene (a 70 BC shipwreck, ancient tomb sealing), artisan craft/metallurgy (Roman furnace melting, casting), or microscopic/forensic science (embedded nanoparticles, chemical bonds, modern laboratory replication). Give modality ("historical_scene", "technical_schematic", or "modern_scientific"). Our Era Illustration and Schematic Engine will illustrate it.
- "unshown": it names something that can be seen, no photo shows it, and it should NOT be illustrated: an irrelevant or out-of-context modern object or setting (modern highway/bridges when the video is about an ancient temple).
Also give each sentence its planned visual, "visual":
- "named_subject": it names one particular thing to see, including a person, action, discovery, document or feature on an object. A picture of the site or another object alone cannot show it.
- "kind_of_thing": it names a kind of thing to see (Roman harbour piers, lime lumps, a drill core, oil lamps) rather than one particular example; a real photo of the same kind and period is honest.
- "abstract": use only if the sentence names nothing visible. If a photo is shown, it must show the actual thing named, even in a question or comparison. Similar objects and people of another era do not qualify.
Judge from the descriptions only. A photo of the documentary's subject does not show a different thing the sentence names. reason: one short sentence.
Also emit reconstruction (boolean), reconstruction_kind, reconstruction_cause, reconstruction_subject_words and
reconstruction_reason for every sentence. Default reconstruction=false, reconstruction_kind=null,
reconstruction_cause=null, reconstruction_subject_words="" and reconstruction_reason="". True is restricted to an
explicit depiction of:
- original_appearance: the subject's lost original appearance, which differs from what survives today;
- unphotographed_interior: an interior for which no photograph exists, not merely an interior absent from this pool;
- mechanism_in_use: the historical mechanism operating, in a state that can no longer be seen;
- construction: the historical process of building the subject, not merely its construction date.
""" + prompt_fields() + """
reconstruction_reason: one short sentence for the human reviewer.
A missing pool photo alone is not evidence that no photograph exists. If uncertain, false. Words such as worked,
inside, turned or originally alone grant no exception: 'Miners worked the salt by hand', 'Inside the museum stands a
statue', and 'The road turns east' are ordinary photographic subjects. A shown or abstract sentence is never a
reconstruction. This assessment does not override fact checks, subject restrictions, reference checks or the
obligation to show an available exact photo."""


def sentences(narration: str) -> List[str]:
    """The narration's sentences, split as the blocked-sentence trim splits them (src/script_engine.py)."""
    return [x for x in sentence_ends.split((narration or "").strip()) if x.strip()]


def pool_descriptions(topic_dir: Path, media: List[Path]) -> List[Dict[str, str]]:
    """[{"file", "text", "caption", "reason"}] for each photo the video can use that has a record in the topic's
    credits.json: its archive caption and the photo review's reason, as one text for the line check and each on its
    own for the writer's picture list. Photos without a record (the shared suite, a clip) have
    nothing to say and are left out; a prepared copy is resolved through checked source lineage."""
    from .credits import load_credits
    from .llm import verdict_reason
    try:
        records = {r.get("file"): r for r in load_credits(Path(topic_dir)).get("images", []) if isinstance(r, dict)}
    except (OSError, ValueError):
        return []
    out, seen = [], set()
    for p in media:
        rec = records.get(Path(str(p)).name)
        if rec is None:
            from .lineage import source_chain
            try:
                originals = {Path(row["path"]).resolve() for row in source_chain(p)
                             if row.get("kind") != "lineage"}
                matches = [row for name, row in records.items()
                           if name and (Path(topic_dir) / name).resolve() in originals]
                rec = matches[0] if len(matches) == 1 else None
            except (OSError, ValueError, KeyError):
                rec = None
        if not rec or rec["file"] in seen:
            continue
        seen.add(rec["file"])
        reason = verdict_reason((rec.get("vision_review") or {}).get("reason"))  # a stored stray note too
        caption = _archive_words(rec)
        text = caption + (f" (the photo review: {reason})" if reason else "")
        out.append({"file": rec["file"], "text": text, "caption": caption, "reason": reason or ""})
    return out[:POOL_MAX]


def keys(narration: str, photos: List[Dict[str, str]]) -> Dict[str, Any]:
    """The cache key: the sentences' words and the photos' descriptions, so a resume, a re-render or a regeneration
    that keeps both pays nothing, and a new photo or a reworded line is asked about again."""
    return {"v": VERSION, "script": fingerprint([" ".join(s.lower().split()) for s in sentences(narration)]),
            "pool": fingerprint([[p["file"], p["text"]] for p in photos])}


def legacy_key(stamp: dict[str, Any], key: dict[str, Any], checkpoints: Any,
               for_pictures: bool = False) -> dict[str, Any] | None:
    """The key of RECONSTRUCTION_ONLY_VERSIONS that this script's stamp or the run's checkpoint was judged under,
    with the same script and photos (the same test as the current key's: a stamp that left no line unshown and is
    not a pictures regeneration, or a reusable checkpoint), else None."""
    for old in RECONSTRUCTION_ONLY_VERSIONS:
        legacy = dict(key, v=old)
        stamped = all(stamp.get(k) == v for k, v in legacy.items()) and not stamp.get("left")
        if (stamped and not for_pictures) or checkpoints.reusable(STAGE, legacy):
            return legacy
    return None


def record_verdicts(run_dir: Path, key: dict[str, Any] | None = None) -> list[dict[str, Any]] | None:
    """The verdicts of the run's record (RECORD_FILE), or None when there is no readable record or, with `key`, the
    record was not judged for that key's script and photos."""
    try:
        record = json.loads((Path(run_dir) / RECORD_FILE).read_text(encoding="utf-8"))
        verdicts = record.get("verdicts")
    except (OSError, ValueError, AttributeError):
        return None
    if key is not None and any(record.get(k) != key.get(k) for k in ("script", "pool")):
        return None
    return [v for v in verdicts if isinstance(v, dict)] if isinstance(verdicts, list) else None


def current_without_reconstruction(verdicts: list[dict[str, Any]] | None) -> bool:
    """Whether a record judged without the structured reconstruction fields stays current: it holds no
    reconstruction verdict (reconstruction true) lacking them (a "reconstruction_cause" key, which every answer of
    this version writes, None included), the only answer the new fields can change. A record of
    RECONSTRUCTION_ONLY_VERSIONS, or of VERSION written before the fields were asked for, with such a verdict is asked
    again once; a record with no reconstruction verdict is never asked again. No record in this run (a stamped
    library script) is current too: as before the version change, the check is not asked again and nothing in
    this run can grant a reconstruction."""
    return not any(v.get("reconstruction") is True and "reconstruction_cause" not in v for v in verdicts or [])


def refresh_reconstruction(old: list[dict[str, Any]], new: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The old record's verdicts with only their reconstruction fields (RECONSTRUCTION_FIELDS) taken from the new
    answer (the same sentences: the key holds the same script), so a version change re-asks the reconstruction and
    changes nothing else: no kind, photo or visual class, hence no rewording, no picture search and no other line.
    A sentence the new answer leaves out, or answers with no reconstruction, loses its reconstruction (fail
    closed)."""
    by = {" ".join(str(v.get("sentence") or "").split()): v for v in new or []}
    out = []
    for v in old:
        n = by.get(" ".join(str(v.get("sentence") or "").split())) or {}
        yes = n.get("reconstruction") is True
        out.append({**v, "reconstruction": yes,
                    "reconstruction_kind": n.get("reconstruction_kind") if yes else None,
                    "reconstruction_cause": n.get("reconstruction_cause") if yes else None,
                    "reconstruction_subject_words": str(n.get("reconstruction_subject_words") or "") if yes else "",
                    "reconstruction_reason": str(n.get("reconstruction_reason") or "") if yes else ""})
    return out


@llm_task("prevoice_lines")
def judge(narration: str, photos: List[Dict[str, str]], subject: str) -> Optional[List[Dict[str, Any]]]:
    """[{"sentence", "kind", "photo", "reason"}] per sentence (one light, text-only call), or None when the model
    could not run. An incomplete report cannot make a sentence abstract or stamp the script as checked."""
    from . import free_llm
    from .llm import LLMError, verdict_reason
    lines = sentences(narration)
    if not lines or not photos:
        return None
    prompt = (f"Documentary: {subject or 'history'}\n\nPhotos the video can show:\n"
              + "\n".join(f"Photo {i}: {p['text']}" for i, p in enumerate(photos, 1))
              + "\n\nNarration sentences:\n" + "\n".join(f"{i}. {s}" for i, s in enumerate(lines, 1))
              + f"\n\nReturn one verdict for each of the {len(lines)} sentences.")
    try:
        # One call on the pipeline's own thread, before any parallel stage starts: the free tier stays serial.
        report = free_llm.call(SYSTEM, prompt, LineReport, role="checker", task_class="light",
                               effort="low", max_tokens=3000)
    except (LLMError, OSError, ValueError) as e:
        log.warning("Line-picture check before the voice could not run (%s); the script goes on as verified.", e)
        return None
    by = {v.index: v for v in report.lines}
    if len(report.lines) != len(lines) or set(by) != set(range(1, len(lines) + 1)):
        return None
    out = []
    for i, s in enumerate(lines, 1):
        v = by[i]
        if v.kind == "shown" and (type(v.photo) is not int or not 1 <= v.photo <= len(photos)):
            return None
        kind = "unshown" if v.kind == "abstract" and _concrete(s) else v.kind
        visual = plan_visual(kind, v.visual)
        if visual == "abstract" and (kind != "abstract" or _concrete(s)):
            visual = plan_visual(kind, None)
        out.append({"sentence": s, "kind": kind, "reason": verdict_reason(v.reason),
                    "photo": v.photo if kind == "shown" else None, "modality": v.modality,
                    "visual": visual,
                    "reconstruction": v.reconstruction if v else False,
                    "reconstruction_kind": v.reconstruction_kind if v else None,
                    "reconstruction_cause": v.reconstruction_cause if v else None,
                    "reconstruction_subject_words": v.reconstruction_subject_words if v else "",
                    "reconstruction_reason": verdict_reason(v.reconstruction_reason) if v else ""})
    return out


def plan_visual(kind: str, visual: str | None) -> str:
    """The sentence's planned visual class: the model's when it gave one, else from its kind (an abstract sentence
    is abstract, a generable one a kind of thing, a shown or unshown one a named subject, as before the plan)."""
    from .picture_coverage import ABSTRACT, KIND_OF_THING, NAMED_SUBJECT, VISUAL_CLASSES
    if visual in VISUAL_CLASSES:
        return str(visual)
    return {"abstract": ABSTRACT, "generable": KIND_OF_THING}.get(kind, NAMED_SUBJECT)


# A made mark on a part of the topic (rc92, Colossi of Memnon 2026-12-25: "verses carved onto the statue recorded
# multiple visits" was answered "abstract", so its beat took a crop chosen by detail alone, three rounds running). The
# model's class stands unless the sentence says that something was carved, inscribed, painted, cut ... on or into a
# thing the topic's own photo descriptions name; a question or a likeness ("looks like a target painted on") never.
# never "written", "cut" or "stamped": treaties, roads and rivers (rc92 review 8)
_MARK_VERBS = ("carved|inscribed|engraved|etched|painted|chiselled|chiseled|incised|scratched|sculpted|sculptured|"
               "hewn|moulded|molded")
_MARK_NOUNS = "inscriptions?|carvings?|engravings?|reliefs?|graffiti|hieroglyphs?|glyphs?|etchings?"
_ON = r"(?:on|onto|into|upon|in|across|along|around|over|inside)"
_DET = r"(?:the|its|their|this|that|these|those|each|every|a|an|one|his|her)"
_MARK = re.compile(rf"\b(?:([a-z][a-z'-]+)\s+)?(?:(?:was|were|is|are|been)\s+)?"
                   rf"(?:(?:{_MARK_VERBS})\s+(?:deep\s+|[a-z]+ly\s+)?|(?:{_MARK_NOUNS})\s+(?:[a-z]+ly\s+)?)"
                   rf"{_ON}\s+{_DET}\s+([a-z][a-z'-]+)(?:\s+([a-z][a-z'-]+))?", re.IGNORECASE)
_COPULA = re.compile(r"\b(?:was|were|is|are|been)\s+", re.IGNORECASE)
_LIKENESS = re.compile(r"\b(like|as if|as though|resembl\w*)\b", re.IGNORECASE)
_NOT_A_PART = {"century", "centuries", "year", "years", "era", "period", "age", "decade", "decades", "reign", "time",
               "times", "dynasty", "millennium", "morning", "night", "day", "days", "dawn", "past", "future", "modern",
               "same", "first", "second", "third", "last", "early", "late", "way", "order", "hope", "name", "honour",
               "honor", "memory"}


def _stem(word: str) -> str:
    w = re.sub(r"['’]s$", "", word.lower()).strip("'")
    return w[:-1] if len(w) > 4 and w.endswith("s") and not w.endswith("ss") else w


def made_mark(sentence: str, photos: list[dict[str, str]] | list[str], subject: str = "") -> str:
    """The words of `sentence` that name a made mark on a part of the topic its photos could show ("verses carved
    onto the statue"), or "" when it names none: a carving, inscription, painting or cut (the participle) on or into
    a thing (a word of four letters or more, not a time) that the topic's photo descriptions (pool_descriptions'
    texts) or its subject name. A question or a likeness is never one."""
    s = " ".join(str(sentence or "").split())
    if not s or s.endswith("?") or _LIKENESS.search(s):
        return ""
    texts = [p.get("text", "") if isinstance(p, dict) else str(p) for p in photos or []] + [subject or ""]
    named = {_stem(w) for t in texts for w in re.findall(r"[A-Za-z][A-Za-z'-]{3,}", t or "")}
    for m in _MARK.finditer(s):
        words = [w for w in (m.group(2), m.group(3)) if w]
        if any(w.lower() in _NOT_A_PART for w in words):   # "carved in the eighth century": a time, not a part
            continue
        if any(len(w) >= 4 and _stem(w) in named for w in words):
            return _COPULA.sub("", m.group(0))   # "verses were carved on the statue": the verses, located
    return ""


# An event or a visible detail stays concrete in a dated line, comparison or question. This also protects
# older plans whose abstract verdict never selected a particular picture.
_VISIBLE = re.compile(
    r"\b(?:uncover(?:ed|ing)|discover(?:ed|ing)|excavat(?:ed|ing)|unearthed|photographed|"
    r"carved|inscribed|etched|engraved|drew|painted|sketched|constructed|demolished|"
    r"dug|trenches?|cutting|buried|broken|burned|burnt|smashed|shattered|abandoned|"
    r"fissures?|cracks?|fragments?|scars?|pupils?|eyes?|beards?|noses?|tools?|"
    r"aircraft|planes?|astronauts?|flights?|crews?|workers?|soldiers?|troops?|"
    r"bronzes?|artifacts?|artefacts?|masks?|obelisks?|statues?|sculptures?|cemeter(?:y|ies)|"
    r"charts?|maps?|decrees?|photographs?|cartoons?|portraits?|inscriptions?|mountains?|"
    r"stones?|blocks?|gears?|ships?|columns?|walls?|towers?|buildings?|"
    r"temples?|tombs?|monuments?|documents?|paintings?)\b",
    re.IGNORECASE)


def _concrete(line: str) -> bool:
    return bool(_VISIBLE.search(line))


def needs_new_plan(key: dict[str, Any], rows: list[dict[str, Any]] | None) -> bool:
    """Revisit an older abstract decision that could mask a visible event. Unchanged scripts can resume."""
    if key.get("v") == VERSION or not rows:
        return False
    # Old sentence boundaries may split an era from its date or split a date range.
    lines = [str(v.get("sentence") or "") for v in rows]
    if any(re.search(r"\b(?:[A-Za-z]\.){2,}", line) for line in lines) and sentences(" ".join(lines)) != lines:
        return True
    return any((v.get("kind") == "abstract" or v.get("visual") == "abstract")
               and _concrete(str(v.get("sentence") or "")) for v in rows)


def planned_visual(verdict: dict[str, Any], photos: list[dict[str, str]] | list[str],
                   subject: str = "") -> dict[str, Any]:
    """Keep the original decision for the writer. Ask for a named picture when an abstract label hides a
    visible event or a line the checker marked shown or unshown. Record the words to locate for a made mark."""
    from .picture_coverage import ABSTRACT, NAMED_SUBJECT
    if (verdict.get("visual") or plan_visual(str(verdict.get("kind") or ""), None)) != ABSTRACT:
        return verdict
    line = str(verdict.get("sentence") or "")
    mark = made_mark(line, photos, subject)
    if mark:
        return {**verdict, "visual": NAMED_SUBJECT, "visual_was": ABSTRACT, "visual_subject": mark}
    if _concrete(line) or verdict.get("kind") in ("shown", "unshown"):
        return {**verdict, "visual": NAMED_SUBJECT}
    return verdict


def needs_rewrite(verdicts: list[dict[str, Any]], payload: dict[str, Any] | None = None,
                  fact_sheet: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """The sentences that go back to the writer: the unshown ones naming a particular thing (named_subject, or no
    class recorded); an unshown kind-of-thing line is left to the render's cascade (a same-kind photo, a detail,
    film, a map, a graphic, an illustration), and an abstract one is never unshown.

    With the script's payload (2026-11-02, illustration panel), also a "generable" named-subject line the fact
    sheet gives no physical descriptor for (no honest illustration can be drawn of it); and protected "marvel"
    lines (protect) are kept from the writer when the fact check supports them with a source: they are routed to
    the render's cascade, marked "route": "cascade", and get the illustration slots first. A protected line with
    no sourced support still goes to the writer, as before. Without a payload, a verdict protect() already marked
    protected and sourced is likewise kept from the writer."""
    from .picture_coverage import ABSTRACT, KIND_OF_THING, NAMED_SUBJECT
    if payload is not None:
        protect(verdicts, payload, fact_sheet)
    out = []
    for v in verdicts or []:
        named_unshown = v.get("kind") == "unshown" and v.get("visual") not in (KIND_OF_THING, ABSTRACT)
        undrawable = (payload is not None and v.get("kind") == "generable" and v.get("visual") == NAMED_SUBJECT
                      and not has_descriptors(v.get("sentence", ""), payload, fact_sheet))
        if not (named_unshown or undrawable):
            continue
        if v.get("protected") and v.get("sourced"):
            v["route"] = "cascade"
            continue
        out.append(v)
    return out


# ------------------------------------------------------------------ protected "marvel" lines (2026-11-02)
# The operator's intent: a striking fact is not rewritten away for lack of a photo. Protected: the hook and the closing
# sentence, and any sentence carrying a figure the packaging shows (a stat card, the title, the thumbnail's two lines).
_ENTITY_STOP = {"The", "A", "An", "This", "That", "These", "Those", "It", "Its", "In", "On", "At", "By", "For", "And",
                "But", "Or", "Yet", "So", "When", "Where", "What", "Why", "How", "Who", "Today", "Then", "There", "Here",
                "One", "Some", "Many", "Most", "Each", "Every", "No", "Not", "As", "If", "Of", "To", "From", "With"}
_NUMBER_WORDS = re.compile(r"\b(hundreds?|thousands?|millions?|billions?|dozens?|half|twice|thrice|one|two|three|four|"
                           r"five|six|seven|eight|nine|ten|eleven|twelve|twenty|thirty|forty|fifty|sixty|seventy|eighty|"
                           r"ninety)\b", re.IGNORECASE)


def _norm_sentence(x: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", str(x or "").lower()).split())


def _figures(text: str) -> set:
    from .fact_sheet import numbers_in
    return {round(n, 3) for n in numbers_in(text or "")}


def packaging_figures(payload: dict[str, Any]) -> set:
    """The figures the packaging shows: stat cards, the title and the thumbnail's two lines."""
    parts = [str(payload.get("title") or "")]
    for card in payload.get("stat_cards") or []:
        if isinstance(card, dict):
            parts += [str(card.get("value") or ""), str(card.get("label") or "")]
    thumb = payload.get("thumbnail") or {}
    if isinstance(thumb, dict):
        parts += [str(thumb.get("line1") or ""), str(thumb.get("line2") or "")]
    return set().union(*(_figures(x) for x in parts)) if parts else set()


def protected_sentences(payload: dict[str, Any]) -> list[str]:
    """The narration's protected sentences: the hook, the payoff (QF-15: reworded, it could lose the noun it shares
    with the hook), the closing sentence, and any sentence carrying a figure the packaging shows
    (packaging_figures)."""
    lines = sentences(payload.get("narration_script") or "")
    ends = [_norm_sentence(payload.get(k)) for k in ("hook_sentence", "payoff_sentence", "closing_sentence")
            if payload.get(k)]
    figures = packaging_figures(payload)
    out = []
    for s in lines:
        n = _norm_sentence(s)
        if (n and any(e and (e in n or n in e) for e in ends)) or (figures and _figures(s) & figures):
            out.append(s)
    return out


def _sheet_for(payload: dict[str, Any], fact_sheet: dict[str, Any] | None) -> dict[str, Any] | None:
    if fact_sheet is not None:
        return fact_sheet
    import json
    path = ((payload.get("fact_review") or {}).get("sheet_path")) or ""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8")) if path else None
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def sourced(sentence: str, payload: dict[str, Any], fact_sheet: dict[str, Any] | None = None) -> bool:
    """Whether the fact check supports this sentence with a source: the payload's fact review is current
    (fact_evidence.current_fact_review) and the sentence's trace names facts of the sheet that carry evidence with
    a source address."""
    try:
        from .fact_evidence import current_fact_review
        if not current_fact_review(payload):
            return False
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False
    sheet = _sheet_for(payload, fact_sheet) or {}
    facts = {str(f.get("id")): f for f in sheet.get("facts") or [] if isinstance(f, dict)}
    target = _norm_sentence(sentence)
    for row in payload.get("sentence_trace") or []:
        if not isinstance(row, dict) or not target or _norm_sentence(row.get("sentence")) != target:
            continue
        for fid in row.get("fact_ids") or []:
            f = facts.get(str(fid))
            if f and any(isinstance(e, dict) and str(e.get("url") or "").startswith("http") for e in f.get("evidence") or []):
                return True
    return False


def protect(verdicts: list[dict[str, Any]], payload: dict[str, Any],
            fact_sheet: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Marks the verdicts of protected sentences "protected": True (and "sourced" when the fact check supports them
    with a source), in place; returns the verdicts."""
    keep = {_norm_sentence(s) for s in protected_sentences(payload or {})}
    for v in verdicts or []:
        if _norm_sentence(v.get("sentence")) in keep:
            v["protected"] = True
            v["sourced"] = sourced(v.get("sentence", ""), payload, fact_sheet)
    return verdicts


def has_descriptors(sentence: str, payload: dict[str, Any], fact_sheet: dict[str, Any] | None = None) -> bool:
    """Whether the fact sheet gives this line's subject the physical descriptors an honest illustration needs."""
    from .image_gen import spec_from_facts
    spec, _ = spec_from_facts(sentence, None, _sheet_for(payload or {}, fact_sheet), payload)
    return spec is not None


def entities(text: str) -> set:
    """Named entities, roughly: capitalized words not opening a sentence, and the stop words aside."""
    out = set()
    for s in sentences(text):
        words = re.findall(r"[A-Za-z][A-Za-z'’-]*", s)
        out |= {_bare(w) for w in words[1:] if w[0].isupper() and w not in _ENTITY_STOP and len(w) > 1}
    return out


def _bare(word: str) -> str:
    """A word without its possessive ("Antikythera's" -> "Antikythera")."""
    return re.sub(r"['’]s$", "", word)


def lost_facts(before: str, after: str) -> list[str]:
    """The numbers (figures and number words) and named entities of `before` that `after` no longer says."""
    lost = [f"{n:g}" for n in sorted(_figures(before) - _figures(after))]
    said = {w.lower() for w in _NUMBER_WORDS.findall(after or "")}
    lost += [w for w in dict.fromkeys(x.lower() for x in _NUMBER_WORDS.findall(before or "")) if w not in said]
    lost += sorted(entities(before) - {_bare(w) for w in re.findall(r"[A-Za-z][A-Za-z'’-]*", after or "")})
    return lost


def protected_rewrite_problem(before_narration: str, after_narration: str, protected: list[str]) -> str:
    """Why a rewording must be refused: it lost a number or a named entity of a protected sentence ("" if none)."""
    for s in protected or []:
        lost = lost_facts(s, after_narration)
        if lost:
            return f"the rewording lost {', '.join(lost[:4])} from the protected line “{clip(s, 60)}”"
    return ""


def unshown(verdicts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The concrete sentences no photo shows; abstract, shown and generable ones are never sent back."""
    return [v for v in verdicts or [] if v.get("kind") == "unshown"]


def generable(verdicts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The sentences approved for era-conditioned illustration or scientific schematics."""
    return [v for v in verdicts or [] if v.get("kind") == "generable"]


def revision_note(lines: List[Dict[str, Any]], photos: List[Dict[str, str]], minimal: bool = False) -> str:
    """The writer's brief: just these sentences, toward what the photos show; every other sentence word for word.
    `minimal`: a regeneration for the pictures, whose script was otherwise approved as it is: the fewest words
    changed, the same facts. A protected line (protect: the hook, the closing line, a line carrying a packaging
    figure) is never asked to move toward the photos: only to be stated as the verified facts support it, with
    every number and name kept (a rewording that loses one is refused: protected_rewrite_problem)."""
    plain = [v for v in lines if not v.get("protected")]
    kept = [v for v in lines if v.get("protected")]
    note = ""
    if plain:
        named = "; ".join(f"“{v['sentence']}”" + (f" ({v['reason']})" if v.get("reason") else "") for v in plain)
        note += ("Before the voiceover: these narration sentences name something none of the video's licensed photos "
                 f"shows, so the picture under them would show something else: {named}. Reword just these sentences "
                 "toward what the photos do show, or say them as an idea, number or question with nothing in particular "
                 "to see. ")
    if kept:
        named = "; ".join(f"“{v['sentence']}”" for v in kept)
        note += ("These protected sentences carry the story's striking facts: " + named + ". Do not reword them toward "
                 "what the photos show; a labelled illustration will carry them. Change them only as far as the verified "
                 "facts require, and keep every number and every name in them. ")
    return (note + "Keep every other sentence word for word, keep the length, and use only the verified facts. "
            + ("The reviewer sent this version back for its pictures only: change as few words as you can in these "
               "sentences, keep the same facts in them, and change nothing else at all. " if minimal else "")
            + PHOTOS_LEAD + "; ".join(f"{i}. {p['text']}" for i, p in enumerate(photos, 1)) + ".")


# A regeneration whose reason is the pictures (production Derinkuyu re-render, 2026-10-29): the script it kept word
# for word left three lines that no photo showed, and nothing could reword them. It may now reword just those lines.
PICTURES_REASON = "pictures"


def rewords_for(feedback: Dict[str, Any]) -> bool:
    """Whether a regeneration with this feedback may reword the lines no picture shows in the script it keeps: only
    one sent back for its pictures (a sound, voice or cover review keeps the words, and their voice, as before)."""
    return (feedback or {}).get("reason") == PICTURES_REASON


def other_lines_changed(before: str, after: str, allowed: List[str]) -> List[str]:
    """The sentences of `before` other than `allowed` that `after` no longer says word for word (spacing aside), in
    order: [] when the rewording changed only the allowed sentences."""
    def norm(x: str) -> str:
        return " ".join((x or "").split())
    now = {norm(x) for x in sentences(after)}
    free = {norm(x) for x in allowed}
    return [x for x in sentences(before) if norm(x) not in free and norm(x) not in now]


def note(rewritten: List[Dict[str, Any]], left: List[Dict[str, Any]], why_left: str = "",
         pictured: Optional[List[str]] = None, regeneration: str = "") -> str:
    """The review card's line ("" when every line has a picture). `pictured`: the lines a photo was found for
    before the voice (the picture side), said so the operator can look at those photos. `regeneration`: the reason
    of the regeneration that kept this script (PICTURES_REASON), said with a rewording so it is not a surprise."""
    def said(vs):
        return "; ".join(f"“{clip(v['sentence'])}”" for v in vs)
    parts = []
    if pictured:
        parts.append(f"a photo found before the voice for: {said([{'sentence': s} for s in pictured])}")
    if rewritten:
        parts.append(f"reworded before the voice{' (you sent it back for its pictures; every other line is kept word for word, and the voiceover is new)' if regeneration else ''}: "
                     f"{said(rewritten)}")
    if left:
        parts.append(f"left as written{f' ({why_left})' if why_left else ''}: {said(left)}. Reword or drop the "
                     "line(s) in a new version, or add a photo that shows it")
    return f"{NOTE_LABEL}: " + "; ".join(parts) + "." if parts else ""


def findings(rewritten: List[Dict[str, Any]], left: List[Dict[str, Any]], why_left: str = "") -> List[str]:
    """One finding text per line, for improve.note (class video.picture_relevance)."""
    return ([f"before the voice, reworded: '{clip(v['sentence'], 120)}': none of the topic's photos shows it "
             f"({clip(v.get('reason', ''), 160)})" for v in rewritten]
            + [f"before the voice, left as written{f' ({why_left})' if why_left else ''}: '{clip(v['sentence'], 120)}': "
               f"none of the topic's photos shows it ({clip(v.get('reason', ''), 160)})" for v in left])


# The picture side first (production Derinkuyu, 2026-10-29: four lines no photo showed cost a writer call, both fact
# checks, a length edit and a second fact-check round, 20 minutes, and the rewording was then refused). Before a line
# goes back to the writer, the pictures are looked for: the pool's reserve context shots (descriptions only, no call)
# and a Commons search for just those lines, bounded as the render's repair search is (GAP_LINES lines, PER_BEAT
# photos each, through the same licence, relevance, text and look screens). The lines are judged again against the
# larger pool; only what is still unshown goes to the writer. A photo that shows a line is recorded (SIDE_FILE) and
# offered to the render, where it is checked against its line again like any other.
SIDE_FILE = "picture_side.json"
GAP_LINES = 5          # beat_images.MAX_BEATS: lines a search is made for
SEARCH_SECONDS = 180   # the picture side's time budget a run (review rc72): the search stops there
GAP_PREFIX = "line"    # the found photos' names, beside the render's beat and gap photos (run_dir/beat_images)


def found_description(cred: Dict[str, Any]) -> Dict[str, str]:
    """A photo the line search found, described as pool_descriptions describes the pool's: its Commons caption and
    what the look saw."""
    from .llm import verdict_reason
    looked = verdict_reason(cred.get("looked"))
    return {"file": Path(str(cred.get("file") or "")).name,
            "text": _archive_words(cred) + (f" (the photo review: {looked})" if looked else "")}


def _archive_words(photo: dict[str, Any]) -> str:
    """The archive's caption of a photo as it may stand in a prompt: its title and description are whatever the
    uploader wrote, and this text goes to the line check and into the writer's notes (note_for,
    line_rewording.brief). Markup and sentences that address a model are left out (src/prompt_fence.py)."""
    from . import prompt_fence
    return prompt_fence.plain_caption(commons.caption(photo, 200), 200)


def load_side(run_dir: Path) -> Dict[str, Any]:
    """This run's picture-side record ({"photos", "reserve", "found", ...}), {} when none or unreadable."""
    import json
    try:
        data = json.loads((Path(run_dir) / SIDE_FILE).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def cited(verdicts: List[Dict[str, Any]], photos: List[Dict[str, str]], first: int) -> List[str]:
    """The files of photos numbered after `first` (the added ones) that a "shown" verdict names."""
    out = []
    for v in verdicts or []:
        n = v.get("photo")
        if v.get("kind") == "shown" and isinstance(n, int) and first < n <= len(photos):
            name = photos[n - 1]["file"]
            if name not in out:
                out.append(name)
    return out


def clip(text: str, n: int = 90) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[:n - 1].rstrip() + "…"


def enabled() -> bool:
    return bool(config.PICTURE_VISION_CHECK) and bool(getattr(config, "PRE_VOICE_LINE_CHECK", True))
