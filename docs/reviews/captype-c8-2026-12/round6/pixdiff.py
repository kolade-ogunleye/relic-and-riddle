"""pixdiff.py <before png dir> <after png dir>: per same-named PNG, identical or the changed pixel count; for a changed
one, the share of changed pixels whose before colour is near the old accent (48,182,242) or after near the new."""
import sys
from pathlib import Path
import numpy as np
from PIL import Image
a, b = Path(sys.argv[1]), Path(sys.argv[2])
same = changed = 0
for f in sorted(a.glob("*.png")):
    g = b / f.name
    if not g.exists():
        continue
    x = np.asarray(Image.open(f).convert("RGB"), np.int16); y = np.asarray(Image.open(g).convert("RGB"), np.int16)
    if x.shape != y.shape:
        print("SHAPE", f.name, x.shape, y.shape); changed += 1; continue
    d = np.abs(x - y).max(2) > 0
    if not d.any():
        same += 1; continue
    changed += 1
    # an accent-drawn pixel: hue near the accent's (blue, B > R) and saturated, before or after
    def accentish(z):
        r, g_, bl = z[..., 0], z[..., 1], z[..., 2]
        return (bl > r + 60) & (g_ > r + 30)
    from scipy.ndimage import binary_dilation
    m = binary_dilation(accentish(x) | accentish(y), iterations=3)
    acc = m[d].mean()
    if acc < 1:
        ys, xs = np.nonzero(d & ~m); print("   outside accent+3px:", len(ys), "bbox", (xs.min(), ys.min(), xs.max(), ys.max()))
    print(f"CHANGED {f.name}: {int(d.sum())} px ({d.mean()*100:.3f} %), within 3 px of an accent-hued pixel {acc*100:.1f} %")
print(f"identical {same}, changed {changed}")
