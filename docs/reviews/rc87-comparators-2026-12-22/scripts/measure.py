"""Sky fringe in a cut-out: visible pixels (alpha >= 8) whose own colour is sky-like (blue over red and green), and
the same counted on its composite over a dark and a light ground (a pixel that reads blue there)."""
import sys
import numpy as np
from PIL import Image
im = np.asarray(Image.open(sys.argv[1]).convert("RGBA")).astype(float)
rgb, a = im[..., :3], im[..., 3:] / 255
def skyish(c):
    return (c[..., 2] - np.maximum(c[..., 0], c[..., 1]) > 25) & (c[..., 2] > 120)
vis = a[..., 0] >= 8 / 255
print("visible", int(vis.sum()), "own colour sky", int((skyish(rgb) & vis).sum()))
for name, g in (("dark", (12, 14, 18)), ("light", (235, 235, 235))):
    comp = rgb * a + np.array(g) * (1 - a)
    print(name, "composite sky", int((skyish(comp) & vis).sum()))
