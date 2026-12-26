"""Counts the heads the Reel's camera cuts, before and after rc97, on the labelled photographs (labels.json, labelled by
eye) in every showing the finished runs' parallax records keep. Reads only.

    python measure.py CHECKOUT OUT_DIR [ERROR]   CHECKOUT holds output/run_*/parallax and the photographs; ERROR
                                                 moves every edge the planner is given by up to this share of the
                                                 picture (a look that is not exact), the count staying on the labels

before: the window and move the run's log records. after: src/parallax.view_for / picture_coverage with the labels as
the look's answer. A head is cut when 3 to 97 % of it is in the window at any of 11 moments of the move."""
import json
import random
import re
import sys
from collections import Counter
from pathlib import Path

import cv2
from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
Image.MAX_IMAGE_PIXELS = None
from src import parallax, photo_focus as pf, picture_coverage  # noqa: E402
from src.credits import sha256_file  # noqa: E402
from src.footage import window_top  # noqa: E402

W, H = 1080, 1920
LABELS = json.loads((HERE / "labels.json").read_text(encoding="utf-8"))
pf._kept = lambda digest: LABELS.get(digest)
pf.can_ask = lambda: False
CHOICE = re.compile(r"Crop choice for beat (\d+) \(([^)]+)\): window (\w+) of (\d)")


def before_windows(rest, preset):
    amount, sx, sy = parallax.PRESETS[preset]
    unit = (rest[2] - rest[0]) / W
    cx, cy, rw = (rest[0] + rest[2]) / 2, (rest[1] + rest[3]) / 2, rest[2] - rest[0]
    rows = []
    for k in range(11):
        e = k / 10
        z = 1 + amount * (e if amount > 0 else e - 1)
        w, x, y = rw / z, cx + sx * (e - 0.5) * unit, cy + sy * (e - 0.5) * unit
        rows.append((x - w / 2, y - w * H / W / 2, x + w / 2, y + w * H / W / 2))
    return rows


def between(view):
    return [tuple(a + (b - a) * k / 10 for a, b in zip(view["start"], view["end"], strict=True)) for k in range(11)]


def blurred(focus, error, seed):
    rng = random.Random(seed)

    def move(row):
        x0, y0, x1, y1 = (min(1.0, max(0.0, v + rng.uniform(-error, error))) for v in row["box"])
        return {**row, "box": [min(x0, x1 - 0.01), min(y0, y1 - 0.01), x1, y1]}
    return {**focus, "heads": [move(r) for r in focus["heads"]], "parts": [move(r) for r in focus["parts"]]}


def verdict(heads, windows):
    """(heads cut at any moment, heads whole all along) of the pixel boxes."""
    cut = sum(any(pf.shown_cut(h, w) for w in windows) for h in heads)
    whole = sum(all(pf._share(h, w) >= 1 - pf.CUT_MIN for w in windows) for h in heads)
    return cut, whole


def frame(rgb, w, band=None):
    from src import brand
    x0, y0, x1, y1 = (round(v) for v in w)
    im = Image.fromarray(rgb).crop((x0, y0, x1, y1)).resize((270, round((band or H) / 4)))
    if band:
        whole = Image.new("RGB", (270, 480), tuple(brand.INK))
        whole.paste(im, (0, window_top(band) // 4))
        return whole
    return im


def main(root: Path, out: Path):
    showings = {}
    for record in sorted((root / "output").glob("run_*/parallax/scene_*.lineage.json")):
        rec = json.loads(record.read_text(encoding="utf-8"))
        path = Path(rec["sources"][0]["path"])
        s = rec["settings"]
        run, beat = record.parts[-3], int(record.name[6:8])
        if not path.is_file():
            continue
        letters = {}
        log = root / "output" / run / "run.log"
        if log.is_file():
            for m in CHOICE.finditer(log.read_text(encoding="utf-8", errors="replace")):
                letters[int(m[1])] = (m[3], int(m[4]), m[2])
        got = letters.get(beat)
        letter = (got[0], got[1]) if got and got[2] == path.name else None
        topic = re.sub(r"^run_|_\d+$", "", run)
        showings.setdefault((path, s["preset"], s.get("variant", 0), letter), []).append((topic, beat))
    known = {p for p, *_ in showings}
    for photo in sorted((root / "assets").glob("*/*_commons.jpg")):     # labelled, never shown yet: the centred push
        if photo not in known and sha256_file(photo) in LABELS:
            showings[(photo, "push", 0, None)] = [(photo.parent.name, 0)]
    rows, tiles, total = [], [], Counter()
    for (path, preset, variant, letter), seen in sorted(showings.items(), key=lambda kv: (kv[1][0], str(kv[0]))):
        label = LABELS.get(sha256_file(path))
        focus = pf.of(path, ask=False)
        if focus is None:
            continue
        rgb = cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)
        h, w = rgb.shape[:2]
        box = None
        starts, cw = parallax.windows(w, h, int(W * 1.18) / int(H * 1.18))
        if letter and letter[0] in "ABCDE" and len(starts) == letter[1]:
            x0 = starts["ABCDE".index(letter[0])]
            box = [x0 / w, 0.0, (x0 + cw) / w, 1.0]
        title = seen[0][0].replace("_", " ")
        before = before_windows(parallax.rest_window(rgb, variant, box), preset)
        heads = [(b[0] * w, b[1] * h, b[2] * w, b[3] * h) for b in (r["box"] for r in focus["heads"])]
        shown, now_heads, now_rgb = path, heads, rgb
        crop = path.parent.parent.name == "detail_crops"
        if crop:                        # a detail crop is cut anew: today's cutter, then today's camera on the new file
            cut_of = json.loads(Path(str(path) + ".lineage.json").read_text(encoding="utf-8"))
            source = Path(cut_of["sources"][0]["path"])
            shown = picture_coverage.detail_crop(source, out / "crops", [], W / H, min_width=600)[0]
            focus = pf.of(shown, ask=False)
            now_rgb = cv2.cvtColor(cv2.imread(str(shown)), cv2.COLOR_BGR2RGB)
            ch, cw = now_rgb.shape[:2]
            now_heads = [(b[0] * cw, b[1] * ch, b[2] * cw, b[3] * ch) for b in (r["box"] for r in focus["heads"])]
            of_source = pf.of(source, ask=False)["heads"]
            part = cut_of["settings"]["box"]
            heads = [tuple((v - part[i % 2]) / (part[i % 2 + 2] - part[i % 2]) * (w, h)[i % 2]
                           for i, v in enumerate(r["box"])) for r in of_source]     # past the crop's own edge too
        if len(sys.argv) > 3:
            focus = blurred(focus, float(sys.argv[3]), str(shown))
        view = parallax.view_for(shown, "", title, preset, variant, None if crop else box,
                                 pf.holds(focus, "", title, None if crop else box), focus)
        after = between(view) if view else (before_windows(parallax.rest_window(now_rgb, variant, None), preset)
                                            if crop else before)
        b, a = verdict(heads, before), verdict(now_heads, after)
        crowd = (label or {}).get("crowd", "")
        total["showings"] += 1
        if heads:
            total["with a head"] += 1
            total["before: a head cut"] += b[0] > 0
            total["after: a head cut"] += a[0] > 0
            total["before: no head whole"] += b[1] == 0
            total["after: no head whole"] += a[1] == 0
            total["worse"] += a[0] > b[0] or a[1] < b[1]
            total["on the ground"] += bool(view and view["ground"])
        name = f"{seen[0][0]}/{path.stem.split('_commons')[0]}{' crop' if crop else ''}"
        rows.append({"photo": name, "move": preset, "repeat": variant, "choice": letter[0] if letter else "",
                     "heads": len(heads), "cut_before": b[0], "whole_before": b[1], "cut_after": a[0],
                     "whole_after": a[1], "ground": bool(view and view["ground"]), "crowd": crowd,
                     "showings": len(seen)})
        if (heads or crowd or view) and (view or b[0] or b[1] == 0):
            band = view["ground"] if view else None
            tiles.append((name, preset, b, a, [frame(rgb, before[0]), frame(rgb, before[-1])],
                          [frame(now_rgb, after[0], band), frame(now_rgb, after[-1], band)]))
    out.mkdir(parents=True, exist_ok=True)
    (out / "table.json").write_text(json.dumps({"total": total, "rows": rows}, indent=1) + "\n", encoding="utf-8",
                                    newline="\n")
    print(json.dumps(total, indent=1))
    per = 12
    for k in range(0, len(tiles), per):
        sheet = Image.new("RGB", (4 * 580, 3 * 282), (30, 30, 30))
        draw = ImageDraw.Draw(sheet)
        for j, (name, preset, b, a, was, now) in enumerate(tiles[k:k + per]):
            x, y = (j % 4) * 580, (j // 4) * 282
            draw.text((x + 4, y + 4), f"{name}  {preset}", fill=(255, 255, 255))
            for dx, said, (cut, whole) in ((4, "before", b), (290, "after", a)):
                draw.text((x + dx, y + 16), f"{said}: {cut} cut, {whole} whole",
                          fill=(255, 140, 120) if cut else (140, 255, 160))
            for i, im in enumerate(was + now):
                sheet.paste(im.resize((138, 245)), (x + 4 + i * 141 + (8 if i > 1 else 0), y + 30))
        sheet.save(out / f"sheet_{k // per + 1}.jpg", quality=80)


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
