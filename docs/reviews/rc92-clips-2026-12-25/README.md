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
| Wide clip | over a blurred copy of itself | a window on the brand's INK ground, between the badge and the captions |
| Clip of 2 s on a 3 s line | placed, last frame held | not placed; one that slips through later is held at release (`clip_length`) |
| Context clip under a line that does not name it | placed | not placed |
| CC BY-SA clip with the setting off | loaded | left out, and the review card says why |
| What was changed | "Photos adapted: cropped, with motion and text added" | "Film clips adapted: shortened, cropped, sound removed" |

`tests/test_rc92_clips.py` holds each rule; the label's frames are read from a composed master.

## How the record works

- `shows`: only `"real"` makes a clip real. Records made before today say nothing, so their clips are labelled now. A
  master made before today that shows one is held for a new render (`reconstruction_label`).
- `segment`, `window`, `original`: the part and picture area cut from the original, and the original's checksum.
- `match`: `"strong"`, else context, with `line_names` (the places or times its line must name).
- `checks`: `passed`, `not run` or `could not run`. Anything but `passed` is said on the film sheet.

An upright crop is used only when it enlarges at most 1.35 times. Of 1,080 lines it would enlarge 1.78 times.

## The checks

- **Cuts:** ffmpeg `scdet` at 6. On three clips, hard cuts scored 14 to 28, a title's flash 7.5, and a palm
  passing close to the camera 7.7 to 9.4 (a false alarm: such a part is refused too). A title that fades in slowly over the picture is **not** seen by this check.
- **Title, text, mark, presenter:** one vision call, only with `--look`. It has not been run on a real clip.

## Share-alike

A CC BY-SA clip puts the whole video under CC BY-SA 4.0, sound included. `docs/sources.md` records commercial use for our
voices, not the right to pass them on, and limits on the generated music that such a licence cannot carry. So these clips are
refused until terms are recorded in `SHARE_ALIKE_CLEARED`. Share-alike **photos** raise the same question and are not
changed here.

## Limits

- The 16:9 documentary shows no clips. Were that turned on, the two badges could meet for half a second in a dissolve.
- No slide shows a frame of a reconstruction: it is left out, as an AI picture is, because a slide has no label.
