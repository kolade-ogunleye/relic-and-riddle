"""
src/brand.py
============
The channel's colour tokens, in one place (visual overhaul, 2026-10-29). Until then each renderer kept its own
gold: (255, 215, 0) in the Story frames, carousels, graphics, covers and art direction, (212, 175, 55) on the
end card, so one Reel showed three golds side by side (visual critic round 4, conflict 3). Every renderer now
reads these; the values are the critic's measured palette (C:/tmp/visual_review/critic_round4/brand4.py), chosen
so each text colour clears WCAG 4.5:1 on INK with room to spare:

    BONE on INK 16.6:1, GOLD on INK 10.6:1, STONE_LT on INK 9.1:1, STONE on INK 6.3:1, INK on GOLD 10.6:1.

GOLD is the figure and accent colour (numbers, years, the active caption word, rules); BONE is the text colour
(warmer than pure white, so it sits on photographs without glare); INK is the ground (shades, halos, panels);
STONE / STONE_LT are secondary text (credits, gaps, notes); TEAL and CORAL are only for charts' second and third
series. DATA_FONT names the fixed-pitch family used for data figures (rulers, axes, indices, units on a drawing),
credits and the badge (typography.get_font), so a count-up's digits do not jitter and a credit reads as a printed
photo credit; a stated quantity (a claim's figure) is set in the display face (the design system, src/brand_system.py).
"""
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Tuple

RGB = Tuple[int, int, int]

# Role tokens (QF-35a, design-freeze ruling Q11, 2026-11-10): the palette, the font families and the masthead strings
# of the frozen designs live in ONE brand configuration object (BrandConfig), read when a design is drawn, never
# copied at import. `brand.GOLD`, `brand.DISPLAY_FONT` and `brand.MASTHEAD` are looked up in the active configuration
# on every read (the module __getattr__ below), so a second brand renders through the same code
# (`with brand.use(cfg): ...`). A design module reads them as `brand.<ROLE>` inside a function: `from .brand import
# GOLD` or a module-level copy would freeze today's value (tests/test_qf35a_role_tokens.py scans for both).
#
# Palette roles: the brand tokens (the critic's measured palette, 2026-10-29), then the design roles that were
# literals in the design modules until QF-35a, each value unchanged. A value may name another role (an alias), so a
# palette that changes INK also moves SEA.
BRAND_PALETTE: Mapping[str, RGB | str] = MappingProxyType({
    "INK": (11, 14, 18),          # #0B0E12, the ground
    "INK2": (21, 24, 30),         # #15181E, a panel one step up from the ground
    "BONE": (243, 237, 226),      # #F3EDE2, text
    "STONE": (154, 147, 133),     # #9A9385, quiet secondary text
    "STONE_LT": (184, 177, 163),  # #B8B1A3, secondary text that must still read at small sizes
    "GOLD": (242, 182, 48),       # #F2B630, figures, accents, the active caption word
    "GOLD_DIM": (138, 106, 30),   # #8A6A1E, a gold line that sits behind text (a timeline spine)
    "TEAL": (79, 179, 191),       # #4FB3BF, a chart's second series; the art direction's fallback accent
    "CORAL": (232, 115, 90),      # #E8735A, a chart's third series
    # maps and globes (graphics.py)
    "SEA": "INK",                 # the sea is the ground
    "LAND": (40, 43, 48),
    "HOME": (92, 74, 42),
    "BORDER": (96, 98, 104),
    "GRID": (24, 28, 34),
    # freeze cycle 3 (SYS-S1-2 / SYS-A-4, lander: option C; AD r2 AD-map-home-3to1: home (163,132,78) on neighbour
    # (92,96,104) drew 1.81:1): home lighter and neighbour darker, so home vs neighbour clears the 3:1 mark gate over
    # the whole relief range (MAP_RELIEF_ENVELOPE); land vs sea is carried by the coast's own mark (COAST_LINE) and the
    # home by its casing (map.home_* tokens); map_fill_problems checks every pair. Neighbour on the warm stone axis
    # (BC r1: the slate was off the warm palette).
    # freeze c8 maps16 round 7c (lander ruling F1, option (a)): (56, 53, 48) darkened, hue kept, to the nearest tone whose
    # flat fill stands 6:1 to the neighbour ink on every palette (default 6.34, second 6.00; was 5.64 / 5.34), so a
    # neighbour name's known ground is the flat fill itself (no darker field); every map gate holds
    "LAND_TINT": (48, 45, 41),    # the relief map's other land (round 6: (88, 92, 100))
    "HOME_TINT": (196, 162, 98),  # the relief map's home country (round 6: (168, 137, 81))
    "SEA_TOP": (14, 22, 34),      # the relief map's sea gradient, top
    "SEA_DEEP": (7, 11, 19),      # and bottom
    "MAP_NAME": "STONE_LT",       # a neighbour's name (round 6)
    "MAP_BORDER": "STONE",        # a neighbour's border (round 3)
    "COUNTRY_OUT_FILL": "STONE_LT",   # a country named outside its fill
    "GLOBE_LAND": (117, 114, 108),    # the context globe's other land (round 6: (176, 170, 160); cycle 3: 3:1 to both)
    "GLOBE_HOME": "GOLD_LIGHT",   # the context globe's home country (cycle 3: GOLD on GLOBE_LAND read 1.3:1)
    "COAST_LINE": "STONE",        # the coast's own mark on the sea side (cycle 3, SYS-A-4: land vs sea by the line)
    "GLOBE_LIMB": "GOLD",         # the globe's 2 px limb (round 6 review)
    "NEUTRAL_LAND": (57, 61, 64),     # a neutral (disputed or unmatched) ground on the globe and relief map (QF-20)
    "NEUTRAL_EDGE": (154, 160, 164),  # and its dashed border
    "GOLD_LIGHT": (250, 214, 120),    # the home coast's inner edge (round 6)
    "WATER_FILL": (110, 155, 166),    # a water body's name
    "PANEL": (10, 10, 12),        # the map title pill (alpha in the caller)
    "HATCH": (100, 115, 130),     # the cross-hatching stroke (alpha in the caller)
    # timelines, scales, sections (graphics.py)
    "SCALE_LINE": (232, 227, 218),    # #E8E3DA, the scale ruler's line, ticks and labels
    "TALL_LABEL_FILL": (189, 182, 170),   # #BDB6AA, a 9:16 timeline label (round 6)
    "EARTH": (38, 31, 24),        # the cross-section's ground
    "EARTH_LINE": (52, 43, 33),   # and its strata
    "ROCK_TOP": (36, 31, 27),     # the carved-rock ground's banded rock, at the surface
    "ROCK_DEEP": (18, 17, 17),    # and deepest
    # social frames (multi_format.py)
    "LEGIBLE_TEXT": (235, 235, 235),  # ensure_legible's assumed text colour
    "PLATE": (12, 16, 22),        # a text plate (alpha in the caller)
    # then-and-now (then_now.py)
    "GLOW_INK": (30, 22, 16),     # #1E1610, the year label's glow
    # art direction (art_direction.py)
    "ACCENT_BACKDROP": (12, 12, 14),  # the dark backdrop an accent's contrast is measured on
    "ACCENT": "TEAL",             # the fallback accent when the hero has no usable hue
})

# Font roles: families registered in typography.FONT_FILES (or font_assets.DERIVED_FAMILIES). None reads the
# configured setting (src/config.py: FONT_NAME for the 9:16 caption, CAPTION_WIDE_FONT for the 16:9 burn-in); a value
# that names another role is that role's family (an alias, so a brand that changes the data face moves the badge).
BRAND_FONTS: Mapping[str, str | None] = MappingProxyType({
    "display": "Anton",           # titles, headlines, card claims
    "masthead": "Cinzel",         # the masthead's serif
    "text": "Montserrat",         # kickers, labels, bodies, eyebrows
    "data": "IBM Plex Mono",      # figures, units, scale bars, credits (Medium 500 and SemiBold 600, OFL 1.1, fonts/)
    "caption": None,              # the 9:16 caption family (config.FONT_NAME)
    "caption_wide": None,         # the 16:9 burn-in family (config.CAPTION_WIDE_FONT)
    "badge": "data",              # the AI-reconstruction badge on the captions (config.RECON_FONT until the port)
})

# Strings: the masthead and the end card's brand lines.
BRAND_TEXT: Mapping[str, str] = MappingProxyType({
    "masthead": "RELIC & RIDDLE",
    "follow": "FOLLOW FOR THE NEXT RELIC",        # the end card's follow line
    # the 16:9 end screen's hand-off (freeze SYS-E-3: it points at no place: YouTube's end-screen elements may never
    # draw, and "right here" on a bare frame points at the photograph; HANDOFF_PLACE_WORDS, checked for every brand)
    "handoff": "The next riddle is waiting.",
})


LIBASS_ROLES = ("caption", "caption_wide", "badge")   # font roles libass draws (a system face may be named)


def _ratio(a: RGB, b: RGB) -> float:
    """The WCAG contrast ratio of two sRGB colours."""
    def lum(c):
        lin = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in (x / 255 for x in c)]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]
    la, lb = lum(a), lum(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def _system_tokens() -> Mapping[str, Any]:
    from .brand_system import SYSTEM_TOKENS
    return SYSTEM_TOKENS


@dataclass(frozen=True)
class BrandConfig:
    """One brand's role tokens: `palette` (role -> RGB, or another role's name), `fonts` (role -> family; None reads
    the configured setting), `text` (the masthead and the end card's lines) and `system` (the design system's tokens,
    src/brand_system.py). Every role of the default must be
    defined; `derive` gives a copy with some roles replaced."""
    name: str = "Relic & Riddle"
    palette: Mapping[str, RGB | str] = field(default_factory=lambda: BRAND_PALETTE)
    fonts: Mapping[str, str | None] = field(default_factory=lambda: BRAND_FONTS)
    text: Mapping[str, str] = field(default_factory=lambda: BRAND_TEXT)
    # The design system's tokens (src/brand_system.py: sizes, ratios, alphas, gaps, easings; cycle 0, 2026-11-15).
    system: Mapping[str, Any] = field(default_factory=lambda: _system_tokens())

    def __post_init__(self) -> None:
        for attr, base in (("palette", BRAND_PALETTE), ("fonts", BRAND_FONTS), ("text", BRAND_TEXT),
                           ("system", _system_tokens())):
            value = getattr(self, attr)
            missing = sorted(set(base) - set(value))
            if missing:
                raise ValueError(f"brand {self.name!r}: {attr} lacks the roles {missing}")
            frozen = {}
            for k, v in dict(value).items():   # round 7 (sweep): a caller's RGB list is copied, never kept mutable
                frozen[k] = tuple(int(c) for c in v) if isinstance(v, (list, tuple)) else v
            object.__setattr__(self, attr, MappingProxyType(frozen))
        from .brand_system import GATES, SYSTEM_TOKENS
        ruled = sorted(set(self.system) & set(GATES))
        if ruled:
            raise ValueError(f"brand {self.name!r}: {ruled} are gates (operator rulings), not brand tokens")
        unknown = sorted(set(self.system) - set(SYSTEM_TOKENS))
        if unknown:   # a SPEC value no renderer reads yet, or a typo: an override that would change nothing
            raise ValueError(f"brand {self.name!r}: {unknown} are not runtime tokens (src/brand_system.py)")
        from .brand_system import TOKEN_DERIVED, TOKEN_RANGES
        for key, (lo, hi) in TOKEN_RANGES.items():
            value = self.system[key]
            if key in TOKEN_DERIVED and value == TOKEN_DERIVED[key]:
                continue   # derived at read time (src/brand_system.py TOKEN_DERIVED)
            if not (isinstance(value, (int, float)) and not isinstance(value, bool) and lo <= value <= hi):
                raise ValueError(f"brand {self.name!r}: {key} = {value!r} is outside its range {lo}..{hi}")
        from .brand_system import XFADE_EASES   # freeze cycle 4: the act dissolve's curve names a crossfade ease
        if self.system.get("motion.act_dissolve_ease") not in XFADE_EASES:
            raise ValueError(f"brand {self.name!r}: motion.act_dissolve_ease = "
                             f"{self.system.get('motion.act_dissolve_ease')!r} is not one of {sorted(XFADE_EASES)}")
        from .brand_system import TOKEN_JOINT
        for key, factor, other in TOKEN_JOINT:
            if self.system[key] > factor * self.system[other] + 1e-12:
                raise ValueError(f"brand {self.name!r}: {key} = {self.system[key]} exceeds {factor} x {other} "
                                 f"({self.system[other]}): the two interact (src/brand_system.py TOKEN_JOINT)")
        # freeze cycle 6 (THENNOW D6): a brand that moves the then-and-now's timing tokens must leave its split
        # long enough to read both markers (the default's is held by tests/test_freeze_thennow_c6.py)
        from .brand_system import TOKEN_TIMING_JOINT
        if any(self.system[k] != SYSTEM_TOKENS[k] for k in TOKEN_TIMING_JOINT):
            from .then_now import timing_problems
            timing = timing_problems(self.system)
            if timing:
                raise ValueError(f"brand {self.name!r}: {' and '.join(TOKEN_TIMING_JOINT)} interact "
                                 "(src/brand_system.py TOKEN_TIMING_JOINT): " + "; ".join(timing))
        for role, v in self.palette.items():   # round 7 (sweep): types checked here, never a crash at draw time
            if isinstance(v, str):
                if v not in self.palette:
                    raise ValueError(f"brand {self.name!r}: palette role {role} names {v!r}, not a palette role")
            elif not (isinstance(v, tuple) and len(v) == 3 and all(0 <= c <= 255 for c in v)):
                raise ValueError(f"brand {self.name!r}: palette role {role} = {v!r} is not an RGB triple")
        for role in self.palette:
            self.colour(role)
        from .brand_system import COLOUR_TOKENS
        for key in COLOUR_TOKENS:   # a colour token names a palette role
            if not isinstance(self.system[key], str) or self.system[key] not in self.palette:
                raise ValueError(f"brand {self.name!r}: {key} = {self.system[key]!r} is not a palette role")
        for key, v in self.text.items():
            if not isinstance(v, str) or not v.strip():
                raise ValueError(f"brand {self.name!r}: text {key} = {v!r} is not a non-empty string")
        for role, fam in self.fonts.items():
            if fam is not None and not isinstance(fam, str):
                raise ValueError(f"brand {self.name!r}: font {role} = {fam!r} is not a family name")
            # the faces Pillow draws must be bundled; the roles libass draws (the captions and the reconstruction
            # badge) may name a system face, which libass resolves and the measures stand in for (QF-35a)
            if isinstance(fam, str) and fam not in self.fonts and role not in LIBASS_ROLES:
                from .font_assets import DERIVED_FAMILIES
                from .typography import FONT_FILES
                if fam not in FONT_FILES and fam not in DERIVED_FAMILIES:
                    raise ValueError(f"brand {self.name!r}: font {role} = {fam!r} is not a registered family")
        # The mark (cycle 0 round 6, adversary r5-1: GOLD = INK drew an invisible diamond): its gold fill is what reads
        # on an INK ground, its INK edge what reads on a bone one; a palette where either misses the mark gate
        # (WCAG 1.4.11) is refused here, before any surface draws it.
        from .brand_system import GATES as _G
        mark_gate = _G["contrast.mark"]
        for a, b in (("GOLD", "INK"), ("INK", "BONE")):   # the mark
            r = _ratio(self.colour(a), self.colour(b))
            if r < mark_gate:
                raise ValueError(f"brand {self.name!r}: the mark's {a} against {b} is {r:.2f}:1, under the "
                                 f"{mark_gate}:1 mark gate (src/brand_system.py contrast.mark)")
        # the lines every surface sets on its INK ground (round 7, sweep: an accepted palette drew share text at 4.32
        # and gold capitals at 3.54): bone text at the text gate, gold capitals (kicker, follow) at the kicker gate
        for a, b, gate in (("BONE", "INK", "contrast.text"), ("GOLD", "INK", "contrast.kicker")):
            r = _ratio(self.colour(a), self.colour(b))
            if r < _G[gate]:
                raise ValueError(f"brand {self.name!r}: {a} on {b} is {r:.2f}:1, under the {_G[gate]}:1 {gate} gate")
        # The kicker (cycle 0 round 7, sweep S1: kicker.colour = INK drew a Story kicker at 1.55:1): its colour sits on
        # the INK text band; a colour that cannot reach the kicker gate there is refused before any surface draws it
        # (on a busy ground multi_format.plan_kicker then takes bone, or draws none).
        k_role = self.system.get("kicker.colour")
        if k_role is not None:
            r = _ratio(self.colour(k_role), self.colour("INK"))
            if r < _G["contrast.kicker"]:
                raise ValueError(f"brand {self.name!r}: kicker.colour {k_role} against INK is {r:.2f}:1, under the "
                                 f"{_G['contrast.kicker']}:1 kicker gate (src/brand_system.py contrast.kicker)")
        for role in self.fonts:
            self._font_role(role)

    def derive(self, name: str, palette: Mapping | None = None, fonts: Mapping | None = None,
               text: Mapping | None = None, system: Mapping | None = None) -> "BrandConfig":
        return BrandConfig(name, {**self.palette, **(palette or {})}, {**self.fonts, **(fonts or {})},
                           {**self.text, **(text or {})}, {**self.system, **(system or {})})

    def colour(self, role: str) -> RGB:
        value, seen = self.palette[role], {role}
        while isinstance(value, str):
            if value in seen:
                raise ValueError(f"brand {self.name!r}: palette alias loop at {role}")
            seen.add(value)
            value = self.palette[value]
        return (int(value[0]), int(value[1]), int(value[2]))

    def _font_role(self, role: str) -> str:
        """The role whose family `role` reads (itself, or the end of its alias chain)."""
        seen = {role}
        while (family := self.fonts[role]) in self.fonts:
            if family in seen:
                raise ValueError(f"brand {self.name!r}: font alias loop at {role}")
            seen.add(family)
            role = family
        return role

    def family(self, role: str) -> str:
        """The family `role` names (the end of its alias chain; None reads the configured setting), as written."""
        role = self._font_role(role)
        family = self.fonts[role]
        if family is None:
            from . import config
            family = {"caption": config.FONT_NAME, "caption_wide": config.CAPTION_WIDE_FONT}[role]
        return family

    def font(self, role: str) -> str:
        family = self.family(role)
        if self._font_role(role) == "display":
            # cycle 0 round 8 (ruling 6): the display face's sizes are in reference units (src/brand_system.py
            # "face-relative display type"); a face that resolves them to other px is named as a DisplayFace
            from .brand_system import display_px_scale
            scale = display_px_scale(self)
            if abs(scale - 1.0) > 1e-9:
                return DisplayFace(family, scale)
        return family


# The map fills (SYS batch 2, panel 2 BC F3: in the blue test brand the home country was filled blue and read as
# water beside the dark sea). Land, home and sea are their own palette roles (LAND / HOME / SEA on the flat map,
# LAND_TINT / HOME_TINT / SEA_TOP / SEA_DEEP on the relief map: the roles any brand sets apart); a brand is refused
# when configured (configure, BrandRefused, beside the display fit corpus) if its home could read as water: a home
# with hue (saturation >= MAP_SAT_MIN) in the water hues (MAP_WATER_HUES: blue to cyan, what a map reader takes for
# sea, whatever this brand's sea is) or within MAP_HUE_APART degrees of a sea role's hue, or the relief home under the
# mark gate (WCAG 1.4.11, 3:1) against either sea stop. The default brand: home hue 38-39, its sea 214-220; relief home
# 5.5 / 6.0:1 on the sea stops. The second test brand (its palette's R and B swapped): HOME_TINT hue 201, refused.
MAP_HUE_APART = 45.0
MAP_SAT_MIN = 0.15
MAP_WATER_HUES = (170.0, 250.0)
MAP_HOME_SEA = (("HOME", ("SEA",)), ("HOME_TINT", ("SEA_TOP", "SEA_DEEP")))
# Freeze cycle 3 (SYS-S1-2 / SYS-A-4, lander ruling: option C): every map mark clears the 3:1 mark gate (WCAG 1.4.11)
# against what it is read against, at the worst of the factors the renderer may shade a role by (MAP_RELIEF_ENVELOPE:
# sRGB, each channel; graphics reads its relief ranges from here, so the drawn pixels stay inside what is checked):
# - the relief home fill against the neighbour fill and both sea stops, over the WHOLE relief range;
# - the coast's line (COAST_LINE, tok map.coast_w px) against both sea stops: land against sea is read by the line, as
#   the neighbour fill sits near the sea's own value;
# - the home casing: the INK core (tok map.home_line_w, >= 2 px) against the home fill, and the GOLD_LIGHT edge
#   (tok map.home_edge_alpha) against the neighbour fill it is read against across the core;
# - the context globe: GLOBE_LAND against the globe's sea (INK) and GLOBE_HOME against GLOBE_LAND, each at the same
#   limb darkening (tok globe.limb_dark: 1 - it is the darkest factor the globe's limb applies).
MAP_RELIEF_ENVELOPE: Mapping[str, tuple[float, float]] = MappingProxyType({
    "HOME_TINT": (0.86, 1.0),     # graphics.RELIEF_HOME_FLOOR .. 1.0 (the home relief only darkens)
    "LAND_TINT": (0.45, 1.2)})    # graphics.RELIEF_NEIGHBOUR: 0.45 + 0.75 x hillshade, hillshade in 0..1


def _shaded(rgb: RGB, factor: float) -> RGB:
    return tuple(max(0, min(255, round(c * factor))) for c in rgb)   # type: ignore[return-value]


def _over(top: RGB, ground: RGB, alpha: float) -> RGB:
    return tuple(round(t * alpha + g * (1 - alpha)) for t, g in zip(top, ground))   # type: ignore[return-value]


def map_mark_ratios(cfg: "BrandConfig") -> dict[str, float]:
    """Each map mark pair's worst ratio (see above), by name."""
    def env(role: str) -> tuple[float, float]:
        return MAP_RELIEF_ENVELOPE.get(role, (1.0, 1.0))

    def worst(a: str, b: str) -> float:
        ca, cb = cfg.colour(a), cfg.colour(b)
        return min(_ratio(_shaded(ca, fa), _shaded(cb, fb)) for fa in env(a) for fb in env(b))
    sys_ = cfg.system
    out = {f"HOME_TINT/{x}": worst("HOME_TINT", x) for x in ("LAND_TINT", "SEA_TOP", "SEA_DEEP")}
    out.update({f"COAST_LINE/{x}": worst("COAST_LINE", x) for x in ("SEA_TOP", "SEA_DEEP")})
    home, land = cfg.colour("HOME_TINT"), cfg.colour("LAND_TINT")
    out["casing INK/HOME_TINT"] = min(_ratio(cfg.colour("INK"), _shaded(home, f)) for f in env("HOME_TINT"))
    edge = [_over(cfg.colour("GOLD_LIGHT"), _shaded(home, f), float(sys_["map.home_edge_alpha"]))
            for f in env("HOME_TINT")]
    out["casing GOLD_LIGHT/LAND_TINT"] = min(_ratio(e, _shaded(land, f)) for e in edge for f in env("LAND_TINT"))
    limb = (1.0 - float(sys_["globe.limb_dark"]), 1.0)
    gl, gh, sea = cfg.colour("GLOBE_LAND"), cfg.colour("GLOBE_HOME"), cfg.colour("INK")
    out["globe GLOBE_LAND/INK"] = min(_ratio(_shaded(gl, f), _shaded(sea, f)) for f in limb)
    out["globe GLOBE_HOME/GLOBE_LAND"] = min(_ratio(_shaded(gh, f), _shaded(gl, f)) for f in limb)
    return out


# Freeze SYS-E-3: the end screen's hand-off line makes no claim about place: the renderer cannot know whether the
# platform draws its end-screen elements (late, suppressed in some players and embeds, made-for-kids), so a word that
# points at a place points at nothing, or at the photograph.
HANDOFF_PLACE_WORDS = frozenset(("here", "right", "left", "below", "above", "beside", "underneath", "next to",
                                 "this way", "click", "tap"))


def handoff_problems(cfg: "BrandConfig") -> list[str]:
    """Why `cfg`'s hand-off line points at a place ([]: it does not)."""
    import re as _re
    line = " ".join(str(cfg.text.get("handoff") or "").lower().split())
    found = sorted(w for w in HANDOFF_PLACE_WORDS if _re.search(r"(?<![a-z])" + _re.escape(w) + r"(?![a-z])", line))
    return [f"hand-off line {cfg.text.get('handoff')!r} points at a place ({', '.join(found)})"] if found else []


def _hue_sat(rgb: RGB) -> tuple[float, float]:
    import colorsys
    h, s, _ = colorsys.rgb_to_hsv(*(c / 255 for c in rgb))
    return h * 360.0, s


# Freeze cycle 7 (maps M3, panel 8 AD-P8-05: the test palettes filled the land in a water blue and the sea in near-black,
# so "GULF OF FINLAND" sat on a ground that read as land and Russia read as water): land must not read as sea in any
# palette. Checked at configure, beside the home's own hue check above, on EVERY land fill against the water fill it is
# read against (MAP_LAND_WATER), as the map's legibility needs it:
# - the WATER FAMILY: a water role (MAP_WATER_ROLES: the seas' fills and a water body's name) is either in the water hues
#   (MAP_WATER_HUES with saturation >= MAP_SAT_MIN: what a map reader takes for water) or neutral (CIELAB chroma under
#   MAP_NEUTRAL_CHROMA: a dark ground the coast's line sets apart); a sea in a land colour (brown, olive) is refused;
# - no land in the water family, by COLOUR DISTANCE (lander ruling on the review, 2026-11-29: a hue band let a teal land,
#   hue 165, and a violet-blue one, hue 262, pass): a chromatic land role (CIELAB chroma at or over MAP_NEUTRAL_CHROMA)
#   stands at least MAP_LAND_WATER_DE00 CIEDE2000 from every water colour at EQUAL LIGHTNESS (its colour alone:
#   lightness is the next rule's), else refused naming the land token and the water token it is too near; a neutral
#   land is told from the sea by lightness alone. The default's nearest: HOME (92,74,42) to SEA 17.2; a teal land
#   (40,110,95) is 13.2 from WATER_FILL and a violet-blue (85,60,150) 14.9 from SEA_TOP: refused;
# - LIGHTNESS ORDER: every land fill is lighter than the water it is read against, by at least MAP_LAND_SEA_DL CIELAB
#   L* (land over sea is how a dark map reads; the coast's mark gate is checked in map_mark_ratios). The default brand:
#   lowest pair LAND (L* 17.9) over SEA (L* 4.6), 13.3; chroma of its land greys 2.6-4.6; seas in the water hues.
MAP_WATER_ROLES = ("SEA", "SEA_TOP", "SEA_DEEP", "WATER_FILL")
MAP_LAND_ROLES = ("HOME", "LAND", "HOME_TINT", "LAND_TINT", "NEUTRAL_LAND", "GLOBE_LAND", "GLOBE_HOME")
MAP_LAND_WATER = (("HOME", ("SEA",)), ("LAND", ("SEA",)), ("NEUTRAL_LAND", ("SEA", "SEA_TOP", "SEA_DEEP")),
                  ("HOME_TINT", ("SEA_TOP", "SEA_DEEP")), ("LAND_TINT", ("SEA_TOP", "SEA_DEEP")),
                  ("GLOBE_LAND", ("INK",)), ("GLOBE_HOME", ("INK",)))
MAP_NEUTRAL_CHROMA = 6.0     # CIELAB C*ab under which a colour has no hue a reader names (the default's greys: <= 4.6)
MAP_LAND_SEA_DL = 10.0       # CIELAB L* every land fill stands over the water it is read against (default: >= 13.3)
MAP_LAND_WATER_DE00 = 8.0    # CIEDE2000 at equal lightness a chromatic land keeps from every CHROMATIC water colour in
#                              any hue (the two indistinguishable); default HOME 23.0 from SEA_TOP, its nearest
# Freeze cycle 7 round 3 (lander ruling N9, 2026-11-30: the check refused muted browns as "the water colour SEA", the
# default HOME cleared it by 1.2): a land's distance is read only from the water colours that HAVE a colour (chroma
# MAP_NEUTRAL_CHROMA or more; a near-neutral water is judged by lightness alone, MAP_LAND_WATER). Against those, a land
# is refused where it lies toward that water's own colour (within MAP_WATER_HUE_REACH degrees of its CIELAB hue: teal,
# grey-green and violet-blue beside the default's waters, at any chroma over MAP_NEUTRAL_CHROMA), or so near it in any
# direction that the two cannot be told apart (CIEDE2000 under MAP_LAND_WATER_DE00 at equal lightness). At equal
# lightness and low chroma every colour is near every other (the old 16 refused muted browns as "SEA"); a muted brown,
# ochre or green is not toward the sea. Proof: tests/test_freeze_c7_maps.py's palette sweep (hue x chroma x lightness).
MAP_WATER_HUE_REACH = 60.0   # CIELAB hue degrees either side of a chromatic water colour (default HOME: 139 away)
# Freeze cycle 8 (maps16; c7 re-review J2: with a blue or navy sea a teal or cyan land, hue 170-220 at C* 25-40, passed
# every check, being "far" from the palette's own water hue): an ABSOLUTE floor besides the palette-relative rule. A
# land role in the hues a reader takes for water whatever this brand's sea is (CIELAB hue MAP_WATER_LAB_HUES, at chroma
# MAP_WATER_LAB_CHROMA or more) is refused.
MAP_WATER_LAB_HUES = (165.0, 320.0)
MAP_WATER_LAB_CHROMA = 10.0


def _lab(rgb: RGB) -> tuple[float, float, float]:
    """CIELAB (D65) of an sRGB colour."""
    def lin(c: float) -> float:
        c = c / 255.0
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (lin(float(c)) for c in rgb[:3])
    x = (0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.95047
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    z = (0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.08883

    def f(t: float) -> float:
        return t ** (1 / 3) if t > 216 / 24389 else (24389 / 27 * t + 16) / 116
    fx, fy, fz = f(x), f(y), f(z)
    return 116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)


def _de00(lab1: tuple[float, float, float], lab2: tuple[float, float, float]) -> float:
    """CIEDE2000 between two CIELAB colours (kL = kC = kH = 1)."""
    import math
    L1, a1, b1 = lab1
    L2, a2, b2 = lab2
    cb = (math.hypot(a1, b1) + math.hypot(a2, b2)) / 2
    g = 0.5 * (1 - math.sqrt(cb ** 7 / (cb ** 7 + 25.0 ** 7)))
    a1p, a2p = (1 + g) * a1, (1 + g) * a2
    c1p, c2p = math.hypot(a1p, b1), math.hypot(a2p, b2)
    h1p = math.degrees(math.atan2(b1, a1p)) % 360
    h2p = math.degrees(math.atan2(b2, a2p)) % 360
    dl, dc = L2 - L1, c2p - c1p
    if c1p * c2p == 0:
        dh = 0.0
    elif abs(h2p - h1p) <= 180:
        dh = h2p - h1p
    else:
        dh = h2p - h1p - 360 if h2p - h1p > 180 else h2p - h1p + 360
    dhh = 2 * math.sqrt(c1p * c2p) * math.sin(math.radians(dh / 2))
    lb, cbp = (L1 + L2) / 2, (c1p + c2p) / 2
    if c1p * c2p == 0:
        hb = h1p + h2p
    elif abs(h1p - h2p) <= 180:
        hb = (h1p + h2p) / 2
    else:
        hb = (h1p + h2p + 360) / 2 if h1p + h2p < 360 else (h1p + h2p - 360) / 2
    t = (1 - 0.17 * math.cos(math.radians(hb - 30)) + 0.24 * math.cos(math.radians(2 * hb))
         + 0.32 * math.cos(math.radians(3 * hb + 6)) - 0.20 * math.cos(math.radians(4 * hb - 63)))
    dth = 30 * math.exp(-((hb - 275) / 25) ** 2)
    rc = 2 * math.sqrt(cbp ** 7 / (cbp ** 7 + 25.0 ** 7))
    sl = 1 + 0.015 * (lb - 50) ** 2 / math.sqrt(20 + (lb - 50) ** 2)
    sc, sh = 1 + 0.045 * cbp, 1 + 0.015 * cbp * t
    rt = -math.sin(math.radians(2 * dth)) * rc
    return math.sqrt((dl / sl) ** 2 + (dc / sc) ** 2 + (dhh / sh) ** 2 + rt * (dc / sc) * (dhh / sh))


def land_water_de00(land: RGB, water: RGB) -> float:
    """CIEDE2000 between a land and a water colour at the water's lightness: how far apart their COLOURS are."""
    a, b = _lab(land), _lab(water)
    return _de00((b[0], a[1], a[2]), b)


def _lab_hue(rgb: RGB) -> float:
    import math
    _l, a, b = _lab(rgb)
    return math.degrees(math.atan2(b, a)) % 360


def land_water_hue_apart(land: RGB, water: RGB) -> float:
    """The CIELAB hue angle between a land and a water colour (0-180 degrees)."""
    return abs((_lab_hue(land) - _lab_hue(water) + 180) % 360 - 180)


def _chroma(rgb: RGB) -> float:
    _l, a, b = _lab(rgb)
    return (a * a + b * b) ** 0.5


def _water_hue(rgb: RGB) -> bool:
    h, s = _hue_sat(rgb)
    return s >= MAP_SAT_MIN and MAP_WATER_HUES[0] <= h <= MAP_WATER_HUES[1]


def map_land_sea_problems(cfg: "BrandConfig") -> list[str]:
    """Why `cfg`'s land could read as its sea ([]: it cannot): the water family, land in it, and lightness order."""
    out = []
    for role in MAP_WATER_ROLES:
        c = cfg.colour(role)
        if not _water_hue(c) and _chroma(c) >= MAP_NEUTRAL_CHROMA:
            h, s = _hue_sat(c)
            out.append(f"map water {role} {c} is not in the water family (hue {h:.0f} deg, chroma {_chroma(c):.1f}: "
                       f"water hues {MAP_WATER_HUES[0]:.0f}-{MAP_WATER_HUES[1]:.0f}, or neutral under chroma "
                       f"{MAP_NEUTRAL_CHROMA:.0f})")
    for land in MAP_LAND_ROLES:   # colour distance from every CHROMATIC water colour, toward its hue (round 3, N9)
        lc = cfg.colour(land)
        if _chroma(lc) < MAP_NEUTRAL_CHROMA:
            continue
        if _chroma(lc) >= MAP_WATER_LAB_CHROMA and MAP_WATER_LAB_HUES[0] <= _lab_hue(lc) <= MAP_WATER_LAB_HUES[1]:
            out.append(f"map land {land} {lc} is in a water colour whatever the sea is: CIELAB hue "
                       f"{_lab_hue(lc):.0f} deg at chroma {_chroma(lc):.1f} ({MAP_WATER_LAB_HUES[0]:.0f}-"
                       f"{MAP_WATER_LAB_HUES[1]:.0f} deg at {MAP_WATER_LAB_CHROMA:.0f} or more is refused)")
        for water in MAP_WATER_ROLES:
            wc = cfg.colour(water)
            if _chroma(wc) < MAP_NEUTRAL_CHROMA:
                continue          # a near-neutral water has no colour to be mistaken for: its lightness order decides
            de, apart = land_water_de00(lc, wc), land_water_hue_apart(lc, wc)
            if de < MAP_LAND_WATER_DE00 or apart <= MAP_WATER_HUE_REACH:
                out.append(f"map land {land} {lc} reads as the water colour {water} {wc}: {apart:.0f} deg of CIELAB hue "
                           f"from it (more than {MAP_WATER_HUE_REACH:.0f} wanted), CIEDE2000 {de:.1f} at equal lightness "
                           f"(at least {MAP_LAND_WATER_DE00:.0f})")
    for land, waters in MAP_LAND_WATER:
        lc = cfg.colour(land)
        ll = _lab(lc)[0]
        for water in waters:
            wc = cfg.colour(water)
            wl = _lab(wc)[0]
            if ll - wl < MAP_LAND_SEA_DL:
                out.append(f"map land {land} {lc} reads as water {water} {wc}: L* {ll:.1f} over {wl:.1f} "
                           f"(land at least {MAP_LAND_SEA_DL:.0f} lighter)")
    return out


def map_fill_problems(cfg: "BrandConfig") -> list[str]:
    """Why `cfg`'s home country could read as its sea ([]: it cannot)."""
    from .brand_system import GATES
    out = []
    for home, seas in MAP_HOME_SEA:
        hc = cfg.colour(home)
        hh, hs = _hue_sat(hc)
        if hs >= MAP_SAT_MIN and MAP_WATER_HUES[0] <= hh <= MAP_WATER_HUES[1]:
            out.append(f"map {home} {hc} has a water hue ({hh:.0f} deg, {MAP_WATER_HUES[0]:.0f}-{MAP_WATER_HUES[1]:.0f})")
        for sea in seas:
            sc = cfg.colour(sea)
            sh, ss = _hue_sat(sc)
            apart = abs((hh - sh + 180) % 360 - 180)
            if hs >= MAP_SAT_MIN and ss >= MAP_SAT_MIN and apart < MAP_HUE_APART:
                out.append(f"map {home} {hc} reads as {sea} {sc}: hues {apart:.0f} deg apart (< {MAP_HUE_APART:.0f})")
    for pair, worst in map_mark_ratios(cfg).items():   # cycle 3 (option C): every pair, at its worst
        if worst < GATES["contrast.mark"]:
            out.append(f"map {pair} is {worst:.2f}:1 at its worst, under the {GATES['contrast.mark']}:1 mark gate")
    if float(cfg.system["map.home_line_w"]) < 2.0:
        out.append(f"map home casing core {cfg.system['map.home_line_w']} px, under 2 px")
    return out + map_land_sea_problems(cfg)   # freeze c7 maps M3


# The caption's unspoken words (freeze c6 cgate, 2026-11-28; operator decision 1, OPERATOR-DECISIONS-2026-11-28.md:
# option C-gate of the caption study, C:\tmp\qf-scratch-c6\capstudy\README.md). Each burst is on screen whole from its
# first frame; a word not yet spoken is drawn DIM, in the caption's upcoming-word colour (video_composer.COL_FUTURE),
# and brightens to bone or gold as it is spoken. The release gate judges every drawn word, so the dim colour is
# DERIVED per palette, never chosen by eye: the palette's CAPTION_DIM_FROM role (STONE_LT, COL_FUTURE's role since
# 2026-10-29) moved toward the caption plate's worst-case ground (the plate's INK at config.COL_BACK's alpha over
# white: video_composer.caption_contrast_record's ground) in steps of CAPTION_DIM_STEP, to the furthest step whose
# contrast on that plate still reaches CAPTION_DIM_TARGET. A palette whose CAPTION_DIM_FROM cannot reach the target on
# the plate, whose spoken bone stands less than CAPTION_DIM_STEP_MIN (luminance ratio) above the dim, or whose accent
# changes less than a plain word as it is spoken (dE00 GOLD-dim under BONE-dim, lander ruling 2026-11-28) is refused
# when configured (caption_dim_problems). The rule only darkens STONE_LT toward the plate: a palette whose STONE_LT is
# itself under the target is refused, never brightened toward bone (one rule, stated).
CAPTION_DIM_FROM = "STONE_LT"
CAPTION_DIM_STEP = 0.01
# The target is calibrated on the release gate itself, not on a design estimate (C:/tmp/qf-scratch-c6/cgate/calib,
# handback HANDBACK-cgate-c6.md "Review fixes"). Every caption word drawn in a candidate dim, the real face at the three
# clip sizes, every capital, small capital and digit and the study's own lines, the worst plate (white ground),
# burned on the master's clock and encoded by the delivery encoder; the gate as ruled 2026-11-28 (each letter's
# surround from 2 px off any coverage, the 1 px band's median guard): 4.63 design (the study's dim) read 4.18 (fails),
# 4.87 read 4.52, 5.00 read 4.65, 5.12 read 4.67, 5.26 read 4.86. The lowest target that holds a 0.15 margin over the
# 4.5 bar there is 5.0; on real masters it reads higher (Roman, every word in the 4.87 dim: 4.65). The study's 4.8
# (contrast.place) is refuted by the gate; 5.5 (contrast.kicker, the first build's) is no longer needed.
CAPTION_DIM_TARGET = 5.0


def caption_dim_target() -> float:
    """CAPTION_DIM_TARGET: the dim's design ratio on the worst plate."""
    return float(CAPTION_DIM_TARGET)


# The least bone / dim luminance ratio a palette may have: below it the spoken word no longer stands out from the words
# still to come (C-gate's point). The study's dim stood 2.56:1 under bone (accepted by the operator at feed size);
# at CAPTION_DIM_TARGET the tested palettes derive 2.30-2.48 (default 2.40; handback HANDBACK-cgate-c6.md). 2.0 refuses
# a palette whose bone sits near the bar (a bone at 6:1 on the plate would leave dim and bone 1.09 apart).
CAPTION_DIM_STEP_MIN = 2.0

# The least perceptible margin (dE00) by which the accent must change more than a plain word as it is spoken: dE00
# GOLD-dim >= BONE-dim + CAPTION_DIM_ACCENT_MARGIN (captype c8 round 9, lander ruling on round 8: "a margin of 0.016
# dE00 is a pass by rounding, not by construction"; 1.0 dE00 is about one just-noticeable difference).
CAPTION_DIM_ACCENT_MARGIN = 1.0


def caption_plate_ground(cfg: "BrandConfig | None" = None) -> RGB:
    """The caption plate as the viewer sees it at its worst: the palette's INK at config.COL_BACK's alpha composited
    over white (over black when the INK is lighter than mid-grey), as video_composer.caption_contrast_record reads it."""
    from . import config as _config
    cfg = cfg or _active
    ink = cfg.colour("INK")
    alpha = int(str(_config.COL_BACK).strip("&Hh")[:2], 16) / 255.0
    lum = _ratio(ink, (0, 0, 0)) * 0.05 - 0.05   # relative luminance from the ratio against black
    ground = (255, 255, 255) if lum < 0.18 else (0, 0, 0)
    return tuple(round(c * (1 - alpha) + g * alpha) for c, g in zip(ink, ground))


def caption_dim_record(cfg: "BrandConfig | None" = None) -> dict[str, Any]:
    """The derived dim colour of `cfg` (None: the active brand) and its measures: {"rgb", "from", "step", "plate",
    "target", "dim_on_plate", "bone_on_plate", "gold_on_plate", "bone_over_dim", "gold_over_dim", "ok"}; "ok" False
    (rgb then the undimmed CAPTION_DIM_FROM colour) when no step reaches the target."""
    from .brand_system import GATES
    cfg = cfg or _active
    base, plate = cfg.colour(CAPTION_DIM_FROM), caption_plate_ground(cfg)
    target = caption_dim_target()
    best, best_s = None, None
    n = int(round(1 / CAPTION_DIM_STEP))
    for k in range(n + 1):
        s = k * CAPTION_DIM_STEP
        c = tuple(round(b * (1 - s) + p * s) for b, p in zip(base, plate))
        if _ratio(c, plate) + 1e-12 < target:
            break
        best, best_s = c, s
    rgb = best or base
    bone, gold = cfg.colour("BONE"), cfg.colour("GOLD")
    lum = lambda c: _ratio(c, (0, 0, 0)) * 0.05 - 0.05   # noqa: E731
    # Captype c8 round 8 (lander ruling on round 6: the accent rule by construction, not a refusal). The dim keeps
    # CAPTION_DIM_FROM's hue lean, and a palette's stone leans toward its own accent (the default's warm stone toward
    # gold, the swapped palettes' cool stone toward their blue), so the step above, which moves lightness only, can
    # leave the accent nearer the dim than bone is. Where it does, the dim is moved toward the grey of its own
    # luminance (its contrast on the plate kept) by the least CAPTION_DIM_STEP that makes the accent change at least as
    # much as a plain word (dE00 GOLD-dim >= BONE-dim); a palette that holds the rule already is untouched (the
    # default: 25.9 >= 21.1). Only a palette that no grey up to the neutral one separates is refused (problems below).
    # Round 9 (lander ruling on round 8): "at least as much" is by CAPTION_DIM_ACCENT_MARGIN, a perceptible margin, not
    # a tie: the second palettes' dim moves 0.44 -> 0.73 of the way to grey (margin 0.016 -> 1.10 dE00); the default
    # (margin 4.8) and the third test brand (7.6) are untouched.
    def separated(c: RGB) -> bool:
        return delta_e2000(gold, c) >= delta_e2000(bone, c) + CAPTION_DIM_ACCENT_MARGIN

    neutral = 0.0
    if best is not None and not separated(rgb):
        grey = _grey_of(rgb)
        for k in range(1, n + 1):
            t = k * CAPTION_DIM_STEP
            c = tuple(round(v * (1 - t) + g * t) for v, g in zip(rgb, grey))
            if _ratio(c, plate) + 1e-12 >= target and separated(c):
                rgb, neutral = c, t
                break
    return {"rgb": tuple(rgb), "from": CAPTION_DIM_FROM, "step": round(best_s or 0.0, 4),
            "neutral_step": round(neutral, 4), "plate": plate,
            "target": target, "dim_on_plate": _ratio(rgb, plate), "bone_on_plate": _ratio(bone, plate),
            "gold_on_plate": _ratio(gold, plate), "bone_over_dim": (lum(bone) + 0.05) / (lum(rgb) + 0.05),
            "gold_over_dim": (lum(gold) + 0.05) / (lum(rgb) + 0.05), "ok": best is not None,
            "de_bone_dim": delta_e2000(bone, rgb), "de_gold_dim": delta_e2000(gold, rgb)}


def _grey_of(c: RGB) -> RGB:
    """The neutral grey of `c`'s relative luminance (WCAG), 8-bit."""
    y = _ratio(c, (0, 0, 0)) * 0.05 - 0.05
    s = 12.92 * y if y <= 0.0031308 else 1.055 * y ** (1 / 2.4) - 0.055
    v = max(0, min(255, round(s * 255)))
    return (v, v, v)


def caption_dim(cfg: "BrandConfig | None" = None) -> RGB:
    """The caption's unspoken-word colour for `cfg` (None: the active brand): caption_dim_record's rgb."""
    return caption_dim_record(cfg)["rgb"]


def caption_dim_problems(cfg: "BrandConfig") -> list[str]:
    """Why `cfg`'s captions cannot draw their unspoken words dim at the bar ([]: they can)."""
    r = caption_dim_record(cfg)
    out = []
    if not r["ok"]:
        out.append(f"caption dim: {CAPTION_DIM_FROM} {cfg.colour(CAPTION_DIM_FROM)} is {r['dim_on_plate']:.2f}:1 on the "
                   f"caption plate {r['plate']}, under the {r['target']}:1 design target (CAPTION_DIM_TARGET): unspoken "
                   "words cannot meet the 4.5:1 text gate after the encode")
    elif r["bone_over_dim"] < CAPTION_DIM_STEP_MIN:
        out.append(f"caption dim {r['rgb']}: spoken BONE stands {r['bone_over_dim']:.2f}:1 above it, under "
                   f"{CAPTION_DIM_STEP_MIN}:1 (spoken and unspoken words would not read apart)")
    elif r["de_gold_dim"] < r["de_bone_dim"] + CAPTION_DIM_ACCENT_MARGIN:
        out.append(f"caption dim {r['rgb']}: the accent (GOLD {cfg.colour('GOLD')}) changes by dE00 {r['de_gold_dim']:.2f} "
                   f"as it is spoken, not {CAPTION_DIM_ACCENT_MARGIN} more than a plain word (BONE, dE00 "
                   f"{r['de_bone_dim']:.2f}): an accent word would not read apart from the words still to come more "
                   "than any other word (lander ruling 2026-11-28; margin: ruling on captype c8 round 8)")
    return out


def _lab(c: RGB) -> tuple[float, float, float]:
    """CIE L*a*b* (D65) of an sRGB colour."""
    def lin(v):
        v /= 255
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (lin(x) for x in c)
    x = (0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.95047
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    z = (0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.08883

    def f(t):
        return t ** (1 / 3) if t > 0.008856 else 7.787 * t + 16 / 116
    return 116 * f(y) - 16, 500 * (f(x) - f(y)), 200 * (f(y) - f(z))


def delta_e2000(c1: RGB, c2: RGB) -> float:
    """The CIEDE2000 colour difference of two sRGB colours."""
    import math
    L1, a1, b1 = _lab(c1)
    L2, a2, b2 = _lab(c2)
    cb = (math.hypot(a1, b1) + math.hypot(a2, b2)) / 2
    g = 0.5 * (1 - math.sqrt(cb ** 7 / (cb ** 7 + 25 ** 7)))
    a1p, a2p = (1 + g) * a1, (1 + g) * a2
    c1p, c2p = math.hypot(a1p, b1), math.hypot(a2p, b2)
    h1p = math.degrees(math.atan2(b1, a1p)) % 360
    h2p = math.degrees(math.atan2(b2, a2p)) % 360
    dlp, dcp = L2 - L1, c2p - c1p
    dhp = 0.0 if c1p * c2p == 0 else (h2p - h1p - 360 if h2p - h1p > 180 else h2p - h1p + 360 if h2p - h1p < -180
                                       else h2p - h1p)
    dHp = 2 * math.sqrt(c1p * c2p) * math.sin(math.radians(dhp / 2))
    lbp, cbp = (L1 + L2) / 2, (c1p + c2p) / 2
    if c1p * c2p == 0:
        hbp = h1p + h2p
    elif abs(h1p - h2p) > 180:
        hbp = (h1p + h2p + 360) / 2 if h1p + h2p < 360 else (h1p + h2p - 360) / 2
    else:
        hbp = (h1p + h2p) / 2
    t = (1 - 0.17 * math.cos(math.radians(hbp - 30)) + 0.24 * math.cos(math.radians(2 * hbp))
         + 0.32 * math.cos(math.radians(3 * hbp + 6)) - 0.20 * math.cos(math.radians(4 * hbp - 63)))
    dth = 30 * math.exp(-(((hbp - 275) / 25) ** 2))
    rc = 2 * math.sqrt(cbp ** 7 / (cbp ** 7 + 25 ** 7))
    sl = 1 + 0.015 * (lbp - 50) ** 2 / math.sqrt(20 + (lbp - 50) ** 2)
    sc, sh = 1 + 0.045 * cbp, 1 + 0.015 * cbp * t
    rt = -math.sin(math.radians(2 * dth)) * rc
    return math.sqrt((dlp / sl) ** 2 + (dcp / sc) ** 2 + (dHp / sh) ** 2 + rt * (dcp / sc) * (dHp / sh))


class DisplayFace(str):
    """The display role's family name when the brand's display face resolves the system's reference sizes to its own
    px (cycle 0 round 8, operator ruling 6): it equals the family name (a comparison, a record, a registry lookup
    read it as the family), and carries `px_scale`, the brand face's px per reference px, which typography.get_font
    applies (the font is rasterised at the scaled px; its `.size` stays the size asked for). The reference face is
    never wrapped (scale 1.0), so the default brand's fonts are exactly as before."""

    px_scale: float = 1.0

    def __new__(cls, family: str, px_scale: float):
        obj = super().__new__(cls, family)
        obj.px_scale = float(px_scale)
        return obj

    def __eq__(self, other) -> bool:   # two scales of one family are two faces (a cache keeps them apart)
        if isinstance(other, DisplayFace):
            return str.__eq__(self, other) and self.px_scale == other.px_scale
        return str.__eq__(self, other)

    def __ne__(self, other) -> bool:
        return not self.__eq__(other)

    __hash__ = str.__hash__   # equal to its family name in every registry lookup

    def __reduce__(self):
        return (DisplayFace, (str.__str__(self), self.px_scale))


DEFAULT_BRAND = BrandConfig()
_active: BrandConfig = DEFAULT_BRAND
_on_change: list = []


def on_change(clear) -> None:
    """Call `clear()` whenever the active brand changes: a cache a design module keeps of a measure taken in a brand
    face (keyed without the family) registers its cache_clear here, so it never serves the previous brand's."""
    _on_change.append(clear)


def active() -> BrandConfig:
    """The brand configuration every design reads now."""
    return _active


def fingerprint(config: BrandConfig | None = None) -> str:
    """A hash of everything a brand draws with (cycle 0 round 8, diagram slides): its resolved palette, faces, text and
    system tokens. A drawing stamped with another fingerprint (a stored poster drawn under an earlier brand or token
    set) is not this brand's drawing."""
    import hashlib
    import json
    cfg = config or _active
    body = {"name": cfg.name, "palette": {k: list(cfg.colour(k)) for k in sorted(cfg.palette)},
            "fonts": {k: cfg.font(k) if k not in ("caption", "caption_wide") else str(cfg.fonts[k])
                      for k in sorted(cfg.fonts)},
            "text": dict(sorted(cfg.text.items())),
            "system": {k: repr(v) for k, v in sorted(cfg.system.items())}}
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=True).encode("ascii")).hexdigest()


class BrandRefused(ValueError):
    """A brand whose display face cannot set the fit corpus (src/brand_system.py validate_display, operator ruling 6):
    refused when it is configured, with every line it cannot set, never run by run in production."""

    def __init__(self, name: str, fails: list[str]):
        self.fails = list(fails)
        super().__init__(f"brand {name!r}: its display type does not set the fit corpus: " + "; ".join(fails))


# The accent bar (captype c8 round 6, lander design ruling on round 5; moved here from the evidence tool by ruling R8,
# round 11b): a brand's accent (GOLD) meets the block family's drawn bar (plate_form: target x block.encode_margin, 8.40)
# on every ground it is drawn on, the opaque block INK and the split panel INK2. A brand whose accent is short is refused
# at configure, naming the accent_to_bar retune (lightness only, hue and saturation kept) or saying none exists.
ACCENT_GROUNDS = ("INK", "INK2")


def _accent_bar() -> float:
    from . import plate_form as pf
    return float(pf.tk("target") * pf.tk("block.encode_margin"))


def _accent_ratios(rgb, grounds) -> list[float]:
    import numpy as np

    from . import plate_form as pf
    lum = float(pf.rel_lum(np.asarray(rgb, np.float32)))
    return [pf.ratio(lum, float(pf.rel_lum(np.asarray(g, np.float32)))) for g in grounds]


def accent_to_bar(rgb, grounds) -> RGB:
    """`rgb` raised in HLS lightness (hue and saturation kept) to the least step that meets the drawn bar on every one of
    `grounds`; returned unchanged when it already does. ValueError when no lightness reaches it."""
    import colorsys
    bar = _accent_bar()
    h, l, s = colorsys.rgb_to_hls(*(c / 255 for c in rgb))
    for i in range(1001):
        c = tuple(round(v * 255) for v in colorsys.hls_to_rgb(h, min(1.0, l + i / 2000), s))
        if min(_accent_ratios(c, grounds)) >= bar:
            return tuple(rgb) if i == 0 else c
    raise ValueError(f"accent {tuple(rgb)} cannot meet {bar:.2f} on {list(grounds)} by lightness")


def accent_bar_problems(cfg: "BrandConfig") -> list[str]:
    """Why `cfg`'s accent misses the drawn bar on its grounds ([]: it meets it), with the retune that would meet it."""
    gold, grounds = tuple(cfg.colour("GOLD")), [tuple(cfg.colour(k)) for k in ACCENT_GROUNDS]
    got, bar = _accent_ratios(gold, grounds), _accent_bar()
    if min(got) >= bar:
        return []
    at = ", ".join(f"{r:.2f}:1 on {k} {g}" for k, g, r in zip(ACCENT_GROUNDS, grounds, got))
    try:
        fix = f"accent_to_bar retunes it to {accent_to_bar(gold, grounds)}"
    except ValueError:
        fix = "no lightness of its hue reaches the bar: choose another accent"
    return [f"accent GOLD {gold} is {at}, under the drawn bar {bar:.2f}:1 (plate_form target x block.encode_margin): "
            f"{fix}"]


VALIDATION_CHECKS = ("display", "map_fill", "handoff", "caption_dim", "accent_bar", "masthead_palette")
# The last VALIDATED configure's waived checks (an evidence harness's record): {check: {"reason", "problems"}}.
last_waived: dict[str, dict[str, Any]] = {}


def configure(config: BrandConfig | None, validate: bool = True,
              waive: Mapping[str, str] | None = None) -> BrandConfig:
    """Make `config` (None: the default) the active brand for the whole process; returns the one it replaced. A brand
    is validated first (ruling 6): BrandRefused when its display face cannot set the fit corpus on its surfaces at
    their floors, or any other VALIDATION_CHECKS check fails. `validate=False` is for a test of the re-theme mechanism
    only. An evidence harness validates (captype c8 round 8, lander ruling on round 6: a gate switched off for a
    palette is a hidden failure) and may name checks in `waive` (check -> the ruling it is waived under): a waived
    check is still run, and its problems are kept in `last_waived` for the harness to print and record; every other
    check refuses as in production. Every surface still refuses on its own floors (refusal.LayoutError)."""
    global _active
    if validate and config is not None and config is not DEFAULT_BRAND:
        waived: dict[str, dict[str, Any]] = {}
        from .brand_system import validate_display
        waive = dict(waive or {})
        unknown = set(waive) - set(VALIDATION_CHECKS)
        if unknown:
            raise ValueError(f"unknown validation checks {sorted(unknown)} (VALIDATION_CHECKS: {VALIDATION_CHECKS})")
        fails: list[str] = []
        for check, run in (("display", validate_display), ("map_fill", map_fill_problems),   # SYS batch 2: map fills
                           ("handoff", handoff_problems),                                    # SYS-E-3: the hand-off line
                           ("caption_dim", caption_dim_problems),                            # c6 cgate: unspoken words
                           ("accent_bar", accent_bar_problems)):                             # R8: accent on its grounds
            got = run(config)
            if check in waive:
                waived[check] = {"reason": waive[check], "problems": list(got)}
            else:
                fails += got
        if not fails:   # freeze cycle 5 (PLATES-06): and the palette's masthead roles on bright and dark grounds
            from .masthead import palette_problems
            got = palette_problems(config)
            if "masthead_palette" in waive:
                waived["masthead_palette"] = {"reason": waive["masthead_palette"], "problems": list(got)}
            else:
                fails = got
        last_waived.clear()   # after palette_problems: it configures the palette itself (unvalidated) to measure it
        last_waived.update(waived)
        if fails:
            raise BrandRefused(config.name, fails)
    previous, _active = _active, config or DEFAULT_BRAND
    if _active is not previous:
        for clear in _on_change:
            clear()
    return previous


@contextmanager
def use(config: BrandConfig, validate: bool = True) -> Iterator[BrandConfig]:
    """Draw with `config` inside the block (process-wide, so the graphics' frame threads see it too); `validate` as
    configure's."""
    previous = configure(config, validate)
    try:
        yield config
    finally:
        configure(previous, validate=False)   # restoring the brand the block replaced


FONT_ROLES = {"DISPLAY_FONT": "display", "MASTHEAD_FONT": "masthead", "TEXT_FONT": "text", "DATA_FONT": "data",
              "CAPTION_FONT": "caption", "CAPTION_WIDE_FONT": "caption_wide", "BADGE_FONT": "badge"}
TEXT_ROLES = {"MASTHEAD": "masthead", "FOLLOW_LINE": "follow", "HANDOFF_LINE": "handoff"}


def __getattr__(name: str):
    """`brand.GOLD`, `brand.DISPLAY_FONT`, `brand.MASTHEAD`: the active brand's role at the moment of the read."""
    cfg = _active
    if name in cfg.palette:
        return cfg.colour(name)
    if name in FONT_ROLES:
        return cfg.font(FONT_ROLES[name])
    if name in TEXT_ROLES:
        return cfg.text[TEXT_ROLES[name]]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | set(_active.palette) | set(FONT_ROLES) | set(TEXT_ROLES))


TEXT_CONTRAST = 4.5              # WCAG AA: every text element, measured on the delivered pixels (= contrast.text)
PLACE_TARGET = 4.8               # what place_text aims for, so JPEG and the master's conversions still leave >= 4.5
                                 # (= contrast.place; both gates stay constants: a brand never lowers them)


def rgba(colour: RGB, alpha: int = 255) -> Tuple[int, int, int, int]:
    return (int(colour[0]), int(colour[1]), int(colour[2]), int(alpha))


def hex_colour(colour: RGB) -> str:
    return "#%02X%02X%02X" % tuple(int(c) for c in colour[:3])


def ass_colour(colour: RGB, alpha: int = 0) -> str:
    """An ASS subtitle colour (&HAABBGGRR&: blue first; alpha 0 is opaque)."""
    r, g, b = (int(c) for c in colour[:3])
    return "&H%02X%02X%02X%02X&" % (int(alpha), b, g, r)
