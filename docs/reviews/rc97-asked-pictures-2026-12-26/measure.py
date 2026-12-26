"""How many of the files a fetch takes show what the topic asks to see, before and now, from listings alone: the real
fetch, with every picture download left out. Asks Commons through the project's own client only (its pauses, maxlag,
the 429 hold): at most 40 requests in all, none after the first 429, none without COMMONS_CONTACT. Every answer is
kept in answers.json and never asked for again, so a second run costs nothing it has.

    python docs/reviews/rc97-asked-pictures-2026-12-26/measure.py WORKDIR [topic id ...]
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

TOPICS = ("washington_monument_two_tone", "terracotta_army_bright_weapons", "nefertiti_unfinished_eye",
          "liberty_bell_crack", "abu_simbel_sun", "forbidden_city_ice_road", "t_rex_tiny_arms", "el_castillo_water")
MOST = 40


class Kept:
    """An answer read before."""

    def __init__(self, body: dict):
        self.body = body

    def json(self) -> dict:
        return self.body


def main(work: Path, ids: list[str]) -> int:
    from scripts import fetch_commons_images as fetch
    from src import asked_pictures, commons, config, photo_pool, storyboard
    from src.photo_queries import with_categories
    if not config.COMMONS_CONTACT:
        sys.exit("COMMONS_CONTACT is not set: Wikimedia's User-Agent policy needs a contact; nothing was asked")
    work.mkdir(parents=True, exist_ok=True)
    book = work / "answers.json"
    answers = json.loads(book.read_text(encoding="utf-8")) if book.is_file() else {}
    asked_now, client = [], commons._get

    def get(url, params=None, **k):
        key = json.dumps([url, params], sort_keys=True)
        if key not in answers:
            if commons._searches(params):   # the listings alone are measured
                raise commons.requests.RequestException("no search in this measurement")
            if len(asked_now) >= MOST:
                raise SystemExit(f"STOPPED: {MOST} requests were made")
            asked_now.append(key)
            answers[key] = client(url, params=params, **k).json()
            book.write_text(json.dumps(answers), encoding="utf-8")
        return Kept(answers[key])

    def no_download(url, dest, **k):
        dest.write_bytes(url.encode())
        return 3000, 3000
    commons._get = get
    fetch.download_jpeg, fetch.stored = no_download, lambda dest: dest
    photo_pool.signature = lambda path: {}
    storyboard.generate_storyboard = lambda *a, **k: None
    bank = json.loads((ROOT / "data/topics/topic_bank.json").read_text(encoding="utf-8"))["topics"]
    specs = json.loads((ROOT / "data/topics/image_queries.json").read_text(encoding="utf-8"))
    things, rows = asked_pictures._groups, []
    for topic in [t for tid in ids for t in bank if t["id"] == tid]:
        spec = {**specs[topic["id"]], "museums": False}
        asked = asked_pictures.Asked(topic, with_categories(spec, topic))
        row = {"id": topic["id"], "asked": sorted(asked.things)}
        for name in ("now", "before"):
            start = len(asked_now)
            asked_pictures._groups = things if name == "now" else (lambda text: frozenset())   # nothing is asked
            with tempfile.TemporaryDirectory() as folder:
                try:
                    fetch.fetch_topic(topic, spec, assets_dir=Path(folder))
                except commons.RateLimited as e:
                    print(f"STOPPED by Wikimedia, nothing more is asked: {e}")
                    return 1
                except commons.requests.RequestException as e:
                    print(f"  {topic['id']} ({name}): {e}")
                images = fetch.load_credits(Path(folder) / topic["id"])["images"]
            asked_pictures._groups = things
            row[name] = {"taken": len(images), "requests": len(asked_now) - start,
                         "show": [im["title"] for im in images if asked.told(im)],
                         "others": [im["title"] for im in images if not asked.told(im)]}
        rows.append(row)
        (work / "result.json").write_text(json.dumps(rows, indent=1, ensure_ascii=False), encoding="utf-8")
        print(json.dumps(row, indent=1, ensure_ascii=False))
    print(f"{len(asked_now)} requests made")
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), sys.argv[2:] or list(TOPICS)))
