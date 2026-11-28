"""Reading a C-gate caption event (freeze c6 cgate, 2026-11-28; operator decision 1, OPERATOR-DECISIONS-2026-11-28.md):
every word of the burst is drawn; a word not yet spoken is in COL_FUTURE (the derived dim) with no ease; the word
being spoken now eases its colour from COL_FUTURE (\\t(0,ms,\\c<its colour>)); a spoken word is in its colour. The
tests written for the hidden placeholders (CAPTION_HIDDEN, until 2026-11-28) read the events through these."""
import re

TOK = re.compile(r"\{([^}]*)\}|([^{]+)")


def _future():
    from src import video_composer as vc
    return vc._col_future().upper()


def word_states(body: str) -> list[tuple[str, str, str]]:
    """[(word, colour, state)] of a CapText event body, a word's parts (a gold core, its bone punctuation) joined:
    colour is the word's main part's drawn colour (an ease's target), state "dim", "now" or "spoken"."""
    fut = _future()
    out, colour, easing, cur = [], None, False, None
    for tag, text in TOK.findall(body):
        if tag:
            cs = re.findall(r"\\c(&H[0-9A-Fa-f]{8}&)", tag)
            if cs:
                easing = "\\t(" in tag and "\\c" in tag.split("\\t(", 1)[1]
                colour = cs[-1].upper()
            continue
        for i, piece in enumerate(text.split(" ")):
            if i > 0:
                cur = None
            if not piece:
                continue
            state = "now" if easing else "dim" if colour == fut else "spoken"
            if cur is None:
                cur = [piece, colour, state, [(colour, state)]]
                out.append(cur)
            else:
                cur[0] += piece
                cur[3].append((colour, state))
                if state == "now":
                    cur[2] = "now"
    res = []
    for w, c, s, parts in out:
        res.append((w, c if len(parts) == 1 else _main_colour(parts), s))
    return res


def _main_colour(parts):
    """A word of several parts: its gold part's colour where one is gold, else its first part's."""
    from src import video_composer as vc
    gold = vc._col_emphasis().upper()
    return gold if any(c == gold for c, _ in parts) else parts[0][0]


def spoken(body: str) -> str:
    """The body's words already spoken or being spoken, as plain text (what the hidden placeholders' visible part
    held until 2026-11-28)."""
    return " ".join(w for w, _, s in word_states(body) if s != "dim")


def dim_words(body: str) -> list[str]:
    return [w for w, _, s in word_states(body) if s == "dim"]


def is_final(body: str) -> bool:
    """No word of the event is still to be spoken (the burst's last event: what `CAPTION_HIDDEN not in t` meant)."""
    return not dim_words(body)
