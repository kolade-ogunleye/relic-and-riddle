"""The 9:16 window over old maps, before and after (rc97 map crop). Boxes made by hand stand for the look's answer; the
windows are the pipeline's own (src/parallax.framed). Reads the photographs only.

    python maps.py CHECKOUT OUT.jpg"""
import sys
from pathlib import Path

import cv2
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
Image.MAX_IMAGE_PIXELS = None
from src import parallax, photo_focus as pf  # noqa: E402

ROSE = "compass rose"
P, F, T = "piri_reis_1513_map", "flannan_isle_lighthouse_disappearance", "tunguska_event_1908"


def row(name, *box, **more):
    return {"name": name, "box": [v / 100 for v in box], **more}


def answer(subject, drawing, parts=(), ornaments=(), telling=None):
    return {"map": True, "heads": [], "drawing": row("map", *drawing), "parts": [{**subject, "subject": True}, *parts],
            "ornaments": list(ornaments), "telling": telling or subject}


MAPS = {
    "venice": (P, "02", answer(row("Venice", 47, 27, 82, 60), (1, 1, 99, 98), [row("sea walls", 11, 61, 72, 81)], [
        row(ROSE, 18.5, 43, 31, 60), row(ROSE, 69.5, 15, 80, 28), row(ROSE, 65, 80, 77, 97),
        row("ship", 28, 25, 39, 37), row("ship", 82, 27, 87, 31), row("island town", 76, 50, 86, 67),
        row("island town", 8, 54, 16, 64)])),
    "world": (P, "07", answer(row("South America", 33.5, 50, 46, 77), (9.5, 26.5, 89.5, 89),
                              [row("southern land", 10, 61, 90, 87), row("Africa", 50, 46, 68, 69)])),
    "europe": (P, "12", answer(row("Mediterranean", 15, 42, 88, 80), (0, 0, 100, 97), [row("Britain", 10, 7, 28, 30)], [
        row(ROSE, 70, 5, 78, 17), row(ROSE, 70, 73, 79, 90), row(ROSE, 23, 74, 33, 92),
        row(ROSE, 36, 92, 43, 100), row(ROSE, 47, 88, 55, 100), row(ROSE, 60, 90, 67, 100)])),
    "alexandria": (P, "30", answer(row("Alexandria", 36.5, 36, 76, 62), (6, 12, 93, 95),
                                   [row("lake", 55, 12, 80, 35)], [
        row(ROSE, 29, 75, 39, 93), row("column", 69, 26, 73, 44), row("fort", 54, 67, 60, 77)])),
    "isles": (F, "01", answer(row("Flannan Isles", 60, 38, 82, 77), (3, 2, 96.5, 95.5),
                              [row("western isles", 16, 46, 28, 58), row("Eilean Mor", 61, 38, 72, 47)],
                              [row("title", 37, 4, 54, 25), row("inset", 71, 2, 96.5, 30), row("inset", 3, 2, 20, 27),
                               row("compass rose", 33, 39, 54, 68), row("table", 78, 92, 96, 95.5)])),
    "survey": (F, "02", answer(row("Eilean Mor", 63, 5, 82, 20), (0, 2, 100, 97), [row("western isles", 8, 20, 22, 37)],
                               [row("coast view", 2, 80, 40, 89), row("coast view", 55, 78, 98, 90)])),
    "siberia": (T, "05", answer(row("explosion", 33.5, 10, 70, 44), (11, 1, 90, 95.5),
                                [row("Baikal", 55, 58, 77, 87)])),
}
SHOTS = [("venice", "", "drift_right"), ("alexandria", "", "drift_right"), ("europe", "", "drift_left"),
         ("europe", "Sailors charted Britain first.", "push"), ("world", "", "rise"),
         ("world", "A great southern land closed the ocean.", "drift_right"), ("isles", "", "push"),
         ("siberia", "Trees fell as far as Baikal.", "pull"),
         # small lands on sharp scans: the camera goes closer
         ("isles", "The light stood on Eilean Mor.", "push"), ("survey", "", "drift_left"),
         ("world", "Africa was drawn well.", "pull"), ("venice", "A ship lies in the lagoon.", "push")]
TITLE = "The map that got it wrong"
SIZE = (180, 320)


def main(root, out):
    known = {}
    pf.of = lambda path, ask=True, title="": known.get(Path(path))
    sheet = Image.new("RGB", (4 * (4 * SIZE[0] + 30), -(-len(SHOTS) // 4) * (SIZE[1] + 34)), (28, 28, 28))
    draw = ImageDraw.Draw(sheet)
    for k, (name, line, preset) in enumerate(SHOTS):
        folder, number, told = MAPS[name]
        photo = root / "assets" / folder / f"{number}_commons.jpg"
        rgb = cv2.cvtColor(cv2.imread(str(photo)), cv2.COLOR_BGR2RGB)
        x, y = (k % 4) * (4 * SIZE[0] + 30), (k // 4) * (SIZE[1] + 34)
        draw.text((x + 4, y + 3), f"{name}: {line or 'by the title'}", fill=(255, 255, 255))
        for n, focus in enumerate((None, told)):
            known[photo] = focus
            _box, view = parallax.framed(photo, line, TITLE, preset, 0, lambda: None)
            _rgb, _area, rest, zoom, pan = parallax._today(photo, preset)
            ends = [view["start"], view["end"]] if view else parallax.today_ends(rest, zoom, pan)
            draw.text((x + 4 + n * (2 * SIZE[0] + 10), y + 16),
                      "after: " + view["name"] if view else "before: the middle", fill=(150, 255, 160) if n else (255, 170, 140))
            for e, window in enumerate(ends):
                shot = Image.fromarray(rgb).crop(tuple(round(v) for v in window)).resize(SIZE, Image.LANCZOS)
                ImageDraw.Draw(shot).line((0, SIZE[1] * 1130 / 1920, SIZE[0], SIZE[1] * 1130 / 1920), fill=(255, 220, 0))
                sheet.paste(shot, (x + 4 + n * (2 * SIZE[0] + 10) + e * (SIZE[0] + 2), y + 30))
            if view:
                w, h = rgb.shape[1], rgb.shape[0]
                part = [v * s for v, s in zip(next(p["box"] for p in told["parts"] + told["ornaments"]
                                                   if p["name"] == view["name"]), (w, h, w, h), strict=True)]
                along = (ends[1][0] - ends[0][0]) / (ends[0][2] - ends[0][0])
                foot = max((part[3] - e[1]) / (e[3] - e[1]) for e in ends)
                fill = max((part[2] - part[0]) / (e[2] - e[0]) for e in ends)
                print(f"{name:11}{preset:12}{view['name']:16} width {(ends[0][2] - ends[0][0]) / w:.2f} of the sheet, "
                      f"land shown {pf._share(part, ends[0]):.2f} -> {pf._share(part, ends[1]):.2f}, "
                      f"ornaments cut {view['cuts']}, travel {along:+.2f}, "
                      f"source px a frame px {min(e[2] - e[0] for e in ends) / 1080:.2f}, "
                      f"land {fill:.2f} of the frame wide, {'UNDER' if foot > 1130 / 1920 else 'above'} the captions")
    sheet.save(out, quality=85)


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
