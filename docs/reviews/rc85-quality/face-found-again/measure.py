"""rc85 face privacy, second look: how many labelled faces and non-faces the local check blurs, before and after.

Usage: python measure.py <repo root> [<photos root>]. Prints JSON and writes measurements.json here.

The candidates are the ones YuNet proposed on the development photos, each labelled by viewing it:
../../quality-fixes-2026-11/QF-50/dev_faces.json (541 photos, QF-50) and borobudur_faces.json here (the Borobudur
pool and the rc84 dev run's beat images). A photo is used only where it is present under <photos root> (default:
the repo root, or RR_FIXTURE_REPO) with the recorded SHA-256 prefix. Each photo goes through the real
detect_human_faces with no cloud model configured; the first YuNet pass is replayed from the recorded candidates,
the second look (privacy._found_again) runs the real YuNet model (tools/yunet.onnx, not in the repository).
Photos whose source record marks them as artwork are skipped, as blur_human_faces skips them. A candidate counts
as blurred when its centre falls inside a returned box. "before" is the same code with the second look switched off
(REFIND_MIN_SCORE = 0, which keeps every box the earlier checks keep: the rc84 behaviour).
"""
import concurrent.futures
import hashlib
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


class ReplayYuNet:
    def __init__(self):
        self.rows = {}

    def detect(self, img):
        import numpy as np
        rows = self.rows.get(id(img))
        return 1, (np.array(rows, dtype=np.float32) if rows else None)


def main(root: Path, photos_root: Path) -> dict:
    sys.path.insert(0, str(root))
    import cv2
    from src import config, host_state, privacy
    config.HOST_STATE_DIR = photos_root / "data" / "host"   # the source records (credits.json) of those photos
    host_state._base = lambda: photos_root.resolve()
    config.GEMINI_API_KEY = ""
    config.FACE_VERIFY_CLOUD = False
    config.FACE_VERIFY_CLOUD_AMBIGUOUS = False
    privacy.claude_available = lambda: False
    if not privacy.MODEL_PATH.exists():
        return {"error": f"{privacy.MODEL_PATH} is missing: the second look cannot run"}
    sets = [json.loads((HERE / "../../quality-fixes-2026-11/QF-50/dev_faces.json").read_text(encoding="utf-8")),
            json.loads((HERE / "borobudur_faces.json").read_text(encoding="utf-8"))]
    photos = [p for s in sets for p in s["photos"] if p["detector"] == "yunet"]
    present = [p for p in photos if (photos_root / p["photo"]).is_file() and
               hashlib.sha256((photos_root / p["photo"]).read_bytes()).hexdigest()[:16] == p["sha256_16"]]
    replay = ReplayYuNet()
    privacy._get_yunet = lambda w, h: replay

    def run(p):
        path = photos_root / p["photo"]
        if privacy.is_artwork(path):
            return p, None
        img = cv2.imread(str(path))
        replay.rows[id(img)] = [list(c["box"]) + list(c.get("landmarks") or [0.0] * 10) + [c["score"]]
                                for c in p["candidates"]]
        faces = privacy.detect_human_faces(img)
        replay.rows.pop(id(img), None)
        return p, [any(fx <= x + w // 2 <= fx + fw and fy <= y + h // 2 <= fy + fh for (fx, fy, fw, fh) in faces)
                   for (x, y, w, h) in (c["box"] for c in p["candidates"])]

    out = {"photos_present": f"{len(present)}/{len(photos)}"}
    floor = privacy.REFIND_MIN_SCORE
    for name, value in (("before", 0.0), ("after", floor)):
        privacy.REFIND_MIN_SCORE = value
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(run, present))
        count = {"face": [0, 0], "not": [0, 0]}
        named = {}
        for p, blurred in results:
            if blurred is None:
                continue
            for c, b in zip(p["candidates"], blurred):
                if c["label"] in count:
                    count[c["label"]][0] += b
                    count[c["label"]][1] += 1
            if "borobudur" in p["photo"]:
                named[p["photo"]] = {lab: "{}/{}".format(sum(b for c, b in zip(p["candidates"], blurred) if c["label"] == lab),
                                                         sum(1 for c in p["candidates"] if c["label"] == lab))
                                     for lab in ("face", "not")}
        out[name] = {"faces_blurred": "{}/{}".format(*count["face"]), "non_faces_blurred": "{}/{}".format(*count["not"]),
                     "borobudur": named}
    privacy.REFIND_MIN_SCORE = floor
    return out


if __name__ == "__main__":
    root = Path(sys.argv[1]).resolve()
    photos_root = Path(sys.argv[2] if len(sys.argv) > 2 else os.environ.get("RR_FIXTURE_REPO") or root).resolve()
    result = main(root, photos_root)
    text = json.dumps(result, indent=1, ensure_ascii=False)
    print(text)
    (HERE / "measurements.json").write_bytes((text + "\n").encode("utf-8"))
