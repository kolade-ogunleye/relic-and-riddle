"""No rendered text is ever cut mid-sentence (operator, 2026-10-25: a posted Kailasa Story frame and an
Antikythera frame ended on "... and model the", because every renderer kept only its first N lines)."""

import pytest
from PIL import Image, ImageDraw

from src.typography import fit_lines, get_font

D = ImageDraw.Draw(Image.new("RGB", (10, 10)))
LONG = ("The bronze gear train was built to track solar and lunar movements through the zodiac, predict eclipses, "
        "and model the Moon's variable speed across the sky. Its maker remains unknown.")


def test_checked_copy_fits_whole_or_refuses_the_box():
    font = get_font("Montserrat", 40)
    with pytest.raises(ValueError, match="Checked copy does not fit"):
        fit_lines(D, LONG, font, 860, 3)  # keeping only the first sentence loses the qualification
    lines, f = fit_lines(D, LONG, font, 860, 5)
    assert " ".join(lines) == " ".join(LONG.split())
    assert f.size <= 40 and len(lines) <= 5
    short, f2 = fit_lines(D, "Thirty miles across.", font, 860, 3)
    assert short == ["Thirty miles across."] and f2 is font
    with pytest.raises(ValueError, match="Checked copy does not fit"):
        fit_lines(D, LONG.split(". ")[0] * 3, font, 300, 2)  # refuse overflow too
