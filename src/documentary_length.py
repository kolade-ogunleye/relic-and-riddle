"""
src/documentary_length.py
=========================
How long a 16:9 documentary may be, from what the topic can supply (doc-S2): never a fixed length the writer pads to.

    minutes = min(DOC_MAX_MINUTES, facts / FACTS_PER_MINUTE, picture_seconds / 60)

facts are the documentary's deep sheet (fact_sheet.build(deep=True)); picture_seconds are the pictures it has to show:
PHOTO_SECONDS per approved photo, GRAPHIC_SECONDS per planned graphic and, once the 16:9 cut shows footage
(FOOTAGE_IN_DOCUMENTARY), each approved archive clip's usable segment within FOOTAGE_MAX_SHARE of the pictures.

Operator ruling 2026-12-20: the length is adaptive and configurable (src/config.py DOC_*_MINUTES). Under
DOC_FLOOR_MINUTES the topic is not made into a documentary at all: it stays Reel-only and the run's progress card says
why (reel_only_note). DOC_TARGET_MINUTES (8:00, the mid-roll length) is preferred whenever the supply allows it: a
documentary under it says why and what would reach it (target_note), and a documentary candidate's photo refresh aims at
it (photo_target). The script is written to the plan's words (WORDS_PER_MINUTE) across its acts.
"""

import math
from dataclasses import dataclass, replace

from . import config

FACTS_PER_MINUTE = 4.5
PHOTO_SECONDS = 7.5
GRAPHIC_SECONDS = 9.0
WORDS_PER_MINUTE = 140        # 4:00-12:00 is 560-1,680 words
WORDS_PER_ACT = 220           # about 1:35 an act: 3 acts at 4:00-5:30, 5 at 8:00, 8 at 12:00
# Acts scale with the length (lander ruling Q5, 2026-12-20): at least 3, so a 4:00 documentary is not cut into acts
# of 112 words each (5 at the old minimum).
MIN_ACTS, MAX_ACTS = 3, 8
# The 16:9 cut takes no footage yet (main.produce_deep_dive plans the approved photos and the channel's graphics only),
# so approved archive film can contribute no seconds to it: counted, it would be shown as photos held longer (padding).
# Its clips are listed on the progress card and counted at their usable segment once the cut shows them.
FOOTAGE_IN_DOCUMENTARY = False


def floor_minutes() -> float:
    return config.DOC_FLOOR_MINUTES


def target_minutes() -> float:
    return config.DOC_TARGET_MINUTES


def max_minutes() -> float:
    return config.DOC_MAX_MINUTES


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


@dataclass(frozen=True)
class LengthPlan:
    facts: int
    photos: int | None      # None: pictures not counted (a script written outside a run: facts and the cap only)
    graphics: int
    footage: tuple[float, ...] = ()   # each approved archive clip's usable seconds (footage.approved_seconds)
    # False: no deep sheet was built, as the pictures cannot reach the floor (rc88 ruling C: pictures first, so the
    # deep sheet's model calls are not spent on a topic its pictures keep Reel-only). Facts then set nothing.
    facts_known: bool = True

    @property
    def footage_seconds(self) -> float:
        """The film's seconds the pictures count: its clips' usable segments, within FOOTAGE_MAX_SHARE of the
        pictures (the share the scene planner holds footage to), and none while the 16:9 cut shows no footage."""
        if not FOOTAGE_IN_DOCUMENTARY or self.photos is None or not self.footage:
            return 0.0
        stills = self.photos * PHOTO_SECONDS + self.graphics * GRAPHIC_SECONDS
        share = min(1.0, max(0.0, float(config.FOOTAGE_MAX_SHARE)))
        cap = math.inf if share >= 1.0 else stills * share / (1.0 - share)
        return min(sum(self.footage), cap)

    @property
    def picture_seconds(self) -> float | None:
        if self.photos is None:
            return None
        return self.photos * PHOTO_SECONDS + self.graphics * GRAPHIC_SECONDS + self.footage_seconds

    @property
    def supplies(self) -> dict[str, float]:
        """Minutes each supply allows, and the cap."""
        out = {"cap": max_minutes()}
        if self.facts_known:
            out["facts"] = self.facts / FACTS_PER_MINUTE
        if self.picture_seconds is not None:
            out["pictures"] = self.picture_seconds / 60
        return out

    @property
    def minutes(self) -> float:
        return min(self.supplies.values())

    @property
    def limited_by(self) -> str:
        """What sets the length: "cap", "facts" or "pictures" (the first that gives the minimum)."""
        supplies = self.supplies
        return min(supplies, key=lambda k: (supplies[k], ("cap", "facts", "pictures").index(k)))

    @property
    def documentary(self) -> bool:
        return self.minutes >= floor_minutes() - 1e-9

    @property
    def below_target(self) -> bool:
        return self.minutes < target_minutes() - 1e-9

    @property
    def words(self) -> int:
        return round(self.minutes * WORDS_PER_MINUTE)

    @property
    def acts(self) -> int:
        return max(MIN_ACTS, min(MAX_ACTS, round(self.words / WORDS_PER_ACT)))

    def act_words(self) -> list[int]:
        """Each act's share of the words, the remainder on the first acts."""
        base, extra = divmod(self.words, self.acts)
        return [base + (1 if i < extra else 0) for i in range(self.acts)]

    def facts_short(self, minutes: float) -> int:
        """Verified facts the deep sheet lacks for `minutes` (0 when no sheet was built: not yet known)."""
        if not self.facts_known:
            return 0
        return max(0, math.ceil(minutes * FACTS_PER_MINUTE - 1e-9) - self.facts)

    def photos_short(self, minutes: float) -> int:
        """Approved photos the pictures lack for `minutes` (0 when pictures are not counted)."""
        photos = self.photos
        if photos is None:
            return 0
        need, extra = minutes * 60 - 1e-9, 0
        while (replace(self, photos=photos + extra).picture_seconds or 0.0) < need:
            extra += 1
        return extra

    def needs(self, minutes: float) -> str:
        """What would reach `minutes`: '26 more photos', '4 more verified facts', or both."""
        parts = []
        photos, facts = self.photos_short(minutes), self.facts_short(minutes)
        if photos:
            parts.append(f"{photos} more photo{'' if photos == 1 else 's'}")
        if facts:
            parts.append(f"{facts} more verified fact{'' if facts == 1 else 's'}")
        return " and ".join(parts)

    def supply(self) -> str:
        """What the topic supplies: '58 facts, 12 photos + 3 graphics' (+ the film clips the pictures count)."""
        if self.photos is None:
            pictures = "pictures not counted"
        else:
            pictures = f"{_plural(self.photos, 'photo')} + {_plural(self.graphics, 'graphic')}"
            if self.footage_seconds:
                pictures += f" + {_plural(len(self.footage), 'film clip')}"
        facts = _plural(self.facts, 'fact') if self.facts_known else "no deep sheet built"
        return f"{facts}, {pictures}"

    def summary(self) -> str:
        """One line for the writer and logs: '12:00 (cap) from 58 facts, 12 photos + 3 graphics'."""
        return f"{clock(self.minutes)} ({self.limited_by}) from {self.supply()}"

    def target_note(self) -> str:
        """Why a documentary lands under the target and what would reach it, '' at or over the target:
        '4:40, limited by pictures: 8:00 needs 26 more photos'."""
        if not self.below_target:
            return ""
        what = {"facts": "verified facts"}.get(self.limited_by, self.limited_by)
        target = clock(target_minutes())
        return f"{clock(self.minutes)}, limited by {what}: {target} needs {self.needs(target_minutes())}"

    def status(self) -> str:
        """The progress card's line: the summary, why it is under the target, and approved film the cut cannot show."""
        line = self.summary()
        if self.below_target:
            line += f". Under the {clock(target_minutes())} target: {self.target_note()}"
        if self.footage and not self.footage_seconds:
            line += (f". {_plural(len(self.footage), 'approved film clip')} not counted: the 16:9 cut shows no "
                     "footage yet")
        return line

    def reel_only_note(self) -> str:
        """Why the topic stays Reel-only, in the progress card's words, and what would make a documentary."""
        what = {"facts": "verified facts", "pictures": "pictures"}.get(self.limited_by, "supply")
        floor = clock(floor_minutes())
        reach = self.needs(floor_minutes())
        return (f"Reel only: {self.supply()} support {clock(self.minutes)} of documentary, under the "
                f"{floor} floor (too few {what})" + (f": {floor} needs {reach}" if reach else "")
                + ". No documentary is made.")


def plan(facts: int | None, photos: int | None, graphics: int = 0, footage=()) -> LengthPlan:
    """The plan from the supply; `facts` None: no deep sheet was built (facts_known False)."""
    return LengthPlan(max(0, int(facts or 0)), None if photos is None else max(0, int(photos)), max(0, int(graphics)),
                      tuple(max(0.0, float(s)) for s in footage or ()), facts is not None)


def pictures_reach_floor(photos: int | None, graphics: int = 0, footage=()) -> bool:
    """Whether the pictures alone could make a documentary of DOC_FLOOR_MINUTES (True when they are not counted)."""
    seconds = plan(None, photos, graphics, footage).picture_seconds
    return seconds is None or seconds / 60 >= floor_minutes() - 1e-9


def clock(minutes: float) -> str:
    """Minutes as m:ss, rounded down to the second (8:00, 2:48)."""
    seconds = max(0, math.floor(minutes * 60 + 1e-9))
    return f"{seconds // 60}:{seconds % 60:02d}"


# ---------------------------------------------------------------- documentary candidates (doc-adaptive)

def deep_facts(topic_id: str) -> int | None:
    """The facts on the topic's deep sheet as today's rules read it, None when it has none (not a candidate)."""
    from . import fact_sheet
    try:
        sheet = fact_sheet.load(topic_id, deep=True)
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return len(sheet.get("facts") or []) if sheet else None


def photo_target(topic_id: str) -> int | None:
    """The usable photos a documentary candidate's pool aims at: what DOC_TARGET_MINUTES needs at the planned graphics,
    or what its facts support if that is less (never fewer than a Reel's MIN_SCENE_IMAGES). None when the topic is not
    a documentary candidate: documentaries are paused, it has no deep sheet, or its facts cannot reach the floor (no
    picture supply would make a documentary of it)."""
    if not config.documentary_enabled():
        return None
    facts = deep_facts(topic_id)
    if facts is None:
        return None
    minutes = min(target_minutes(), max_minutes(), facts / FACTS_PER_MINUTE)
    if minutes < floor_minutes() - 1e-9:
        return None
    from .scene_planner import MAX_GRAPHICS
    return max(config.MIN_SCENE_IMAGES, plan(facts, 0, MAX_GRAPHICS).photos_short(minutes))
