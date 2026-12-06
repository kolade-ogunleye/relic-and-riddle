"""Bait phrases in every dev run's copy (read-only): before (as stored) and after (strip_bait)."""
import json, sys, glob, os
sys.path.insert(0, sys.argv[2])
from src.bait_check import ask_allowed, bait_findings, strip_bait
out = sys.argv[1]
DISPLAY = {"heading", "kicker", "line1", "line2", "eyebrow", "tagline"}
def fields(s, comp):
    yield "title", s.get("title"), True
    for k in ("caption", "carousel_caption", "first_comment", "share_line"):
        yield k, s.get(k), True
    yield "poll", (s.get("poll") or {}).get("question"), True
    for i, c in enumerate(s.get("carousel_slides") or [], 1):
        yield f"carousel slide {i} heading", c.get("heading"), False
        yield f"carousel slide {i} body", c.get("body"), True
    for i, c in enumerate(s.get("story_slides") or [], 1):
        for k in ("kicker", "line1", "line2"):
            yield f"story slide {i} {k}", c.get(k), False
        yield f"story slide {i} body", c.get("body"), True
    th = s.get("thumbnail") or {}
    for k in ("eyebrow", "line1", "line2", "tagline"):
        yield f"cover {k}", th.get(k), False
    for k, v in ((comp or {}).get("platforms") or {}).items():
        yield f"companion {k}", v.get("caption") or v.get("description"), True
runs = before = after = 0
rows = []
for d in sorted(glob.glob(os.path.join(out, "run_*"))):
    p = os.path.join(d, "verified_script.json")
    if not os.path.isfile(p):
        continue
    runs += 1
    s = json.load(open(p, encoding="utf-8"))
    cp = os.path.join(d, "companion_posting.json")
    comp = json.load(open(cp, encoding="utf-8")) if os.path.isfile(cp) and len(sys.argv) < 4 else None
    for name, text, shout in fields(s, comp):
        if not text:
            continue
        f = bait_findings(text, shout)
        if f:
            stripped, left = strip_bait(text, shout)
            if name == "share_line" and not ask_allowed("instagram"):
                left = []   # normalize_copy drops the writer's share line (operator ruling 2026-12-05)
            if name.startswith("companion youtube"):
                left = strip_bait(text, shout, "youtube")[1]
            before += len(f); after += len(left)
            rows.append((os.path.basename(d), name, [x.phrase + " (" + x.kind + ")" for x in f], [x.phrase for x in left]))
print(f"runs {runs}  bait findings before {before}  after strip {after}")
for r in rows:
    print(" ", r[0][:44], "|", r[1], "|", r[2], "| left:", r[3])
