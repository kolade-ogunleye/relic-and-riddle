"""rc89 privacy: count the faces and the false boxes a version of src/privacy.py blurs on real photos.

  python measure.py detect <set> <repo root> <photos root> <out.jsonl> [light ...]
      The real check of <repo root> (its tools/yunet.onnx, local verification only; a photo its is_artwork skips gets
      no box) on every photo of <set>.json, at full light, and on the photos with people at each `light` (0.35 = a
      copy at 35 % brightness). The set `photos` is the read-only production sample; `holdout` is the independent
      review's 465 development photos, labelled by the reviewer. A photo with another SHA-256 prefix is left out.
  python measure.py compare <set> <before.jsonl> <after.jsonl>
      The counts in README.md.

photos.json holds numbers and file names only: each photo's size, the boxes of the people's faces in it (labelled by
viewing every candidate of seven detector passes close up), and of heads turned away and faces in printed photos
("other": blurred or not, neither a miss nor a false box). No picture of anyone is kept.
"""
import hashlib
import json
import sys
import time
from multiprocessing import Pool
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _init(repo: str) -> None:
    sys.path.insert(0, repo)
    import cv2
    cv2.setNumThreads(3)
    from src import config, privacy
    config.GEMINI_API_KEY = ""
    config.FACE_VERIFY_CLOUD = config.FACE_VERIFY_CLOUD_AMBIGUOUS = False
    privacy.claude_available = lambda: False


def _detect(job: tuple[str, str, str, float]) -> dict:
    import cv2
    from src import privacy
    root, name, sha16, light = job
    path = Path(root) / name
    if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest()[:16] != sha16:
        return {"photo": name, "light": light, "missing": True}
    if privacy.is_artwork(path):
        return {"photo": name, "light": light, "seconds": 0.0, "boxes": []}
    img = cv2.imread(str(path))
    if light != 1.0:
        img = cv2.convertScaleAbs(img, alpha=light)
    start = time.perf_counter()
    boxes = privacy.detect_human_faces(img, art_like=privacy.looks_like_art(path))
    return {"photo": name, "light": light, "seconds": round(time.perf_counter() - start, 2),
            "boxes": [[int(v) for v in b] for b in boxes]}


def _hit(a, b) -> bool:
    return (b[0] <= a[0] + a[2] / 2 <= b[0] + b[2] and b[1] <= a[1] + a[3] / 2 <= b[1] + b[3]) or (
        a[0] <= b[0] + b[2] / 2 <= a[0] + a[2] and a[1] <= b[1] + b[3] / 2 <= a[1] + a[3])


def _read(path: str) -> dict:
    rows = (json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines())
    return {(r["photo"], r["light"]): r["boxes"] for r in rows if not r.get("missing")}


def compare(photos: list[dict], before: dict, after: dict) -> dict:
    out = {"photos": 0, "faces": 0, "faces_11px": 0}
    for who, runs in (("before", before), ("after", after)):
        n = {"faces": 0, "faces_11px": 0, "boxes_on_others": 0, "false_boxes": 0}
        for p in photos:
            boxes = runs.get((p["photo"], 1.0))
            if p["artwork"] or boxes is None:
                continue
            for f in p["faces"]:
                found = any(_hit(b, f) for b in boxes)
                n["faces"] += found
                n["faces_11px"] += found and f[2] >= 11
            for b in boxes:
                if not any(_hit(b, f) for f in p["faces"]):
                    n["boxes_on_others" if any(_hit(b, o) for o in p["other"]) else "false_boxes"] += 1
        for light in sorted({k[1] for k in runs} - {1.0}, reverse=True):
            full = kept = 0
            for p in photos:
                if (p["photo"], light) in runs and not p["artwork"]:
                    for f in p["faces"]:
                        if any(_hit(b, f) for b in runs[p["photo"], 1.0]):
                            full += 1
                            kept += any(_hit(b, f) for b in runs[p["photo"], light])
            n[f"kept_at_{light:.0%}"] = f"{kept} of {full}"
        out[who] = n
    checked = [p for p in photos if not p["artwork"] and (p["photo"], 1.0) in after]
    out["photos"] = len(checked)
    out["faces"] = sum(len(p["faces"]) for p in checked)
    out["faces_11px"] = sum(f[2] >= 11 for p in checked for f in p["faces"])
    out["lost"] = [[p["photo"], f] for p in checked for f in p["faces"]
                   if any(_hit(b, f) for b in before[p["photo"], 1.0])
                   and not any(_hit(b, f) for b in after[p["photo"], 1.0])]
    out["missed_11px"] = [[p["photo"], f] for p in checked for f in p["faces"]
                          if f[2] >= 11 and not any(_hit(b, f) for b in after[p["photo"], 1.0])]
    out["new_false_boxes"] = [[p["photo"], b] for p in checked for b in after[p["photo"], 1.0]
                              if not any(_hit(b, q) for q in [*p["faces"], *p["other"], *before[p["photo"], 1.0]])]
    return out


def main() -> None:
    mode, name = sys.argv[1:3]
    photos = json.loads((HERE / f"{name}.json").read_text(encoding="utf-8"))
    if mode == "compare":
        print(json.dumps(compare(photos, _read(sys.argv[3]), _read(sys.argv[4])), indent=1))
        return
    repo, root, out = sys.argv[3:6]
    jobs = [(root, p["photo"], p["sha256_16"], 1.0) for p in photos]
    jobs += [(root, p["photo"], p["sha256_16"], float(light)) for light in sys.argv[6:] for p in photos if p["faces"]]
    with Pool(6, initializer=_init, initargs=(repo,)) as pool, Path(out).open("w", encoding="utf-8") as fh:
        for r in pool.imap_unordered(_detect, jobs):
            fh.write(json.dumps(r) + "\n")


if __name__ == "__main__":
    main()
