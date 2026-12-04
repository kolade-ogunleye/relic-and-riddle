"""Draws the notifications panel's item pages for 1, 2, 3 and 7 open items (QF-153 evidence)."""
import json, sys, tempfile
from pathlib import Path
sys.path.insert(0, ".")
from src.db import PipelineDatabase
from src import notifications as n

ITEMS = [  # (section, key, title, body, emoji, actions)
    (n.NEEDS, "gate:a", "Blocked at the release gate", "Not approved: one picture's licence can't be confirmed.", "⛔",
     [{"text": "Back to the queue", "callback_data": "requeue:a"}]),
    (n.NEEDS, "timeout:b", "Review timed out", "Nothing was posted; the render is kept.", "⏰",
     [{"text": "Resend for review", "callback_data": "resend:b"}]),
    (n.INFO, "posted:c", "Posted to YouTube", "The video is live.", "📮", []),
    (n.INFO, "posted:d", "Posted to Facebook", "The video is live.", "📮", []),
    (n.NEEDS, "fail:e", "Run failed", "The voice step stopped.", "❌", [{"text": "Try again", "callback_data": "retry:e"}]),
    (n.INFO, "posted:f", "Posted to Instagram", "The reel is live.", "📮", []),
    (n.INFO, "backup:g", "Backup finished", "Nightly backup written.", "🗄️", []),
]
T0, NOW = 1_000_000.0, 1_000_000.0 + 600

def show(count, which):
    """One scenario in its own temporary folder, removed when it is drawn."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        return _show(count, which, Path(folder))


def _show(count, which, tmp):
    bank = tmp / "bank.json"; bank.write_text(json.dumps({"topics": []}), encoding="utf-8")
    db = PipelineDatabase(db_path=tmp / "t.db", topic_bank_file=bank)
    for k, (sec, key, title, body, emoji, acts) in enumerate(ITEMS[:count]):
        n.post(db, sec, key, title, body, emoji=emoji, actions=acts, now=T0 + k)
    items = n.open_items(db)
    book = n.pages(items, NOW)
    out = []
    for idx in which:
        item = items[idx]
        page = next(p for p, pg in enumerate(book, 1) if any(i["id"] == item["id"] for i in pg))
        n.set_view(db, page, item["id"], page, tapped=NOW)
        text, rows = n.render(db, now=NOW)
        ids = {i["id"]: k + 1 for k, i in enumerate(items)}
        out.append(f"#### {count} open: item {idx + 1} of the list ({item['title']}), opened from page {page}\n")
        out.append("```text\n" + text + "\n```\n")
        def lab(b):
            cd = b["callback_data"]
            tgt = cd.split(":")
            note = f" -> item {ids[int(tgt[1])]}" if tgt[0] == "n" and len(tgt) == 2 else ""
            return f"[ {b['text']} ] ({cd}{note})"
        out.append("```text\n" + "\n".join(" ".join(lab(b) for b in r) for r in rows) + "\n```\n")
    return "\n".join(out)

print("\n".join([show(1, [0]), show(2, [0, 1]), show(3, [0, 1, 2]), show(7, [0, 4, 5, 6])]))
