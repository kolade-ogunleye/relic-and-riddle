"""Hold a photo pool's writer lock from a second process, as a fetch does (used by tests/test_tg_g3_fix.py).

argv: repo root, topic folder, ready flag file, seconds to hold, [seconds after which a fetched photo is added].
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from src import credits  # noqa: E402

topic, flag, seconds = Path(sys.argv[2]), Path(sys.argv[3]), float(sys.argv[4])
add_after = float(sys.argv[5]) if len(sys.argv) > 5 else -1.0
with credits.pool_lock(topic, wait=30):
    flag.write_text("held", encoding="utf-8")
    start, added = time.time(), False
    while time.time() - start < seconds:
        if 0 <= add_after <= time.time() - start and not added:
            from PIL import Image
            Image.new("RGB", (48, 36), (200, 10, 10)).save(topic / "fetched-new.png")
            data = credits.load_credits(topic, include_missing=True)
            data["images"].append({"file": "fetched-new.png", "title": "Fetched while the sheet was open",
                                   "license": "CC BY 4.0", "artist": "Archive", "source_url": "https://example.org/new"})
            data["reviewed"] = False
            credits.save_credits(topic, data)
            added = True
        time.sleep(0.05)
flag.write_text("released", encoding="utf-8")
