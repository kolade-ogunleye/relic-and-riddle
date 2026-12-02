import sys, os
tree = sys.argv[1]; sys.dont_write_bytecode = True; sys.path.insert(0, tree); sys.path.insert(0, tree + "/tests")
import logging; logging.disable(logging.WARNING)
os.chdir(tree)
import test_captype_c8_r3_2026_12_01 as t
from src import video_composer as vc
filt = sys.argv[2] if len(sys.argv) > 2 else None
for wide in (False, True):
    ends = []
    for run in t.RUNS:
        if filt and filt not in run: continue
        bursts, rec = t._delivered(run, wide)
        flat = [w for raw, *_ in bursts for w in raw]
        at = -1
        for (raw, *_), nxt in zip(bursts, bursts[1:]):
            last = raw[-1]; at += len(raw)
            if vc._ends_clause(last) or t._sentence_end(last): continue
            if vc.caption_closed_end(flat, at):
                ends.append(f"{run[4:30]}: {' '.join(raw)} | {' '.join(nxt[0][:4])}")
    print("WIDE" if wide else "TALL", len(ends)); print("\n".join(ends))
