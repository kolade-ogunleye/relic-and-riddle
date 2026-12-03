"""newfail.py: per palette, the 'under 4.5:1 after a platform re-encode' elements per Gol slide (IG then FB, in the
render log's order) at base, round 4 and round 5; NEW = an element round 5 logs where base does not.

    python newfail.py <the stream's scratch folder>   (it holds r3/, r4/ and r5/)"""
import re
import sys
S = sys.argv[1].rstrip("/\\") + "/"
RX = re.compile(r"(carousel_slide_\d+)\.jpg: under 4\.5:1 after a platform re-encode: \[(.*)\]")
def read(path):
    out, seen = {}, {}
    for line in open(path, encoding="utf-8", errors="replace"):
        m = RX.search(line)
        if not m:
            continue
        k = m.group(1); seen[k] = seen.get(k, 0) + 1
        surf = ("IG", "FB", "IG2", "FB2", "x5", "x6")[seen[k] - 1]
        out[(surf, k)] = {x.strip(" '") for x in m.group(2).split(",")}
    return out
for b in ("default", "second", "second-colours"):
    base = read(S + f"r3/final_base_{b}/render.log"); r4 = read(S + f"r4/final_r4_{b}/render.log")
    r5 = read(S + f"r5/final_r5_{b}/render.log")
    new = {k: sorted(v - base.get(k, set())) for k, v in r5.items() if v - base.get(k, set())}
    new4 = {k: sorted(v - base.get(k, set())) for k, v in r4.items() if v - base.get(k, set())}
    gone = {k: sorted(v - r5.get(k, set())) for k, v in base.items() if v - r5.get(k, set())}
    print(b, "| new vs base, round 4:", new4, "| round 5:", new, "| base's gone at round 5:", gone)
