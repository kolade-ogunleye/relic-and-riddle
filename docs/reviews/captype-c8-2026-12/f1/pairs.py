"""pairs.py <f1 scratch> <out dir>: base | tip scale posters, half size, for Aswan and Wieliczka (9:16 and 16:9)."""
import sys
from pathlib import Path
from PIL import Image
src, out = Path(sys.argv[1]), Path(sys.argv[2])
out.mkdir(parents=True, exist_ok=True)
for run in ("run_unfinished_obelisk_aswan_1792993374", "run_wieliczka_salt_mine_1792974672"):
    for var in ("916", "169", "slide"):
        a, b = (src / t / run / var / "graphics" / "graphic_scale.jpg" for t in ("sc_base", "sc_tip2"))
        if not (a.is_file() and b.is_file()):
            print("missing", run, var)
            continue
        A, B = Image.open(a).convert("RGB"), Image.open(b).convert("RGB")
        w, h = A.width // 2, A.height // 2
        pair = Image.new("RGB", (w * 2 + 16, h), (255, 255, 255))
        pair.paste(A.resize((w, h)), (0, 0))
        pair.paste(B.resize((w, h)), (w + 16, 0))
        name = f"{run.split('_')[-2] if 'aswan' in run else 'wieliczka'}_{run[-10:]}_{var}_base-left_tip-right.jpg"
        pair.save(out / name, quality=85)
        print(out / name)
