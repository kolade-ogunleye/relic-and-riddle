"""Can any input reach youtube_thumbnail._kicker_font? Render with copies that drop one headline line and offer a
short eyebrow, spying the call; and what the kicker's cap is at its 40 px token at the 168 px feed width."""
import sys, logging, json
tree = sys.argv[1]; logging.disable(logging.WARNING)
sys.dont_write_bytecode = True
sys.path.insert(0, tree)
from PIL import Image
from src import brand, youtube_thumbnail as yt
from src.brand_system import tok, TYPE
from src.typography import cap_height, get_font
calls = []
real = yt._kicker_font


def spy(text, width):
    f = real(text, width)
    calls.append({"text": text, "width": width, "size": getattr(f, "size", None)})
    return f


yt._kicker_font = spy
photo = Image.new("RGB", (1920, 1080), (70, 64, 58))
copies = [{"line1": "SAHARA EYE", "line2": "THE EYE OF THE GREAT SAHARA DESERT", "eyebrow": "DESERT ANOMALY"},
          {"line1": "THE EYE OF THE GREAT SAHARA DESERT", "line2": "SAHARA EYE", "tagline": "NOBODY BUILT IT"}]
out = []
for c in copies:
    meta = {}
    try:
        yt.render(photo, dict(c), meta=meta)
        res = "drawn"
    except Exception as e:
        res = f"refused: {type(e).__name__}: {str(e)[:150]}"
    out.append({"copy": c, "result": res, "fill_from": meta.get("headline_fill_from"),
                "fill_dropped": meta.get("headline_fill_dropped"), "lines_dropped": meta.get("headline_lines_dropped")})
k40 = get_font(brand.TEXT_FONT, TYPE["wide"]["kicker"], weight=tok("kicker.weight"), role="kicker")
print(json.dumps({"calls": calls, "renders": out, "wide_kicker_token": TYPE["wide"]["kicker"],
                  "cap_at_token": cap_height(k40), "cap_at_168": cap_height(k40) * yt.FEED_WIDTHS[0] / yt.W,
                  "LINE_FLOOR": yt.LINE_FLOOR, "QUAL_PX": yt.QUAL_PX}, indent=1, default=str))
