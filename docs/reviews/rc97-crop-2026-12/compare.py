"""Compares the kept answers of the look at what counts in a photograph (cache/photo_focus.json) with the heads labelled
by eye (labels.json). Reads the two files only: no key, no call, no picture.

    python compare.py CACHE_FILE [--all]        --all lists every compared photograph, not only the ones that differ

Matched by the photographs' bytes. A head is found when an answered head overlaps it by half (IoU). "off" is the
largest distance of an edge, in shares of the picture: the planner was measured with edges up to 0.02 off."""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
FOUND, TOLERATED = 0.5, 0.02


def iou(a, b):
    ix, iy = max(0.0, min(a[2], b[2]) - max(a[0], b[0])), max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - ix * iy
    return ix * iy / union if union > 0 else 0.0


def touches(a, b):
    return min(a[2], b[2]) > max(a[0], b[0]) and min(a[3], b[3]) > max(a[1], b[1])


def compare(label, answer):
    """{"found", "missed", "extra", "off": the worst edge of the found heads, "ignored"}."""
    told = [h["box"] for h in answer.get("heads") or []]
    telling = (answer.get("telling") or {}).get("box")
    ignored = bool(told and telling and not any(touches(h, telling) for h in told))     # photo_focus.of leaves them out
    left = [] if ignored else list(told)
    offs, missed = [], 0
    for head in (h["box"] for h in label["heads"]):
        best = max(left, key=lambda b, head=head: iou(head, b), default=None)
        if best is None or iou(head, best) < FOUND:
            missed += 1
            continue
        left.remove(best)
        offs.append(max(abs(x - y) for x, y in zip(head, best, strict=True)))
    return {"found": len(offs), "missed": missed, "extra": len(left), "off": max(offs, default=0.0), "ignored": ignored}


def main(argv):
    labels = json.loads((HERE / "labels.json").read_text(encoding="utf-8"))
    kept = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
    both = [(label, compare(label, kept[digest])) for digest, label in labels.items()
            if isinstance(kept.get(digest), dict) and "heads" in kept[digest]]
    print(f"{len(both)} of {len(labels)} labelled photographs have a kept answer ({len(kept)} answers in the file)")
    for label, row in both:
        right = not row["missed"] and not row["extra"] and row["off"] <= TOLERATED
        if "--all" in argv or not right:
            note = f"  ({label['crowd']})" if label.get("crowd") else ""
            print(f"  {'ok ' if right else 'DIFFERS'} {label['photo']}: {row['found']} found, {row['missed']} missed, "
                  f"{row['extra']} not labelled, worst edge {row['off']:.3f} off"
                  f"{', heads ignored: none touches the telling part' if row['ignored'] else ''}{note}")
    total = {k: sum(r[k] for _l, r in both) for k in ("found", "missed", "extra")}
    offs = sorted(r["off"] for _l, r in both if r["found"])
    print(f"heads: {total['found']} found, {total['missed']} missed, {total['extra']} not labelled")
    if offs:
        print(f"worst edge per photograph: median {offs[len(offs) // 2]:.3f}, largest {offs[-1]:.3f}; "
              f"{sum(o > TOLERATED for o in offs)} of {len(offs)} over {TOLERATED}")


if __name__ == "__main__":
    if not sys.argv[1:]:
        sys.exit(__doc__)
    main(sys.argv[1:])
