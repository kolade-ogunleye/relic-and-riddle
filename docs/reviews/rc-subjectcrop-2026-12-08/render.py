"""Q-01 evidence: the Reel's parallax base frame (parallax.repeat_crop at 1274 x 2265, the frame at rest) of real run
photos, and the candidate strip the crop choice shows the light model (parallax.chosen_box with the look stubbed to
give no answer: no call is made, the strip is drawn by the shipped code). Each shown photo's credit is read from the
run's provenance.json. argv: worktree, checkout holding the runs, out dir,
scratch dir. Photos are COPIED to the scratch dir and hash-checked (nothing is written beside the originals)."""
import glob
import hashlib
import json
import shutil
import sys
from pathlib import Path

WT, MAIN, OUT, SCR = (Path(a) for a in sys.argv[1:5])
sys.path.insert(0, str(WT))
import cv2  # noqa: E402
import numpy as np  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

from src import beat_images, free_llm, parallax  # noqa: E402

free_llm.ready = lambda: False            # no call: the strip and the fallback only
free_llm.claude_engine = lambda: False
beat_images.crop_can_ask = lambda: True   # so the strip is drawn ...
beat_images.crop_choice = lambda *a: None  # ... and the look gives no answer
beat_images.CROP_CHOICE_FILE = SCR / "crop_choice.json"
BW, BH = int(1080 * parallax.OVERSCAN), int(1920 * parallax.OVERSCAN)
RUNS = ["run_nazca_lines_runway_paradox_1796759558", "run_richat_structure_sahara_eye_1796358116",
        "run_roman_self_healing_concrete_1795857682"]
BEAT10 = ("run_nazca_lines_runway_paradox_1796759558", "scene_10")
RICHAT01 = ("run_richat_structure_sahara_eye_1796358116", "scene_01")
SHOWN = {BEAT10, RICHAT01, ("run_nazca_lines_runway_paradox_1796759558", "scene_05"),
         ("run_richat_structure_sahara_eye_1796358116", "scene_03"),
         ("run_roman_self_healing_concrete_1795857682", "scene_06")}
OUT.mkdir(parents=True, exist_ok=True)


def lines(run):
    """Each scene's narration line, from the run's own record (beat_coverage.json, 1-based beats)."""
    cov = json.loads((MAIN / "output" / run / "beat_coverage.json").read_text(encoding="utf-8"))
    rows = cov if isinstance(cov, list) else cov.get("beats", [])
    return {f"scene_{r['beat']:02d}": r.get("line", "") for r in rows if isinstance(r, dict) and "beat" in r}


def credit(run, scene):
    """The clip's source credit in the run's provenance.json (title, artist, licence, source URL)."""
    def walk(x):
        if isinstance(x, dict):
            if x.get("file") == f"{scene}.mp4" and x.get("title"):
                yield {k: x.get(k) for k in ("title", "artist", "license", "source_url")}
            for v in x.values():
                yield from walk(v)
        elif isinstance(x, list):
            for v in x:
                yield from walk(v)
    prov = json.loads((MAIN / "output" / run / "provenance.json").read_text(encoding="utf-8"))
    return next(walk(prov), None)


def frame(path, box):
    bgr = cv2.imread(str(path), cv2.IMREAD_COLOR)
    return parallax.repeat_crop(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB), BW, BH, 0, box)


def pair(before, after, label, out):
    w, h = BW // 2, BH // 2
    im = Image.new("RGB", (2 * w + 24, h + 48), (20, 20, 20))
    im.paste(Image.fromarray(before).resize((w, h), Image.LANCZOS), (0, 48))
    im.paste(Image.fromarray(after).resize((w, h), Image.LANCZOS), (w + 24, 48))
    d = ImageDraw.Draw(im)
    d.text((8, 8), "BEFORE (centred crop)", fill=(255, 255, 255))
    d.text((w + 32, 8), "AFTER (" + label + ")", fill=(255, 255, 255))
    im.save(out, "JPEG", quality=85)


rows = []
for run in RUNS:
    said = lines(run)
    for f in sorted(glob.glob(str(MAIN / "output" / run / "parallax" / "*.lineage.json"))):
        d = json.loads(Path(f).read_text(encoding="utf-8"))
        scene = Path(f).name.split(".")[0]
        rel = d["sources"][0]["path"].replace(chr(92), "/").split("relic-and-riddle/")[-1]
        copy = SCR / run / Path(rel).name
        copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(MAIN / rel, copy)
        assert hashlib.sha256(copy.read_bytes()).hexdigest() == d["sources"][0]["sha256"], rel
        w, h = Image.open(copy).size
        starts, cw = parallax.windows(w, h, BW / BH)
        tag = run.split("_")[1] + "_" + scene
        strip = SCR / f"{tag}_candidates.jpg"
        box = parallax.chosen_box(copy, said.get(scene, ""), strip, int(scene[-2:]))
        row = {"run": run, "scene": scene, "photo": rel, "size": [w, h], "line": said.get(scene, ""),
               "candidate_lefts": starts, "window_width": cw, "look": bool(starts and said.get(scene)),
               "no_answer_box": box,
               "no_answer_byte_identical": bool(np.array_equal(frame(copy, box), frame(copy, None)))}
        if (run, scene) in SHOWN and starts:
            row["credit"] = credit(run, scene)
            shutil.copyfile(strip, OUT / f"{tag}_candidates.jpg")
            if (run, scene) == BEAT10:
                x0 = starts[-1]                                   # window C: the one holding the sign
                after = [x0 / w, 0.0, (x0 + cw) / w, 1.0]
                pair(frame(copy, None), frame(copy, after), "window C", OUT / f"{tag}_before_after_half.jpg")
                row["window_C_box"] = after
            else:
                pair(frame(copy, None), frame(copy, box), "no answer: centred crop, unchanged",
                     OUT / f"{tag}_no_answer_half.jpg")
        rows.append(row)
        print(json.dumps(row))
looks = {run: sum(r["look"] for r in rows if r["run"] == run) for run in RUNS}
(OUT / "measurements.json").write_text(json.dumps({"frame": [BW, BH], "looks_per_run": looks, "photos": rows},
                                                  indent=1, ensure_ascii=False) + "\n", encoding="utf-8",
                                       newline="\n")
