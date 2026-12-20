"""
src/documentary_length.py
=========================
How long a 16:9 documentary may be, from what the topic can supply (doc-S2): never a fixed length the writer pads to.

    minutes = min(MAX_MINUTES, facts / FACTS_PER_MINUTE, picture_seconds / 60)

facts are the documentary's deep sheet (fact_sheet.build(deep=True)); picture_seconds are the pictures it has to show:
PHOTO_SECONDS per approved photo and GRAPHIC_SECONDS per planned graphic (until lane S4 measures its own picture
supply). Under FLOOR_MINUTES the topic is not made into a documentary at all: it stays Reel-only and the run's progress
card says why (reel_only_note). The script is written to the plan's words (WORDS_PER_MINUTE) across its acts.
"""

import math
from dataclasses import dataclass

MAX_MINUTES = 12.0
FLOOR_MINUTES = 8.0
FACTS_PER_MINUTE = 4.5
PHOTO_SECONDS = 7.5
GRAPHIC_SECONDS = 9.0
WORDS_PER_MINUTE = 140        # 8:00-12:00 is 1,120-1,680 words
WORDS_PER_ACT = 220           # about 1:35 an act: 5 acts at the floor, 8 at the cap
MIN_ACTS, MAX_ACTS = 5, 8


@dataclass(frozen=True)
class LengthPlan:
    facts: int
    photos: int | None      # None: pictures not counted (a script written outside a run: facts and the cap only)
    graphics: int

    @property
    def picture_seconds(self) -> float | None:
        if self.photos is None:
            return None
        return self.photos * PHOTO_SECONDS + self.graphics * GRAPHIC_SECONDS

    @property
    def supplies(self) -> dict[str, float]:
        """Minutes each supply allows, and the cap."""
        out = {"cap": MAX_MINUTES, "facts": self.facts / FACTS_PER_MINUTE}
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
        return self.minutes >= FLOOR_MINUTES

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

    def supply(self) -> str:
        """What the topic supplies: '58 facts, 12 photos + 3 graphics'."""
        pictures = ("pictures not counted" if self.photos is None else
                    f"{self.photos} photo{'' if self.photos == 1 else 's'} + {self.graphics} "
                    f"graphic{'' if self.graphics == 1 else 's'}")
        return f"{self.facts} fact{'' if self.facts == 1 else 's'}, {pictures}"

    def summary(self) -> str:
        """One line for logs and the progress card: '12:00 (cap) from 58 facts, 12 photos + 3 graphics'."""
        return f"{clock(self.minutes)} ({self.limited_by}) from {self.supply()}"

    def reel_only_note(self) -> str:
        """Why the topic stays Reel-only, in the progress card's words."""
        what = {"facts": "verified facts", "pictures": "pictures"}.get(self.limited_by, "supply")
        return (f"Reel only: {self.supply()} support {clock(self.minutes)} of documentary, under the "
                f"{clock(FLOOR_MINUTES)} floor (too few {what}). No documentary is made.")


def plan(facts: int, photos: int | None, graphics: int = 0) -> LengthPlan:
    return LengthPlan(max(0, int(facts)), None if photos is None else max(0, int(photos)), max(0, int(graphics)))


def clock(minutes: float) -> str:
    """Minutes as m:ss, rounded down to the second (8:00, 2:48)."""
    seconds = max(0, math.floor(minutes * 60 + 1e-9))
    return f"{seconds // 60}:{seconds % 60:02d}"
