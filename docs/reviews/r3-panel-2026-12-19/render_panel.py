"""Render the pinned notifications panel from a copy of a database with the code of one tree.

usage: python render_panel.py <code root> <db copy | fixture:N | fixture:prod> <out file> <now epoch> [sync|-] [view]

view: "group:<subject>" (its 📂 page), "item:<title subject>" (opened by its number) or "alone:<title subject>"
(a group member opened alone, as its group page's ① ② or Open shows it), "id:<item id>" (that item opened by its
number) or "info" (the info list).

`sync` runs one condition scan first (as the deployed bot does within 20 s of its start), on the work copy only.
The report: phone height (the tests' measure: 32 units a line, a folded quote 3 lines, a button row 2 lines), text
lines, labels and callbacks, the top item and why, the plain text and the buttons. No path is written into it.
"""
import shutil
import sys
import tempfile
from pathlib import Path

root, source, out, now = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3]), float(sys.argv[4])
run_sync = len(sys.argv) > 5 and sys.argv[5] == "sync"
sys.path.insert(0, str(root))
work_dir = Path(tempfile.mkdtemp())
from src import notifications as n  # noqa: E402
from src.db import PipelineDatabase  # noqa: E402

if source.startswith("fixture:"):
    import json
    bank = work_dir / "bank.json"
    bank.write_text(json.dumps({"topics": []}), encoding="utf-8")
    db = PipelineDatabase(db_path=work_dir / "fixture.db", topic_bank_file=bank)
    sys.path.insert(0, str(Path(__file__).parent))
    from fixture_sets import post_set  # noqa: E402
    post_set(db, source.split(":", 1)[1])
    n.set_checks(db, True)
    label = source
else:
    work = work_dir / "work.db"
    shutil.copyfile(source, work)
    db = PipelineDatabase(db_path=work)
    label = "development DB, read-only copy"


def rk(run_id):
    try:
        return db.run_key(run_id)
    except Exception:  # noqa: BLE001
        return ""


if run_sync:
    from src import notice_conditions
    notice_conditions.sync(db, now)
try:
    n.set_view(db, tapped=now)
except TypeError:
    n.set_view(db, 1, None, 1, now)
view = sys.argv[6] if len(sys.argv) > 6 else ""
if view.startswith("group:"):   # the group page of the subject, as its "📂 All k" button opens it
    st = n.panel_items(db, now)
    entry = next(e for e in st["entries"] if view[6:].casefold() in str(e[0].get("subject") or "").casefold())
    n.open_list(db, "g" + n.group_ref(n.group_key(entry[0])))
elif view == "info":   # the info list, as ℹ️ Info opens it
    n.set_view(db, 1, kind="info", tapped=now)
elif view.startswith("id:"):   # one item by its id (two items of one topic and title read the same otherwise)
    n.set_view(db, 1, int(view[3:]), tapped=now)
elif view.startswith(("item:", "alone:")):  # an item opened by its number, or alone from its group's page (Open)
    said = view.split(":", 1)[1]
    item = next(i for i in n.open_items(db) if said in i["title"] + " " + str(i.get("subject") or ""))
    n.set_view(db, 1, item["id"], tapped=now, **({"alone": True} if view.startswith("alone:") else {}))
text, rows = n.render(db, now, rk)
plain = n.plain(text)


def phone_height(text, rows):
    height, quote = 0, None
    for raw in text.split("\n"):
        if "<blockquote expandable>" in raw:
            quote = 0
        shown = n.plain(raw)
        if quote is not None:
            quote += max(1, -(-n.tg_len(shown) // 32))
            if "</blockquote>" in raw:
                height += min(quote, 3)
                quote = None
            continue
        height += max(1, -(-n.tg_len(shown) // 32)) if shown.strip() else 1
    return height + 2 * len(rows)


needs = [i for i in n.open_items(db) if i["section"] == "needs"]
why = ""
if hasattr(n, "panel_items"):
    st = n.panel_items(db, now)
    if st["needs"]:
        top = st["needs"][0]
        rank = n.rank(top, st.get("slots") or {})
        first_seen = "first appeared" in (n.rank.__doc__ or "")
        why = (f"{top['title']} · {top.get('subject') or ''}: "
               + {0: "the soonest deadline", 1: "blocks the soonest booked slot",
                  2: "the oldest (first seen) item" if first_seen else "the newest item"}.get(rank[0], "")
               + ("" if rank[0] != 2 else ", as no item has a deadline or a slot"))
else:
    items = sorted(needs, key=lambda i: -float(i["updated_at"]))
    why = (f"{items[0]['title']} · {items[0].get('subject') or ''}: the newest written (updated_at), the list's order"
           if items else "")
over = [(k, n.tg_len(ln)) for k, ln in enumerate(plain.split("\n")) if n.tg_len(ln) > 32]
labels = [b["text"] for r in rows for b in r]
report = [
    f"source: {label}  now: {now:.0f}  view: {view or 'default'}  open Needs-you items: {len(needs)}"
    + ("  (one condition scan run first)" if run_sync else ""),
    f"phone height: {phone_height(text, rows)} lines (32 units a line, folded quote 3, a button row 2)",
    f"text lines: {len(plain.split(chr(10)))}  button rows: {len(rows)}  tg_len: {n.tg_len(plain)} of 4096",
    f"lines over 32 units: {len(over)} " + (str(over) if over else ""),
    f"labels over 28: {[t for t in labels if len(t) > 28]}  callbacks over 64 bytes: "
    f"{[b['callback_data'] for r in rows for b in r if len(b['callback_data'].encode()) > 64]}",
    f"top item: {why}",
    "",
    "---- as the phone shows it ----",
    plain,
    "",
    "---- buttons ----",
    *[" | ".join(f"[{b['text']}]" for b in r) for r in rows],
    "",
]
out.write_text("\n".join(report), encoding="utf-8", newline="\n")
print("\n".join(report[:6]))
