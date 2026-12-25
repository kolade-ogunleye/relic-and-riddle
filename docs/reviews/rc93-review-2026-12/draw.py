"""The screens as Telegram receives them, drawn by the code of this tree from stored runs of the development bot.

    python draw.py <root of the code> <copy of the development database> <folder with copies of the runs> <out folder>

The database and the runs are copies; Telegram is a stand-in (chat.py). The bookings are examples: the test bot has none.
Pictures: one PNG for each screen, and sheet.png with all of them, with Chrome's own headless mode."""
import base64
import html
import io
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from chat import Bench, Chat, use  # noqa: E402

CSS = """
*{box-sizing:border-box}body{margin:0;background:#d9d6cf;font:15px/1.36 -apple-system,"SF Pro Text","Segoe UI",sans-serif;padding:26px}
.g{display:flex;flex-wrap:wrap;gap:26px 30px;align-items:flex-start}.c{width:390px}.c>p{font-weight:600;margin:0 0 7px;color:#1d1c1a;font-size:17px}
.phone{background:#0e1621;color:#fff;border-radius:16px;padding:8px;display:flex;flex-direction:column;gap:8px;overflow:hidden}
.clip{height:640px;justify-content:flex-end}.clip.top{justify-content:flex-start}
.msg{width:346px;flex:none}.mine{align-self:flex-end;width:auto;max-width:300px}.mine .b{background:#2b5278;padding:7px 11px}
.b{background:#182533;border-radius:13px;padding:8px 11px 10px;overflow:hidden;overflow-wrap:anywhere;white-space:pre-wrap}
.b>div{margin:0 0 7px}.h{font-weight:700;font-size:17px;line-height:1.28}.h4{font-weight:700;margin-top:11px!important}
.q{background:rgba(106,179,243,.1);border-left:3px solid #6ab3f3;border-radius:4px;padding:5px 8px;font-size:14.5px}.q div{margin:0 0 5px}
.v{margin:-8px -11px 6px!important;position:relative}.v img{width:100%;height:470px;object-fit:cover;object-position:50% 40%;display:block}.v i{position:absolute;inset:0;margin:auto;width:54px;height:54px;border-radius:50%;background:rgba(0,0,0,.5);display:grid;place-items:center;font:21px sans-serif;padding-left:4px}
.s{display:flex;gap:5px;margin-right:-11px!important}.s img{width:118px;height:210px;object-fit:cover;border-radius:7px;flex:none}
.co{display:grid;grid-template-columns:1fr 1fr;gap:5px}.co img,.ph img{width:100%;max-height:300px;object-fit:cover;border-radius:7px;display:block}.duo img{height:128px}
.k{margin-top:3px;display:grid;gap:3px}.r{display:flex;gap:3px}.r span{flex:1 1 0;min-width:0;border-radius:8px;min-height:40px;padding:4px 6px;background:rgba(43,61,82,.92);font:500 14px/1.15 "Segoe UI",sans-serif;display:grid;place-items:center;white-space:nowrap;overflow:hidden}
.b .r{margin-top:-4px!important}.success{background:#2f9e55!important}.danger{background:#c94a43!important}.primary{background:#2f7fc9!important}.off{opacity:.55}
.d{background:rgba(255,255,255,.06);border-radius:7px;padding:8px 9px}.pin{border-left:2.5px solid #6ab3f3;padding:2px 9px;font-size:13px;color:#7d8e9e}.ring{align-self:center}
"""


def words(t):
    if isinstance(t, list):
        return "".join(map(words, t))
    if isinstance(t, dict):
        return f"<b>{words(t['text'])}</b>" if t["type"] == "bold" else words(t["text"])
    return html.escape(str(t))


def quoted(text):
    return (text or "").replace("<blockquote>", '<div class="q">').replace("</blockquote>", "</div>")


class Paper:
    def __init__(self, chat, seconds=48):
        self.chat, self.small = chat, {}

    def img(self, number):
        if number not in self.small:
            from PIL import Image
            data = self.chat.files.get(number)
            if not data:
                return ""
            im = Image.open(io.BytesIO(data)).convert("RGB")
            im.thumbnail((720, 1100))
            out = io.BytesIO()
            im.save(out, "JPEG", quality=80)
            self.small[number] = "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode()
        return f'<img src="{self.small[number]}">'

    def keys(self, rows, cls="k"):
        return f'<div class="{cls}">' + "".join('<div class="r">' + "".join(
            f'<span class="{b.get("style", "")}{" off" if str(b.get("callback_data", "")).startswith("v2.off") else ""}">'
            f'{html.escape(b["text"])}</span>' for b in row) + "</div>" for row in rows) + "</div>"

    def block(self, b):
        kind = b["type"]
        if kind == "paragraph":
            return f"<div>{words(b['text'])}</div>"
        if kind == "heading":
            return f'<div class="{"h" if b["size"] < 4 else "h4"}">{words(b["text"])}</div>'
        if kind == "blockquote":
            return '<div class="q">' + "".join(map(self.block, b["blocks"])) + "</div>"
        if kind == "photo":
            return f'<div class="ph">{self.img(b["photo"]["media"])}</div>'
        if kind in ("slideshow", "collage"):
            inner = "".join(self.img(x["photo"]["media"]) for x in b["blocks"])
            return f'<div class="{"s" if kind == "slideshow" else "co"}">{inner}</div>'
        if kind == "details":
            return f'<div class="d">▸ {words(b["summary"])}</div>'
        if kind == "buttons":
            return self.keys([b["buttons"]], "in")
        return ""

    def message(self, m, full=True):
        if m.get("mine"):
            return f'<div class="msg mine"><div class="b">{html.escape(m["text"])}</div></div>'
        out = ""
        if m.get("video"):
            out += f'<div class="v">{self.img(m.get("cover"))}<i>▶</i></div><div>{quoted(m.get("caption"))}</div>'
        elif m.get("photo"):
            out += f'<div class="ph">{self.img(m["photo"])}</div><div>{m.get("caption") or ""}</div>'
        if m.get("rich_message"):
            out += "".join(map(self.block, json.loads(m["rich_message"])["blocks"]))
        elif m.get("text"):
            out += f"<div>{m['text'].replace('<blockquote', '<div class=q').replace('</blockquote>', '</div>')}</div>"
        rows = json.loads(m.get("reply_markup") or "{}").get("inline_keyboard") or []
        return f'<div class="msg"><div class="b">{out}</div>{self.keys(rows) if rows else ""}</div>'


def screen(paper, title, mids, clip="", height=0):
    body = "".join(paper.message(paper.chat.messages[m]) for m in mids if m in paper.chat.messages)
    tall = f' style="height:{height}px"' if height else ""
    return f'<div class="c"><p>{html.escape(title)}</p><div class="phone {clip}"{tall}>{body}</div></div>'


def shoot(page, out, width, height):
    chrome = shutil.which("chrome") or r"C:\Program Files\Google\Chrome\Application\chrome.exe"
    out.unlink(missing_ok=True)
    profile = tempfile.mkdtemp(prefix="shot-", dir=out.parent)
    p = subprocess.Popen([chrome, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={profile}",
                          "--hide-scrollbars", "--virtual-time-budget=4000", f"--window-size={width},{height}",
                          f"--screenshot={out}", page.resolve().as_uri()], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    size, end = -1, time.time() + 60
    while time.time() < end and p.poll() is None:
        time.sleep(.7)
        now = out.stat().st_size if out.exists() else 0
        if now and now == size:
            break
        size = now
    if p.poll() is None:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
    time.sleep(.4)
    shutil.rmtree(profile, ignore_errors=True)


def sheet(groups, out, name, width=1770):
    from PIL import Image, ImageChops
    page = out / f"{name}.html"
    page.write_text(f"<!doctype html><meta charset=utf-8><style>{CSS}</style><div class=g>" + "".join(groups) + "</div>",
                    encoding="utf-8", newline="\n")
    picture = out / f"{name}.png"
    shoot(page, picture, width, 9000)
    im = Image.open(picture).convert("RGB")
    box = ImageChops.difference(im, Image.new("RGB", im.size, im.getpixel((2, im.height - 2)))).getbbox()
    im.crop((0, 0, im.width, min(im.height, box[3] + 26))).save(picture)
    page.unlink()
    return picture
