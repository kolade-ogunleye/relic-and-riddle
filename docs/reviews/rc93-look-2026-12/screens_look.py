"""Every page of step F in every state, as Telegram receives it, on made-up data (stage.py), dark and light.

    python screens_look.py <root of the code> <out folder> [a page: phone, home, pinned, queue, status, posting, progress]
"""
import json
import pathlib
import shutil
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from stage import Stage, use  # noqa: E402

ROOT, OUT = (pathlib.Path(a).resolve() for a in sys.argv[1:3])
ONLY = sys.argv[3] if len(sys.argv) > 3 else ""
use(ROOT)
import draw  # noqa: E402

LIGHT = """body{background:#ecebe7}.phone{background:#d5e0e5;color:#000}.b{background:#fff}.r span{background:rgba(120,146,166,.8);color:#fff}
.q{background:rgba(47,127,201,.08)}.pin{color:#667}"""
SMALL = ".c{width:362px}.phone{padding:7px}.b,.b div{white-space:pre-wrap}.b>div{margin:0}.q{margin:4px 0}code{font-family:inherit}"
OUT.mkdir(parents=True, exist_ok=True)
sheets, n = {}, 0


def stage(**kw):
    global n
    n += 1
    folder = OUT / "work" / f"s{n}"
    shutil.rmtree(folder, ignore_errors=True)
    return Stage(folder, **kw)


def show(sheet, title, s, message):
    paper = draw.Paper(s.chat)
    message = {**message, "text": message["text"].replace("<blockquote expandable>", "<blockquote>")}
    sheets.setdefault(sheet, []).append(f'<div class="c"><p>{title}</p><div class="phone">{paper.message(message)}</div></div>')


def tap(s, command="cdash", args=""):
    return s.message(*s.page(command, args))


def want(name):
    return not ONLY or ONLY == name


if want("home"):
    s = stage()
    s.give()
    s.run(19)
    s.run(20, hours=30)
    r = s.run(18, "scheduled", 40)
    s.book(r, days=1)
    show("home", "Two reviews, a Reel tomorrow only", s, tap(s))
    s.run(17, "failed", 5, "The picture service did not answer.")
    s.pinned()
    show("home", "... and a run stopped", s, tap(s))
    s = stage()
    s.give(ready=3)
    s.run(1, "producing", .4)
    for k in (1, 2, 3):
        s.book(s.run(17 + k - 1, "scheduled", 40), days=k)
    s.pinned()
    show("home", "A run works, three days booked", s, tap(s))
    s = stage()
    s.give(ready=4)
    s.run(20, "approved", 3)
    s.pinned()
    show("home", "Nothing needs you, no Reel booked", s, tap(s))
    s = stage()
    s.give(ready=0)
    s.db.set_setting("scheduler_paused", "true")
    s.disk = (7.4, 100.0)
    s.pinned()
    show("home", "Paused, low disk, nothing ready", s, tap(s))
    s = stage(live=False, daily=False)
    s.give(ready=1)
    from src import control
    show("home", "The test bot, just started", s, s.message(*control.startup_dashboard_card(s.db)))
    s = stage()
    s.db.set_setting("daemon_schedule", json.dumps({"time": "00:00", "timezone": "America/Edmonton"}))
    s.give(ready=5, short=9, facts=6, yours=0)
    r = s.run(20, "scheduled", 60)
    s.book(r, "carousel", status="posting", days=0)
    s.pinned()
    show("home", "No video today, a carousel goes out", s, tap(s))
    s = stage(topics=0)
    s.pinned()
    show("home", "Empty: no topic at all", s, tap(s))
    s = stage()
    real, control.intakes = control.intakes, lambda *a, **k: None
    show("home", "Pictures are being counted", s, tap(s))
    control.intakes = real

if want("queue"):
    s = stage()
    s.give()
    s.run(20)
    s.db.bump_topic("03_topic")
    show("queue", "The queue", s, tap(s, "qrefresh"))
    show("queue", "Page 2", s, tap(s, "qpage", "1"))
    show("queue", "A topic that is ready", s, tap(s, "v2.topic", "02_topic"))
    show("queue", "A topic that waits, long title", s, tap(s, "v2.topic", "11_topic"))
    show("queue", "Taken out", s, tap(s, "v2.out", "02_topic"))
    s.db.record_topic_status("09_topic", "failed")
    show("queue", "Set aside", s, tap(s, "v2.aside"))
    show("queue", "One of them, by its number", s, tap(s, "v2.topic", "09_topic"))
    show("queue", "Moved to the front", s, tap(s, "v2.front", "05_topic"))
    show("queue", "An old Bump button", s, tap(s, "qbump", "05_topic"))
    s.run(1, "producing", .4)
    show("queue", "While one is made", s, tap(s, "qrefresh"))
    s = stage(topics=0)
    show("queue", "Empty", s, tap(s, "qrefresh"))

if want("status"):
    s = stage()
    s.give()
    s.run(20, hours=2)
    s.pinned()
    show("status", "All in order", s, tap(s, "cstat"))
    s.run(17, "failed", 3, "x")
    s.accounts = {"problems": ["YouTube needs you to sign in again. Shorts wait until then."], "upload_post": {}}
    s.disk = (7.4, 100.0)
    from src import provider_status
    provider_status.quiet_lines = lambda: ["💤 Kling is out of credit or at its limit: the opening picture moves without it"]
    s.pinned()
    show("status", "Things need a look", s, tap(s, "cstat"))
    s.db.set_setting("scheduler_paused", "true")
    s.accounts = {}
    show("status", "Paused, accounts not checked", s, tap(s, "cstat"))
    show("status", "All figures", s, tap(s, "v2.figures"))
    s = stage()
    show("status", "Storage, first day", s, tap(s, "v2.storage"))
    from datetime import datetime, timedelta
    s.db.set_setting("disk-free-by-day", json.dumps({f"{datetime.now() - timedelta(days=k):%Y-%m-%d}": 31 + k for k in range(1, 9)}))
    s.disk = (31.0, 100.0)
    show("status", "Storage, filling", s, tap(s, "v2.storage"))
    s.disk = (3.2, 100.0)
    show("status", "Storage, full", s, tap(s, "v2.storage"))

if want("posting"):
    s = stage()
    r1, r2, r3, r4, r5 = (s.run(k, "scheduled", 50 + k) for k in (20, 11, 18, 17, 16))
    s.book(r1, days=1)
    s.book(r1, "carousel", status="waiting")
    s.book(r2, days=2, hour=18)
    s.book(r3, "carousel", days=0, status="unknown", detail={"failed": {"facebook": "refused"}})
    s.book(r4, days=-1, status="blocked", detail={"reasons": ["Its voice has no licence on record"]})
    s.book(r5, days=-2, status="published")
    show("posting", "Needs you, next, after, lately", s, tap(s, "cposts"))
    show("posting", "An episode: booked", s, tap(s, "cpost", s.db.run_key(r1)))
    show("posting", "An episode: held", s, tap(s, "cpost", s.db.run_key(r4)))
    show("posting", "An episode: partly out", s, tap(s, "cpost", s.db.run_key(r3)))
    show("posting", "The week", s, tap(s, "cslots"))
    s.db.set_setting("scheduler_paused", "true")
    show("posting", "Paused", s, tap(s, "cposts"))
    s = stage()
    show("posting", "Nothing booked", s, tap(s, "cposts"))
    s = stage(live=False, daily=False)
    show("posting", "The test bot", s, tap(s, "cposts"))
    s = stage()
    for k in range(1, 13):
        s.book(s.run(k, "scheduled", 60 + k), days=k, hour=11 if k % 2 else 18)
    show("posting", "Many", s, tap(s, "cposts"))

if want("progress"):
    from src import progress_page
    s = stage(live=False)
    r = s.run(1, "producing", .4)
    s.db.set_setting("regenerating:" + r, "Other: Use a different photo for every part, and never repeat one that was shown.")
    a = s.db.get_active_progress()

    def card(title, record, step, total=5, details="Drawing the map", rows=None):
        show("progress", title, s, s.message(progress_page.text(s.db, r, "Old Harbour Lighthouse", record, step, total, details),
                                              rows or s.bot._progress_buttons(r)))
    card("A new version works", a, 3)
    s.db.set_setting("regenerating:" + r, "")
    card("Just begun", {**a, "step_started": {"1": a["start_time"]}}, 1, details="")
    from src.telegram_state import put
    import time
    put(s.db, "cancel-ask", r, {"at": time.time(), "message_id": 1})
    card("Cancel it?", a, 3)
    show("progress", "Stopped", s, s.message(progress_page.outcome("Old Harbour Lighthouse", 3, cause="A photo is shown twice (parts 1 and 3)"), []))
    show("progress", "Cancelled", s, s.message(progress_page.outcome("Old Harbour Lighthouse", 3, cancelled=True), []))
    show("progress", "/progress, nothing is made", *(lambda q: (q, tap(q, "cprog")))(stage()))

if want("pinned"):
    s = stage()
    s.give(ready=6)
    show("pinned", "Nothing", s, s.pinned())
    s.run(20)
    show("pinned", "One review", s, s.pinned())
    s.run(19, hours=20)
    show("pinned", "Two reviews", s, s.pinned())
    s.run(17, "failed", 3, "The picture service did not answer.")
    s.run(16, "failed", 3, "A photo is shown twice (parts 1 and 3).")
    from src import notifications as notes
    notes.post(s.db, notes.INFO, "went-out:1", "Carousel posted", "On Instagram and Facebook.", emoji="✅", subject="Moon Gate Bridge")
    notes.post(s.db, notes.INFO, "release:x", "Version rc93 runs now", "", emoji="📦")
    show("pinned", "Four things, two that can wait", s, s.pinned())
    with s.db._conn() as c:
        c.execute("UPDATE approvals SET decision='approved'")
        c.execute("UPDATE runs SET status='approved' WHERE status IN ('failed','pending_approval')")
    show("pinned", "Only things that can wait", s, s.pinned())
    s = stage(live=False, daily=False)
    s.give(ready=1)
    s.accounts = {"problems": ["YouTube needs you to sign in again."], "upload_post": {}}
    s.disk = (3.0, 100.0)
    for k in range(12, 20):
        s.run(k, "failed", k, "The picture service did not answer after three tries, so the run ended.")
    show("pinned", "Many", s, s.pinned())
    s = stage()
    s.give(ready=6)
    r = s.run(20, "publish_unknown", 3)
    notes.post(s.db, notes.NEEDS, "unconfirmed:" + r, "Did it go out?", "Its upload started and no answer came back, so it may be "
               "out. Look at Instagram and Facebook.", emoji="❓", subject="Silent Organ", run=r,
               actions=notes.upload_question(s.db.run_key(r)))
    show("pinned", "A question only you can answer", s, s.pinned())

# Home on a whole phone: 390 x 844 points, text of 17 as Telegram draws it on an iPhone, its own bars around the chat
PHONE = """body{padding:0}.g{gap:26px}.tel{width:390px;height:844px;background:#0b131c;color:#fff;position:relative;overflow:hidden;
font:17px/22px -apple-system,"SF Pro Text","Segoe UI",sans-serif;display:flex;flex-direction:column}
.bar{flex:none;background:#17212b;display:flex;align-items:center;padding:0 16px}.st{height:47px;font-weight:600;font-size:15px;padding-left:34px}
.nav{height:44px;justify-content:center;font-weight:600}.pinned{height:50px;border-top:1px solid #0b131c;font-size:15px;line-height:19px}
.pinned div{border-left:2px solid #6ab3f3;padding-left:9px}.pinned b{color:#6ab3f3}.chat{flex:1;display:flex;align-items:flex-end;padding:6px 8px;overflow:hidden}
.inp{height:48px;color:#7d8e9e}.home{height:34px}.chat .msg{width:360px}.chat .b{padding:7px 11px 8px}.chat .b div{margin:0;white-space:pre-wrap}
.chat .r span{font-size:16px;min-height:42px}"""
phones = []


def phone(title, s, message, pin):
    paper = draw.Paper(s.chat)
    phones.append(f'<div><p style="font:600 17px sans-serif;margin:0 0 8px;padding:14px 0 0">{title}</p><div class="tel"><div class="bar st">9:41</div>'
                  f'<div class="bar nav">Relic &amp; Riddle</div><div class="bar pinned"><div><b>Pinned Message</b><br>{pin}</div></div>'
                  f'<div class="chat">{paper.message(message)}</div><div class="bar inp">Message</div><div class="bar home"></div></div></div>')


if want("phone"):
    from src import notifications as notes

    def shown(title, s):
        pin = notes.plain(s.pinned()["text"]).split("\n")[0]   # the card first: it does the checks
        phone(title, s, tap(s), pin)
    s = stage()
    s.give()
    s.run(20)
    for k in (1, 2, 3):
        s.book(s.run(17 + k - 1, "scheduled", 40), days=k)
    shown("A review waits, three days booked", s)
    s = stage()
    s.give(yours=0)
    s.run(20, "approved", 3)
    for k in (1, 2, 3):
        s.book(s.run(16 + k - 1, "scheduled", 40), days=k)
    shown("Nothing needs you", s)
    s = stage()
    s.give()
    s.run(19)
    s.run(20, hours=30)
    s.book(s.run(18, "scheduled", 40), days=1)
    s.run(17, "failed", 5, "The picture service did not answer.")
    s.disk = (7.4, 100.0)
    shown("The fullest: three need you, days free, low disk", s)

css = draw.CSS
if phones:
    draw.CSS = css + PHONE
    print(draw.sheet(phones, OUT, "phone", 1250))
for theme, extra in (("dark", SMALL), ("light", SMALL + LIGHT)):
    draw.CSS = css + extra
    for name, groups in sheets.items():
        print(draw.sheet(groups, OUT, f"{name}-{theme}", 1620))
