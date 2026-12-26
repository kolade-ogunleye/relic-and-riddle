"""Draws the Reel's map for every place of the topic bank (tests/fixtures/rc92_map_places.json) and a few more at
6.0 s, the drawing's designed length and the hardest of the usual ones (the names ride out for longest), and writes each
map's last frame with what the video check's own rule (src/caption_band.recorded) says of it. Every place is drawn twice:
"before" with rc96's rule for the names (clear of the captions' band while at rest), "after" as the code now is. The
framing and the words are the same in both (map_card.chosen is untouched). Run from the repository root:

    python -B docs/reviews/rc97-map-2026-12/draw_places.py <folder> [name ...]    (places already in its rows.json are kept)
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
from src import beat_cues, caption_band, graphics, map_card, safe_zones  # noqa: E402

MORE = {  # tall, wide, island and southern countries the bank has no place in
    "x_uluru": ("Uluru", -25.3444, 131.0369, "Australia", "Northern Territory"),
    "x_milford": ("Milford Sound", -44.6717, 167.9256, "New Zealand", "Southland"),
    "x_urnes": ("Urnes Stave Church", 61.2981, 7.3225, "Norway", "Vestland"),
    "x_himeji": ("Himeji Castle", 34.8394, 134.6939, "Japan", "Himeji"),
    "x_hue": ("Imperial City of Hue", 16.4698, 107.5786, "Vietnam", "Hue"),
    "x_paine": ("Torres del Paine", -51.0, -73.1, "Chile", "Magallanes"),
    "x_sigiriya": ("Sigiriya", 7.957, 80.7603, "Sri Lanka", "Central Province"),
    "x_robben": ("Robben Island", -33.8067, 18.3662, "South Africa", "Cape Town"),
    "x_timbuktu": ("Timbuktu", 16.7666, -3.0026, "Mali", "Tombouctou"),
    "x_brasilia": ("Brasilia", -15.7975, -47.8919, "Brazil", "Federal District"),
    "x_kourion": ("Kourion", 34.6644, 32.8878, "Cyprus", "Limassol"),
    "x_socotra": ("Socotra", 12.4634, 53.8237, "Yemen", "Socotra"),
}


def main(out, only):
    places = dict(json.loads(Path("tests/fixtures/rc92_map_places.json").read_text("utf-8")))
    for key, (label, lat, lon, country, region) in MORE.items():
        places[key] = {"label": label, "lat": lat, "lon": lon, "country": country, "region": region}
    graphics.graded_frame = lambda *a, **k: None
    floor = graphics.get_text_bounds(1080, 1920)[1]
    left, top, right, _ = graphics.map_text_box(1080, 1920)
    kept = out / "rows.json"
    rows = json.loads(kept.read_text("utf-8")) if kept.is_file() else {}
    made_once, rule = {}, map_card.under_names
    choose = map_card.chosen

    def once(*a):
        key = repr((a[0], a[1], a[2], a[3], a[7]))
        if key not in made_once:
            made_once.clear()
            made_once[key] = choose(*a)
        return made_once[key]
    map_card.chosen = once

    def rc96(pin, end, air, width, height):
        return 0.0, float(safe_zones.caption_band_top(width, height)), float(width), float(height)
    for key in only or sorted(places):
        if f"{key}|after" in rows:
            continue
        place = {"matched": "name", "approximate": False, **places[key]}
        for when, seconds in (("before", 6.0), ("after", 6.0)):
            map_card.under_names = rc96 if when == "before" else rule
            clip = out / when / key / "graphic_map.mp4"
            began = time.perf_counter()
            with graphics.resting_only(), graphics.poster_only(), \
                    beat_cues.drawing(beat_cues.Plan(beat_cues.Beat(seconds))):
                try:
                    made = graphics.render_map(dict(place), clip)
                except graphics.LayoutError as e:
                    made, rows[f"{key}|{when}"] = None, {"refused": str(e)}
            if made is None:
                continue
            layout = json.loads(Path(f"{clip}.layout.json").read_text("utf-8"))
            drawn = json.loads(Path(f"{clip}.contrast.json").read_text("utf-8"))["elements"]
            names = [e for e in drawn if e["name"] not in ("place", "region")]
            found = caption_band.recorded(clip, floor)
            rows[f"{key}|{when}"] = {
                "label": place["label"], "country": place["country"], "on": layout["on"], "span": layout["span_close"],
                "pin": layout["anchor"], "words": layout["label_box"], "water": layout["water"],
                "neighbours": layout["neighbours"], "names": {e["text"]: e["box"] for e in names},
                "low": max([e["box"][3] for e in drawn]), "found": [f"{f.name} y {f.bottom}" for f in found],
                "past_sides": [e["text"] for e in names if e["box"][0] < left - 4 or e["box"][2] > right + 4],
                "past_top": [e["text"] for e in names if e["box"][1] < top - 4],
                "took_s": round(time.perf_counter() - began, 1)}
            print(key, when, rows[f"{key}|{when}"]["found"], rows[f"{key}|{when}"]["took_s"], flush=True)
            (out / "rows.json").write_text(json.dumps(rows, indent=1, ensure_ascii=False), "utf-8", newline="\n")


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2:])
