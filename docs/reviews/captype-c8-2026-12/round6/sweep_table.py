"""sweep_table.py <probe dir>...: every accent plate's 24-offset platform sweep (0-23 px): min, offsets under 4.5."""
import json, sys
from pathlib import Path
for d in sys.argv[1:]:
    data = json.loads((Path(d) / "probe.json").read_text(encoding="utf-8"))
    worst, n, under = 99, 0, 0
    print(f"== {d}")
    for rec in data:
        p = Path(rec["path"])
        for e in rec["els"]:
            if "sweep" not in e:
                continue
            s = e["sweep"]; n += 1; u = sum(1 for v in s if v < 4.5); under += bool(u); worst = min(worst, min(s))
            tag = "slide_02" in p.name
            if tag or u:
                print(f"  {p.parent.name}/{p.stem} {e['el']} '{e['text']}' {e['px']}px fill {e['fill'][:3]} delivered {e['delivered']:.2f} "
                      f"platform {e['platform']:.2f} sweep {min(s):.2f}-{max(s):.2f} under4.5 {u}/24")
    print(f"  accent plates swept: {n}; plates with any offset under 4.5: {under}; worst offset: {worst}")
