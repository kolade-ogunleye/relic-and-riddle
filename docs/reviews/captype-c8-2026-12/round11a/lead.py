import sys, os
tree = sys.argv[1]; sys.dont_write_bytecode = True; sys.path.insert(0, tree); sys.path.insert(0, tree + "/tests")
import logging; logging.disable(logging.WARNING)
os.chdir(tree)
import test_captype_c8_r3_2026_12_01 as t
for wide in (False, True):
    for run in t.RUNS:
        bursts, rec = t._delivered(run, wide)
        for e in rec.get("lead_rows", []):
            print("WIDE" if wide else "TALL", run[4:30], e["text"], "::", e["why"])
