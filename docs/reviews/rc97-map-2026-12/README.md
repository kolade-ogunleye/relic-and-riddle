# rc97: the map and the space above the captions (2026-12-26)

The Sphinx run's map was "running into the space above the captions" in all three passes of the video check
(85/100 each time).

## Root cause

The finding is `caption_collision` (`src/video_qa.py`), with the words in `SCENE_FIXES`. It compares the boxes the
drawing records beside its clip (`src/caption_band.recorded`) with the graphics' floor, y 1090. It does not look at the
lit country's shape. The element it named was a small sea name: `"RED SEA" reaches y=1099 px, 9 px past its limit`.

1. **The check read the wrong drawing.** Since rc92 a graphic is drawn again for its beat, and the master shows that
   file. The check was given the plan's own drawing (as designed, 6.0 s), which is in no video.

   | Sphinx run, "RED SEA" | length | lowest y | past 1090 |
   |---|---|---|---|
   | `graphic_map.mp4`, read by the check | 6.0 s | 1099 | yes |
   | `retimed/graphic_map.beat2.mp4`, in the video | 4.733 s | 1043 | no |

   So the finding was false for this video.
2. **The map could really do it on a longer beat.** The view pushes in until the last frame and the small names ride
   their ground away from the pin. They were placed clear of the captions (y 1130) while the view rests, not on the
   last frame, and not against the floor the check uses (y 1090). A name low on the map ends lower.

Peru's map in the other run was not flagged. Its record is not in the dev `output/`; on its frames the lowest small name
is "South Pacific Ocean", level with the pin's label and well over the floor, so there was nothing to ride past it.
Peru is not safe as such: Nazca's map breaks the rule at 6.0 s ("CHILE", y 1135).

## Change

- `main.py`, `src/video_qa.py`: the check reads the record of the file the master shows (`drawn`). The finding still
  names the plan's clip, which the repair compares and withdraws. The limit, the tolerances and the reading of the
  master's own frames are unchanged.
- `src/map_card.py` `under_names`: a sea's or neighbour's name is set only where its foot is still on or over the floor
  on the clip's last frame. Where no such place exists it is not drawn. Size, contrast, framing, pin, title and
  captions are unchanged.
- The repair loop is unchanged; see below.

## Proof: 45 places, 6.0 s

`table.md` has each place; `sheet_1.jpg` to `sheet_3.jpg` show each last frame before and after (red line: y 1090; grey
box: the captions' band). `draw_places.py` and `sheets.py` make them. "Before" is this code with rc96's rule put back.

| | before | after |
|---|---|---|
| maps the check flags | 15 of 45 | 0 of 45 |
| sea and neighbour names drawn | 79 | 72 |
| pin, title or framing moved | | 0 |

The cost: some small names are no longer drawn at 6.0 s, "Red Sea" on the Sphinx map among them. At that run's own
4.733 s it is still drawn (`tests/test_rc97_map_floor.py`).

## Renders

Dev logs kept (`pipeline.log`, `.1`, `.5`) and the 76 runs in `output/` that have a script record: this finding in one
run, the Sphinx, in all three passes.

**Renders this change would have saved in the recorded runs: none that can be proved.** In both repairs beat 4's photo
was flagged too, and that alone sends the plan back. What the map finding did cost: a second scene plan in each of the
two repairs (about a minute each, for a withdrawal the photo gate then refused) and the 85/100 on the last pass.

A finding no plan can mend already costs no render of its own (D-16, D-16b, rc89): the graphic is dropped where a photo
can take its beat, and otherwise the loop stops before the render. The new test runs the Sphinx's shape through the real
loop: two renders when the photo is mended by the second pass, three only while the photo is still flagged.

A redraw step was not added: with the names placed for the last frame, the same drawing made again has nothing to leave
out. In the drawings kept in `output/`, the only one whose record passes the floor is the Sphinx's designed map.

## Left

- The small names also ride outwards past the sides of the Reel box (26 of 45 maps at 6.0 s) and over its top (10 of
  45). No check reports it, it was so before, and closing it would cost more names. Not changed.
- Production's own Sphinx run was not looked at; its cause is taken to be the same.
