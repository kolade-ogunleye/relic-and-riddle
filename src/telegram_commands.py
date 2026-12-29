"""Public operator commands (the "/" menu and Help), grouped by what the operator is doing. Each command has
few arguments and, where a family of actions belongs together, subcommands (/queue bump 4) instead of more
commands. A description is what stands before the first " · " and is true as it is written; the forms follow, each
one copyable, and a note stands in [brackets]. Help names every form that works: the others are in SILENT, with why
(tests/test_rc102_commands.py compares both ways)."""
TYPED_ONLY = "Typed only"   # in Help, not in the menu
GROUPS = {
    "Everyday": [
        ("dashboard", "Home: what needs you, the next post, the queue"),
        ("reviews", "Videos that wait for your yes or no · 2 · history · [2: the review with that number]"),
        ("posts", "What goes out next, what went out, and what failed · 5 · slots · now 5 · move 5 · cancel 5 · retry "
                  "5 · slides 5 · "
                  "reels · facebook · facebook week · [5: the episode's number on Posting. slots: the week, day by "
                  "day. "
                  "now, cancel and retry ask first; move shows the free times. slides: "
                  "correct the words of a waiting carousel. reels: one or two Reels a day]"),
        ("queue", "Your topics: which are ready, what the others wait for · 4 · all · bump 4 · drop 4 · requeue 4 · "
                  "undo · next · [4: that topic. Several at once: bump 4 7 9, or drop 7-9. undo takes back the last "
                  "drop only. next: the topic the next run makes]"),
        ("photos", "A topic's pictures: look, find more, send, switch off · 4 · 4 fetch · 4 upload · 4 drop 8 9 · "
                   "4 keep 8 9 · 4 subject Page title · [Tap under a picture to switch it on or off. The numbers are "
                   "those of its page. Subject names the topic's English Wikipedia page, which its pictures are "
                   "checked "
                   "against.]"),
        ("render", "Make one video now; it costs money and comes to you first · 4 · fresh script · reuse 12 · "
                   "[4: that topic; it moves to the front. fresh STEP: that step and the later ones again (facts, "
                   "script, "
                   "voice, music, clips). reuse N: what run N made and passed, for its own topic. It works while "
                   "paused "
                   "too]"),
        ("produce", "Make several videos, each after you decide on the last one · 3 · [from 1 to 14]"),
        ("status", "What is wrong now, and whether each part works · [Money and counts: /figures. The disk: /storage]"),
        ("pause", "No video starts and no post goes out by itself · [A video that is being made goes on. /render and "
                  "Post now still work]"),
        ("resume", "Videos start and posts go out by themselves again"),
        ("help", "Every command, with its forms · topics · results · trouble · typed"),
    ],
    "Topics": [
        ("add", "Add a topic by its title; pictures and facts come later · The Lost Labyrinth · "
                "[With the page it comes from: /add Title | https://page]"),
        ("ideas", "Ideas for new topics, checked and ready to add · waiting · research · [waiting: those only you can "
                  "decide on. research: a paid search, which starts at once]"),
    ],
    "Results and money": [
        ("analytics", "How your videos did on every platform · ig · fb · yt · ytlong · carousels · videos · 3 · "
                      "chart · [3: the number on videos]"),
        ("digest", "The week: what went wrong, your reports, the results"),
        ("claude", "Claude first or Gemini: turn on or off, spending limits · off · openai · [off acts at once; "
                   "turning on is a button and asks first. The limits have buttons too. Typed, each acts at once: "
                   "cap N, dollars a billing cycle; brake N, dollars a day; day N, the day the cycle starts. openai: "
                   "the model that takes text work when Claude is out, with what it spent; after it, on asks "
                   "first; off, last (the last tier only) and its own dollars a day act at once]"),
        ("sources", "Compares an episode's sentences with their sources; it warns · on · off · [Both act at once. "
                    "What may say more than its source stands on the review; no text changes. At most $1 a video. "
                    "Button: Status, Sources]"),
    ],
    "Trouble": [
        ("alerts", "Every message of the last 90 days · clear · [clear empties the news on the pinned card; Undo for "
                   "30 "
                   "seconds]"),
        ("jobs", "What is running now, and how to cancel it"),
        ("accounts", "Test now whether the posting accounts work"),
        ("issue", "Report a problem, with a screenshot if you like · [Reply to a card to attach it, or send a photo "
                  "with "
                  "/issue and your words. Your reports are on /digest]"),
        ("clear", "Tidy the chat; reviews and running videos stay"),
        ("deploy", "Look now for a new signed version; it installs when idle · [Only on the real bot. It looks by "
                   "itself "
                   "every 2 minutes]"),
    ],
    TYPED_ONLY: [
        ("progress", "The video being made, and its steps · [Button: Home, Show the progress]"),
        ("activity", "What you tapped and typed, with times · 50 · agent on · agent off · [50: that many lines, at "
                     "most "
                     "50. agent: a tester's taps count apart. Button: Status, All figures, Activity]"),
        ("music", "Library music: listen, keep or remove, find more · find · review · library · [Button: Status, Music]"),
        ("footage", "Send your own clip, or check a topic's archive film · 4 · 4 find · [Button: a topic's pictures, "
                    "Archive film. Its sheet shows the source and the licence and gives the lines to copy for Use and "
                    "Drop. find searches the Internet Archive. Your own clip: send it, up to 20 MB, with the caption "
                    "/footage 4 | source: URL | licence: CC BY 4.0 | licence_url: URL | author: Name]"),
        ("figures", "All figures: runs, bookings, money · [Button: Status, All figures]"),
        ("storage", "The disk: what is full, what can go · [Button: Status, Storage]"),
        ("autopilot", "Work by itself: on or off, videos ahead · [Button: Status, Work by itself]"),
    ],
}
FIRST_LINE = {TYPED_ONLY: "These are not in the menu. Type them, or use the button named."}
# They refuse anywhere else
DEVELOPMENT_FORMS = {"claude": ("compare", "compare result", "openai compare", "openai pictures",
                                "openai facts", "openai checker", "openai result"),
                     "sources": ("check dev opus",)}

# Telegram's own first command (sent when the chat is opened) is the Dashboard. The others are the names the pages
# carry (2026-12-26: /posting was unknown although the page is called Posting): a test types each page's own name.
ALIASES = {"start": "dashboard", "home": "dashboard", "pictures": "photos", "posting": "posts", "week": "posts slots",
           "slides": "posts slides",
           "reels": "posts reels", "facebook": "posts facebook", "history": "reviews history", "audience": "analytics",
           "reports": "digest", "storage": "v2.storage", "figures": "v2.figures", "happened": "alerts",
           "aside": "v2.aside", "autopilot": "v2.self", "openai": "claude openai"}
# Commands that ended (operator, 2026-12-28), and the one line each is answered with. None may promise what it did.
RETIRED = {"ask": "See /status or /posts.", "improve": "See /digest.", "improvements": "See /digest.",
           "covers": "The cover is on the review: /reviews."}

# What a first word (of /photos and /footage: also a second one) stands for: the handler's own name of the action.
PHOTO_VERBS = {"fetch": "fetchimages", "review": "review", "keep": "keep", "drop": "drop", "unkeep": "unkeep",
               "upload": "upload", "restore": "restore", "subject": "photosubject"}
QUEUE_VERBS = {"bump": "bump", "drop": "drop_topic", "requeue": "requeue", "undo": "undo", "next": "next", "add": "add"}
FILM_VERBS = {"find": "filmfind", "use": "filmuse", "real": "filmreal", "drop": "filmdrop"}
POSTS_VERBS = ("now", "move", "cancel", "retry", "slides")
POSTS_PAGES = ("slots", "reels", "facebook")
IDEA_VERBS = {"research": "propose", "waiting": "proposals"}
RENDER_VERBS = ("fresh", "reuse")
REVIEW_VERBS = {"history": "history"}
MUSIC_VERBS = ("find", "library")
CLAUDE_VERBS = ("cap", "brake", "day", "off")
OPENAI_PAGE = ("openai",)                # /claude openai: OpenAI's own page (src/openai_tier.py)
OPENAI_VERBS = ("off", "last", "brake")  # after it, each acts at once; "on" asks first (OPENAI_ASKS)
OPENAI_ASKS = ("on",)                    # anything else is the page, or a measurement on the test bot
SOURCES_VERBS = ("on", "off")
# Every word a command takes, those the handler reads itself included ("N": a number)
WORDS = {
    "queue": (*QUEUE_VERBS, "N", "all", "full"), "footage": ("N", *FILM_VERBS), "render": ("N", *RENDER_VERBS),
    "reviews": ("N", *REVIEW_VERBS), "posts": ("N", *POSTS_VERBS, *POSTS_PAGES),
    "claude": (*CLAUDE_VERBS, "compare", *OPENAI_PAGE),
    "sources": (*SOURCES_VERBS, "check"),
    "photos": ("N", *PHOTO_VERBS), "ideas": tuple(IDEA_VERBS), "music": (*MUSIC_VERBS, "review", "N"),
    "analytics": ("ig", "fb", "yt", "ytlong", "carousels", "videos", "chart", "run", "N"),
    "alerts": ("clear", "restore"), "activity": ("N", "agent"), "clear": ("N", "all"), "produce": ("N",),
    "progress": ("N",),
}
# Forms that work and that Help does not name, each with why. Nothing else may be missing there.
SILENT = {
    ("queue", "add"): "a second name of /add", ("queue", "full"): "a second name of all",
    ("photos", "review"): "a second name of /photos 4", ("photos", "unkeep"): "a second name of drop",
    ("photos", "restore"): "a second name of keep", ("footage", "use"): "its film sheet gives the line to copy",
    ("footage", "real"): "its film sheet gives the line to copy",
    ("footage", "drop"): "its film sheet gives the line to copy", ("music", "N"): "the review has a button for it",
    ("analytics", "run"): "the number on videos does it", ("alerts", "restore"): "a button's own form",
    ("clear", "N"): "how far back to look: 500 messages do", ("clear", "all"): "how far back to look",
    ("progress", "N"): "a card's own form", ("claude", "compare"): "in Help on the test bot, the only one it runs on",
    ("sources", "check"): "in Help on the test bot, the only one it runs on",
    ("review", ""): "a slip of the finger for /reviews",
}


def menu():
    """What Telegram's menu shows."""
    return [{"command": command, "description": description.split(" · ")[0]}
            for name, group in GROUPS.items() if name != TYPED_ONLY for command, description in group]


def public():
    """Every command that can be typed: the menu's, those only typed, and the pages' other names."""
    return {command for group in GROUPS.values() for command, _ in group} | set(ALIASES)


def retired(command):
    """The one line that answers a command that ended, or None."""
    return f"/{command} is gone. {RETIRED[command]}" if command in RETIRED else None


# How the groups were named until rc102: texts still in the chat, and what is typed from habit
OLD_GROUPS = {"pictures": "Everyday", "photos": "Everyday", "diagnostics": "Trouble", "diag": "Trouble"}


def find_group(name):
    """The group a typed or tapped name means: any case, its first word or a prefix (/help topics, results, typed)."""
    wanted = (name or "").strip().lower()
    if not wanted:
        return None
    return next((g for g in GROUPS if g.lower() == wanted), None) or OLD_GROUPS.get(wanted.split()[0]) or next(
        (g for g in GROUPS if g.lower().startswith(wanted) or g.lower().split()[0] == wanted), None)


def help_text(group=None):
    """One group's commands, each on its own line, its forms under it (three to a line, each one copyable:
    "/render 4"), and a note in [brackets] in italics, never as a command to copy; every group when none is named."""
    import html

    from . import config
    groups = {group: GROUPS[group]} if group in GROUPS else GROUPS
    blocks = []
    for name, commands in groups.items():
        lines = [f"<b>{name}</b>"] + ([f"<i>{FIRST_LINE[name]}</i>"] if name in FIRST_LINE else [])
        for command, description in commands:
            what, *rest = description.split(" · ")
            rest += DEVELOPMENT_FORMS.get(command, ()) if config.RELIC_ENVIRONMENT == "development" else ()
            forms = [f"<code>/{command} {f}</code>" for f in rest if not f.startswith("[")]
            notes = [f"<i>{html.escape(f.strip('[]'))}</i>" for f in rest if f.startswith("[")]
            lines.append(f"/{command} — {what}")
            for i in range(0, len(forms), 3):
                lines.append("    " + "   ".join(forms[i:i + 3]))
            lines += ["    " + n for n in notes]
        if name == TYPED_ONLY:
            other = [a for a in ALIASES if a != "start" and a not in {c for c, _ in commands}]
            lines.append("Other names of the same pages: " + ", ".join(f"/{a}" for a in other))
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def normalise_command(command, args):
    """(command, args) as the handler knows them: an alias becomes its new form, and a subcommand of /queue,
    /render, /reviews, /posts, /photos, /ideas, /music or /activity becomes the action it stands for.
    Idempotent, so the bot and the handler may both apply it."""
    command, args = (command or "").strip().lower(), (args or "").strip()
    if command in ALIASES:
        head, _, rest = ALIASES[command].partition(" ")
        command, args = head, (rest + " " + args).strip()
    words = args.split()
    first = words[0].lower() if words else ""
    rest = " ".join(words[1:])
    if command == "queue":
        if first in QUEUE_VERBS:
            return QUEUE_VERBS[first], rest
        if args.isdecimal():   # one topic by its number (control.typed_number names it)
            return "topicnumber", args
    elif command == "footage" and words and "|" not in args:  # an upload's caption carries "|" and stays as it is
        action = words[1].lower() if len(words) > 1 else ""
        if action in FILM_VERBS:
            return FILM_VERBS[action], " ".join([words[0]] + words[2:])
        if len(words) == 1:
            return "filmlist", words[0]
    elif command == "sources":   # /sources · /sources on · /sources check dev opus
        return ("v2.srcset" if first in SOURCES_VERBS else "v2.sources"), args
    elif command == "render":
        if first in RENDER_VERBS:
            return "runopt", args
        # A typed number is marked "#N": a tapped Render names its topic, so a bare number reaching the handler is
        # an earlier queue's button, never a topic to move to the front (QF-173)
        return ("qrender", "#" + args.lstrip("#")) if args else ("run", "")
    elif command == "reviews" and first in REVIEW_VERBS:
        return REVIEW_VERBS[first], rest
    elif command == "posts" and args.isdecimal():   # an episode by its number on Posting (control.typed_number)
        return "episodenumber", args
    elif command == "posts" and first in POSTS_PAGES:
        if first == "slots":
            return "cslots", rest
        if first == "facebook":   # /posts facebook · /posts facebook week
            return ("v2.week", "") if rest.lower() == "week" else ("v2.feed", rest)
        return ("v2.reelset" if rest else "v2.reels"), rest   # /posts reels · /posts reels 1
    elif command == "posts" and first in POSTS_VERBS and rest:
        return "postsdo", f"{first} {rest}"      # rest: the episode's number on Posting
    elif command == "claude" and first in OPENAI_PAGE:   # /claude openai · /claude openai off · openai brake 5
        second = words[1].lower() if len(words) > 1 else ""
        if second in OPENAI_ASKS:   # the question with the models, the prices, the cap and the brake; its button acts
            return "v2.openaiask", ""
        return ("v2.openaiset" if second in OPENAI_VERBS else "v2.openai"), rest
    elif command == "claude":   # /claude · /claude cap 160 · /claude compare
        return ("v2.claudeset" if first in CLAUDE_VERBS else "v2.claude"), args
    elif command == "photos":
        if not words:
            return "images", ""
        if first in PHOTO_VERBS:  # /photos review 4
            return PHOTO_VERBS[first], rest
        if len(words) > 1 and words[1].lower() in PHOTO_VERBS:  # /photos 4 review · /photos 4 keep 2 7
            verb = words[1].lower()
            return (PHOTO_VERBS[verb],
                    " ".join([words[0]] + words[2:]) if verb in ("keep", "drop", "unkeep", "restore", "subject")
                    else words[0])
        return "image", words[0]
    elif command == "ideas":
        if first in IDEA_VERBS:
            return IDEA_VERBS[first], rest
    elif command == "music" and first in MUSIC_VERBS:
        return "music", ("fetch " + rest).strip() if first == "find" else "approved"
    elif command == "activity":
        return "audit", args
    return command, args
