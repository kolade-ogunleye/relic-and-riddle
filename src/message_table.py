"""Every message the bot starts by itself, and where it goes (the operator's approved list, 24 December 2026).

The rule: a message **rings** when you must decide or do something now, or something you count on did not happen.
Everything else **waits** quietly on the pinned card, or stands only in 🗒️ What happened (90 days). One matter is one
message: it is written again in place, and rings again only when what you must do has changed (`Ring.matter`).

notifications.post reads this table by the message's key, so the sender does not decide how loud it is. A kind that is
not here is shown as its sender asked and logged as a warning; tests/test_rc92_messages.py fails when the source sends
one, and when a row here is sent by nobody.

`AS_TODAY`: a kind a later release of the plan may change (`step`); until then it is exactly as it was.
`HELD`: a place kept for a message another change of rc92 brings; its owner removes the mark when it is sent."""
from __future__ import annotations

from typing import NamedTuple

RINGS, WAITS, NOTED, AS_TODAY = "rings", "waits on the pinned card", "only in What happened", "as before"


class Kind(NamedTuple):
    key: str          # the message's key, or its start when it ends with ":" (the rest names the run, topic or post)
    where: str
    rule: int         # its line in the message rule (1 to 12 ring, 13 to 19 wait); 0: only in What happened
    said: str         # what it says, in a few words
    page: str = ""    # the page that shows the same fact (needed for a kind that does not ring)
    step: int = 2     # the release of the plan that changes it
    held: str = ""    # HELD: who brings it
    each: bool = False   # each one answers something you asked for: a Dismiss of the last never silences the next
    hours: int = 24   # how long one that needs nothing stays on the pinned card; What happened keeps it 90 days


TABLE = (
    # ---- reviews
    Kind("cond:reviews", RINGS, 1, "A review waits (and, once, that it closes soon: rule 2)"),
    Kind("cond:review-not-approvable:", WAITS, 16, "A review that only a new version, or its later run, settles",
         "Reviews"),
    Kind("fail:", RINGS, 8, "A run stopped, and the bot does not try it again by itself (else it waits)"),
    Kind("review-closed:", NOTED, 0, "A review closed undecided", "Older reviews"),
    Kind("undelivered:", AS_TODAY, 0, "A review was not delivered", "Reviews", 4),
    Kind("review-lost:", AS_TODAY, 0, "A review could not be sent or resumed", "Reviews", 4),
    Kind("unsafe:", AS_TODAY, 7, "Approved although its checks had blocked it", "Posting", 4),
    Kind("review-still:", NOTED, 0, "A review still waits; the daily run can start", "Reviews"),
    Kind("review-video:", NOTED, 0, "The review's video is being made again", "Reviews"),
    Kind("rejected:", WAITS, 16, "You rejected a video (its Undo stands here while it runs)", "History", hours=1),
    Kind("regen:", NOTED, 0, "You asked for a new version", "Progress"),
    Kind("autoapprove-illustration:", NOTED, 0, "Not approved by itself: a drawing or a new voice", "Reviews"),
    Kind("autoapprove-flash:", NOTED, 0, "Not approved by itself: a possible flash", "Reviews"),
    Kind("slides-edited:", WAITS, 16, "The slides you edited would not post as they are drawn", "Reviews", each=True),
    Kind("cond:candidate:", WAITS, 16, "A finished dry run can be posted", "Reviews"),
    # ---- runs
    Kind("worker-crash", RINGS, 8, "The process that makes the video crashed"),
    Kind("cond:late:", RINGS, 8, "A run stopped, or a new version did not start"),
    Kind("gate:", RINGS, 8, "A video did not pass its checks"),
    Kind("fact-starved:", RINGS, 8, "Too few facts, and no other topic started"),
    Kind("fact-starved-next:", WAITS, 16, "Too few facts; the next topic started", "History"),
    Kind("rerender-refused", RINGS, 8, "The run you asked for did not start", each=True),
    Kind("batch-failed", RINGS, 8, "An episode of the batch failed before it began, or stopped the batch"),
    Kind("preflight", RINGS, 10, "No run could start: a check failed"),
    Kind("research-wait", RINGS, 9, "No video: Wikipedia asked us to wait"),
    Kind("research-named:", RINGS, 8, "A topic you named waits for Wikipedia and does not start by itself"),
    Kind("research-wait:", RINGS, 8, "A new version waits for Wikipedia and does not start by itself"),
    Kind("cancel:", NOTED, 0, "You cancelled a run", "History"),
    Kind("regen-limit:", AS_TODAY, 0, "No more new versions for this video", "Reviews", 4),
    Kind("cond:queued:", AS_TODAY, 0, "A new version waits for the run before it", "Jobs", 4),
    Kind("voice-fallback-run:", NOTED, 0, "This video has the second voice", "the review"),
    Kind("voice-fallback", NOTED, 0, "The second voice does not answer; the first one works", "Status"),
    Kind("paused-skip", NOTED, 0, "No run, because everything is paused", "Home and Status"),
    Kind("daily-skipped", WAITS, 19, "Today's video waits: another run is still going", "Home and Status"),
    Kind("batch-stopped", WAITS, 16, "A batch ended or stopped (what stopped it rang by itself)", "Queue", hours=6),
    Kind("batch-next", NOTED, 0, "The next episode of the batch is queued", "Queue"),
    Kind("regenerating:", NOTED, 0, "The new version starts", "Progress"),
    Kind("no-video", RINGS, 9, "No video: the bot was off or stopped before it began, or the daily run could not "
         "begin, or its turn came too late"),
    # ---- topics and pictures
    Kind("cond:low-queue", RINGS, 9, "The queue is running empty; and, once more, none is ready"),
    Kind("commons-search-busy", WAITS, 16, "The daily run waits for Commons and tries again", "Home and Status"),
    Kind("photos-skipped", WAITS, 13, "Topics passed over: too few pictures", "Pictures"),
    Kind("not-ready:", WAITS, 16, "The topic you named has too few pictures (its answer stands where you asked)",
         "Pictures", 3),
    Kind("cond:empty-queue", RINGS, 9, "No topic is ready"),
    Kind("standstill", RINGS, 9, "No Reel is booked for the next slot and none is coming, or videos wait for you"),
    Kind("autopilot-stopped", RINGS, 9, "No run starts by itself: the same failure again and again"),
    Kind("queue-empty", RINGS, 9, "No video today: no topic is ready"),
    Kind("run-skipped", RINGS, 9, "No video today: every topic waits for a review"),
    Kind("cond:photo-hold", WAITS, 13, "Picture searches are paused; they go on by themselves", "Pictures"),
    Kind("photos-turned:", NOTED, 0, "Pictures were turned the right way up", "Pictures"),
    Kind("job:", WAITS, 16, "Work you started is done, or was not done (pictures found: rule 13)", "Jobs", hours=12),
    Kind("jobs-cut-off", WAITS, 16, "Work you started was cut off by a restart", "Jobs", hours=12),
    Kind("fact-sheet:", WAITS, 16, "The facts of a topic could not be looked up; its run tries again", "Queue"),
    Kind("documentary-space-short", RINGS, 11, "The disk is nearly full"),
    Kind("cond:disk", RINGS, 11, "The disk is filling up; and, once more, new videos stop"),
    # ---- posting: unchanged until release 6
    Kind("posted:", AS_TODAY, 14, "Approved and booked; then: went out, with its links", "Posting", 6, hours=6),
    Kind("approved:", AS_TODAY, 15, "Booked", "Posting", 6, hours=2),
    Kind("unconfirmed:", AS_TODAY, 5, "Did it go out?", "Posting", 6),
    Kind("cond:unconfirmed:", AS_TODAY, 5, "Did it go out?", "Posting", 6),
    Kind("cond:notposted:", AS_TODAY, 5, "It did not go out: choose", "Posting", 6),
    Kind("cond:booking-unknown:", AS_TODAY, 5, "Did it go out? (TikTok, Facebook text or photo)", "Posting", 6),
    Kind("unlicensed:", AS_TODAY, 6, "Not posted: the voice has no licence", "Posting", 6),
    Kind("missed:", AS_TODAY, 6, "It is still held at its time, and was moved again", "Posting", 6),
    Kind("slot-moved:", WAITS, 15, "It missed its time and has a new one: rings once (rc103), nothing to do", "Posting",
         each=True),
    Kind("post-held:", AS_TODAY, 6, "Not posted yet", "Posting", 6),
    Kind("second-check:", RINGS, 6, "The second fact check did not pass: nothing of it posts"),
    Kind("second-check-passed:", WAITS, 16, "The second fact check that was missing is made up", "Posting"),
    Kind("post-failed:", AS_TODAY, 6, "Not posted, held, no free time, or not sure", "Posting", 6),
    Kind("carousel-expired:", AS_TODAY, 6, "A carousel ran out of time", "Posting", 6),
    Kind("slide-fix:", RINGS, 3, "The slides you corrected are drawn: look and use them (or why they cannot be used)",
         each=True),
    Kind("rehearsal:", RINGS, 6, "A booked post would not go out, found in a rehearsal days before its slot"),
    Kind("rehearsal-redrawn:", WAITS, 16, "A carousel its look had held was drawn again and passes", "Posting"),
    Kind("carousel-feed-day:", AS_TODAY, 15, "A carousel waits for its Facebook day", "Posting", 6),
    Kind("carousel-moved:", NOTED, 0, "A carousel's planned time changed by itself (without a slot: post-failed:)",
         "Posting"),
    Kind("gallery-booked:", WAITS, 16, "A carousel's Facebook gallery is booked, or does not go out", "Posting"),
    Kind("went-out:", AS_TODAY, 14, "A carousel, Short, TikTok or Facebook post went out", "Posting", 6, hours=6),
    Kind("cover-missing:", WAITS, 16, "YouTube did not take a Short's cover in any try", "Posting"),
    Kind("sent-result:", WAITS, 16, "What came of a post or retry you started, when you had left its page", "Posting"),
    Kind("sent-not-done:", RINGS, 7, "A post or retry you started did not go out, and you had left its page",
         each=True),
    Kind("short:", AS_TODAY, 5, "A YouTube Short: not sure, or failed", "Posting", 6),
    Kind("short-", AS_TODAY, 7, "A private YouTube Short needs a look", "Posting", 6),
    Kind("tiktok-not-booked:", AS_TODAY, 6, "TikTok was not booked", "Posting", 6),
    Kind("fbtext:", AS_TODAY, 3, "A Facebook text post to decide", "Posting", 6),
    Kind("fbweek", RINGS, 3, "The next Facebook posts wait for you, on one page"),
    Kind("fbweek-empty", WAITS, 16, "A week without any Facebook post to approve, and why", "Facebook week"),
    Kind("fbweek-fault", WAITS, 16, "A source of the Facebook posts could not be read", "Facebook week"),
    Kind("fbweek-swap:", WAITS, 16, "You asked for another Facebook post and none fits", "Facebook week", each=True),
    Kind("fb-post-report", WAITS, 14, "Four weeks of Facebook posts compared", "Facebook week"),
    Kind("fbphoto:", AS_TODAY, 3, "A Facebook photo card to decide", "Posting", 6),
    Kind("fb-dry:", AS_TODAY, 0, "A Facebook post on a dry run", "Posting", 6),
    Kind("fb-finishing:", AS_TODAY, 18, "Captions or cover are missing on Facebook", "Posting", 6),
    Kind("caption-credit:", WAITS, 18, "The credit line of a posted Reel is missing or cut on Facebook", "Posting"),
    Kind("credits-page:", WAITS, 18, "The public credits page is not up", "Posting", 6),
    Kind("credits-token", AS_TODAY, 18, "The credits pages' token ends soon, or does not work", "Posting", 6),
    Kind("facts-again:", AS_TODAY, 0, "Its facts were checked again before it posts", "Posting", 6),
    Kind("ledger-error:", WAITS, 18, "Not checked for repeats", "Posting", 6),
    Kind("posting-error", AS_TODAY, 6, "Posting met an error", "Posting", 6),
    # ---- the bot
    Kind("cond:accounts", AS_TODAY, 10, "A sign-in or key does not work", "Accounts", 6),
    Kind("cond:providers", RINGS, 10, "A service does not answer or its limit is reached"),
    Kind("cond:providers-quiet", WAITS, 18, "A paid extra has no balance; videos are made without it", "Status"),
    Kind("claude-first", WAITS, 18, "Who writes now, Claude or Gemini, and why: money, an outage, a missing key",
         "Status"),
    Kind("voice-gate-off", RINGS, 10, "The voice licence is not checked"),
    Kind("narrator-identity", RINGS, 10, "The voice is not the approved one"),
    Kind("meta-token", RINGS, 10, "The Meta token does not reach the channel, or may not do what is needed"),
    Kind("graph-dates", RINGS, 10, "The Facebook sign-in or version ends in 14 or 3 days"),
    Kind("gemini-models", RINGS, 10, "A writing model is retired, or its key is refused"),
    Kind("monetised-platforms", RINGS, 10, "A platform name in the settings is wrong"),
    Kind("service-state", AS_TODAY, 0, "The bot stopped, or is back", "Home"),
    Kind("taps-interrupted", RINGS, 12, "Your tap was lost: the bot restarted before it was done"),
    Kind("taps-opened", NOTED, 0, "A tap that only opened a page was lost in a restart", "What happened"),
    Kind("typed-while-off", WAITS, 16, "What you typed while the bot was off was not done", "What happened"),
    Kind("commands-not-done", WAITS, 16, "A command sent while the bot was off, or cut off by a restart, was not done",
         "What happened"),
    Kind("layout-repost", AS_TODAY, 0, "The bot's cards could not be sent again", "Status", 4),
    Kind("old-messages", NOTED, 0, "Old messages cannot be deleted", "What happened"),
    Kind("earlier:", AS_TODAY, 0, "Carried over from the earlier chat, once", "What happened"),
    Kind("release", WAITS, 17, "A version is being installed", "Status", hours=3),
    Kind("release:", WAITS, 17, "A version runs, or was not installed", "Status", hours=6),
    Kind("shipped-changed", NOTED, 0, "A version changed files this computer has its own copy of", "What happened"),
    Kind("settings-check", NOTED, 0, "Settings compared with the new version", "What happened"),
    Kind("backups", NOTED, 0, "A backup is late: one quiet line (operator, 2026-12-25)", "Status"),
    Kind("maintenance:apply", WAITS, 18, "Program parts can be updated (test bot only)", "Status"),
    Kind("maintenance:flaw", WAITS, 18, "A program part has a known security flaw", "Status"),
    Kind("maintenance:weekly", NOTED, 0, "The weekly check of the program parts", "What happened"),
    Kind("updates", WAITS, 16, "Updates were not installed (test bot only)", "Status"),
    Kind("updates-done", NOTED, 0, "Updates were installed (test bot only)", "What happened"),
    Kind("policy:action", RINGS, 11, "A Meta rule changed and asks you to act"),
    Kind("policy:weekly", NOTED, 0, "The weekly look at Meta's rules", "What happened"),
    Kind("policy:failed", WAITS, 18, "Meta's rules could not be read two weeks in a row", "Status"),
    Kind("digest-ready", NOTED, 0, "The weekly report is ready", "Status"),
    Kind("ideas-low", RINGS, 9, "The ideas left to check are enough for under four weeks, although it looks for more"),
    Kind("ideas-added:", NOTED, 0, "Topics that Keep the queue full added by itself, with Undo", "What happened"),
    Kind("cond:proposals", WAITS, 19, "A new writing rule won its test", "Digest"),
    Kind("improvement-cycle", WAITS, 19, "The nightly test of new writing rules stopped", "What happened"),
    # ---- places kept for the other changes of rc92
    Kind("daily-message", WAITS, 19, "The day: what was made, what waits for you, what is stuck", "Home and Status"),
    Kind("reels-per-day", WAITS, 15, "One or two Reels a day from now on", "The week"),
    Kind("second-episode", WAITS, 16, "No second episode for now", "The week"),
    Kind("share-alike-topics", WAITS, 16, "Topics that wait since share-alike pictures are not used, once", "Queue"),
    Kind("lost-videos", WAITS, 16, "Why videos were lost, once after a release", "Digest"),
    Kind("reels-compared", WAITS, 16, "How two Reels a day compare with one, once", "The week"),
)
# What is sent to the chat as a message of its own, by the function that sends it: the bot's cards, their copies, and
# answers. Every process of the bot sends through these (the run worker its own progress card). None rings but the one
# line of the alert, which is made of the messages above that ring. The same test reads the source for any other.
CARDS = {
    "_send": "the pinned card", "_copy": "a card sent again in its place", "_send_ring": "the line that rings",
    "_api": "the second half of a plain text too long for one message",
    "send_progress_card": "the progress card, by the process that makes the run; silent",
    "update_progress_card": "the progress card again, when it was gone; silent",
    "_show_dashboard_locked": "the navigator", "come_down": "the navigator, sent again under what was typed; silent",
    "show_navigation_panel": "the navigator, after a picture page",
    "_call": "the review: how each of its requests goes out",
    "_send_card": "the review: its card, in the navigator; silent",
    "_send_video": "the review: its video with the decisions; silent",
    "_upload_pictures": "the review's pictures, sent once, silently, and removed",
    "_send_full_caption": "the review: a caption whole, to copy; silent",
    "_edit": "the review's two messages, changed in place",
    "notify": "an answer, or the earlier chat's message", "send_photo": "a picture page", "send_audio": "a music page",
    "nudge": "the earlier chat's short answer",
    "_not_taken": "the answer to typed words while the database is locked and no page can be drawn; silent",
}
# A message whose arrival ends another: "rc93 runs now" ends "rc93 is being installed"
ENDS = {"release:": "release"}
_EXACT = {k.key: k for k in TABLE if not k.key.endswith((":", "-"))}
_STARTS = sorted((k for k in TABLE if k.key.endswith((":", "-"))), key=lambda k: -len(k.key))


def find(key: str | None) -> Kind | None:
    """The kind a message's key names, or None: the exact key, else the longest start that fits."""
    key = str(key or "")
    return _EXACT.get(key) or next((k for k in _STARTS if key.startswith(k.key)), None)
