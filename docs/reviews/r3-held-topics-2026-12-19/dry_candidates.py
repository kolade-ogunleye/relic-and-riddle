"""Dry photo search for the eight r3-held-topics topics, in two steps (run from the worktree's root).

`search <worktree> <topic> [target]`: the fetcher's own first pass (scripts/fetch_commons_images.py: query_plan, the
graded and plain Commons searches, candidates, best_first, the namesake rule, interleave), open licences first and
then CC BY-SA, without downloading anything. It records the pool the fetcher would take (its first `target` admitted
files, in its own order) in <worktree>/assets/_r3_dry/<topic>/dry.json (copied here as dry/<topic>.json).

`thumbs <worktree> <topic>`: that pool as Wikimedia's 330 px thumbnails, one every 30 s or more; the first 429 stops
the step (its Retry-After is printed), with no retry and no other client.

Both steps refuse to run without COMMONS_CONTACT (review round 1, 2026-12-19): Wikimedia's User-Agent policy asks
every automated client for a way to contact its operator. The 2026-12-19 run had none (a worktree has no `.env`),
which did not follow the policy; later fetches go through the development bot, with its contact.
"""
import json
import sys
import time
from pathlib import Path
from urllib.parse import quote, unquote

import requests

STEP, ROOT, TOPIC = sys.argv[1], Path(sys.argv[2]).resolve(), sys.argv[3]
sys.path.insert(0, str(ROOT))

FOLDER = ROOT / "assets/_r3_dry" / TOPIC


def require_contact() -> None:
    from src import config
    if not config.COMMONS_CONTACT:
        sys.exit("COMMONS_CONTACT is not set: Wikimedia's User-Agent policy needs a contact; nothing was sent")


def thumb_url(url: str) -> str:
    path = url.split("?")[0]
    name = unquote(path.rsplit("/", 1)[-1])
    if "/thumb/" in path:   # the fetcher's 2880 px rendition of a file over 35 MB
        return path.rsplit("/", 1)[0] + "/330px-" + quote(name.split("px-", 1)[-1])
    return path.replace("/wikipedia/commons/", "/wikipedia/commons/thumb/", 1) + "/330px-" + quote(name)


def search_step(target: int) -> None:
    from scripts.fetch_commons_images import interleave
    from src.commons import best_first, candidates, search, search_graded
    from src.credits import is_share_alike, normalize
    from src.photo_queries import query_plan, require_identity

    spec = json.loads((ROOT / "data/topics/image_queries.json").read_text(encoding="utf-8"))[TOPIC]
    queries, keyword_names, anchor = query_plan(spec)
    require_identity(spec, anchor)
    keywords = [normalize(k) for k in keyword_names]
    exclude = [normalize(x) for x in spec.get("exclude", [])]

    def namesake(cand):
        text = normalize(" ".join([cand.get("title", ""), cand.get("description", "")] + cand.get("categories", [])))
        return [x for x in exclude if x in text]

    results, raw = {}, set()
    for q in queries:
        seen, found = set(), []
        for p in search_graded(q) + search(q):
            if p["title"] not in seen:
                seen.add(p["title"])
                found.append(p)
        results[q], raw = found, raw | seen
    pools, excluded = [], {}
    for allow_sa in (False, True):
        ranked = interleave([best_first(list(candidates(results[q], keywords, allow_sa)), keywords, None)
                             for q in queries])
        pool, seen = [], set()
        for cand in ranked:
            if cand["title"] in seen or cand["relevance"] <= 0:
                continue
            hit = namesake(cand)
            if hit:
                excluded[cand["title"]] = hit
                continue
            seen.add(cand["title"])
            pool.append(cand)
        pools.append(pool)
    open_titles = {c["title"] for c in pools[0]}
    sa_extra = [c for c in pools[1] if c["title"] not in open_titles and is_share_alike(c.get("license", ""))]
    take = (pools[0] + sa_extra)[:target]
    FOLDER.mkdir(parents=True, exist_ok=True)
    summary = {"topic": TOPIC, "queries": queries, "commons_results": len(raw), "admitted_open": len(pools[0]),
               "admitted_share_alike_extra": len(sa_extra), "excluded_as_namesake": len(excluded),
               "excluded": excluded,
               "taken": [{"photo": n, "title": c["title"], "author": c.get("artist", ""),
                          "license": c.get("license", ""), "width": c["width"], "height": c["height"],
                          "relevance": c["relevance"], "source_url": c.get("source_url", ""),
                          "thumb": thumb_url(c["download_url"])} for n, c in enumerate(take, 1)]}
    (FOLDER / "dry.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1) + "\n", encoding="utf-8",
                                     newline="\n")
    print(TOPIC, "results", len(raw), "open", len(pools[0]), "sa+", len(sa_extra), "namesake", len(excluded),
          "taken", len(take))


def thumbs_step() -> None:
    from src import commons

    summary = json.loads((FOLDER / "dry.json").read_text(encoding="utf-8"))
    got = refused = 0
    cap = len(summary["taken"]) if TOPIC == "lalibela" else 12   # the whole Lalibela set is checked by eye
    for row in summary["taken"][:cap]:
        dest = FOLDER / f"{row['photo']:02d}.jpg"
        if dest.is_file():
            got += 1
            continue
        time.sleep(30.0)
        resp = requests.get(row["thumb"], headers=commons.headers_for(row["thumb"]), timeout=30)
        if resp.status_code == 429:   # Wikimedia's limit: stop here, never retry or switch client
            print(TOPIC, "thumbs", got, "of", cap, "stopped: 429, Retry-After", resp.headers.get("Retry-After"))
            return
        if resp.ok:
            dest.write_bytes(resp.content)
            got += 1
        else:
            refused += 1
    print(TOPIC, "thumbs", got, "of", cap, "refused", refused)


require_contact()
if STEP == "search":
    search_step(int(sys.argv[4]) if len(sys.argv) > 4 else 20)
else:
    thumbs_step()
