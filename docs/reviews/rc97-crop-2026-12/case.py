"""The case's photo beats, first and last frame of each camera clip: the finished run's own clips above, the clips
src/parallax.render_scenes draws now below, with the free area (white) and the caption band's top (yellow). Reads only.

    python case.py RUN_COPY CHECKOUT OUT_DIR     RUN_COPY holds the run's parallax/ folder"""
import json
import sys
from pathlib import Path

import cv2
from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
from src import beat_images, parallax, photo_focus as pf, picture_coverage  # noqa: E402

LABELS = json.loads((HERE / "labels.json").read_text(encoding="utf-8"))
pf._kept = lambda digest: LABELS.get(digest)
pf.can_ask = beat_images.crop_can_ask = lambda: False
TITLE = "Who broke the nose?"
SIZE = (216, 384)


def ends(clip):
    cap = cv2.VideoCapture(str(clip))
    frames = []
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        frames = [frames[0] if frames else frame, frame]
    return [Image.fromarray(cv2.cvtColor(f, cv2.COLOR_BGR2RGB)).resize(SIZE) for f in frames]


def main(run: Path, root: Path, out: Path):
    clips = sorted((run / "parallax").glob("scene_*.mp4"))
    scenes, presets, kept = [], [], []
    for clip in clips:                   # the photographs the run shows whole, for the crops cut beside them
        path = Path(json.loads(Path(str(clip) + ".lineage.json").read_text(encoding="utf-8"))["sources"][0]["path"])
        if "detail_crops" not in path.parts:
            kept.append(path)
    for clip in clips:
        rec = json.loads(Path(str(clip) + ".lineage.json").read_text(encoding="utf-8"))
        path = Path(rec["sources"][0]["path"])
        if "detail_crops" in path.parts:
            source = next(p for p in (root / "assets").glob(f"*/{path.stem}.jpg")
                          if any(p.parent.name in part for part in path.parts))
            taken = [w for p in kept if pf._steps(p)[0].resolve() == source.resolve()
                     for w in pf.in_original(p, parallax.shown_windows(p, "", TITLE, out / "s.jpg"))]
            path = picture_coverage.detail_crop(source, out / "crops", [], 9 / 16, min_width=600, taken=taken,
                                                title=TITLE)[0]
        scenes.append(path)
        presets.append((rec["settings"]["preset"], rec["settings"].get("variant", 0)))
    sheet = Image.new("RGB", (len(clips) * (2 * SIZE[0] + 12), 2 * (SIZE[1] + 20)), (20, 20, 20))
    draw = ImageDraw.Draw(sheet)
    x0, y0, x1, y1 = (v / 5 for v in pf.free_areas((1080, 1920))[0])
    for k, (clip, scene, (preset, variant)) in enumerate(zip(clips, scenes, presets)):
        view = parallax.view_for(scene, "", TITLE, preset, variant, focus=pf.of(scene, ask=False))
        new = parallax.render_clip(scene, out / f"after_{clip.name}", 1.0, preset, variant=variant,
                                   **({"view": view} if view else {}))
        for row, frames in enumerate((ends(clip), ends(new))):
            for i, im in enumerate(frames):
                x, y = k * (2 * SIZE[0] + 12) + i * (SIZE[0] + 2), row * (SIZE[1] + 20) + 18
                sheet.paste(im, (x, y))
                draw.rectangle((x + x0, y + y0, x + x1, y + y1), outline=(255, 255, 255))
                draw.line((x, y + 226, x + SIZE[0], y + 226), fill=(255, 220, 0))
            draw.text((k * (2 * SIZE[0] + 12) + 4, row * (SIZE[1] + 20) + 3),
                      f"{'after' if row else 'before'}  beat {int(clip.stem[6:8])}  {preset}", fill=(255, 255, 255))
    out.mkdir(parents=True, exist_ok=True)
    half = len(clips) // 2 + len(clips) % 2
    w = 2 * SIZE[0] + 12
    sheet.crop((0, 0, half * w, sheet.height)).save(out / "case_1.jpg", quality=82)
    sheet.crop((half * w, 0, sheet.width, sheet.height)).save(out / "case_2.jpg", quality=82)


if __name__ == "__main__":
    main(*(Path(a) for a in sys.argv[1:4]))
