"""Seed the anniversary calendar (src/anniversaries.py) into data/topics/topic_bank.json.

For each bank topic with a Wikidata item it reads the item's day-precision dates (one wbgetentities call per 50
items, the labels of its significant events, and the plain text of the item's English Wikipedia article for the
topics that have a Wikidata date), one request at a time through src.commons._get (the Wikimedia contact header,
maxlag with a waiting retry, Retry-After honoured). It reads the topic's fact sheet (data/fact_sheets) offline. Each
date becomes a record by anniversaries.reconcile: verified only against its source, a conflict recorded and never
used, heritage listings excluded.

The answers it read are written to --record, with each date statement's references (reference URL, stated in,
imported from) and the labels of the works they cite: Wikidata counts as a second source only through a reference
outside Wikimedia (lander ruling N1). `--offline` rebuilds from that record without any network call;
`--fetch-references` adds the references to a record made before they were kept (one wbgetentities call for the
items with a date, one for the cited works' labels, same etiquette) and rebuilds. A record's `event`, `use` and
`note` are curation: a re-run keeps them for the same date.

    python scripts/seed_anniversaries.py --record docs/reviews/rel-anniv-2026-12-05/wikimedia_answers.json \
        --report docs/reviews/rel-anniv-2026-12-05/counts.json [--offline | --fetch-references] [--dry-run]
"""
import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

BANK = ROOT / "data/topics/topic_bank.json"
SNAPSHOT = ROOT / "data/topics/wikidata_snapshot.json"
# QF-73's eight topics: their Wikidata items, verified by the row owner from the item and UNESCO pages.
IDENTITIES = ROOT / "docs/reviews/quality-fixes-2026-11/QF-73/photo_search_identities.json"
FACT_SHEETS = ROOT / "data/fact_sheets"
WIKIDATA_API = "https://www.wikidata.org/w/api.php"
WIKIPEDIA_API = "https://en.wikipedia.org/w/api.php"
MAXLAG = 30   # read-only; the replica lag sat above 5 s all day on 2026-12-05 (maxlag=5 refused for 4 min)
CURATED = ("event", "use", "note", "outside_sources")   # hand curation a re-run keeps for the same date


def qids(bank: dict) -> dict:
    """{topic id: QID} from the recorded Wikidata snapshot, then the QF-73 identities."""
    out = {}
    snap = json.loads(SNAPSHOT.read_text(encoding="utf-8")).get("topics") or {}
    for tid, entry in snap.items():
        ids = str((entry.get("request") or {}).get("ids") or "")
        if ids.startswith("Q") and "|" not in ids:
            out[tid] = ids
    if IDENTITIES.is_file():
        for rec in json.loads(IDENTITIES.read_text(encoding="utf-8")).get("records") or []:
            out.setdefault(rec["topic"], rec["qid"])
    known = {t["id"] for t in bank["topics"]}
    return {tid: q for tid, q in out.items() if tid in known}


def fact_sheet(tid: str) -> dict:
    path = FACT_SHEETS / f"{tid}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def _api(url: str, params: dict) -> dict:
    from src.commons import _get
    resp = _get(url, params={**params, "format": "json", "maxlag": MAXLAG}, timeout=60, max_wait=300)
    return resp.json()


def fetch(bank: dict) -> dict:
    """The answers the seeding reads: {"entities": {...}, "event_labels": {...}, "articles": {title: text}}."""
    from src.anniversaries import wikidata_candidates
    items = sorted(set(qids(bank).values()))
    entities = {}
    for start in range(0, len(items), 50):
        answer = _api(WIKIDATA_API, {"action": "wbgetentities", "ids": "|".join(items[start:start + 50]),
                                     "props": "labels|claims|sitelinks", "languages": "en", "sitefilter": "enwiki"})
        entities.update(answer.get("entities") or {})
    targets = sorted({((s.get("mainsnak") or {}).get("datavalue") or {}).get("value", {}).get("id", "")
                      for e in entities.values() for s in (e.get("claims") or {}).get("P793") or []} - {""})
    labels = _labels(targets + _cited_works(entities))
    work_sites = _work_sites(_cited_works(entities))
    articles = {}
    for _qid, entity in sorted(entities.items()):
        title = ((entity.get("sitelinks") or {}).get("enwiki") or {}).get("title")
        if title and wikidata_candidates(entity, labels)["candidates"]:
            answer = _api(WIKIPEDIA_API, {"action": "query", "prop": "extracts", "explaintext": 1, "titles": title,
                                          "redirects": 1, "formatversion": 2})
            pages = (answer.get("query") or {}).get("pages") or []
            articles[title] = pages[0].get("extract", "") if pages else ""
    return {"entities": entities, "event_labels": labels, "articles": articles, "work_sites": work_sites}


def _labels(qids_: list) -> dict:
    labels = {}
    targets = sorted(set(qids_))
    for start in range(0, len(targets), 50):
        answer = _api(WIKIDATA_API, {"action": "wbgetentities", "ids": "|".join(targets[start:start + 50]),
                                     "props": "labels", "languages": "en"})
        labels.update({q: ((e.get("labels") or {}).get("en") or {}).get("value", q)
                       for q, e in (answer.get("entities") or {}).items()})
    return labels


def _work_sites(qids_: list) -> dict:
    """{cited work: its official website (P856)}: the key a stated-in reference counts under (R3-1)."""
    sites = {}
    targets = sorted(set(qids_))
    for start in range(0, len(targets), 50):
        answer = _api(WIKIDATA_API, {"action": "wbgetentities", "ids": "|".join(targets[start:start + 50]),
                                     "props": "claims"})
        for q, e in (answer.get("entities") or {}).items():
            for st in (e.get("claims") or {}).get("P856") or []:
                value = ((st.get("mainsnak") or {}).get("datavalue") or {}).get("value")
                if isinstance(value, str) and st.get("rank") != "deprecated":
                    sites.setdefault(q, value)
    return sites


def _cited_works(entities: dict) -> list:
    """The stated-in (P248) items the date statements' references cite."""
    from src.anniversaries import STATED_IN
    return sorted({((snak.get("datavalue") or {}).get("value") or {}).get("id", "")
                   for e in entities.values() for statements in (e.get("claims") or {}).values()
                   for st in statements for ref in st.get("references") or []
                   for snak in (ref.get("snaks") or {}).get(STATED_IN) or []} - {""})


def fetch_references(answers: dict) -> dict:
    """The record with the references of every item that has a date (re-read: the record before round 3 kept none)."""
    from src.anniversaries import wikidata_candidates
    dated = sorted(q for q, e in answers["entities"].items()
                   if any(wikidata_candidates(e, answers.get("event_labels")).values()))
    fresh = {}
    for start in range(0, len(dated), 50):
        answer = _api(WIKIDATA_API, {"action": "wbgetentities", "ids": "|".join(dated[start:start + 50]),
                                     "props": "claims"})
        fresh.update(answer.get("entities") or {})
    entities = dict(answers["entities"])
    for q, e in fresh.items():
        entities[q] = dict(entities.get(q) or {}, claims=e.get("claims") or {})
    labels = dict(answers.get("event_labels") or {})
    labels.update(_labels([q for q in _cited_works(entities) if q not in labels]))
    sites = dict(answers.get("work_sites") or {})
    sites.update(_work_sites([q for q in _cited_works(entities) if q not in sites]))
    return _trim(dict(answers, entities=entities, event_labels=labels, work_sites=sites))


def _trim(answers: dict) -> dict:
    """The record keeps what the seeding used: labels, sitelinks and the statements it reads (event dates, heritage
    designations, significant events) with only the reference snaks that name a source (reference URL, stated in,
    imported from), and of each article only the paragraphs that write out a full date (all the verification reads)."""
    import re
    from src.anniversaries import EVENT_PROPERTIES, HERITAGE_PROPERTY, REFERENCE_URL, SIGNIFICANT_EVENT, STATED_IN, \
        dates_in
    read = {*EVENT_PROPERTIES, HERITAGE_PROPERTY, SIGNIFICANT_EVENT}
    cite = (REFERENCE_URL, STATED_IN, "P143")

    def statement(st):
        kept = {k: v for k, v in st.items() if k in ("mainsnak", "qualifiers", "rank")}
        if "references" in st:
            kept["references"] = [{"snaks": {p: v for p, v in (r.get("snaks") or {}).items() if p in cite}}
                                  for r in st["references"]]
        return kept
    keep = {}
    for qid, e in answers["entities"].items():
        claims = {p: [statement(st) for st in s]
                  for p, s in (e.get("claims") or {}).items() if p in read and '"time"' in json.dumps(s)}
        keep[qid] = {"id": e.get("id"), "labels": e.get("labels"), "sitelinks": e.get("sitelinks"), "claims": claims}
    articles = {title: "\n".join(s for s in re.split(r"\n+", text) if dates_in(s) or dates_in(s, uncertain=True))
                for title, text in answers["articles"].items()}
    out: dict[str, Any] = dict(answers, entities=keep, articles=articles)
    if any("references" in st for e in keep.values() for s in e["claims"].values() for st in s):
        out["references_read"] = True
    return out


def build(bank: dict, answers: dict) -> tuple[dict, dict]:
    """(the bank with each topic's `anniversaries`, the counts)."""
    from src.anniversaries import fact_sheet_candidates, reconcile, usable, wikidata_candidates
    ids = qids(bank)
    counts = {"topics": len(bank["topics"]), "with_qid": 0, "wikidata_day_dates": 0, "heritage_excluded": 0,
              "julian_skipped": 0, "per_topic": {}}
    for topic in bank["topics"]:
        tid = topic["id"]
        entity = answers["entities"].get(ids.get(tid, ""), {})
        found = wikidata_candidates(entity, answers.get("event_labels"), answers.get("work_sites")) if entity else \
            {"candidates": [], "heritage": [], "skipped": []}
        counts["with_qid"] += bool(entity)
        counts["wikidata_day_dates"] += len(found["candidates"])
        counts["heritage_excluded"] += len(found["heritage"])
        counts["julian_skipped"] += len(found["skipped"])
        title = ((entity.get("sitelinks") or {}).get("enwiki") or {}).get("title", "")
        article_url = f"https://en.wikipedia.org/wiki/{title.replace(' ', '_')}" if title else ""
        old = {(r.get("month_day"), r.get("year")): r for r in topic.get("anniversaries") or []}
        outside = {(year, int(md[:2]), int(md[3:])): r["outside_sources"] for (md, year), r in old.items()
                   if r.get("outside_sources")}   # curated, checked by a person: kept and counted (round 4)
        records = reconcile(found["candidates"], fact_sheet_candidates(fact_sheet(tid)),
                            answers.get("articles", {}).get(title, ""), article_url, outside)
        for r in records:
            r.update({k: old[(r["month_day"], r["year"])][k] for k in CURATED
                      if k in old.get((r["month_day"], r["year"]), {})})
        if records:
            topic["anniversaries"] = records
        else:
            topic.pop("anniversaries", None)
        if records or found["heritage"]:
            counts["per_topic"][tid] = {
                "records": len(records), "verified": sum(usable(r) for r in records),
                "reel": sum(usable(r) and r["use"] == "reel" for r in records),
                "conflicts": [f"{r['month_day']} {r['year']}: {r['conflict']}" for r in records if r["conflict"]],
                "unverified": [f"{r['month_day']} {r['year']}: {r['how']}" for r in records
                               if not r["verified"] and not r["conflict"]],
                "heritage_excluded": len(found["heritage"])}
    every = [r for t in bank["topics"] for r in t.get("anniversaries") or []]
    counts.update({
        "records": len(every), "usable": sum(map(usable, every)),
        "usable_reel": sum(usable(r) and r["use"] == "reel" for r in every),
        "usable_text_only": sum(usable(r) and r["use"] == "text" for r in every),
        "conflicts": sum(bool(r["conflict"]) for r in every),
        "unverified": sum(not r["verified"] and not r["conflict"] for r in every),
        "topics_with_usable": sum(any(map(usable, t.get("anniversaries") or [])) for t in bank["topics"]),
        "usable_per_year_non_leap": sum(usable(r) and r["month_day"] != "02-29" for r in every),
    })
    return bank, counts


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("--record", type=Path, required=True, help="the Wikimedia answers read (written, or read "
                                                                   "with --offline)")
    parser.add_argument("--report", type=Path, help="write the counts here")
    parser.add_argument("--offline", action="store_true", help="rebuild from --record, no network")
    parser.add_argument("--fetch-references", action="store_true",
                        help="add the date statements' references to --record (network), then rebuild")
    parser.add_argument("--dry-run", action="store_true", help="do not write the bank")
    args = parser.parse_args(argv)
    bank = json.loads(BANK.read_text(encoding="utf-8"))
    if args.offline or args.fetch_references:
        answers = json.loads(args.record.read_text(encoding="utf-8"))
        if args.fetch_references:
            answers = fetch_references(answers)
            args.record.write_text(json.dumps(answers, indent=1, ensure_ascii=False, sort_keys=True) + "\n",
                                   encoding="utf-8", newline="\n")
        elif not answers.get("references_read"):
            raise SystemExit("The record has no statement references (made before round 3): run --fetch-references.")
    else:
        answers = _trim(fetch(bank))
        args.record.parent.mkdir(parents=True, exist_ok=True)
        args.record.write_text(json.dumps(answers, indent=1, ensure_ascii=False, sort_keys=True) + "\n",
                               encoding="utf-8", newline="\n")
    bank, counts = build(bank, answers)
    if not args.dry_run:
        BANK.write_text(json.dumps(bank, indent=2, ensure_ascii=False), encoding="utf-8", newline="\n")
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(counts, indent=1, ensure_ascii=False) + "\n", encoding="utf-8",
                               newline="\n")
    print(json.dumps({k: v for k, v in counts.items() if k != "per_topic"}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
