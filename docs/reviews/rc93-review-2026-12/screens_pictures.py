"""Step 5's screens (draw.py's tool): the one list, a topic's pictures with their switches, the questions, and its states.

    python screens_pictures.py <root of the code> <copy of the database> <folder with copies of topics' pictures> <out folder>

The pictures and their records are copies of the development bot's; nothing of them is changed but in the copies."""
import pathlib
import shutil
import sys

import draw
from chat import Bench, Chat, use

ROOT, DB, ASSETS, OUT = (pathlib.Path(a).resolve() for a in sys.argv[1:5])
use(ROOT)
OUT.mkdir(parents=True, exist_ok=True)
work, assets = OUT / "work.db", OUT / "assets"
shutil.copyfile(DB, work)
shutil.rmtree(assets, ignore_errors=True)
shutil.copytree(ASSETS, assets)

from src import config, notice_conditions, picture_set  # noqa: E402
from src.bot_identity import PRODUCTION_BOT_ID  # noqa: E402

config.ASSETS_DIR = assets
notice_conditions._queue = lambda db: []
chat = Chat()
bench = Bench(work, chat, PRODUCTION_BOT_ID, assets=assets)
db, bot = bench.db, bench.bot
from src.control import make_command_handler  # noqa: E402

bench.handler = bot.command_handler = make_command_handler(db, lambda: None, lambda *a, **k: "", assets_dir=assets,
                                                           pictures=bot.pictures.open)
with db._conn() as c:
    c.execute("DELETE FROM telegram_cards")
    c.execute("DELETE FROM notifications")
    c.execute("UPDATE runs SET status='failed' WHERE status='producing'")
    c.execute("DELETE FROM settings WHERE key LIKE 'telegram_%' OR key LIKE 'layout%' OR key LIKE 'ring%' OR key LIKE 'v2-%'")
db.set_setting("layout-migrated", "1")
paper, shots = draw.Paper(chat), []


def nav():
    return int(db.get_setting("telegram_dashboard_id"))


def show(title, clip=""):
    shots.append(draw.screen(paper, title, [nav()], clip))


def under(number):
    """A tap on the switch under this picture."""
    import json
    blocks = json.loads(chat.messages[nav()]["rich_message"])["blocks"]
    data = next(b["callback_data"] for block in blocks if block["type"] == "buttons" for b in block["buttons"]
                if f" {number} ·" in b["text"])
    return bench.tap(data, nav())


bot.layout.take()
bot.layout.tick(force=True)
bot.show_dashboard()
bench.tap("cimages:", nav())
show("1. Pictures: the one list")
topic = "lalibela"
from src.credits import load_credits, save_credits  # noqa: E402

data = load_credits(assets / topic)   # two examples: this set has no picture that needs a word
for p in [p for p in picture_set.pictures(assets / topic, data) if p.state == "used"][9:11]:
    row = next(r for r in data["images"] if r["file"] == p.row["file"])
    row["vision_review"] = {**row["vision_review"], "people_prominent": True, "reason": "Visitors stand in front of the church."}
save_credits(assets / topic, data)
bench.tap(f"v2.pics:{topic}", nav())
show("2. A topic's pictures")
print(under(2), under(5), under(6), sep="\n")
show("3. Three switched off")
bench.press("▶")
show("4. The next page: people")
bench.press("Answer")
show("5. One question at a time")
print(bench.press("Use it"), bench.press("Leave it out"), sep="\n")
show("6. All answered")
print(bench.press("Use these"))
show("7. In use")
for p in [p for p in picture_set.pictures(assets / topic) if p.state == "used"][3:]:
    picture_set.switch(assets / topic, p.token, False)
bot.pictures.open(topic)
show("8. Too few")
bench.tap("v2.pics:camp_century_nuclear_ice_city", nav())
show("9. A topic without pictures")
print(draw.sheet(shots, OUT, "sheet-pictures", 2130), len(chat.messages), "messages left")
shutil.rmtree(assets)
