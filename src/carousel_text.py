"""The carousel's caption with its photo credits: one composer for the review and the slot (2026-12-13).

Operator ruling, 2026-12-13: every licensed photo (CC BY, CC BY-SA) is credited on every published surface that
shows it, and the release gate refuses a post that lacks it. A carousel may show photos its Reel did not use, and
their credits were composed only when the carousel posted (main.PipelineCoordinator._carousel_request, QF-126), days
after Approve: the review showed the caption "before the photo credit lines the post adds" and the gate had no line
for it (verification of 2026-12-13: 18 carousel-only photos, 13 of them CC BY-SA, in 11 of the 14 dev runs since
2026-12-01; 0 credit lines in every saved carousel caption).

`compose` is that slot code, moved here whole, so that the review (`review`, called by the release gate and the
review card) and the slot run the same function on the same records:

- at the slot, on the slides that post (Instagram's copy and Facebook's);
- at review, on the slides when they are drawn (installed, or a staged drawing still bound to its plan: a dry run's
  review drawing, a Preview carousel), else on every photo the plan may draw from (`review_photos`).

What is posted is what the slot composes: a plan redrawn, a photo dropped or a record changed after the review is
checked again there, and a carousel that fails is held (CarouselCreditHold), never posted without a credit.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

CAPTION_MAX = 2200  # Instagram's caption and comment limit


class CarouselCreditHold(ValueError):
    """A carousel that cannot carry the photo credits its licences ask for as it is drawn (QF-126): not posted, and
    held (PipelineCoordinator._hold_carousel) with the hold alert's Redraw when a redraw can be made, and as a
    carousel that will not post when it cannot (no plan to draw from). A ValueError, so every caller that refuses
    a carousel request still does. Its message is the reason, without the action.

    final: no redraw can help (the same photos ask the same credits under the caption its review approved), so it
    is held as a carousel that will not post, whatever its plan. redraw: what a redraw does about it, said beside
    the Redraw button when one can be made. said: the reason as the review says it, each photo by its number on the
    photo sheet and its title, never by file name (the booking's own words stay as its notices pin them). fit: the
    credits are complete and only too long for the caption. photo, lacks, more: the first photo at fault as its sheet
    names it ("photo 7, “title”"), what its credit lacks in a word or two ("no author"), and how many more photos
    are at fault: the review card's one status line, never parsed out of the sentence."""

    REDRAW = "A redraw gives its slides records, so its caption credits only the photos they show"
    RESTORE = ("Restore or correct the photo's credit record (credits.json beside the photo) first; a redraw "
               "then credits the photo from it")

    def __init__(self, reason: str, *, final: bool = False, redraw: str = "", said: str = "",
                 fit: bool = False, photo: str = "", lacks: str = "", more: int = 0) -> None:
        super().__init__(reason)
        self.final = final
        self.redraw = redraw or self.REDRAW
        self.said = said or reason[:1].upper() + reason[1:] + "."
        self.fit = fit
        self.photo, self.lacks, self.more = photo, lacks, more


def run_ledger(run_dir: Path) -> dict[str, Any] | None:
    """A run folder's provenance ledger, None when it is missing or cannot be read."""
    try:
        data = json.loads((Path(run_dir) / "provenance.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def shown_slides(slides: list[str] | None) -> list[Path]:
    """The slides whose photos a carousel's one caption credits: Instagram's and, when the run made one,
    Facebook's copy (a carousel packaged before rc68 matched its photos apart)."""
    shown = [Path(s) for s in slides or []]
    if shown and (shown[0].parent.parent / "carousel_fb").is_dir():
        shown += sorted((shown[0].parent.parent / "carousel_fb").glob("carousel_slide_*.jpg"))
    return shown


def located(entry: dict[str, Any], photo: Path) -> dict[str, Any]:
    """A photo's credit record with where the photo is (itself and what it was made from), so a reason names it by
    its number on its topic's photo sheet (credits._credit_subjects). The credit line reads none of it."""
    try:
        from .lineage import source_chain
        made_from = [str(r["path"]) for r in source_chain(photo) if r.get("path")]
    except (OSError, ValueError, KeyError, TypeError):
        made_from = []
    return {**entry, "path": str(photo), "source_paths": made_from}


def named(records: list[dict[str, Any]]) -> list[str]:
    """Each credit record's photo as the operator knows it: "photo 3, “title” by author" (the photo sheet's number
    when it is one of a topic's photos here)."""
    from .credits import _credit_subjects, asset_attribution
    items = [{"kind": "image", "line": asset_attribution(r), "record": r} for r in records]
    names = _credit_subjects(items)
    return [names[id(i)] for i in items]


def _sheet_name(photo: Path) -> str:
    """A photo with no readable credit record, as the operator can find it: "photo 3" on its topic's sheet, else
    "a photo" (never its file name)."""
    from .credits import _sheet_number
    number = _sheet_number(located({}, photo))
    return f"photo {number}" if number else "a photo"


def post_text(payload: dict[str, Any], slides: list[str] | None = None, hashtags: list[str] | None = None,
              credits: tuple[list[str], bool] | None = None) -> tuple[str, str]:
    """(caption, first comment) for a carousel. The caption is the carousel's own text (Meta and Upload-Post
    flag duplicate captions; older scripts without one fall back to the Reel caption), with no hashtag outside
    `hashtags` when given (publishable.carousel_base: the topic's list, as the review card shows), then a credit line
    for every photo the slides show whose licence asks for one (credits.asset_attribution, read from each
    slide's record): the Reel caption's first credit line covered neither every photo nor only these
    (platform audit, 2026-10-28). Credits that would take the caption over Instagram's 2,200 characters go
    in the first comment instead. A slide without a record (drawn before records were kept) adds the Reel
    caption's summary credit line, as before. `credits`: the photos' credit lines and whether every one could
    be read, when the caller has them (compose, which also reads the run's ledger: QF-126)."""
    from . import beat_images
    from .multi_format import carousel_credits
    if hashtags is not None:
        from .publishable import carousel_base
        base = carousel_base(payload, hashtags)
    else:
        base = (payload.get("carousel_caption") or "").strip() or payload.get("caption", "")
    lines, readable = credits if credits is not None else carousel_credits(shown_slides(slides))
    if not readable:  # some slide has no record: the Reel caption's summary line covers what it showed
        from .credits import CREDIT_ADAPTED
        from .multi_format import CAROUSEL_ADAPTED
        borrowed = [ln.replace(CREDIT_ADAPTED, "") for ln in payload.get("caption", "").splitlines()
                    if ln.startswith(beat_images.CREDIT_PREFIXES)][:1]
        lines = ([ln for ln in lines if ln != CAROUSEL_ADAPTED] + borrowed
                 + ([CAROUSEL_ADAPTED] if borrowed or lines else []))
    have = {ln.strip() for ln in base.splitlines()}
    missing = [ln for ln in lines if ln.strip() not in have]
    if not missing:
        return base, ""
    block = "\n".join(missing)
    if len(base.rstrip()) + 2 + len(block) <= CAPTION_MAX:
        return base.rstrip() + "\n\n" + block, ""
    comment, left = [], []
    for ln in missing:
        (comment if len("\n".join(comment + [ln])) <= CAPTION_MAX else left).append(ln)
    if left:
        log.warning("Carousel credits do not fit the caption or its first comment; %d line(s) left out: %s",
                    len(left), "; ".join(left)[:300])
    return base, "\n".join(comment)


def own_graphic_credits(ledger: dict[str, Any], run_dir: Path | None, picture: Path) -> list[dict[str, Any]] | None:
    """The credit records a slide's picture asks for when it is one of this run's own graphics (a diagram slide shows
    the poster of a drawing or a map), or None when nothing proves that: the carousel then stays held, as for any
    picture nothing credits. Review of 2026-12-13, F3, and the lander's ruling on it: "ours" is never read from a
    file's name or folder. It is proven by records our own code wrote, each checked against the files' bytes:

    1. the picture is a drawing redrawn for the slide, with its lineage file (multi_format.current_poster,
       "diagram_redraw") naming one graphic of the run; or it is the graphic's video poster, with the record the
       drawing code wrote as it saved it (graphics._encode, lineage.record_poster) naming the clip it is the last
       frame of. A poster with no such record is not ours, whatever its name: the plan's seal of a poster
       (carousel_lazy.seal_posters) says only that the file has not changed since production, and a file that was
       already there when the seal was made composed as ours (re-review of 2026-12-13, R1-2). Posters drawn before
       the record existed stay held;
    2. that graphic (the .mp4) is in this run's graphics folder, its bytes those of its own lineage file, which says
       our generator drew it ("procedural_graphic", original_drawing: lineage.record_graphic);
    3. the run's ledger holds that graphic, or a copy made from it, and its record decides: a licence that asks a
       credit gives that credit (a graphic built on a CC BY photo is credited as the photo is); an original drawing
       gives its reference photos' credits; a graphic over other media with no licence of its own (a map) asks for
       none only when its rights are verified and every media file it embeds is recorded as asking for none.
    Anything else is None."""
    from . import lineage
    from .credits import _file_key, _file_keys, ledger_photo_credits, sha256_file
    picture = Path(picture)
    if not run_dir or not ledger:
        return None
    try:
        own = (Path(run_dir) / "graphics").resolve()
        if lineage.sidecar(picture).is_file():
            drawn, operation = _own_record(picture), "diagram_redraw"
        else:
            drawn, operation = _own_record(picture, lineage.poster_record(picture)), lineage.POSTER_OPERATION
        sources = (drawn or {}).get("sources") or []
        if not drawn or drawn.get("operation") != operation or len(sources) != 1:
            return None
        graphic = Path(str(sources[0]["path"]))
        if not sources[0].get("sha256") or sources[0]["sha256"] != sha256_file(graphic):
            return None   # the graphic is not the one this picture was recorded against
        if graphic.parent.resolve() != own:
            return None
        made = _own_record(graphic)
        settings = (made or {}).get("settings") or {}
        if not made or made.get("operation") != "procedural_graphic" or settings.get("original_drawing") is not True:
            return None
        found = ledger_photo_credits(ledger, graphic)
        if found is not None:
            return found
        # in the ledger with no licence of its own: only our drawing over media that asks for no credit
        keys, digest = _file_keys(graphic), sha256_file(graphic)
        assets = [a for a in ledger.get("assets") or [] if isinstance(a, dict) and (
            _file_keys(a.get("path")) & keys or (digest and a.get("sha256") == digest)
            or keys & {_file_key(p) for p in a.get("source_paths") or []})]
        media = {_file_key(p) for p in settings.get("media_sources") or []}
        for asset in assets:
            embedded = asset.get("embedded_source_credits") or []
            free = {_file_key(c.get("path")) for c in embedded
                    if isinstance(c, dict) and c.get("attribution_required") is False}
            if (asset.get("rights_status") != "verified" or asset.get("license") or not embedded
                    or len(free) != len(embedded) or not media <= free):
                return None
        return [] if assets else None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def _own_record(path: Path, kept: Path | None = None) -> dict[str, Any] | None:
    """A file's lineage record (or the record at `kept`: a poster's) when it is that file's, bytes unchanged since
    it was written (lineage.source_chain's own test of the file; its sources are not read again here: a graphic's
    data files, such as the reference facts, change after the run, which does not change what the graphic is), else
    None."""
    from .credits import sha256_file
    from .lineage import sidecar
    record = json.loads((kept or sidecar(path)).read_text(encoding="utf-8"))
    whole = isinstance(record, dict) and Path(str(record["path"])).resolve() == Path(path).resolve()
    return record if whole and record.get("sha256") and record["sha256"] == sha256_file(Path(path)) else None


def _redrawn(picture: Path) -> bool:
    """Whether the picture's lineage file says it is a diagram redrawn for a slide (multi_format.current_poster)."""
    from .lineage import sidecar
    try:
        return json.loads(sidecar(picture).read_text(encoding="utf-8")).get("operation") == "diagram_redraw"
    except (OSError, ValueError, AttributeError):
        return False


def _photo_lines(photos: list[Path]) -> list[str]:
    """multi_format.carousel_credits' lines for photos that are on no slide yet (a plan's): each photo's line once,
    in order, the slides' CC BY-SA 4.0 notice when one is ShareAlike and the note of changes. Written here, not as
    a parameter there: multi_format.py is drawing code (carousel_lazy.CODE), and a change to it discards every
    staged drawing (review of 2026-12-13, F4)."""
    from .credits import asset_attribution, is_share_alike
    from .multi_format import CAROUSEL_ADAPTED, CAROUSEL_SHARE_ALIKE, photo_credit
    entries = [e for e in map(photo_credit, photos) if e]
    lines = list(dict.fromkeys(ln for ln in map(asset_attribution, entries) if ln))
    share_alike = any(is_share_alike(e.get("license", "")) for e in entries)
    return ([CAROUSEL_SHARE_ALIKE] if share_alike else []) + lines + ([CAROUSEL_ADAPTED] if lines else [])


def _short(lacking: str) -> str:
    """credits.incomplete_credit's words as the status line says them: "its author (the source names one: ...)" ->
    "no author"."""
    return "no " + re.sub(r"\s*\([^)]*\)", "", lacking).replace("its ", "")


def _plain_name(name: str) -> str:
    """`named`'s "photo 7, “title” by author" without its author: the status line's name."""
    return name.rsplit("” by ", 1)[0] + "”" if "” by " in name else name


def compose(payload: dict[str, Any], hashtags: list[str], slides: list[str] | None = None, *,
            photos: list[Path] | None = None, run_dir: Path | None = None) -> tuple[str, str]:
    """(caption, first comment) the carousel posts: `_composed` without its records."""
    return _composed(payload, hashtags, slides, photos=photos, run_dir=run_dir)[:2]   # type: ignore[return-value]


def _composed(payload: dict[str, Any], hashtags: list[str], slides: list[str] | None = None, *,
              photos: list[Path] | None = None, run_dir: Path | None = None) -> tuple:
    """(caption, first comment, the credit records it carries, how many of its pictures are the run's own graphics:
    own_graphic_credits) of the carousel's post: its caption base
    (publishable.carousel_base over `hashtags`), then the photo credits. `slides`: the Instagram copy's slides
    (Facebook's copy is read beside them); `photos`:
    for a carousel not drawn yet, the photos its plan may draw from, in place of slides. `run_dir`: the run's folder
    (its ledger and recorded page ids), by default the slides' own.

    QF-126: every credit a licence asks for is in the caption, or the carousel is not posted
    (CarouselCreditHold). A shown photo is credited from its own record (credits.json beside it); one whose
    record cannot be read (the file missing or damaged, a derived copy's lineage file gone) from the run's
    ledger, where its record decides. When neither says what that photo asks, the carousel is held: the credits
    of the run's other photos do not credit it (a carousel may show a photo its Reel did not use, which the
    ledger then does not hold). When a slide has no record of what it shows, the caption credits every photo of
    the run (_ledger_credited) or the carousel is held.

    QF-126b: photo credits whose one-photo lines do not fit are written one line a licence (every photo with its
    five parts: credits.with_compact_photo_lines), and a caption that holds them so carries them.

    2026-12-13: the caption is then read as each platform's request carries it (publisher._caption_for: Facebook's
    grid copy has its own wording), and a credit missing from either, or a text over the limit, holds it too."""
    # A first comment is posted after the carousel and its failure does not fail the post
    # (publisher.publish_photos), so a credit moved there could be lost with the carousel already public; lines
    # that fit neither the caption nor the comment were left out with a log line only.
    from .credits import (
        asset_attribution,
        credit_present,
        incomplete_credit,
        is_share_alike,
        ledger_photo_credits,
        with_compact_photo_lines,
        with_page_ids,
        withdrawn_credit,
    )
    from .multi_format import (
        CAROUSEL_ADAPTED,
        CAROUSEL_SHARE_ALIKE,
        carousel_credits,
        photo_credit,
        slide_photos,
        slide_record,
    )
    shown = shown_slides(slides)
    if run_dir is None and shown:
        run_dir = shown[0].parent.parent
    slide_lines, readable = carousel_credits(shown) if photos is None else (_photo_lines(photos), True)
    if photos is None:
        photos = [photo for slide in shown for photo in slide_photos(slide)]
    entries: list[dict[str, Any]] = []
    from_ledger: list[dict[str, Any]] = []
    unread: list[Path] = []
    ledger, withdrawn, withdrawn_photos, ours = None, [], [], 0
    for photo in dict.fromkeys(photos):
        # QF-65e: a credit withdrawn since render is not credited from the ledger's older record: held
        why = withdrawn_credit(photo)
        if why:
            withdrawn.append(why)
            withdrawn_photos.append(photo)
            continue
        entry = photo_credit(photo)
        if entry:
            entries.append(located(entry, photo))
            continue
        # Review of QF-126, round 2: a photo without a readable entry was skipped, and the carousel went out
        # without its credit. The run's ledger recorded the photo when the Reel was made: its record decides.
        if ledger is None:
            ledger = (run_ledger(run_dir) if run_dir else None) or {}
        # 2026-12-13 (F3): a drawing redrawn for a slide is decided by own_graphic_credits alone, which checks every
        # record against the files' bytes (the ledger lookup follows a lineage file without checking it)
        try:
            found = ledger_photo_credits(ledger, photo) if ledger and not _redrawn(photo) else None
        except (TypeError, AttributeError, ValueError):
            found = None
        if found is None:   # one of the run's own graphics, proven by its records, else unread
            found = own_graphic_credits(ledger, run_dir, photo)
            ours += found is not None
        if found is None:
            unread.append(photo)
        else:
            from_ledger += found
    restore = CarouselCreditHold.RESTORE
    if withdrawn:
        names = [f"{_sheet_name(p)} ({re.sub(r'^[^:]+: ', '', why)})"
                 for p, why in zip(withdrawn_photos, withdrawn, strict=False)]
        raise CarouselCreditHold(f"the credit of {len(withdrawn)} of its photos was withdrawn after the video was "
                                 f"made, so it may not be shown ({'; '.join(withdrawn)})", redraw=restore,
                                 photo=_sheet_name(withdrawn_photos[0]), lacks="credit withdrawn",
                                 more=len(withdrawn) - 1,
                                 said="The carousel shows a photo whose credit was withdrawn after the video was "
                                      f"made, so it may not be shown: {'; '.join(names)}.")
    if unread:
        # The run's other credits are no credit for this photo, so the caption is not filled from them: held.
        ledger_file = Path(run_dir or ".") / "provenance.json"
        state = ("is missing" if not ledger_file.is_file()
                 else "could not be read" if run_ledger(ledger_file.parent) is None
                 else f"does not hold {'that photo' if len(unread) == 1 else 'those photos'} with a licence")
        ask = "its licence asks" if len(unread) == 1 else "their licences ask"
        # What the slide's own record calls the picture (a description only: it stays held). A diagram slide shows
        # one of the run's graphics; one whose records do not prove it (own_graphic_credits) is held here.
        diagrams = {p for slide in shown if (slide_record(slide) or {}).get("archetype") == "diagram"
                    for p in slide_photos(slide)[:1]}
        what = ["the picture of a diagram slide" if p in diagrams else _sheet_name(p) for p in unread]
        raise CarouselCreditHold(
            f"the credit record of {len(unread)} of its photos (credits.json beside the photo) cannot be read, and "
            f"the episode's provenance record {state}, so nothing says what credit {ask}", redraw=restore,
            photo=what[0], lacks="no credit record", more=len(unread) - 1,
            said=f"The carousel shows {', '.join(dict.fromkeys(what))}, whose credit "
                 f"record cannot be read, and the episode's provenance record {state}, so nothing says what credit "
                 f"{ask}.")
    records = entries + from_ledger
    names = named(records)
    for entry, name in zip(records, names, strict=False):
        item = {"kind": "image", "line": asset_attribution(entry), "record": entry}
        lacking = incomplete_credit(item, regenerate=False) if item["line"] else ""
        if lacking:
            from .credits import _credit_subject
            raise CarouselCreditHold(f"the credit of a photo it shows ({_credit_subject(item)}) lacks {lacking}, "
                                     "which its licence asks for", redraw=restore,
                                     photo=_plain_name(name), lacks=_short(lacking),
                                     said=f"The carousel's credit for {name} lacks {lacking}, which its licence "
                                          "asks for.")
    if from_ledger:
        notices = (CAROUSEL_SHARE_ALIKE, CAROUSEL_ADAPTED)
        photo_lines = [ln for ln in slide_lines if ln not in notices]
        photo_lines += [ln for ln in dict.fromkeys(asset_attribution(r) for r in from_ledger)
                        if ln and ln not in photo_lines]
        share_alike = CAROUSEL_SHARE_ALIKE in slide_lines or any(
            is_share_alike(r.get("license") or "") for r in from_ledger)
        slide_lines = (([CAROUSEL_SHARE_ALIKE] if share_alike else []) + photo_lines
                       + ([CAROUSEL_ADAPTED] if photo_lines else []))
    caption, comment = post_text(payload, hashtags=hashtags, credits=(slide_lines, readable))
    # QF-126b: one-photo lines that do not fit are written in the compact form (one line a licence, each photo
    # with its five parts), with the page ids the run's folder records; never a lookup at posting time.
    records = with_page_ids(records, run_dir) if records else []
    if comment and readable:
        compacted = with_compact_photo_lines(slide_lines, records)
        if compacted != slide_lines:
            slide_lines = compacted
            caption, comment = post_text(payload, hashtags=hashtags, credits=(slide_lines, readable))
    if shown and not readable:
        if run_dir is None:   # not reached with slides (their folder is the default above); never credited from none
            raise CarouselCreditHold("a slide has no record of the photo it shows, and the run's folder is not "
                                     "known, so its provenance record cannot be read")
        caption, comment = _ledger_credited(caption, comment, run_dir)
    have = {ln.strip() for ln in caption.splitlines()}
    by_line = {asset_attribution(r): r for r in records}
    # a photo's line is in the caption as written, or as a compact line with the same five parts (credit_present)
    outside = [ln for ln in slide_lines if ln.strip() not in have
               and not (ln in by_line and credit_present(by_line[ln], caption))]
    outside += [ln for ln in comment.splitlines() if ln.strip() and ln not in outside and ln.strip() not in have]
    if outside:
        # Review of QF-126, round 2: this carousel's review is approved and its Reel posted, so its caption
        # cannot be edited any more, and a redraw shows the same photos: nothing makes these credits fit.
        size = f"{len(outside)} credit line(s) of its photos ({len(chr(10).join(outside)):,} characters)"
        used = f"({len(caption):,} of {CAPTION_MAX:,} characters used)"
        raise CarouselCreditHold(
            f"{size} do not fit its caption {used}. A credit its "
            "licence asks for is never shortened, left out or moved to a comment, and the caption was approved "
            "with its review and cannot be changed now", final=True, fit=True,
            lacks="its credits do not fit the caption",
            said=f"The carousel's photo credits do not fit its caption: {size} are left over {used}. A credit its "
                 "licence asks for is never shortened, left out or moved to a comment.")
    if readable:
        _hold_unless_carried(caption, slide_lines, records)
    return caption, comment, records, ours


def _hold_unless_carried(caption: str, lines: list[str], records: list[dict[str, Any]]) -> None:
    """Holds the carousel unless each platform's request carries every credit line whole, within the caption limit
    (2026-12-13): Instagram's and Facebook's texts are written from the one caption by publisher._caption_for, and
    nothing read the credits after Facebook's own rewording (verification of 2026-12-13, section 2)."""
    from .credits import asset_attribution, credit_present
    from .publishable import CAROUSEL_PLATFORMS
    from .publisher import _caption_for
    by_line = {asset_attribution(r): r for r in records}
    for platform in CAROUSEL_PLATFORMS:
        text = _caption_for("carousel", caption, [platform])
        have = {ln.strip() for ln in text.splitlines()}
        lost = [ln for ln in lines if ln.strip() not in have
                and not (ln in by_line and credit_present(by_line[ln], text))]
        where = f"{platform.capitalize()}'s carousel caption"
        if lost:
            named_lost = named([by_line[ln] for ln in lost if ln in by_line])
            what = "; ".join(named_lost) if named_lost else "the licence notice of its photos"
            raise CarouselCreditHold(f"{where} would not carry {len(lost)} credit line(s) of its photos", final=True,
                                     said=f"{where} would not carry the credit of {what}.",
                                     photo=_plain_name(named_lost[0]) if named_lost else "",
                                     lacks=f"credit not in {where}", more=max(0, len(named_lost) - 1))
        if platform == "instagram" and len(text) > CAPTION_MAX:   # the limit compose fits the credits to
            raise CarouselCreditHold(f"{where} is {len(text):,} characters with its credits; the platform takes "
                                     f"{CAPTION_MAX:,}", final=True, fit=True,
                                     lacks="its credits do not fit the caption")


def _ledger_credited(caption: str, comment: str, run_dir: Path) -> tuple[str, str]:
    """(caption, "") for a carousel with a slide that has no record (drawn before slide records were kept), which
    cannot say whose photo it shows: the caption credits every photo of its run, from the run's ledger
    (credits.required_credits: a superset of what the slides show), with the slides' own share-alike and
    adapted notices, in place of the Reel caption's summary line it borrowed ("Images via ...: name (licence)":
    no title, no link). Raises CarouselCreditHold when the ledger is missing or cannot be read, a credit is
    incomplete, or the credits do not fit the caption (review of QF-126, round 1; ruled 2026-11-14: never posted
    without). What can be done about it is said by the caller (_post_photos: a redraw, whose new slides keep
    records, when the run has a plan to draw from).

    A run folder with no ledger file is held whatever its copy says (review of QF-126, round 2, and its
    ruling 1): the copy's own credit lines are never taken as the whole set, and a copy without one cannot
    show that no credit is asked."""
    from . import beat_images
    from .credits import (
        _credit_subject,
        compact_credit_works,
        incomplete_credit,
        recorded_photos,
        required_credits,
        split_attribution,
        with_compact_photo_lines,
        withdrawn_credit,
    )
    from .multi_format import CAROUSEL_ADAPTED, CAROUSEL_SHARE_ALIKE
    why = "its slides were drawn before slide records were kept, so it must credit every photo of its episode"
    if not (run_dir / "provenance.json").is_file():
        raise CarouselCreditHold(f"{why}, and the episode's provenance record is missing")
    try:
        asked = required_credits(json.loads((run_dir / "provenance.json").read_text(encoding="utf-8")), run_dir)
    except (OSError, ValueError, TypeError, AttributeError, KeyError) as e:
        raise CarouselCreditHold(f"{why}, and the episode's provenance record could not be read "
                                 f"({type(e).__name__})") from e
    photos = [item for item in asked if item["kind"] == "image"]
    withdrawn = [why for item in photos for photo in recorded_photos(item.get("record"))
                 for why in [withdrawn_credit(photo)] if why]
    if withdrawn:   # QF-65e: a photo of the episode whose credit was withdrawn after render
        raise CarouselCreditHold(f"{why}, and the credit of one was withdrawn after the video was made "
                                 f"({'; '.join(dict.fromkeys(withdrawn))})")
    for item in photos:
        lacking = incomplete_credit(item, regenerate=False)
        if lacking:
            raise CarouselCreditHold(f"{why}, and the credit of one lacks {lacking} ({_credit_subject(item)})")
    if not photos:   # nothing in the episode asks for a photo credit
        return caption, comment
    body, held = split_attribution(caption)
    held += [ln for ln in comment.splitlines() if ln.strip()]
    notices = (CAROUSEL_SHARE_ALIKE, CAROUSEL_ADAPTED)
    lines = ([CAROUSEL_SHARE_ALIKE] if any(i["kind"] == "share_alike" for i in asked) or CAROUSEL_SHARE_ALIKE in held
             else []) + [item["line"] for item in photos]
    lines += [ln for ln in held if ln not in notices and not ln.startswith(beat_images.CREDIT_PREFIXES)
              and not compact_credit_works(ln)]   # a compact line is the pipeline's own, written again below
    lines = list(dict.fromkeys(ln.strip() for ln in lines)) + [CAROUSEL_ADAPTED]
    credited = body.rstrip() + chr(10) * 2 + chr(10).join(lines)
    if len(credited) > CAPTION_MAX:   # QF-126b: the same credits, one line a licence
        compacted = with_compact_photo_lines(lines, [item["record"] for item in photos])
        credited = min(credited, body.rstrip() + chr(10) * 2 + chr(10).join(compacted), key=len)
    if len(credited) > CAPTION_MAX:
        raise CarouselCreditHold(
            f"{why} ({len(photos)} photo credit line(s)), and with them its caption is {len(credited):,} "
            f"characters, over the {CAPTION_MAX:,} a caption takes", fit=True)
    return credited, ""


# ---------------------------------------------------------------- the review's reading (2026-12-13)
SLIDES, DRAWING, PLAN = "slides", "drawing", "plan"
FIT_NOTE = ("Together, the credits of every photo it may show are too long for its caption; its slides show only "
            "some of them, and it is held at its slot if theirs do not fit. Preview the carousel to check the photos "
            "it will show.")


def review_photos(run_dir: Path, payload: dict[str, Any]) -> tuple[str, list[str], list[Path] | None] | None:
    """What the review reads the carousel's credits from: (SLIDES, its installed slides, None); else (DRAWING, the
    staged drawing's slides, None) while that drawing is the one its slot would post (unheld, intact and bound to
    the plan, the photos and the drawing code as they are now: carousel_lazy.digest, the slot's own reuse rule);
    else (PLAN, [], every photo the plan may draw from). None for a run with no carousel."""
    from . import carousel_lazy
    run_dir = Path(run_dir)
    slides = carousel_lazy.drawn(run_dir)
    if slides:
        return SLIDES, slides, None
    if not carousel_lazy.planned(run_dir):
        return None
    record = carousel_lazy.load(run_dir) or {}
    stage = run_dir / carousel_lazy.STAGE
    try:
        bound = (not record.get("held") and carousel_lazy._intact(stage, record)
                 and record.get("digest") == carousel_lazy.digest(run_dir, payload))
    except OSError:
        bound = False
    if bound:
        return DRAWING, sorted(str(p) for p in (stage / "carousel").glob(carousel_lazy.SLIDES)), None
    try:   # every photo the plan lists, changed since or not: a credit is read from the photo's record
        from .ai_label import is_ai_picture
        return PLAN, [], [p for p, _ in carousel_lazy._read_plan(run_dir)[1] if not is_ai_picture(p)]
    except carousel_lazy.CarouselHeld:
        return None   # a plan that cannot be read is held with its own reason (carousel_lazy.plan_problem)


def review(run_dir: Path | None, payload: dict[str, Any], hashtags: list[str]) -> dict[str, Any] | None:
    """The carousel's credits as the review shows them, from the slot's own function (`_composed`): {"source":
    SLIDES, DRAWING or PLAN, "photos": how many photos were read, "count": how many of them ask for a credit,
    "caption": the caption with its credits, "credits": its credit lines as they post, and "held": why the carousel
    would not post (CarouselCreditHold.said) with "fault": {"photo", "lacks", "more"}, or "note": the one thing the
    slot alone can settle; "own": how many of its pictures are the run's own graphics (own_graphic_credits), which
    ask for no credit of their own}. None for a run with no carousel to credit.

    From installed slides or a bound drawing this is the text the slot posts. From the plan, every photo it may draw
    from is read: more than its slides will show. Each one's credit must be complete (any of them may be drawn), but
    their lines together need not fit the caption: the slides drawn at the slot show some of them, and the slot
    holds the carousel if those do not fit. That case is a note: nothing is missing from a post not drawn yet. The
    diagrams a plan may show are read with its photos when the run's records prove them its own (_plan_diagrams),
    so an undrawn deck discloses them too (re-review of 2026-12-13: it showed none)."""
    if run_dir is None:
        return None
    found = review_photos(Path(run_dir), payload)
    if found is None:
        return None
    source, slides, photos = found
    read = photos if photos is not None else [p for s in shown_slides(slides) for p in _slide_photos(s)]
    out: dict[str, Any] = {"source": source, "photos": len(dict.fromkeys(read))}
    diagrams = _plan_diagrams(Path(run_dir)) if source == PLAN else []
    try:
        caption, _, records, ours = _composed(payload, hashtags, slides, run_dir=Path(run_dir),
                                              photos=None if photos is None else photos + diagrams)
    except CarouselCreditHold as hold:
        if not (hold.fit and source == PLAN):
            return {**out, "held": hold.said, "fault": {"photo": hold.photo, "lacks": hold.lacks, "more": hold.more}}
        lines = _photo_lines(photos or [])   # each complete (checked before the fit): shown beside the note
        return {**out, "credits": lines, "count": max(0, len(lines) - 1 - (lines[:1] == [_share_alike()])),
                "note": FIT_NOTE, **({"own": len(diagrams)} if diagrams else {})}
    from .credits import asset_attribution
    from .publishable import carousel_base
    base = carousel_base(payload, hashtags).rstrip()
    block = caption[len(base):] if caption.startswith(base) else caption
    return {**out, "caption": caption, "credits": [ln for ln in block.splitlines() if ln.strip()],
            "count": len({ln for ln in map(asset_attribution, records) if ln}), **({"own": ours} if ours else {})}


def _plan_diagrams(run_dir: Path) -> list[Path]:
    """The diagram posters an undrawn deck may show that this run's records prove are its own graphics
    (own_graphic_credits: never by name or folder). One the records do not prove is left out, not held: the slot
    draws a diagram slide from the poster or from a redraw with its own record, and holds the carousel then if the
    picture it shows is not proven."""
    from . import carousel_lazy
    ledger = run_ledger(run_dir) or {}
    try:
        posters = carousel_lazy._shown_posters(run_dir)
    except (OSError, ValueError):
        return []
    return [p for p in posters if own_graphic_credits(ledger, run_dir, p) is not None]


def _slide_photos(slide: Path) -> list[Path]:
    from .multi_format import slide_photos
    return slide_photos(slide)


def _share_alike() -> str:
    from .multi_format import CAROUSEL_SHARE_ALIKE
    return CAROUSEL_SHARE_ALIKE
