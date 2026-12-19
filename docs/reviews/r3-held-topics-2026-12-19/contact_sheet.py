"""Contact sheet per topic from the dry search (dry_candidates.py): photo N in the fetcher's order, its licence,
Commons title and author, drawn at full size and saved as a half-size JPEG. A pool row without its author is refused:
a CC BY thumbnail on a sheet needs its author named (review round 1, 2026-12-19). Commons' Artist value is often
HTML (a link); the sheet draws its text, as the published credits do (review round 2).

    python contact_sheet.py <worktree> <out dir> <topic> [<topic> ...]
"""
import json
import sys
from pathlib import Path

CELL, LABEL, COLS = 420, 126, 5


def author_text(value) -> str:
    """The author as a credit prints it: tags and entities gone, one line, no links, e-mails or handles."""
    from src.commons import _plain
    from src.credits import sanitise_credit_text
    return sanitise_credit_text(_plain(str(value or "")))


def main(root: Path, out: Path, topics: list[str]) -> None:
    sys.path.insert(0, str(root))
    from PIL import Image, ImageDraw, ImageFont, ImageOps

    out.mkdir(parents=True, exist_ok=True)
    try:
        font = ImageFont.truetype("arial.ttf", 25)
    except OSError:
        font = ImageFont.load_default()
    for topic in topics:
        folder = root / "assets/_r3_dry" / topic
        rows = json.loads((folder / "dry.json").read_text(encoding="utf-8"))["taken"]
        authors = [author_text(row.get("author")) for row in rows]
        if not all(authors):
            sys.exit(f"{topic}: a photo without its author cannot go on a sheet (re-run dry_candidates.py search)")
        lines = max(1, (len(rows) + COLS - 1) // COLS)
        sheet = Image.new("RGB", (COLS * CELL, lines * (CELL + LABEL)), "white")
        draw = ImageDraw.Draw(sheet)
        for n, (row, author) in enumerate(zip(rows, authors, strict=True)):
            x, y = (n % COLS) * CELL, (n // COLS) * (CELL + LABEL)
            thumb = folder / f"{row['photo']:02d}.jpg"
            if thumb.is_file():
                with Image.open(thumb) as im:
                    tile = ImageOps.contain(ImageOps.exif_transpose(im).convert("RGB"), (CELL - 8, CELL - 8))
                sheet.paste(tile, (x + (CELL - tile.width) // 2, y + (CELL - tile.height) // 2))
            else:
                draw.text((x + 20, y + CELL // 2), "not viewed", fill="#aa0000", font=font)
            title = str(row["title"]).removeprefix("File:")
            draw.text((x + 6, y + CELL + 2), f"photo {row['photo']}  {row['license']}", fill="black", font=font)
            draw.text((x + 6, y + CELL + 32), title[:32], fill="#333333", font=font)
            draw.text((x + 6, y + CELL + 62), title[32:64], fill="#333333", font=font)
            draw.text((x + 6, y + CELL + 92), f"by {author}"[:34], fill="#333333", font=font)
        half = sheet.resize((sheet.width // 2, sheet.height // 2), Image.LANCZOS)
        half.save(out / f"{topic}_contact_sheet.jpg", "JPEG", quality=82, optimize=True)
        print(topic, len(rows), half.size)


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(), Path(sys.argv[2]), sys.argv[3:])
