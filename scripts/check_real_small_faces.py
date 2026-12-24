"""Evidence for rc85's second look (src/privacy.py): in real beat images, small visitors' faces that rc84 blurred and
4b295b18 did not are still found, so they keep their blur. Not a test: the photos are run outputs showing real people,
never committed to the repository, so CI cannot run them, and a test CI skips is a skip baseline that only ratchets
down (QF-75). Run it where the photos are, with the YuNet model (tools/yunet.onnx), after any change to the face check:

    python scripts/check_real_small_faces.py ROOT [ROOT ...]

Each ROOT holds output/run_* (the development checkout, the read-only production sample). A photo counts only with its
recorded SHA-256 prefix. Exit 0 when every face is found, 1 when one is not, 2 when a photo or the model is missing.
"""
import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# (photo under a ROOT, SHA-256 prefix, the face's box x, y, w, h in the photo)
REAL_SMALL_FACES = [
    ("output/run_wieliczka_salt_mine_1793538298/beat_images/beat10_2.jpg", "a6577d4dad818368", (2352, 3060, 26, 38)),
    ("output/run_roman_self_healing_concrete_1793024565/beat_images/beat04_3.jpg", "d99f65a4b9d55a09",
     (1732, 4367, 18, 25)),
    ("output/run_roman_self_healing_concrete_1793019615/beat_images/beat04_1.jpg", "dc0fd1bf21676873",
     (2421, 3764, 32, 47)),
    ("output/run_roman_self_healing_concrete_1793163918/beat_images/beat03_3.jpg", "2c2753f150985850",
     (1786, 4360, 26, 37)),
    ("output/run_roman_self_healing_concrete_1795857682/beat_images/gap04_3.jpg", "2d9c88f23eb3769c",
     (3314, 2326, 24, 30)),
    ("output/run_gol_gumbaz_whispering_gallery_1793278143/beat_images/beat03_1.jpg", "53b6c844a41e97c9",
     (2545, 1837, 18, 22)),
]


def real_photo(roots: list[Path], rel: str, sha16: str) -> Path | None:
    """The photo under the first root that holds it with its recorded SHA-256 prefix."""
    for root in roots:
        path = root / rel
        if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest()[:16] == sha16:
            return path
    return None


def main(argv: list[str]) -> int:
    import cv2

    from src import config, privacy   # the repository root is on the path (above)

    roots = [Path(a) for a in argv]
    if not roots:
        print(__doc__)
        return 2
    if not privacy.MODEL_PATH.exists():
        print(f"The YuNet model is not here: {privacy.MODEL_PATH}")
        return 2
    config.FACE_VERIFY_CLOUD = config.FACE_VERIFY_CLOUD_AMBIGUOUS = False   # the local check alone, as the tests had it
    config.FACE_THOROUGH_CHECK = True   # all of it, whatever this host has set
    missing = lost = 0
    for rel, sha16, (x, y, w, h) in REAL_SMALL_FACES:
        path = real_photo(roots, rel, sha16)
        if path is None:
            missing += 1
            print(f"MISSING  {rel} (sha256 {sha16}…)")
            continue
        img = cv2.imread(str(path))
        if img is None:   # present with its recorded hash, yet not a picture OpenCV reads
            missing += 1
            print(f"UNREADABLE  {rel}")
            continue
        faces = privacy.detect_human_faces(img)
        cx, cy = x + w // 2, y + h // 2
        found = any(fx <= cx <= fx + fw and fy <= cy <= fy + fh for fx, fy, fw, fh in faces)
        lost += not found
        print(f"{'BLURRED' if found else 'LOST   '}  {rel} ({w} px wide)")
    total = len(REAL_SMALL_FACES)
    print(f"{total - missing - lost} of {total} faces found; {missing} photo(s) missing")
    return 1 if lost else 2 if missing else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
