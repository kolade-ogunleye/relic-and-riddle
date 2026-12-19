# Next release, fixes B: carousel "text taller than the key area" (item i4), 2026-12-19

## What was reported

The dev test of the stability release (run_derinkuyu_underground_city_1797639210, 2026-12-18) logged four times:
`Carousel slide text taller than the key area at its smallest scale: EXTREME DEPTHS` (slide 4, a `colossal_stat`
slide: kicker, the two-line figure "APPROXIMATELY / 280 FT DEEP", the heading "EXTREME DEPTHS", a three-line body).

## What the slide measures

Canvas 1440 x 1800 (design px x 4/3). Measured from the run's own `carousel_draw/*/still_layout.json`:

| copy      | key area   | stack ink  | inside the key area by | band edge (key floor) | photo zone foot |
|-----------|------------|------------|------------------------|-----------------------|-----------------|
| Instagram | 225..1551  | 810..1551  | 585 px at the top      | 900                   | 810             |
| Facebook  | 225..1551  | 798..1551  | 573 px at the top      | 747                   | 747             |

The text was never taller than the key area. On the Instagram copy, the stack's top ink (810) reached 90 px above
the first band position (900). That band position is the photo zone's foot, which the zone-ladder archetypes try to
clear with their own scale ladder (`_zone_edge`, the "key floor"). When the smallest scale still does not clear it,
the designed fallback applies: the photo zone ends at the stack's top ink (`photo_zone_shrunk`, recorded). The
warning reported that fallback as text overflowing the key area.

Across every real carousel slide on disk (dev output and the read-only production sample), 434 slides have
0 stacks outside the key area. 41 of the 94 zone-ladder slides (`colossal_stat`, `debate`) take the
zone fallback, and each of them logged the same misleading warning.

## The change

`multi_format._slide_text`: the warning is kept only for a stack that does not clear the key area itself
(KEY_TOP). A stack that only reaches above the photo zone's band edge is logged at debug level, as the zone fallback
it is. **No pixel changes**: before and after are the same image (`i4_derinkuyu_s04_carousel_as_drawn_half.jpg`).

## Files

- `i4_derinkuyu_s04_carousel_as_drawn_half.jpg`: the Instagram slide as drawn (identical before and after).
- `i4_derinkuyu_s04_carousel_measured_half.jpg`, `i4_derinkuyu_s04_carousel_fb_measured_half.jpg`: the same
  slides with the key area, band edge, photo zone foot and stack ink lines drawn over them.

All images are half size (720 x 900).

## Left open (design, not this batch)

The stack is tall because the figure's hedge word takes a display line of its own ("APPROXIMATELY" above
"280 FT DEEP"). The slide's line record already marks this as `unit_split` ("APPROXIMATELY | 280"). Whether a hedge
word belongs in the figure lockup or in the body is a typography ruling. It was not changed here.

## Review round 2: accepted, not changed

- **L-b.** While the queued photo sets are still being counted, the dashboard can wait up to twice
  `DASHBOARD_POOL_COUNT_WAIT_SECONDS` on the bot thread: `ready_pools` waits once, then `render_offer` waits again
  for the same uncounted sets. With the default of 1 s that is about 2 s, and only after a restart or a credits
  change. Accepted as it is.
- **L-c.** Runs made from 2026-12-05 until this branch credit `share_line` in engagement learning, but the posting
  clean-up cut that line from the posted text, so the learning attributes those posts to a line that was not shown.
  This is historic data only: new captions record `caption_share`. Nothing changes in code unless the learning is
  re-run over those runs.
