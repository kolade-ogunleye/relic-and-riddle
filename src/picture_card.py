"""A topic's pictures as one page of the navigator (rc93, step 5): two side by side, each with its own switch under it.

The page takes the place of the numbered sheet with its typed drop and keep commands, of the page of dropped pictures
and of the topic's picture menu. A tap switches the picture it stands under (picture_set: by its bytes, whatever
became of the numbers), and the same message is drawn again. Pictures that need your word are asked one at a time,
large.

Codes: v2.pics:<topic>[:<page>] opens it, v2.pic:<topic>:<picture>:<on|off> switches, v2.ask:<topic>[:<picture>] asks,
v2.say:<topic>:<picture>:<use|out> answers, v2.use:<topic>@<set> takes the set, v2.views:<topic>[:<page>] shows what
view each picture is on record with, v2.view:<topic>:<picture>:<view> corrects it (rc104).
Lock order: ours, then the message's."""

import contextlib
import html
import io
import json
import logging
import tempfile
import threading
from pathlib import Path
from typing import Any

from . import config, picture_set, review_card
from .image_review import required_photos
from .credits import PHOTO_RECORD_ERRORS, PoolBusy, author_name, load_credits
from .fitting import UNOPENED, unopened
from .review_card import bold, head, para, photo
from .telegram_ui import HOME

log = logging.getLogger(__name__)
ACTIONS = {"v2.pics", "v2.pic", "v2.ask", "v2.say", "v2.use", "v2.views", "v2.view"}
VIEW_WORDS = {"exterior": "the whole", "interior": "inside", "plan": "a plan", "detail": "a part"}
NEXT_VIEW = {"exterior": "inside", "interior": "plan", "plan": "part", "detail": "whole"}  # photo_views.VIEWS
VIEW = "v2-pictures"  # setting: which topic's page the navigator shows, and which part of it
NUMBERS = "picture-numbers"  # telegram_transport: Telegram's own number of each picture as it is shown here
PER_PAGE = 8
TILE, LARGE = (640, 512), 1600  # a picture on the page; the longer side of the one a question is about
DARK = 0.3  # a picture that is off, so the page shows at a glance what is on
BACK = {"text": "← Pictures", "callback_data": "cimages:"}
MAKING = "A video of this topic is being made: its pictures stay as they are until it is done."


def _count(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else many or one + 's'}"


def seen_set(db, topic_id: str) -> str:
    """The set of this topic as its page showed it last (telegram_images.review_digest), "" when it is not known."""
    try:
        seen = json.loads(db.get_setting(VIEW) or "{}")
        return str(seen.get("set") or "") if seen.get("topic") == topic_id else ""
    except (AttributeError, TypeError, ValueError):
        return ""


def today(data: str) -> str:
    """A picture button of an earlier release as the page that took its place: every one of them opens it, none of them
    changes or approves anything any more."""
    action, _, rest = data.partition(":")
    ref = rest.partition("@")[0].strip()
    if action in ("imagepick", "reviewpick"):
        return "cimages:all"
    if action in ("imagehelp", "review", "restore", "imgok", "imgcancel"):
        return f"v2.pics:{ref}:old" if ref and action == "imgok" else f"v2.pics:{ref}" if ref else "cimages:all"
    return data


class PictureCard:
    def __init__(self, bot):
        self.bot, self.db = bot, bot.db
        self._lock = threading.RLock()

    # ---------------------------------------------------------- what is shown
    def view(self) -> dict[str, Any]:
        try:
            view = json.loads(self.db.get_setting(VIEW) or "{}")
        except ValueError:
            view = {}
        return view if isinstance(view, dict) else {}

    def _topic(self, ref: str) -> dict[str, Any]:
        from .telegram_images import topic_for

        return topic_for(self.db, ref, check_producing=False)

    @staticmethod
    def _folder(topic: dict[str, Any]) -> Path:
        return Path(config.ASSETS_DIR) / topic["id"]

    def _making(self, topic: dict[str, Any]) -> bool:
        with self.db._conn() as conn:
            return bool(
                conn.execute("SELECT 1 FROM runs WHERE topic_id=? AND status='producing'", (topic["id"],)).fetchone()
            )

    def _top(self, topic: dict[str, Any], *lines: str) -> list[dict[str, Any]]:
        from .bot_identity import first_line
        from .control import runs_are_dry

        first = review_card.plain_text(first_line(self.bot.bot_token, not runs_are_dry(self.db)))
        return [
            *([para(bold(first))] if first else []),
            head(f"{topic['serial']}. {topic['title']}"),
            *[para(line) for line in lines if line],
        ]

    def _doors(self, topic: dict[str, Any], ref: str, more: str = "🔎 Find more", lead: bool = False) -> list:
        """Find more and Send my own, as they are now: a search that runs says so, one that cannot run is not
        offered."""
        from .control import job_button
        from .telegram_images import fetch_hold, subject_line

        own = {"text": "📎 Send my own", "callback_data": f"upload:{ref}"}
        rows: list[list[dict[str, Any]]] = (
            [[own]]
            if fetch_hold(topic["id"])
            else [[{**job_button(self.db, f"fetchimages:{ref}", more), **({"style": "primary"} if lead else {})}, own]]
        )
        rows.append([{"text": "🎞 Archive film", "callback_data": f"filmlist:{ref}"}])
        if subject_line(topic["id"], topic["serial"])[1]:  # the page its pictures are checked against (rc87)
            rows.append([{"text": "📖 Set the subject page", "copy_text": {"text": f"/photos {ref} subject "}}])
        return rows

    def _page(self, topic: dict[str, Any], view: dict[str, Any], notice: str = ""):
        """The topic's page: (its blocks, its buttons)."""
        from .control import documentary_photos
        from .telegram_images import fetch_hold, last_picture_shortage, review_digest, subject_line, topic_ref

        ref, folder, need = topic_ref(topic["id"]), self._folder(topic), required_photos()
        try:
            data = load_credits(folder)
            listed = picture_set.pictures(folder, data)
        except PHOTO_RECORD_ERRORS as e:
            log.warning("The pictures of %s cannot be read: %s", topic["id"], e)
            return [
                *self._top(topic, "⚠️ The record of its pictures cannot be read, so nothing can be changed here.")
            ], [[BACK, HOME]]
        notes = [notice] if notice else []
        making = self._making(topic)
        if not making and not view.get("views") and (shortage := last_picture_shortage(self.db, topic["id"])):
            notes.append("⚠️ " + shortage)
        small = [subject_line(topic["id"], topic["serial"])[0], fetch_hold(topic["id"])]
        if not listed:
            return [*self._top(topic, *notes, f"No pictures yet. A video needs {need} at minimum.", *small)], [
                *self._doors(topic, ref, lead=True),
                [BACK, HOME],
            ]
        on, fresh = (sum(p.state in states for p in listed) for states in (picture_set.ON, ("fresh",)))
        people, licence = sum(p.state == "people" for p in listed), sum(p.state == "licence" for p in listed)
        pages = -(-len(listed) // PER_PAGE)
        page = min(max(int(view.get("page") or 0), 0), pages - 1)
        view["page"], view["set"] = page, review_digest(folder, drawing=True)
        yours, missing = picture_set.approved(data), max(0, need - on)
        lent = yours and bool(missing) and on + people >= need  # an automatic video takes those with people too
        if making:
            state = "🎬 " + MAKING
        elif fresh and yours and (lent or not missing):
            state = "⏳ Selection saved. Only pictures that pass the checks can be used."
        elif yours and (lent or not missing):
            state = "✅ In use. The next video of this topic takes them."
        elif missing:
            state = f"⛔ {missing} too few. Switch more on, or find more."
        else:
            state = "Tap under a picture to switch it on or off."
        out = self._top(
            topic,
            " · ".join(
                x
                for x in (f"{on} selected · {on - fresh} usable · {fresh} awaiting checks" if fresh else f"{on} used",
                          f"a video needs {need} at minimum",
                          f"page {page + 1} of {pages}" if pages > 1 else "")
                if x
            ),
            *notes,
            state,
            "⚠️ The final edit may need more distinct pictures." if on == need and not making else "",
        )
        if people:
            them = "it" if people == 1 else "them"
            out.append(
                para(
                    f"❓ {_count(people, 'shows', 'show')} people of today. "
                    + (
                        f"If you do not answer, a video takes {them} only if the others run short."
                        if not missing or fresh
                        else f"Without {them} there are {on} of {need}, so if you do not answer, an automatic video "
                        f"takes {them}."
                    )
                )
            )
        if fresh:
            out.append(
                para(
                    f"▫️ {_count(fresh, 'is', 'are')} not checked yet. The check looks at "
                    f"{'it' if fresh == 1 else 'them'} before a video does."
                )
            )
        if licence:
            out.append(
                para(
                    f"⚖️ {_count(licence, 'has', 'have')} a doubtful licence. A video never uses "
                    f"{'it' if licence == 1 else 'them'}."
                )
            )
        if barred := sum(p.state == "barred" for p in listed):
            out.append(
                para(
                    f"{_count(barred, 'has', 'have')} a licence we do not use, so "
                    f"{'it stays' if barred == 1 else 'they stay'}"
                    " off."
                )
            )
        by_view = bool(view.get("views"))
        if by_view:
            out = self._top(
                topic,
                f"What each picture shows · page {page + 1} of {pages}",
                *notes,
                "A sentence that no picture shows gets one of the whole, never a part. Tap a wrong one to change it.",
            )
        shown = listed[page * PER_PAGE : (page + 1) * PER_PAGE]
        left_out: dict[str, list[str]] = {}
        for p in shown:
            if p.state == "spare" or (p.state == "off" and not p.row.get(picture_set.OFF)):
                left_out.setdefault(picture_set.not_counted(p.row), []).append(str(p.number))
        if unopened(data["images"]) and not missing:
            out.append(para(f"⛔ {UNOPENED}. Find more, or send your own."))
        if left_out:
            out.append(para("Not counted: " + "; ".join(f"{', '.join(n)}: {why}" for why, n in left_out.items()) + "."))
        numbers = self._numbers(shown)
        for at in range(0, len(shown), 2):
            pair = shown[at : at + 2]
            seen = [photo(numbers[p.token]) for p in pair if numbers.get(p.token)]
            if len(seen) == 2:
                out.append({"type": "collage", "blocks": seen})
            else:  # one could not be shown: said, never left out in silence
                out += [
                    *seen,
                    *[para(f"⚠️ Picture {p.number} could not be shown.") for p in pair if not numbers.get(p.token)],
                ]
            button = self._view_button if by_view else self._switch_button
            out.append({"type": "buttons", "buttons": [button(ref, p) for p in pair]})
        if doc := documentary_photos(topic["id"], data["images"]):
            small.insert(0, doc[0].upper() + doc[1:] + ".")
        out += [para(line) for line in small if line]

        def dead(words: str) -> dict[str, str]:
            return {"text": words, "callback_data": f"v2.off:{ref}"}

        rows, turn = [], "v2.views" if by_view else "v2.pics"
        if pages > 1:
            rows.append(
                [
                    {"text": "◀", "callback_data": f"{turn}:{ref}:{page - 1}"} if page else dead("·"),
                    dead(f"{page + 1} of {pages}"),
                    {"text": "▶", "callback_data": f"{turn}:{ref}:{page + 1}"} if page + 1 < pages else dead("·"),
                ]
            )
        if by_view:
            return out, [*rows, [{"text": "▦ On or off", "callback_data": f"v2.pics:{ref}:{page}"}], [BACK, HOME]]
        asked = people + licence
        if asked and not making and not (yours and not people):
            rows.append(
                [
                    {
                        "text": f"Answer {_count(asked, 'question')} ▶",
                        "style": "primary",
                        "callback_data": f"v2.ask:{ref}",
                    }
                ]
            )
        if making:
            rows.append([dead("🎬 A video is being made")])
        elif fresh and (lent or (yours and not missing and not people)):
            rows.append([dead(f"⏳ {fresh} awaiting checks")])
        elif lent:
            rows.append([dead(f"✅ In use · {_count(on + people, 'picture')}")])
        elif missing:
            rows.append([dead(f"{missing} too few")])
        elif yours and not people:
            rows.append([dead(f"✅ In use · {_count(on, 'picture')}")])
        else:
            rows.append(
                [
                    {
                        "text": f"Use these {on} pictures",
                        "style": "success",
                        "callback_data": f"v2.use:{ref}@{view['set']}",
                    }
                ]
            )
        rows += self._doors(
            topic, ref, f"🔎 Find {missing} more" if missing else "🔎 Find more", lead=bool(missing and not asked)
        )
        rows.append([{"text": "👁 What each shows", "callback_data": f"v2.views:{ref}:{page}"}])
        return out, [*rows, [BACK, HOME]]

    @staticmethod
    def _view_button(ref: str, p: picture_set.Picture) -> dict[str, str]:
        """The view on its record, "✎" where it is your word; a tap makes it the next one."""
        from .photo_views import current, yours
        from .scene_planner import _stand_in_view

        row = current(p.row, p.path)
        now = _stand_in_view(row)
        mark = "✎ " if yours(row) else ""
        return {
            "text": f"{mark}{p.number} · {VIEW_WORDS.get(now, 'not known')}",
            "callback_data": f"v2.view:{ref}:{p.token}:{NEXT_VIEW.get(now, 'whole')}",
        }

    @staticmethod
    def _switch_button(ref: str, p: picture_set.Picture) -> dict[str, str]:
        if p.state in ("people", "licence"):
            words = f"❓ {p.number} · people: use it?" if p.state == "people" else f"⚖️ {p.number} · its licence?"
            return {"text": words, "callback_data": f"v2.ask:{ref}:{p.token}"}
        if p.state == "barred":
            return {"text": f"✕ {p.number} · licence not used", "callback_data": f"v2.off:{ref}"}
        return {
            "callback_data": f"v2.pic:{ref}:{p.token}:{'off' if p.state in picture_set.ON else 'on'}",
            **(
                {"text": f"✓ {p.number} · used", "style": "success"}
                if p.state == "used"
                else {"text": f"✓ {p.number} · to be checked"}
                if p.state == "fresh"
                else {"text": f"✕ {p.number} · not used"}
            ),
        }

    def _question(self, topic: dict[str, Any], view: dict[str, Any], notice: str = ""):
        """One picture that needs your word, large. None when none does any more."""
        from .telegram_images import topic_ref

        ref, listed = topic_ref(topic["id"]), picture_set.pictures(self._folder(topic))
        asked = [p for p in listed if p.state in ("people", "licence")]
        p = next((p for p in asked if p.token == view.get("ask")), None) or (asked[0] if asked else None)
        if not p:
            return None
        view["ask"], view["page"] = p.token, (p.number - 1) // PER_PAGE
        at = asked.index(p)
        number = self._numbers([p], large=True).get(p.token)
        licence = " · ".join(str(x) for x in (p.row.get("license"), author_name(p.row)) if x)
        said = (
            [bold("❓ People of today stand out"), f"\n{p.why}\nIts licence is in order. Use it?"]
            if p.state == "people"
            else [
                bold("⚖️ Its licence is not in order"),
                f"\n{p.why[:1].upper() + p.why[1:]}. A video never uses it like this.",
            ]
        )
        out = [
            *self._top(topic, notice),
            para(f"Picture {p.number} of {len(listed)} · question {at + 1} of {len(asked)}"),
            photo(number) if number else para("⚠️ The picture could not be shown."),
            {"type": "blockquote", "blocks": [para(*said)]},
            *([para(licence)] if licence else []),
        ]
        source = str(p.row.get("source_url") or "")
        leave = {"text": "✕ Leave it out", "callback_data": f"v2.say:{ref}:{p.token}:out"}
        rows = [
            [{"text": "✓ Use it", "style": "success", "callback_data": f"v2.say:{ref}:{p.token}:use"}, leave]
            if p.state == "people"
            else [leave]
        ]
        if len(asked) > 1:
            rows.append(
                [
                    {
                        "text": "Later: next question ▶",
                        "callback_data": f"v2.ask:{ref}:{asked[(at + 1) % len(asked)].token}",
                    }
                ]
            )
        if source.startswith(("https://", "http://")):
            rows.append([{"text": "🔗 Where it comes from", "url": source}])
        rows.append([{"text": "▦ All pictures", "callback_data": f"v2.pics:{ref}:{view['page']}"}, HOME])
        return out, rows

    # ---------------------------------------------------------- the pictures themselves
    @staticmethod
    def _draw_tile(path: Path, on: bool, large: bool) -> bytes:
        from PIL import Image, ImageEnhance, ImageOps

        with Image.open(path) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
            if large:
                im.thumbnail((LARGE, LARGE))
            else:
                im = ImageOps.fit(im, TILE)
            if not on:
                im = ImageEnhance.Brightness(im).enhance(DARK)
            out = io.BytesIO()
            im.save(out, "JPEG", quality=85)
        return out.getvalue()

    def _numbers(self, shown: list[picture_set.Picture], large: bool = False) -> dict[str, str]:
        """Telegram's own number for each picture as it is shown now, by its token. A picture is sent once, on and off
        together, so a switch only draws the page again; what was sent is removed at once."""
        from .credits import sha256_file
        from .telegram_state import get, put

        def key(p, on):
            return f"{p.token}:{'large' if large else 'on' if on else 'off'}:1"

        want = [
            (p, on)
            for p in shown
            for on in ((True,) if large else (True, False))
            if not get(self.db, NUMBERS, key(p, on))
        ]
        if want:
            sent: list[int] = []
            with tempfile.TemporaryDirectory() as folder:
                items = []
                for n, (p, on) in enumerate(want):
                    path = Path(folder) / f"{n}.jpg"
                    try:
                        path.write_bytes(self._draw_tile(p.path, on, large))
                    except Exception as e:  # noqa: BLE001 - a file nobody can open: the page says so
                        log.warning("Picture %s cannot be drawn: %s", p.path.name, e)
                        continue
                    items.append({"path": str(path), "sha256": sha256_file(path), "key": key(p, on)})
                try:
                    found = self.bot.review._upload_pictures("", items, sent)
                finally:
                    if sent:
                        self.bot.delete_messages(sent)
            for item in items:
                if number := found.get(item["sha256"]):
                    put(self.db, NUMBERS, item["key"], number)
        return {
            p.token: number
            for p in shown
            if (number := get(self.db, NUMBERS, key(p, p.state not in ("off", "spare", "barred"))))
        }

    # ---------------------------------------------------------- drawing
    def open(self, ref: str, page: int = 0, notice: str = "", ask: str | None = None, views: bool = False) -> bool:
        """Shows the topic's pictures in the navigator. True when Telegram took the page."""
        with self._lock:
            topic = self._topic(ref)
            view = {"topic": topic["id"], "page": page, "ask": ask, "views": views}
            drawn = self._question(topic, view, notice) if ask is not None else None
            return self._draw(view, *(drawn or self._page(topic, view, notice)))

    def _draw(self, view: dict[str, Any], blocks, rows) -> bool:
        from .telegram_images import topic_ref

        review, stored = self.bot.review, self.db.get_setting("telegram_dashboard_id")
        old = self.bot._current_panel(int(stored)) if stored and stored.isdigit() else None
        if old and review.message() == old:
            review.left(old)  # an open review is left: its video goes with it
        blocks = review_card.fit(blocks)
        outcome = "gone"
        if old and not self.bot._is_media(old):
            with self.bot._message_lock(old):
                outcome = review._edit(
                    old,
                    "editMessageText",
                    review._card_data(blocks, rows),
                    review._card_data(review._without_pictures(blocks), rows),
                )
        mid = old
        if outcome in ("gone", "unknown"):
            mid = review._send_card(blocks, rows)
            if not mid:
                return False
            review._take_navigator(old, mid, rows)
            if old:
                with contextlib.suppress(Exception):
                    if not self.bot.delete_message(old):
                        self.bot._strip_buttons(old)
        elif outcome == "refused":
            return False
        self.db.set_setting(VIEW, json.dumps({**view, "mid": mid}))
        self.bot.__dict__.setdefault("_content", {})[mid] = ("🖼 Pictures", rows)
        self.bot._record_kind(mid, media=False)
        with self.bot._panel_lock:
            self.bot._panel_screen[mid] = f"v2.pics:{topic_ref(view['topic'])}:{view['page']}"
            self.bot._panel_trail[mid] = ["cdash:", "cimages:"]
        from .telegram_bot import _PANEL

        if (panel := _PANEL.get()) and panel[0] is self.bot:
            panel[3] = True  # the command drew its own page: "Done." was written over the one a typed /photos 4 opened
        return True

    # ---------------------------------------------------------- taps
    def tap(self, cq: dict[str, Any]) -> None:
        """A tap on the page. Always answered; the page is drawn as the set is now, whatever the tap did."""
        action, _, rest = str(cq.get("data", "")).partition(":")
        said = ""
        with self._lock:
            try:
                said = self._tap(action, rest)
            except Exception as e:  # noqa: BLE001 - a tap always gets its answer
                from .telegram_images import UnknownReference

                log.warning("Picture tap %s failed: %s", action, e)
                mid = (cq.get("message") or {}).get("message_id")
                if mid and isinstance(e, UnknownReference):  # a button of a topic that has gone: said where it stood
                    from .telegram_bot import refusal_screen

                    text, _ = refusal_screen(e, tapped=True)
                    self.bot.show_navigation_panel(mid, text, [[BACK, HOME]])
                said = (
                    str(e)
                    if isinstance(e, (UnknownReference, ValueError))
                    else "That did not finish. Look at the page before you tap again."
                )
        self.bot._answer_callback(cq.get("id", ""), html.unescape(said)[:200])

    def _tap(self, action: str, rest: str) -> str:
        from .credits import StalePhotoSelection
        from .publication_lock import publication_lock
        from .telegram_images import topic_ref

        ref, _, arg = rest.partition("@" if action == "v2.use" else ":")
        topic = self._topic(ref)
        ref, view = topic_ref(topic["id"]), self.view()
        page = int(view.get("page") or 0) if view.get("topic") == topic["id"] else 0
        if action == "v2.pics":
            old = arg == "old"  # Approve on a sheet of an earlier release: what it showed is not what stands here
            opened = self.open(
                ref,
                int(arg) if arg.isdigit() else page,
                notice="That button is from an earlier version. Nothing was approved: look, then use them here."
                if old
                else "",
            )
            return "" if opened else "The page was not drawn: Telegram did not take it. Try again."
        if action == "v2.views":
            opened = self.open(ref, int(arg) if arg.isdigit() else page, views=True)
            return "" if opened else "The page was not drawn: Telegram did not take it. Try again."
        if action == "v2.ask":
            return (
                "" if self.open(ref, page, ask=arg) else "The page was not drawn: Telegram did not take it. Try again."
            )
        folder, said, ask = self._folder(topic), "", None
        if self._making(topic):
            self.open(ref, page, views=action == "v2.view")
            return MAKING
        try:
            with publication_lock(self.db.db_path, "topic-images:" + topic["id"]):
                if action == "v2.view":
                    from .photo_views import current, say
                    from .scene_planner import _stand_in_view

                    wanted, _, to = arg.partition(":")
                    before = next((p for p in picture_set.pictures(folder) if p.token == wanted), None)
                    if not before:
                        raise StalePhotoSelection(picture_set.GONE)
                    expected = _stand_in_view(current(before.row, before.path))
                    if to != NEXT_VIEW.get(expected, "whole"):
                        raise StalePhotoSelection("Open the current view button. Nothing was changed.")
                    now = say(folder, wanted, to, expected=expected)
                    said = f"{before.number} shows {VIEW_WORDS[now]} now"
                elif action == "v2.use":
                    count, fresh = picture_set.use(folder, arg)
                    said = (f"{count} selected · {fresh} awaiting checks." if fresh
                            else f"In use: {_count(count, 'picture')}.")
                else:
                    wanted, _, answer = arg.partition(":")
                    # Old licence labels carried only a token. A rights correction
                    # can leave the token unchanged without authorizing a switch.
                    choices = ("use", "out") if action == "v2.say" else ("on", "off")
                    if answer not in choices:
                        raise StalePhotoSelection("Open the current picture button. Nothing was changed.")
                    before = next((p for p in picture_set.pictures(folder) if p.token == wanted), None)
                    if not before:
                        raise StalePhotoSelection(picture_set.GONE)
                    # the button says what it was drawn to do: a second tap on it changes nothing
                    on = answer in ("use", "on")
                    if action == "v2.say" or on != (before.state in picture_set.ON):
                        picture_set.switch(folder, wanted, on)
                    now = next((p for p in picture_set.pictures(folder) if p.token == wanted), None)
                    used = bool(now and now.state in picture_set.ON)
                    said = f"{before.number} is {'used' if used else 'not used'} now"
                    if now and now.state == "fresh":
                        said = f"{before.number} selected, awaiting checks."
                    if on and not used:
                        said = "It is not used all the same: the set has a picture that is nearly the same."
                    ask = "" if action == "v2.say" else None
        except (StalePhotoSelection, PoolBusy) as e:
            said = str(e)
        if not self.open(ref, page, ask=ask, views=action == "v2.view"):
            return (said + ". " if said else "") + "The page was not drawn anew: Telegram did not take it."
        return said
