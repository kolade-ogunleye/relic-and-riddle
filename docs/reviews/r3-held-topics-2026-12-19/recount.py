"""Recount the recorded dry search (dry/<topic>.json) under the current exclusions, offline (review round 1).

No request is sent. Two things can be read from the record without the network:
- each namesake exclusion lists the phrases that matched; one whose phrases are all gone from the topic's current
  `exclude` would now be admitted (its place in the fetcher's order is not recorded);
- each pooled photo's title, checked against the current exclusions (descriptions and categories were not
  recorded, so a phrase that only a description holds is not seen here).

    python recount.py <worktree> [<topic> ...]
"""
import json
import sys
from pathlib import Path


def main(root: Path, topics: list[str]) -> None:
    sys.path.insert(0, str(root))
    from src.credits import normalize   # the checkout's own rule

    here = Path(__file__).resolve().parent
    specs = json.loads((root / "data/topics/image_queries.json").read_text(encoding="utf-8"))
    for topic in topics or sorted(p.stem for p in (here / "dry").glob("*.json")):
        record = json.loads((here / "dry" / f"{topic}.json").read_text(encoding="utf-8"))
        exclude = [normalize(x) for x in specs[topic]["exclude"]]
        readmitted = sorted(title for title, hits in record["excluded"].items()
                            if not any(normalize(h) in exclude for h in hits))
        refused = [(row["photo"], row["title"]) for row in record["taken"]
                   if any(x in normalize(row["title"]) for x in exclude)]
        print(f"{topic}: recorded namesakes {len(record['excluded'])}, still excluded "
              f"{len(record['excluded']) - len(readmitted)}, now admitted {len(readmitted)}; "
              f"pool of {len(record['taken'])}, now refused by title {len(refused)}")
        for title in readmitted:
            print("  now admitted:", title)
        for photo, title in refused:
            print(f"  now refused: photo {photo}, {title}")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(), sys.argv[2:])
