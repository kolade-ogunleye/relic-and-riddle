# Film clips picked by hand (rc92, 25 December 2026)

A clip is picked for one topic by a person, cut by `src/clips.py`, and approved on the film sheet. There is no search: the
source measured failed its pass mark (1 of 40 topics). No third-party frame is kept in this repository.

## What changed, measured on the same input

| Rule | Before (2818896b) | Now |
|---|---|---|
| Clip whose record says "reconstruction", or nothing | verdict `real`; the video check is told "real archive film" | verdict `reconstruction`; "a reconstruction clip (computer-made or staged, not real film)" |
| Word on screen | none | RECONSTRUCTION, in the AI label's corner badge, frames 45 to 89 of a clip cut in at 45 and out at 90 |
| Platform AI label | off | off: a reconstruction is not AI media |
| Part shown | 6 s from 35 % of the file | the part and window the record states; a file that is not that part is left out |
| Picture in the frame | the whole wide shot, about a third of the frame, over a blurred copy of itself | the window the record states: 76 % of the frame from 1,080 lines, 51 % from 720, clean-edged on the INK ground |
| Clip of 2 s on a 3 s line | placed, last frame held | not placed; one that slips through later is held at release (`clip_length`) |
| Context clip under a line that does not name it | placed | not placed |
| CC BY-SA clip | loaded | refused at the cut, on the film sheet, in the run and at release, and it says why |
| What was changed | "Photos adapted: cropped, with motion and text added" | "Film clips adapted: shortened, cropped, sound removed" |

`tests/test_rc92_clips.py` holds each rule; the label's frames are read from a composed master.

## How the record works

- `shows`: only `"real"` makes a clip real. Records made before today say nothing, so their clips are labelled now. A
  master made before today that shows one is held for a new render (`reconstruction_label`).
- `segment`, `window`, `original`: the part and picture area cut from the original, and the original's checksum.
- `match`: `"strong"`, else context, with `line_names` (the places or times its line must name).
- `shows_decided`: who said on the film sheet what the film shows, and when. "Real film" there is the only way a found film
  becomes real; the search never says it.
- `clip_id` instead of `id` while it waits, and a mark before the checksum of a clip that is not real: rc91 and rc89 were run
  on such records and left both clips out (docs/deployment.md has the rollback step).
- `checks`: `passed`, `not run` or `could not run`. Anything but `passed` is said on the film sheet.

## The window

It is chosen for each clip: as tall and narrow as it can be without cutting the subject, showing a channel's mark or
enlarging more than 1.35 times, so 800 px wide or more (a full 9:16 crop of 1,080 lines would enlarge 1.78 times).
`clips.cut` refuses a narrower one and writes the enlargement in the record.

| Clip | Window of the original | Enlarged | In the frame | Share |
|---|---|---|---|---|
| Tutankhamun's coffin (238.3 to 243.3 s) | 800 x 1080 at x 540 | 1.35 | 1080 x 1458, y 231 to 1689 | 76 % |
| Nebra disc, 720 lines (18.3 to 24.3 s) | 800 x 720 at x 230 | 1.35 | 1080 x 972, y 438 to 1410 | 51 % |

A tall window stands in the middle, with the label and the captions on the picture. One too short to reach the label
stands as high as it can with its foot still under the captions. A wide window, for a subject no taller one holds, stands
between the label and the captions.

## The licence rule

One function, `footage.clip_licence_problem`, at the cut, on the film sheet, in the loader, in the plan and at release. The
whole licence name must be CC BY with its version (a country code before 4.0), CC0 or public domain. CC BY also needs that
licence's own creativecommons.org address and the maker's name. "Curated Archive" is no longer put in place of a name.

## The checks

- **Cuts:** ffmpeg `scdet` at 6. On the clips measured, hard cuts scored 14 to 28, a title's flash 7.5, and a palm
  passing close to the camera 7.7 to 9.4 (a false alarm: such a part is refused too). A title that fades in slowly over the picture is **not** seen by this check.
- **Title, text, mark, presenter:** one vision call, only with `--look`. It has not been run on a real clip.

## The last second

A Reel ends on a one-second loop bridge that holds the last picture and fades into the first. Until the review of 25
December neither word was drawn on it. Now the badge stands on every bridge frame that shows its picture (a labelled first
picture's from the frame it starts to show). Two different words cannot share the corner: then no bridge is drawn.
The release looks for each word on the master's own frames (`src/label_frames.py`); the composition record says only which
picture is on which frames. It takes the letters' and the plate's pixels from the badge as libass draws it from the
composer's own file, so the two cannot drift apart. Measured through the delivery encode, both words, 9:16 and 16:9, ten
pictures: the letters are lighter than the plate by 183 to 225 (of 255) for the word asked for, 70 to 125 for the other
word, -53 to 36 for none; the threshold is 154. A master made before this has no such record, and its bridge is not checked.

## Share-alike

A video made with a CC BY-SA clip must itself be CC BY-SA 4.0, and our sound cannot be. The ruling of 25 December is that
such a clip is never used; CC BY 4.0 clips are. Share-alike **photos** are not changed here.

## Limits

- The 16:9 documentary shows no clips. Were that turned on, the two badges could meet for half a second in a dissolve.
- No slide shows a frame of a reconstruction: it is left out, as an AI picture is, because a slide has no label.
