import numpy as np
from PIL import Image, ImageDraw
from pathlib import Path
from src import still_layout
from src.video_qa import QualityAuditor


def test_carousel_slide_margin_false_positive_eliminated(tmp_path):
    """Same verification for carousel slides: layout metadata prevents high-contrast
    background photos from falsely triggering margin_encroachment."""
    carousel_dir = tmp_path / "carousel"
    carousel_dir.mkdir()

    noise = np.random.RandomState(42).randint(0, 255, (1800, 1440, 3), dtype=np.uint8)
    img = Image.fromarray(noise, "RGB")
    slide_path = carousel_dir / "carousel_slide_01.jpg"
    img.save(slide_path, quality=95)

    lay = still_layout.Layout("carousel", (1440, 1800), (80, 200, 1360, 1600))
    lay.add("heading", (120, 250, 1200, 400))
    still_layout.save(slide_path, lay, {"renderer": "dummy"})

    auditor = QualityAuditor()
    res = auditor.audit_carousel_slides(carousel_dir)
    encroachments = [i for i in res["issues"] if i["type"] == "margin_encroachment"]
    assert not encroachments, f"Expected no false-positive encroachment, got {encroachments}"
