"""Re-check stored Wikidata life-term bases under the fixed rules (review RC-SOURCES S-1 and R2-1). READ-ONLY.

A photo admitted before 2026-12-07 on a `wikidata-p570:<QID>:<year>` basis may have been judged on its Commons Credit
link (a collection, a collector or a depicted person, not the author), on its first P170 creator only, or on its
Artist link after the creator lookup failed. The posting checks do not re-derive a stored basis
(image_rights.recorded_basis_ok), so this script re-judges each one before a release's first posting run:

  - it scans every *.json file under each ROOT given (assets/<topic>/credits.json and any other stored record) for
    records whose worldwide_basis.source_life_term starts with "wikidata-p570:";
  - for each, it reads the file's Commons page (imageinfo, templates, page id) and judges its authors as the
    pipeline now does: a recorded QID, else every P170 creator, else the Artist field's links (never Credit); every
    author must have died more than 70 years ago; an unknown author refuses the file; a lookup that fails is
    "could not check";
  - it prints one line per record (file, stored basis, verdict, reason) and a count.

It never writes: files are only opened for reading, and the Wikimedia calls are GET reads through src/commons._get
(the contact User-Agent, maxlag, Retry-After, one request at a time). Give the roots explicitly; there is no default.

    python scripts/recheck_pd_bases.py <pool root> [<pool root> ...]

Exit 0 when every basis re-checks ok (or none was found), 1 when any would be refused or could not be checked.
"""

import argparse
import json
import sys
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

PREFIX = "wikidata-p570:"
OK, REFUSED, UNCHECKED = "ok", "would be refused", "could not check"


def stored_records(roots) -> Iterator[tuple[Path, dict]]:
    """(json file, record) for every record under `roots` carrying a stored Wikidata life-term basis. Read only."""
    for root in roots:
        root = Path(root)
        files = [root] if root.is_file() else sorted(root.rglob("*.json"))
        for path in files:
            try:
                with open(path, encoding="utf-8") as f:   # read only
                    data = json.load(f)
            except (OSError, ValueError):
                continue
            yield from ((path, rec) for rec in _walk(data))


def _walk(node) -> Iterator[dict]:
    if isinstance(node, dict):
        basis = node.get("worldwide_basis")
        if isinstance(basis, dict) and str(basis.get("source_life_term") or "").startswith(PREFIX):
            yield node
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from _walk(value)


def commons_page(title: str) -> dict | None:
    """The Commons file page's API record (page id, templates, imageinfo with extmetadata), None when missing.
    Raises image_rights.LookupFailed when the lookup does not answer."""
    import requests

    from src import commons
    from src.image_rights import LookupFailed
    try:
        response = commons._get(commons.API, params={
            "action": "query", "format": "json", "titles": title, "prop": "imageinfo|templates|categories",
            "iiprop": "extmetadata", "tllimit": "max", "cllimit": "max"}, timeout=30, max_wait=60)
        pages = list(((response.json() or {}).get("query") or {}).get("pages", {}).values())
    except (requests.RequestException, ValueError, AttributeError) as e:
        raise LookupFailed(f"Commons page lookup for {title} failed ({e})") from e
    return next((p for p in pages if isinstance(p, dict) and p.get("ns") == 6 and "missing" not in p), None)


def recheck(record: dict) -> tuple[str, str]:
    """(verdict, reason) for one stored record under the fixed rules."""
    from src.credits import commons_file_title
    from src.image_rights import LookupFailed, author_qids_from_meta, judge_authors
    basis = record.get("worldwide_basis") or {}
    stored = str(basis.get("source_life_term") or "")
    title = commons_file_title(record.get("source_url")) or commons_file_title(basis.get("evidence"))
    if not title:
        return UNCHECKED, "no Commons file page recorded for it"
    try:
        page = commons_page(title)
    except LookupFailed as e:
        return UNCHECKED, str(e)
    if page is None:
        return UNCHECKED, f"{title} is not on Commons any more"
    meta = ((page.get("imageinfo") or [{}])[0] or {}).get("extmetadata") or {}
    try:
        authors = author_qids_from_meta(meta, page, strict=True)
    except LookupFailed as e:
        return UNCHECKED, str(e)
    verdict, term, reason = judge_authors(authors)
    if verdict == "ok":
        return OK, reason if term == stored else f"{reason}; the basis now names {term}"
    return (REFUSED if verdict == "refused" else UNCHECKED), reason


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("roots", nargs="+", type=Path, help="pool roots (or single JSON files) to scan; read only")
    args = parser.parse_args(argv)
    counts = {OK: 0, REFUSED: 0, UNCHECKED: 0}
    for path, record in stored_records(args.roots):
        verdict, reason = recheck(record)
        counts[verdict] += 1
        name = record.get("file") or record.get("title") or record.get("source_url") or "?"
        print(f"{path} | {name} | {record['worldwide_basis']['source_life_term']} | {verdict} | {reason}")
    print(f"Checked {sum(counts.values())}: " + ", ".join(f"{n} {v}" for v, n in counts.items()))
    return 0 if not counts[REFUSED] and not counts[UNCHECKED] else 1


if __name__ == "__main__":
    sys.exit(main())
