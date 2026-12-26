"""The contact sheets and the table of draw_places.py's folder: python -B docs/reviews/rc97-map-2026-12/sheets.py <folder>

Each pair is one place, before and after, its last frame of 6.0 s; the red line is the graphics' floor (y 1090), the
grey box the band the captions stand in."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
from PIL import Image, ImageDraw  # noqa: E402

from src import graphics, safe_zones  # noqa: E402
from src.typography import get_font  # noqa: E402

HERE, W, H, HEAD, ACROSS, PLACES = Path(__file__).parent, 270, 480, 44, 8, 16


def main(folder):
    rows = json.loads((folder / "rows.json").read_text("utf-8"))
    keys = list(dict.fromkeys(k.split("|")[0] for k in rows))
    keys = [k for k in keys if "found" in rows[f"{k}|before"] and "found" in rows.get(f"{k}|after", {})]
    keys.sort(key=lambda k: (not rows[f"{k}|before"]["found"], rows[f"{k}|before"]["country"]))
    floor, band = graphics.get_text_bounds(1080, 1920)[1] / 4, safe_zones.caption_band_top(1080, 1920) / 4
    font = get_font("Montserrat", 15, weight=600)
    for page in range(0, len(keys), PLACES):
        some = keys[page:page + PLACES]
        sheet = Image.new("RGB", (ACROSS * (W + 6), -(-len(some) * 2 // ACROSS) * (H + HEAD)), (250, 250, 248))
        d = ImageDraw.Draw(sheet)
        for n, (key, when) in enumerate((k, w) for k in some for w in ("before", "after")):
            x, y = n % ACROSS * (W + 6), n // ACROSS * (H + HEAD)
            row = rows[f"{key}|{when}"]
            im = Image.open(folder / when / key / "graphic_map.jpg").resize((W, H), Image.Resampling.LANCZOS)
            sheet.paste(im, (x, y + HEAD))
            d.line([(x, y + HEAD + floor), (x + W, y + HEAD + floor)], fill=(230, 60, 60), width=1)
            d.rectangle([x + 30, y + HEAD + band, x + 212, y + HEAD + band + 60], outline=(150, 150, 150))
            d.text((x + 4, y + 4), f"{row['label'][:24]}, {when}", font=font, fill=(20, 20, 20))
            d.text((x + 4, y + 23), "found: " + row["found"][0].replace(" ", "")[:22] if row["found"] else "clear", font=font,
                   fill=(200, 30, 30) if row["found"] else (20, 120, 50))
        sheet.save(HERE / f"sheet_{page // PLACES + 1}.jpg", quality=86)
    plain = lambda names: {k.replace("\n", " ") for k in names}  # noqa: E731
    lines = ["| Place | Country | Words on | Lowest element, before | after | Check before | Check after | Names no longer drawn "
             "| Names now drawn |", "|---|---|---|---|---|---|---|---|---|"]
    for k in keys:
        b, a = rows[f"{k}|before"], rows[f"{k}|after"]
        gone, new = plain(b["names"]) - plain(a["names"]), plain(a["names"]) - plain(b["names"])
        same = b["pin"] == a["pin"] and b["words"] == a["words"] and b["span"] == a["span"]
        lines.append(f"| {b['label']} | {b['country']} | {b['on']}{'' if same else ' (MOVED)'} | {b['low']} | {a['low']} | "
                     f"{'; '.join(b['found']) or 'clear'} | {'; '.join(a['found']) or 'clear'} | {', '.join(sorted(gone))} | "
                     f"{', '.join(sorted(new))} |")
    (HERE / "table.md").write_text("\n".join(lines) + "\n", "utf-8", newline="\n")
    count = {w: sum(bool(rows[f"{k}|{w}"]["found"]) for k in keys) for w in ("before", "after")}
    names = {w: sum(len(rows[f"{k}|{w}"]["water"]) + len(rows[f"{k}|{w}"]["neighbours"]) for k in keys) for w in count}
    print(len(keys), "places; found", count, "names", names, "past the sides", sum(bool(rows[f"{k}|after"]["past_sides"])
          for k in keys), "past the top", sum(bool(rows[f"{k}|after"]["past_top"]) for k in keys))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
