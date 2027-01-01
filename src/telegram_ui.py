"""
src/telegram_ui.py
==================
One look for every operator screen (the 2026-10-25 overhaul). A screen is: a title line (one emoji, one name),
an optional one-line summary under it, short lines (a fact a line, never a fact-packed one), a blockquote for
anything quoted or long, only the buttons that belong to the screen, and the same two navigation buttons at
the bottom: ← one level up, 🏠 Home. Every screen names its parent here, so "up" always means one level.
"""
import html
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

HOME_CB = "cdash:"
HOME = {"text": "🏠 Home", "callback_data": HOME_CB}
BUTTON_LIMIT = 28  # characters a button shows whole on a phone; longer labels are set at a word boundary

# callback prefix -> (emoji, name, parent callback). The parent is where ← goes. A screen with a topic or run
# in its callback (v2.pics:<topic>, cpost:<run>) names the parent screen; the button carries no argument.
SCREENS: Dict[str, Tuple[str, str, Optional[str]]] = {
    "cdash": ("🏛️", "Home", None),
    "cpause": ("⏸", "Pause", HOME_CB),
    "cprog": ("⏳", "Progress", HOME_CB),
    "qrefresh": ("📋", "Queue", HOME_CB), "qpage": ("📋", "Queue", HOME_CB),
    # rc93: a topic's page and what is done with it (each answers with the queue), the topics set aside
    "v2.topic": ("📋", "Topic", "qrefresh:"), "v2.aside": ("📥", "Set aside", "qrefresh:"),
    "v2.front": ("📋", "Queue", HOME_CB), "v2.out": ("📋", "Queue", HOME_CB), "v2.back": ("📋", "Queue", HOME_CB),
    "v2.make": ("📋", "Queue", HOME_CB),
    # rc103: checked records for waiting topics, sent as a file (src/topic_updates.py)
    "v2.facts": ("📄", "New facts", "qrefresh:"), "v2.factsok": ("📄", "New facts", "qrefresh:"),
    "v2.factsundo": ("📄", "New facts", "qrefresh:"),
    # rc93: Ideas, its list, its cards one by one with their filter, and the ideas only you can decide on
    "cideas": ("💡", "Ideas", "qrefresh:"), "cprop": ("❓", "Decide", "cideas:"),
    "v2.idealist": ("📋", "Ideas that passed", "cideas:"), "v2.idealeave": ("📋", "Ideas that passed", "cideas:"),
    "v2.idea": ("👆", "One by one", "cideas:"), "v2.ideaf": ("🗂", "Fields", "v2.idea:"),
    "v2.ideaadd": ("👆", "One by one", "cideas:"), "v2.ideano": ("👆", "One by one", "cideas:"),
    "v2.ideaback": ("👆", "One by one", "cideas:"), "v2.ideaseek": ("👆", "One by one", "cideas:"),
    "ptadd": ("❓", "Decide", "cideas:"), "ptskip": ("❓", "Decide", "cideas:"),
    "v2.ideaall": ("💡", "Ideas", "qrefresh:"), "v2.ideabest": ("💡", "Ideas", "qrefresh:"),
    "v2.ideaundo": ("💡", "Ideas", "qrefresh:"), "v2.ideafill": ("💡", "Ideas", "qrefresh:"),
    "v2.ideago": ("💡", "Ideas", "qrefresh:"), "v2.idealimit": ("💰", "Limit for ideas", "cideas:"),
    "creviews": ("🎬", "Reviews", HOME_CB), "chistory": ("📚", "History", "creviews:"), "chist": ("📚", "Review", "chistory:"),
    "cposts": ("🗓", "Posting", HOME_CB), "cpost": ("🗓", "Episode", "cposts:"), "cslots": ("🗓", "The week", "cposts:"),
    "v2.older": ("🕘", "Older reviews", "creviews:"),
    "v2.reels": ("🎬", "Reels a day", "cslots:"), "v2.reelset": ("🎬", "Reels a day", "cslots:"),   # rc92
    "v2.week": ("📝", "Facebook week", "cposts:"), "v2.weekask": ("📝", "Approve all?", "v2.week:"),   # rc100
    "v2.weekgo": ("📝", "Approve all Facebook posts", "cposts:"), "v2.weekskip": ("📝", "Skip a post", "cposts:"),
    "v2.weekswap": ("📝", "Swap a post", "cposts:"), "v2.weekrep": ("📊", "How they do", "v2.week:"),
    "v2.sources": ("🔎", "Sources", "cstat:"), "v2.srcset": ("🔎", "Sources", "cstat:"),   # rc102
    "v2.srccheck": ("🔎", "Sources", "v2.sources:"),
    "v2.feed": ("📘", "Facebook posts", "cslots:"), "v2.feedask": ("📘", "Turn on?", "v2.feed:"),   # rc100
    "v2.feedon": ("📘", "Turn Facebook posts on", "cslots:"),
    "v2.feedoff": ("📘", "Turn Facebook posts off", "cslots:"),
    "v2.feedplan": ("📘", "Facebook posts a week", "cslots:"),
    "v2.self": ("🤖", "Work by itself", "cstat:"), "v2.selfset": ("🤖", "Work by itself", "cstat:"),   # rc98
    "v2.selfgo": ("🤖", "Work by itself", "cstat:"), "v2.selfleave": ("🤖", "Work by itself", "cstat:"),
    "v2.selfstock": ("🤖", "Work by itself", "cstat:"), "v2.selfpics": ("🤖", "Work by itself", "cstat:"),
    "v2.claude": ("🧠", "Claude first", "cstat:"), "v2.claudeask": ("🧠", "Claude first", "cstat:"),   # rc102
    "v2.claudeon": ("🧠", "Claude first", "cstat:"), "v2.claudeset": ("🧠", "Claude first", "cstat:"),
    "v2.claudecmp": ("⚖️", "Compare", "v2.claude:"),
    # rc93: a post at your own day and time (src/own_time.py)
    "v2.time": ("🕐", "Change time", "cposts:"), "v2.timetype": ("⌨️", "Own time", "cposts:"),
    "v2.timeat": ("🕐", "Post it then?", "cposts:"),
    "v2.timeok": ("🗓", "Episode", "cposts:"), "v2.timeundo": ("🗓", "Episode", "cposts:"),
    # rc102: the words of an approved carousel's slides, put right before it posts (src/slide_fix.py)
    "v2.slides": ("✏️", "Correct the slides", "cposts:"), "v2.slidetype": ("✏️", "New slide words", "cposts:"),
    "v2.slideset": ("✏️", "Correct the slides", "cposts:"), "v2.slidedraw": ("✏️", "Correct the slides", "cposts:"),
    "v2.slidedeck": ("🖼", "The corrected slides", "cposts:"),
    "v2.slideuse": ("🗓", "Episode", "cposts:"), "v2.slidekeep": ("🗓", "Episode", "cposts:"),
    "postnowask": ("⚡", "Post now", "cposts:"), "cancelask": ("⏹", "Cancel booking", "cposts:"),
    "newversionask": ("♻️", "New version", "cposts:"),
    "v2.keepbookask": ("🗓", "Keep the original?", "cposts:"), "v2.keepbook": ("🗓", "Episode", "cposts:"),
    "v2.keepbookno": ("🗓", "Episode", "cposts:"), "v2.holdbook": ("🗓", "Episode", "cposts:"),
    # Posting actions that ask first, each stating what it does (QF-159, QF-167)
    "ytshortask": ("▶️", "Post Short now", "cposts:"), "retryreelask": ("🔁", "Retry Reel", "cposts:"),
    "retrypostask": ("🔁", "Retry", "cposts:"), "rebookask": ("📱", "Book again", "cposts:"),
    "carspaceask": ("📤", "Post anyway", "cposts:"), "carredrawask": ("🎨", "Redraw carousel", "cposts:"),
    "npqueueask": ("↩️", "Back to queue", "cposts:"),
    "cimages": ("🖼", "Pictures", HOME_CB), "v2.pics": ("🖼", "Its pictures", "cimages:"),
    "v2.views": ("👁", "What each shows", "cimages:"),
    "photosubject": ("📖", "Subject page", "cimages:"),   # /photos N subject: sets it (rc87)
    "upload": ("📎", "Upload", "cimages:"),
    "ccov": ("🎨", "Covers", "cimages:"), "covers": ("🎨", "Covers", "cimages:"),
    "cmusic": ("🎵", "Music", "cstat:"), "musicmenu": ("🎵", "Music", "cstat:"), "mfmenu": ("🎵", "Find music", "cmusic:"),
    "mreview": ("🎵", "Music review", "cmusic:"), "mlibrary": ("🎵", "Music library", "cmusic:"),
    "cstat": ("📊", "Status", HOME_CB), "canalytics": ("📈", "Audience overview", "cstat:"), "caudit": ("🛡", "Activity", "cstat:"),
    # The analytics dashboard (2026-10-28): one platform, one video across platforms, the video picker.
    "caplat": ("📊", "Platform analytics", "canalytics:"), "cavideo": ("🎞", "Video audience", "capick:0"),
    "capick": ("🎞", "Videos measured", "canalytics:"),
    # The audience chart (2026-10-29): a photo of the last six Reels' 7-day views, ← back to the overview.
    "cachart": ("📊", "Audience chart", "canalytics:"),
    # rc93: the disk, and the long page of figures that Status was
    "v2.storage": ("💽", "Storage", "cstat:"), "v2.figures": ("📄", "All figures", "cstat:"),
    "cdigest": ("📰", "Digest", "cstat:"), "cimprove": ("📰", "Digest", "cstat:"),   # cimprove: older buttons
    "v2.done": ("📰", "Digest", "cstat:"), "v2.undone": ("📰", "Digest", "cstat:"),   # rc102: a report, and its Undo
    "impinfo": ("🧭", "Writing rule", "cdigest:"),   # a rule that won its test, with its yes and no
    "caccounts": ("🔗", "Accounts", "cstat:"), "calerts": ("🔔", "Alerts", "cstat:"), "jobs": ("🧰", "Jobs", "cstat:"),
    "chelp": ("❓", "Help", HOME_CB),
    "runstop": ("⏹", "Cancel run", "jobs:"), "runstopok": ("⏹", "Cancel run", "jobs:"),
    "unqueue": ("⏹", "Cancel queued version", HOME_CB),
    # U-09: Cancel job, its confirmation for a long or paid job, and Keep running (each answers with Jobs)
    "jobcancel": ("⏹", "Cancel job", "jobs:"), "jobok": ("⏹", "Cancel job", "jobs:"),
    "jobkeep": ("🧰", "Keep running", "jobs:"),
    "edit": ("✏️", "Edit text", HOME_CB), "cfootage": ("🎞", "Footage", "cimages:"),
    # QF-81: a review's carousel, drawn on demand from its card (both copies, audited as at its slot)
    "ccar": ("🖼", "Carousel preview", "creviews:"),
    # The clean chat (UI-01): the pinned notifications panel (not a dashboard screen: no parent, no 🏠) and its
    # 90-day record under Status.
    "cnote": ("🔔", "Notifications", None), "cnotices": ("🗒️", "What happened", "cstat:"),
    # An open review (rc93): the navigator shows it, but ← never opens one again (no parent).
    "crev": ("🎬", "Review", None),
    # QF-151: a Facebook text post's card (from its Needs-you item or Posting), its Approve & post confirmation, its
    # Edit text prompt, and the decisions taken on it (each answers with the card again)
    "fbt": ("📝", "Text post", "cposts:"), "fbtask": ("📝", "Post this text?", "v2.week:"),
    "fbtedit": ("✏️", "Edit text post", "v2.week:"), "fbtgo": ("📝", "Text post", "cposts:"),
    "fbtskip": ("📝", "Text post", "cposts:"), "fbtundo": ("📝", "Text post", "cposts:"),
    "fbtok": ("📝", "Text post", "cposts:"), "fbtno": ("📝", "Text post", "cposts:"),
    # QF-151 P1: a Facebook photo card's card (its image with the review), its Approve & post confirmation and the
    # decisions taken on it
    "fbp": ("🏞", "Photo card", "cposts:"), "fbpask": ("🏞", "Post this photo card?", "v2.week:"),
    "fbpgo": ("🏞", "Photo card", "cposts:"), "fbpskip": ("🏞", "Photo card", "cposts:"),
    "fbpundo": ("🏞", "Photo card", "cposts:"), "fbpok": ("🏞", "Photo card", "cposts:"),
    "fbpno": ("🏞", "Photo card", "cposts:"),
    # QF-152: the answer for a TikTok whose upload never answered (it shows the episode's posts again)
    "ttok": ("🎵", "TikTok", "cposts:"), "ttno": ("🎵", "TikTok", "cposts:"),
    # Operator ruling 2026-12-19: a YouTube Short of unknown or failed outcome is looked up, then settled by you
    "v2.reelhistory": ("🔎", "Check Reel history", "cposts:"),
    "shfind": ("🔎", "Check YouTube Short", "cposts:"), "shlive": ("▶️", "YouTube Short", "cposts:"),
    "shnot": ("▶️", "YouTube Short", "cposts:"), "shundo": ("▶️", "YouTube Short", "cposts:"),
}
# Callbacks of the panels that are not dashboard screens (design §12): the notifications panel's item, page,
# Dismiss all info and Undo taps. Every callback prefix is in SCREENS or here.
PANEL_KINDS = {"n", "np", "nall", "nundo", "pstop", "pkeep", "pstopok",
               # the review panel's pager, tabs, decisions, reason step, typed input and the decided item's Undo
               "rvp", "rvr", "rvg", "rvk", "rvs", "rvn", "rvd", "rvu", "rve", "rvc",
               "rvshow", "rvua",
               "rvx",   # the carousel preview, drawn into the review's card
               "rvf",   # QF-175: Edit text's Full caption
               # rc92: Approve, its Undo on the same card, and the label that stands where Approve stood
               "v2.ok", "v2.undo", "v2.off", "v2.noflash",
               "v2.wake", "v2.again"}   # rc93: "Show Approve again", when a message of the bot's had to go out
NOTE_PAGES = {"np", "rvp", "rvshow", "rvx", "v2.off", "v2.wake", "page"}   # taps that only turn a page (rc92)
# The names the command handler takes for these screens, from typed commands once telegram_commands.normalise_command
# has read them: only menu() and ALIASES are typed as they are, and the older names are subcommands now (/history is
# /reviews history, /chart is /analytics chart). Each draws the screen of its callback key; typed_callback gives
# the callback that replays it, which starts the panel's ← trail as the Dashboard does.
TYPED_SCREENS = {
    "queue": "qrefresh", "progress": "cprog", "status": "cstat", "reviews": "creviews", "history": "chistory",
    "posts": "cposts", "photos": "cimages", "images": "cimages", "image": "v2.pics", "music": "cmusic",
    "ideas": "cideas", "proposals": "cprop", "alerts": "calerts",
    "audit": "caudit", "activity": "caudit", "analytics": "canalytics", "chart": "cachart",
    "digest": "cdigest", "accounts": "caccounts", "help": "chelp",
}
# rc92: every button this release draws or still answers, by its code (the part before ":"). A tap with any other code
# is an old or unknown button: it does nothing and opens its page (TelegramApprovalBot._answer_old_button). It is never
# handed on as a typed command: "run:" started a run and "pause:" paused everything. A new code starts with "v2.", which
# no command does, so a release before this one answers it as unknown after a rollback.
# The screens' own codes (taken here, before the typed names join SCREENS; Subject page is only typed), and the actions:
BUTTONS = (frozenset(SCREENS) - {"photosubject"}) | PANEL_KINDS | {
    # a reason on an earlier release's card, and closing a card
    "rsn", "resend", "close", "done", "page",
    # posting: post, book, retry, cancel, move, the platform fixes, a new version
    "pubok", "pubno", "simpub", "postreal", "promote", "postnow", "retryreel", "retrypost", "rerender", "newversion",
    "rebook", "fbcaptions", "fbcover", "ytshort", "ytthumb", "cancelpost", "movepost", "npqueue", "rpok", "rpno",
    "carexpire", "carredraw", "carspace", "upd",
    # the queue, the pause (the first four are rc92's: they open their page and change nothing)
    "qbump", "qdrop", "pickbump", "pickdrop", "qrender", "qdoc", "qretry", "requeue", "cpause", "cresume",
    # photos, film, music, covers
    "v2.pic", "v2.view", "v2.ask", "v2.say", "v2.use",
    "phundo", "fetchimages", "filmfind", "filmlist", "filmundo", "footundo", "mfetch", "mkeep",
    "photoundo", "mdel", "mnext", "mcancel", "cov", "covlock", "uploadcancel", "uploadlic", "uploadnew", "uploadown",
    # ideas (an older card's Research, Add and Skip), writing rules
    "propose", "cpropose", "tadd", "tskip", "impok", "impno", "imprev"}
# rc93: the buttons of the UNESCO browser, which the catalogue replaces: old, and their page is Ideas
OLD_IDEAS = {"cdisc", "discoverpanel", "uadd", "uskip"}
# rc93: every button that starts a run or sends something to a platform. Its tap counts only on a message that has
# stood still for START_STILL_SECONDS (TelegramApprovalBot._just_moved): the second half of a double tap, which lands on
# whatever the first one drew, starts nothing. Wherever such a button stands, on any page and on the pinned card. The
# review's own decisions have their own times (review_panel.APPROVE_STILL_SECONDS).
STARTS = frozenset({
    "qrender", "qdoc", "qretry", "v2.make", "rerender", "newversion",                       # a run
    "v2.srccheck",   # paid work, and it stands where its question was
    "promote", "postnow", "simpub", "retryreel", "retrypost", "rebook", "carspace", "carredraw", "v2.timeok",
    "v2.slideuse",   # the corrected slides post at their slot from then on
    "movepost", "ytshort", "shnot", "ytthumb", "fbcaptions", "fbcover", "fbtgo", "fbpgo",   # a post, or a part of one
    "v2.ideaadd", "v2.ideago", "v2.ideaseek", "propose", "cpropose",                         # paid work on ideas
    "v2.claudeon", "v2.claudecmp",   # paid work, and each stands where its question was
    "v2.feedon", "v2.feedoff",   # each stands where the other, or its question, was
    "v2.weekgo",   # it stands where Approve all was
    "v2.done", "v2.undone",   # the reports are numbered anew: the second half of a double tap closed the next one
    "v2.ideaundo"})   # it stands where Add was: the second half of a double tap took the topics out again
# rc102: ... and every button that decides or answers something, by the same rule: its place is taken by the next
# post's, idea's or picture's (a double tap on "It posted" answered for two posts, one on "Not for us" threw two ideas
# away), or by its own Undo. The review's decisions keep their own times; what is not here only shows something, names
# what it switches and stays where it is (a picture's switch), or has its Undo on the pinned card (Dismiss, Later):
# tests/test_rc102_chatbugs.py sorts every code.
DECIDES = frozenset({
    "v2.keepbook", "v2.keepbookno", "v2.holdbook",
    "pubok", "pubno", "rpok", "rpno", "ttok", "ttno", "fbtok", "fbtno", "fbpok", "fbpno", "shlive", "shundo",
    "npqueue", "cancelpost", "carexpire", "requeue", "unqueue", "resend", "rsn", "upd", "v2.timeundo",
    "fbtskip", "fbtundo", "fbpskip", "fbpundo", "v2.weekskip", "v2.weekswap", "v2.feedplan", "v2.reelset",
    "runstopok", "pstopok", "jobcancel", "jobok", "nall", "nundo", "cpause", "cresume",
    "v2.front", "v2.out", "v2.back", "qbump", "qdrop", "pickbump", "pickdrop", "v2.factsok", "v2.factsundo",
    "ptadd", "ptskip", "tadd", "tskip", "impok", "impno", "imprev", "v2.ideano", "v2.ideaback", "v2.idealeave",
    "v2.ideaall", "v2.ideabest", "v2.ideafill", "v2.idealimit",
    "v2.selfset", "v2.selfgo", "v2.selfleave", "v2.selfstock", "v2.selfpics", "v2.claudeset",
    "v2.srcset", "v2.slideset", "v2.slidedraw", "v2.slidekeep",
    "v2.say", "v2.use", "phundo", "photoundo", "filmundo", "footundo", "fetchimages", "filmfind", "mfetch",
    "mkeep", "mdel", "covlock", "uploadcancel", "uploadlic", "uploadown", "uploadnew"})
HELD_BACK = STARTS | DECIDES
# Handled while the bot waits for a platform or for the checks before a post (up to 15 minutes): never on the two
# threads that answer every other button (TelegramApprovalBot._queue_navigation)
UPLOADS = frozenset({
    "promote", "postnow", "simpub", "retryreel", "retrypost", "rebook", "carspace", "carredraw", "movepost",
    "v2.timeok", "ytshort", "shnot", "shfind", "v2.reelhistory", "ytthumb",
    "fbcaptions", "fbcover", "fbtgo", "fbpgo", "v2.weekgo"})
START_STILL_SECONDS = 1.5
JUST_MOVED = "The page had just changed, so nothing was done. Tap again."
IN_HAND = "Your first tap is being done. This second one did nothing."
SCREENS.update({typed: SCREENS[key] for typed, key in TYPED_SCREENS.items()})


# Screens a ← may replay: they only show something. The others in SCREENS do something when opened (start a
# contact-sheet job, open an edit or upload flow, confirm a cancel), so ← never repeats them.
NOT_REPLAYABLE = {"cpause", "runstop", "runstopok", "jobcancel", "jobok", "jobkeep",
                  "edit", "upload", "photosubject", "v2.front", "v2.out", "v2.back", "v2.make", "mreview", "mfmenu",
                  "unqueue", "ccar", "fbtask", "fbtedit", "fbtgo", "fbtskip", "fbtundo", "fbtok", "fbtno",
                  "fbpask", "fbpgo", "fbpskip", "fbpundo", "fbpok", "fbpno", "ttok", "ttno",
                  "v2.reelhistory", "shfind", "shlive", "shnot", "shundo", "v2.reelset", "v2.timetype", "v2.timeat",
                  "v2.srcset", "v2.srccheck", "v2.factsok", "v2.factsundo",
                  "v2.feedask", "v2.feedon", "v2.feedoff", "v2.feedplan", "v2.weekask", "v2.weekgo", "v2.weekskip",
                  "v2.weekswap",
                  "v2.keepbookask", "v2.keepbook", "v2.keepbookno", "v2.holdbook",
                  "v2.slidetype", "v2.slideset", "v2.slidedraw", "v2.slidedeck", "v2.slideuse", "v2.slidekeep",
                  "v2.timeok", "v2.timeundo", "ptadd", "ptskip", "v2.idealeave", "v2.ideaadd",
                  "v2.selfset", "v2.selfgo", "v2.selfleave", "v2.selfstock", "v2.selfpics",
                  "v2.done", "v2.undone", "v2.claudeask", "v2.claudeon", "v2.claudeset", "v2.claudecmp",
                  "v2.ideano", "v2.ideaback", "v2.ideaseek", "v2.ideaall", "v2.ideabest", "v2.ideaundo", "v2.ideafill",
                  "v2.ideago", "v2.idealimit"}
# Of those, the screens that only open a question or a look-up (Cancel run?, Post this text?, the Short's check, an
# edit): never replayed, yet no answer either; the answer is the screen's own button. A notification item offering one
# stays open when it is tapped (notifications.opens_a_screen): the Short's check closed its "YouTube Short
# unconfirmed" item before shlive or shnot recorded anything (r4 integration review, 2026-12-19).
# r5 (2026-12-19): every button an item can carry is sorted into "opens" (here) or "acts" (the rest), by a test
# (tests/test_r5_item_openers_partition.py): ✏️ Edit text (fbtedit) closed the Facebook text draft's item while the post
# was still a draft, and nothing reopened it; 🖼 Review the set and Review waiting closed their job result's item as
# the review opened. Openers outside SCREENS (a look or a question that is not a dashboard screen) count too.
OPENS_ONLY = {"runstop", "edit", "upload", "mreview", "mfmenu", "mnext",
              "mcancel", "ccar", "filmlist", "postreal", "fbtask", "fbtedit", "fbpask", "shfind", "v2.reelhistory",
              "v2.timetype", "v2.timeat", "v2.feedask", "v2.weekask", "v2.claudeask",
              "v2.slidetype", "v2.slidedeck", "v2.keepbookask"}
# Askers: an action that asks first in some cases, decided when it runs (Cancel job asks for a long or paid job and
# cancels a short free one at once). Its handler says it asked (TelegramApprovalBot._item_asked), and the item stays
# open until the question is answered.
ASKS_WHEN_TAPPED = {"jobcancel"}


def opens_only(callback: str | None) -> bool:
    """Whether a callback only opens a screen, a question or a look-up (OPENS_ONLY), read with its arguments where the
    same key both opens and acts: Undo removal (mreview:undo <token>) acts; a Post the YouTube Short without its
    confirmation's token (ytshort:<run>) only asks Post Short now? first."""
    key, _, args = (callback or "").partition(":")
    if key == "mreview" and args.startswith("undo "):
        return False
    if key == "ytshort" and ":" not in args:
        return True
    return key in OPENS_ONLY
TRAIL_LIMIT = 12


def replayable(callback: Optional[str]) -> bool:
    key = (callback or "").partition(":")[0]
    return key in SCREENS and key not in NOT_REPLAYABLE


def step(trail: List[str], callback: str) -> List[str]:
    """The panel's path after `callback` is shown (operator, 2026-10-25: ← goes back to where you came from,
    Jobs back to Status, a run's history back to its page). The Dashboard starts a new path; ← to the screen
    before pops; another page or a Refresh of the same screen replaces it; anything else is a step down."""
    if not replayable(callback):
        return trail
    if callback.partition(":")[0] == "cdash":
        return [callback]
    if len(trail) >= 2 and trail[-2] == callback:
        return trail[:-1]
    if trail and SCREENS[trail[-1].partition(":")[0]][1] == SCREENS[callback.partition(":")[0]][1]:
        return trail[:-1] + [callback]
    return (trail + [callback])[-TRAIL_LIMIT:]


def typed_callback(command: str | None, args: str = "") -> str | None:
    """The callback that draws the screen a typed command drew (its handler name mapped by TYPED_SCREENS, or a
    callback key such as cslots from /posts slots), with its arguments when they fit a button's 64 bytes; None when
    the command draws no screen a ← may replay."""
    key = TYPED_SCREENS.get(command or "", command or "")
    if key in TYPED_SCREENS or key not in SCREENS:
        return None
    data = f"{key}:{(args or '').strip()}"
    if len(data.encode("utf-8")) > 64:
        data = f"{key}:"
    return data if replayable(data) else None


def from_item_screen(trail: Sequence[str], opened: Sequence[str], callback: str | None) -> bool:
    """Whether `callback`, drawn on a panel whose path is `trail`, is the screen a notification item opened with
    path `opened` (rc84 item 2), or another page of it, so its ← goes back to the item: the same path to it, the
    same screen at its end."""
    if not opened or not trail or len(trail) != len(opened) or list(trail[:-1]) != list(opened[:-1]):
        return False
    key = (callback or "").partition(":")[0]
    return trail[-1].partition(":")[0] == key == opened[-1].partition(":")[0]


def left_item_screen(trail: Sequence[str], opened: Sequence[str]) -> bool:
    """Whether the panel's path `trail` has left the screen an item opened (path `opened`): home, or back past
    it, or elsewhere. A screen opened from it (deeper) has not: ← there comes back to it."""
    if len(trail) < len(opened) or list(trail[:len(opened) - 1]) != list(opened[:-1]):
        return True
    return trail[len(opened) - 1].partition(":")[0] != opened[-1].partition(":")[0]


def answered_from(trail: Sequence[str], drawn: str | None = None) -> str | None:
    """Where ← goes from an action's answer (rc84 item 4): the newest screen of the path that is not a question
    (an "...ask" screen asks before an action; going back to it would offer the action again), else None (🏠 alone).
    `drawn`: the callback whose answer is being drawn. When it is itself a screen of the path (Progress answers with
    plain text), it is not its own way back (rc86 A11: Progress offered "← Progress")."""
    own = SCREENS.get((drawn or "").partition(":")[0], (None, None))[1]
    for callback in reversed(list(trail or [])):
        key = callback.partition(":")[0]
        if replayable(callback) and not key.endswith("ask") and key != "cdash" and SCREENS[key][1] != own:
            return callback
    return None


def came_from(trail: Sequence[str], callback: Optional[str]) -> Optional[str]:
    """Where ← goes from `callback`: the screen it was opened from when the path knows it, else its parent."""
    key = (callback or "").partition(":")[0]
    if len(trail) >= 2 and trail[-1].partition(":")[0] == key:
        return trail[-2]
    return parent_of(callback)


def hourglass() -> str:
    """The progress card's hourglass turns on each redraw (the card redraws every minute): a minimal sign of
    life, with no custom animated emoji (bots have none)."""
    import time
    return "⏳" if int(time.time() // 60) % 2 else "⌛"


def screen_name(callback: Optional[str]) -> Optional[str]:
    found = SCREENS.get((callback or "").partition(":")[0])
    return f"{found[0]} {found[1]}" if found else None


def parent_of(callback: Optional[str]) -> Optional[str]:
    found = SCREENS.get((callback or "").partition(":")[0])
    return found[2] if found else None


def back_button(parent: Optional[str]) -> Optional[Dict[str, str]]:
    """← to the parent screen (named, so the operator knows where it goes)."""
    if not parent or parent == HOME_CB:
        return None
    if parent.partition(":")[0] == "n":   # rc84 item 2: the notification item the screen was opened from
        return {"text": "← Notification", "callback_data": parent}
    found = SCREENS.get(parent.partition(":")[0])
    return {"text": label(f"← {found[1]}") if found else "← Back", "callback_data": parent}


def nav(parent: Optional[str] = HOME_CB, extra: Optional[Dict[str, str]] = None) -> List[List[Dict[str, str]]]:
    """The last row of every screen: ← one level up (when there is one) and 🏠 Home; `extra` (a
    Refresh, say) joins the row before them when there is room."""
    row = [b for b in (extra, back_button(parent)) if b] + [HOME]
    return [row]


PAGER_GLYPHS = ("⏮", "◀", "▶", "⏭")   # control.pager's arrows: a page of a screen, never a way back to it


def with_nav(rows: Sequence[Sequence[Dict[str, str]]], parent: Optional[str] = HOME_CB,
             extra: Optional[Dict[str, str]] = None) -> List[List[Dict[str, str]]]:
    """`rows` with the navigation row appended once (an earlier Dashboard button is dropped, so there is one). A
    handler's own button to the top of the screen ← goes to is dropped too, whichever page of it ← names (D-07:
    Progress showed "📋 Queue" beside "← Queue", which went to the Queue's page 2). Kept: a pager arrow, a button
    that names an item (an argument), and one that does something (not replayable) under the same screen name."""
    skip = {HOME_CB, parent} if parent else {HOME_CB}  # a handler's own "← Parent" is replaced by the standard one
    up = SCREENS.get(parent.partition(":")[0]) if parent and parent != HOME_CB else None

    def same_screen(b: dict[str, Any]) -> bool:
        key, _, arg = str(b.get("callback_data") or "").partition(":")
        found = SCREENS.get(key)
        return bool(up and found and found[1] == up[1] and not arg and replayable(f"{key}:")
                    and str(b.get("text", ""))[:1] not in PAGER_GLYPHS)
    kept = [[b for b in row if b.get("callback_data") not in skip and not str(b.get("text", "")).startswith("←")
             and not same_screen(b)]
            for row in rows if row]
    kept = [row for row in kept if row]
    return kept + nav(parent, extra)


def title(key_or_emoji: str, name: Optional[str] = None, summary: Optional[str] = None) -> str:
    """'🎬 <b>Reviews</b>' with an optional second line of plain summary (never packed into the title)."""
    if name is None:
        emoji, name, _ = SCREENS.get(key_or_emoji.partition(":")[0], ("•", key_or_emoji, None))
    else:
        emoji = key_or_emoji
    head = f"{emoji} <b>{html.escape(name)}</b>"
    return head + (f"\n{summary}" if summary else "")


def section(heading: str, lines: Sequence[str]) -> str:
    """A bold heading over its lines; '' for a section with nothing to say."""
    body = [ln for ln in lines if ln]
    return (f"<b>{html.escape(heading)}</b>\n" + "\n".join(body)) if body else ""


def compose(*blocks: Optional[str]) -> str:
    """Blocks separated by one blank line; empty blocks leave no gap."""
    return "\n\n".join(b.strip("\n") for b in blocks if b and b.strip())


def quote(text: str, expandable: bool = False, limit: int = 1200) -> str:
    """A blockquote for quoted or long text (a reason, an error, a caption): Telegram folds an expandable one."""
    body = html.escape(" ".join(str(text or "").split())[:limit])
    if not body:
        return ""
    return f"<blockquote expandable>{body}</blockquote>" if expandable else f"<blockquote>{body}</blockquote>"


def label(text: str, limit: int = BUTTON_LIMIT) -> str:
    """A button label that shows whole: cut at a word boundary with an ellipsis, never mid-word."""
    text = " ".join(str(text or "").split())
    if len(text) <= limit:
        return text
    cut = text[:limit - 1].rsplit(" ", 1)[0].rstrip(" ,;:·(—-")
    return (cut or text[:limit - 1]) + "…"


def button(text: str, callback: str) -> Dict[str, str]:
    return {"text": label(text), "callback_data": callback}


def counted(text: str, n: int) -> str:
    """'🎬 Reviews (2)' when there is something, else the plain label."""
    return f"{text} ({n})" if n else text


def long_labels(rows: Sequence[Sequence[Dict[str, Any]]], limit: int = BUTTON_LIMIT) -> List[str]:
    """Button texts over the limit (for the tests that keep every screen's buttons whole)."""
    return [b["text"] for row in rows for b in row if len(str(b.get("text", ""))) > limit]


_SEPARATED = re.compile(r" · ")


def too_packed(text: str, max_separators: int = 3) -> List[str]:
    """Lines that pack more than `max_separators` ' · ' facts (for the tests that keep lines short)."""
    return [ln for ln in re.sub(r"<[^>]+>", "", text).splitlines() if len(_SEPARATED.findall(ln)) > max_separators]
