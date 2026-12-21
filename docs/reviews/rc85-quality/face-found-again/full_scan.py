"""Review round 1: every photo the pipeline may blur (development and production-sample assets, and every run's beat
images, which production blurs upscaled and colour balanced), with the real YuNet model.

  python full_scan.py scan <repo root> <photo list> <out.jsonl>
      One pass of the real detect_human_faces per photo, local verification only. _found_again is wrapped to
      record its real score and answer 1.0, so the boxes returned are rc84's; each carries its second-look score
      ("nolook" when none was taken). rc85 keeps a box when it is narrower than REFIND_MIN_WIDTH, when its score
      is None, or when it is at least REFIND_MIN_SCORE.
  python full_scan.py variants <repo root> <out.json> <scan.jsonl> [<scan.jsonl> ...]
      Every rc84-blurred box at least REFIND_MIN_WIDTH wide (the only ones the second look can clear), looked at
      again on the photo darkened to 35 %, at half contrast, as JPEG quality 35, and at half size. Each transform
      is applied to the box's surroundings (twice its size on every side, aligned to 16 px so the JPEG blocks fall
      as on the whole photo); _found_again reads no further than one box size around it.
  python full_scan.py summary <out.json> <variants.json> <scan.jsonl> [...]
      The counts in measurements.json ("full_scan"): boxes rc84 blurs, those rc85 still clears (each checked by
      eye: none is a face, see README), and every box a variant would clear that the unmodified photo keeps.
"""
import json
import sys
from multiprocessing import Pool
from pathlib import Path

ROOT: Path | None = None


def _init(root: str) -> None:
    global ROOT
    ROOT = Path(root)
    sys.path.insert(0, root)
    import cv2
    cv2.setNumThreads(2)
    from src import config, privacy
    config.GEMINI_API_KEY = ""
    config.FACE_VERIFY_CLOUD = False
    config.FACE_VERIFY_CLOUD_AMBIGUOUS = False
    privacy.claude_available = lambda: False


def _scan(path: str) -> dict:
    import cv2
    from src import privacy
    img = cv2.imread(path)
    if img is None:
        return {"photo": path, "error": "unreadable"}
    real, scores = privacy._found_again, {}

    def record(im, box):
        scores[tuple(box)] = real(im, box)
        return 1.0
    privacy._found_again = record
    try:
        boxes = privacy.detect_human_faces(img)
    finally:
        privacy._found_again = real
    H, W = img.shape[:2]
    return {"photo": path, "W": W, "H": H,
            "boxes": [{"box": list(map(int, b)), "again": scores.get(tuple(b), "nolook"),
                       "share": round(min(b[2], b[3]) / min(H, W), 4)} for b in boxes]}


def _variants(job: tuple[str, list[list[int]]]) -> list[dict]:
    import cv2
    import numpy as np
    from src import privacy
    path, boxes = job
    img = cv2.imread(path)
    H, W = img.shape[:2]
    out = []
    for x, y, w, h in boxes:
        m = 2 * max(w, h)
        x0, y0 = max(0, x - m) // 16 * 16, max(0, y - m) // 16 * 16
        x1, y1 = min(W, x + w + m), min(H, y + h + m)
        crop = img[y0:y1, x0:x1]
        b = (x - x0, y - y0, w, h)
        f = crop.astype(np.float32)
        jpg = cv2.imdecode(cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 35])[1], cv2.IMREAD_COLOR)
        half = cv2.resize(crop, (crop.shape[1] // 2, crop.shape[0] // 2), interpolation=cv2.INTER_AREA)
        hb = (b[0] // 2, b[1] // 2, max(1, w // 2), max(1, h // 2))
        row = {"photo": path, "box": [x, y, w, h],
               "plain": privacy._found_again(crop, b),
               "dark35": privacy._found_again((f * 0.35).astype(np.uint8), b),
               "half_contrast": privacy._found_again((f * 0.5 + 64).astype(np.uint8), b),
               "jpeg35": privacy._found_again(jpg, b)}
        # at half size a box under REFIND_MIN_WIDTH is not looked at again (rc85 keeps it), as on a real photo
        row["half_size"] = privacy._found_again(half, hb) if hb[2] >= privacy.REFIND_MIN_WIDTH else "nolook"
        out.append(row)
    return out


def _rel(path: str) -> str:
    """A photo as "development:<path in the checkout>", or "production sample" alone (its paths are not recorded)."""
    p = path.replace("\\", "/")
    for mark, name in (("/prod-export-data/", "production sample"), ("/output/", "development"),
                       ("/assets/", "development")):
        if mark in p:
            cut = p.index(mark) + (len(mark) if name == "production sample" else 1)
            return name if name == "production sample" else f"{name}:{p[cut:]}"
    return Path(p).name


def _read_scans(files: list[str]) -> dict[str, dict]:
    rows = {}
    for f in files:
        for line in Path(f).read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            rows[r["photo"]] = r
    return rows


def main() -> None:
    mode = sys.argv[1]
    if mode == "scan":
        root, listing, out = sys.argv[2:5]
        paths = [p.strip() for p in Path(listing).read_text(encoding="utf-8").splitlines() if p.strip()]
        with Pool(4, initializer=_init, initargs=(root,)) as pool, Path(out).open("w", encoding="utf-8") as fh:
            for r in pool.imap_unordered(_scan, paths, chunksize=2):
                fh.write(json.dumps(r) + "\n")
                fh.flush()
        return
    if mode == "variants":
        root, out, scans = sys.argv[2], sys.argv[3], sys.argv[4:]
        _init(root)
        from src import privacy
        jobs = [(p, [b["box"] for b in r.get("boxes", []) if b["box"][2] >= privacy.REFIND_MIN_WIDTH])
                for p, r in _read_scans(scans).items()]
        jobs = [j for j in jobs if j[1]]
        rows = []
        with Pool(4, initializer=_init, initargs=(root,)) as pool:
            for part in pool.imap_unordered(_variants, jobs, chunksize=2):
                rows.extend(part)
        Path(out).write_text(json.dumps(rows, indent=0), encoding="utf-8")
        return
    out, variants, scans = sys.argv[2], sys.argv[3], sys.argv[4:]
    floor, gate = 0.20, 64
    rows = _read_scans(scans)
    boxes = [(p, b) for p, r in rows.items() for b in r.get("boxes", [])]

    def cleared(b, width_gate):
        a = b["again"]
        return a not in ("nolook", None) and a < floor and b["box"][2] >= width_gate

    def kind(p):
        return ("production sample " if "prod-export-data" in p else "development ") + (
            "beat images" if "/beat_images/" in p else "assets")
    per = {}
    for p in rows:
        per.setdefault(kind(p), {"photos": 0, "boxes": 0, "cleared_first_version": 0, "cleared": 0})
        per[kind(p)]["photos"] += 1
    for p, b in boxes:
        k = per[kind(p)]
        k["boxes"] += 1
        k["cleared_first_version"] += cleared(b, 0)
        k["cleared"] += cleared(b, gate)
    var = json.loads(Path(variants).read_text(encoding="utf-8"))
    flips = {}
    for name in ("dark35", "half_contrast", "jpeg35", "half_size"):
        flips[name] = [{"photo": _rel(r["photo"]), "box": r["box"], "plain": round(r["plain"], 3), name: round(r[name], 3)}
                       for r in var if r["plain"] is not None and r["plain"] >= floor
                       and r[name] not in ("nolook", None) and r[name] < floor]
    summary = {"photos": len(rows), "rc84_blurred_boxes": len(boxes),
               "cleared_first_version_4b295b18": sum(cleared(b, 0) for _p, b in boxes),
               "cleared_now": sum(cleared(b, gate) for _p, b in boxes),
               "cleared_now_widths_px": [min(b["box"][2] for _p, b in boxes if cleared(b, gate)),
                                         max(b["box"][2] for _p, b in boxes if cleared(b, gate))],
               "by_source": per, "boxes_looked_at_in_variants": len(var),
               "variant_clears_of_boxes_the_photo_keeps": {k: len(v) for k, v in flips.items()},
               "variant_clear_rows": flips}
    Path(out).write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "variant_clear_rows"}, indent=1))


if __name__ == "__main__":
    main()
