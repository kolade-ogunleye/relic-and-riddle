"""Run the local salient-object models (rembg ONNX exports: u2net, isnet, BiRefNet lite) on an image; save masks."""
import sys
import numpy as np
import onnxruntime as ort
from PIL import Image
MD = sys.argv[4] + "/"   # the folder holding the rembg ONNX exports (freeze-system-2026-11-15 corpus/subject/SOURCES.md)
SPECS = {"u2net": ("u2net.onnx", 320, (0.485, 0.456, 0.406), (0.229, 0.224, 0.225), False),
         "isnet": ("isnet-general-use.onnx", 1024, (0.5, 0.5, 0.5), (1.0, 1.0, 1.0), False),
         "birefnet": ("BiRefNet-general-bb_swin_v1_tiny-epoch_232.onnx", 1024, (0.485, 0.456, 0.406), (0.229, 0.224, 0.225), True)}
def mask(im, name):
    f, side, mean, std, sig = SPECS[name]
    s = ort.InferenceSession(MD + f, providers=["CPUExecutionProvider"])
    a = np.asarray(im.resize((side, side), Image.LANCZOS), dtype=np.float32)
    a = a / max(float(a.max()), 1e-6)
    a = (a - np.array(mean, np.float32)) / np.array(std, np.float32)
    y = s.run(None, {s.get_inputs()[0].name: a.transpose(2, 0, 1)[None].astype(np.float32)})[0][0, 0]
    if sig:
        y = 1 / (1 + np.exp(-y))
    y = (y - y.min()) / max(float(y.max() - y.min()), 1e-6)
    return Image.fromarray((y * 255).astype(np.uint8)).resize(im.size, Image.BILINEAR)
if __name__ == "__main__":
    src, out, names = sys.argv[1], sys.argv[2], sys.argv[3].split(",")   # argv[4]: model folder; argv[5]: crop box
    box = tuple(int(v) for v in sys.argv[5].split(",")) if len(sys.argv) > 5 else None
    im = Image.open(src).convert("RGB")
    if box:
        im = im.crop(box)
    for n in names:
        m = mask(im, n)
        m.save(f"{out}_{n}.png")
        print(n, "fg frac", (np.asarray(m) > 127).mean())
