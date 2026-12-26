"""A photograph and its own detail crop in one Reel: how much what the camera shows of the two overlaps (IoU, the largest
over every move of both), on the labelled photographs with one or two heads. Reads the photographs; crops go to OUT.

    python own_crop.py CHECKOUT OUT

alone: the crop cut without regard to the photograph (the first version of rc97). beside: cut while the photograph is on
another beat (picture_coverage.detail_crop's `taken`). Pairs over the limit are refused by the plan gate."""
import json
import sys
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
Image.MAX_IMAGE_PIXELS = None
from src import beat_images, parallax, photo_focus as pf, picture_coverage as pc  # noqa: E402

LABELS = json.loads((HERE / "labels.json").read_text(encoding="utf-8"))
pf._kept = lambda digest: LABELS.get(digest)
pf.can_ask = beat_images.crop_can_ask = lambda: False


def main(root, out):
    rows = []
    for label in LABELS.values():
        photo = root / "assets" / label["photo"]
        if not photo.is_file() or not 1 <= len(label["heads"]) <= 2:
            continue
        shown = parallax.shown_windows(photo, "", "", out / "s.jpg")
        row = [label["photo"]]
        for name, taken in (("alone", ()), ("beside", shown)):
            got = pc.detail_crop(photo, out / name, [], 9 / 16, min_width=600, taken=taken)
            row.append(None if got is None else round(pc.overlap(got[0], "", "", shown), 2))
        row.append(None if got is None else pf.cuts_head(label, got[1]))
        rows.append(row)
    rows.sort(key=lambda r: -(r[1] or 0))
    for name, k in (("alone", 1), ("beside", 2)):
        got = sorted(r[k] for r in rows if r[k] is not None)
        print(f"{name}: {len(got)} crops of {len(rows)} photographs; median {got[len(got) // 2]:.2f}, largest "
              f"{got[-1]:.2f}, over {pc.DETAIL_MAX_IOU}: {sum(v > pc.DETAIL_MAX_IOU for v in got)}")
    print("beside, a head cut:", sum(bool(r[3]) for r in rows))
    for r in rows:
        print("  ", *r)


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
