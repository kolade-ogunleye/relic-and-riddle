"""same.py <ref_dir> <new_dir>: per PNG in new_dir, pixel-identical to ref_dir's same name? Lists the ones that differ."""
import sys
from pathlib import Path
import numpy as np
from PIL import Image
ref, new = Path(sys.argv[1]), Path(sys.argv[2])
same, diff, miss = [], [], []
for p in sorted(new.glob("*.png")):
    q = ref / p.name
    if not q.is_file():
        miss.append(p.stem); continue
    a, b = np.asarray(Image.open(p).convert("RGB")), np.asarray(Image.open(q).convert("RGB"))
    (same if a.shape == b.shape and (a == b).all() else diff).append(p.stem)
print(f"identical {len(same)} / differ {len(diff)} / missing {len(miss)}")
for s in diff: print("  DIFF", s)
for s in miss: print("  MISS", s)
