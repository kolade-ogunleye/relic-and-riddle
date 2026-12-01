"""QF-90 acceptance metric: third-party notices, the tools manifest, and a missing YuNet model.
Usage: python measure.py <repo root> [--pip-licenses-json FILE] [--tools DIR]
Prints JSON; writes measurements.json next to this script only when run on this tree's own root.

1. THIRD_PARTY_NOTICES.md: present; its Python rows against requirements.lock; with FILE (pip-licenses 5.5.5
   --format=json --with-system, run on an environment installed from requirements.lock), the licences that differ.
2. tools/MANIFEST.json: entries; with DIR (a machine's tools/ folder, read only), the provisioned files whose sha256
   matches.
3. YuNet absent: in a fresh interpreter importing the tree given, the model path pointed at a missing file: how many
   warnings two lookups log, and whether the detection answer is marked incomplete (so its blur is not cached).
No network, no write outside a temporary folder.
"""
import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

PROBE = r'''
import json, logging, sys, tempfile
from pathlib import Path
sys.path.insert(0, ".")
import numpy as np
from src import privacy
records = []
class Keep(logging.Handler):
    def emit(self, record):
        records.append(record.getMessage())
logging.getLogger("src.privacy").addHandler(Keep())
logging.getLogger("src.privacy").setLevel(logging.INFO)
privacy.MODEL_PATH = Path(tempfile.mkdtemp()) / "yunet.onnx"
privacy._get_yunet(64, 64); privacy._get_yunet(128, 128)
status = {}
privacy.detect_human_faces(np.full((64, 64, 3), 128, np.uint8), status=status)
print(json.dumps({"missing_model_warnings": sum("YuNet" in m and "missing" in m for m in records),
                  "answer_marked_incomplete": status.get("complete") is False}))
'''


def measure(root: Path, pip_json: str | None, tools: str | None) -> dict:
    out: dict = {}
    notices = root / "THIRD_PARTY_NOTICES.md"
    manifest = root / "tools" / "MANIFEST.json"
    out["notices_present"] = notices.is_file()
    out["manifest_present"] = manifest.is_file()
    if notices.is_file() and (root / "scripts" / "third_party_notices.py").is_file():
        sys.path.insert(0, str(root))
        from scripts import third_party_notices as nt
        out["lock_entries"] = len(nt.lock_entries(root))
        out["notice_rows"] = len(nt.committed_rows(root))
        reported = nt.pip_licenses(pip_json) if pip_json else {}
        problems = nt.check(root, reported)
        locked = {nt.canonicalize_name(n): v for n, v, _ in nt.lock_entries(root)}
        out["pip_licenses_packages_compared"] = sum(locked.get(k) == v for k, (v, _) in reported.items())
        out["notice_problems"] = problems
    if manifest.is_file():
        files = json.loads(manifest.read_text(encoding="utf-8"))["files"]
        out["manifest_entries"] = len(files)
        if tools:
            base = Path(tools)
            out["provisioned_files_matching_sha256"] = sum(
                1 for f in files if f["sha256"] and (base / f["file"].removeprefix("tools/")).is_file()
                and hashlib.sha256((base / f["file"].removeprefix("tools/")).read_bytes()).hexdigest() == f["sha256"])
            out["provisioned_files"] = sum(1 for f in files if f["provisioned"])
    r = subprocess.run([sys.executable, "-c", PROBE], cwd=root, capture_output=True, text=True, timeout=300)
    if r.returncode:
        raise SystemExit(r.stderr[-2000:])
    out.update(json.loads(r.stdout.strip().splitlines()[-1]))
    out["acceptance"] = bool(out["notices_present"] and out["manifest_present"] and not out.get("notice_problems")
                             and out.get("notice_rows") == out.get("lock_entries")
                             and out["missing_model_warnings"] == 1 and out["answer_marked_incomplete"])
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("root", nargs="?", default=".")
    ap.add_argument("--pip-licenses-json")
    ap.add_argument("--tools")
    a = ap.parse_args()
    root = Path(a.root).resolve()
    result = measure(root, a.pip_licenses_json, a.tools)
    print(json.dumps(result, indent=2))
    here = Path(__file__).resolve().parent
    if here.parents[3] == root:
        (here / "measurements.json").write_bytes((json.dumps(result, indent=2) + "\n").encode())
