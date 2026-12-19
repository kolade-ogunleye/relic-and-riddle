"""The production panel of 18-19 Dec as the design note's mock-up shows it (docs: DESIGN-PANEL-PHONE.md): six
Needs-you items and ten info items, their titles, subjects, bodies and buttons as the senders write them. Shared by
the phone-panel tests (test_r3_panel_phone.py)."""
from datetime import datetime

T0 = datetime(2026, 12, 18, 17, 0).timestamp()
DEADLINE = datetime(2026, 12, 24, 18, 0).timestamp()

NEEDS = [
    # (key, emoji, title, subject, body, actions, extra)
    ("post-failed:7", "⏳", "Carousel without a slot", "Lycurgus Cup",
     "<b>\"The Roman Cup That Shifts from Green to Red\"</b>\n\nIts carousel has no slot before its deadline, Thu 24 "
     "Dec 6:00 PM: the carousel days are full.\n\n▶️ Post anyway: it posts at Tue 22 Dec 6:00 PM, after the checks "
     "every carousel passes.\n⏹ Let it expire: nothing is posted. If you do nothing, it expires at its deadline.",
     [{"text": "▶️ Post anyway", "callback_data": "carspaceask:7"},
      {"text": "⏹ Let it expire", "callback_data": "carexpire:7"}], {"due_at": DEADLINE}),
    ("cond:late:run_skull", "🔁", "Rejected, can be made again", "Ancient Skull",
     "The script named a museum the sources do not support.\nThe work made so far is kept.",
     [{"text": "Make again", "callback_data": "rerender:41"}, {"text": "Details", "callback_data": "chist:41"}], {}),
    ("fail:run_memnon", "❌", "Run failed", "Colossi of Memnon",
     "Nothing was posted. The voice provider refused the request (HTTP 429) after three tries.",
     [{"text": "Re-render", "callback_data": "rerender:44"}, {"text": "Details", "callback_data": "chist:44"}], {}),
    ("fail:run_hal", "❌", "Run failed", "Hal Saflieni Hypogeum",
     "Nothing was posted. The fact check found two claims it could not trace.",
     [{"text": "Back to the queue", "callback_data": "requeue:hal_saflieni"},
      {"text": "Details", "callback_data": "chist:45"}], {}),
    ("cond:photos", "🖼", "Photo sets not ready", "",
     "Only 1 of 4 queued topics have photos ready.", [{"text": "🖼 Pictures", "callback_data": "cimages:"}], {}),
    ("cond:providers", "⛔", "A provider is unavailable", "",
     "Kling: out of credit. Top up the account, then runs use it again.",
     [{"text": "📊 Status", "callback_data": "cstat:"}], {}),
]

INFO = [
    ("posted:run_sig", "✅", "Approved", "Sigiriya", "Posts Sat 19 Dec 6:00 PM. Undo until 5:45 PM."),
    ("posted:run_nazca", "📮", "Posted", "Nazca Lines", "Instagram, Facebook and YouTube: all three are live."),
    ("cancel:run_x", "⏹️", "Render cancelled", "Piri Reis Map", "Cancelled from the progress panel."),
    ("digest:w51", "📰", "Weekly digest", "", "12 runs, 9 posted, 2 failed, 1 rejected."),
    ("job:31", "🧰", "Photos fetched", "Göbekli Tepe", "14 photos found, 9 usable."),
    ("regen:run_ant", "🔄", "New version", "Antikythera Mechanism", "Your note: shorter intro."),
    ("posted:run_pet", "📮", "Posted", "Petra", "All three platforms are live."),
    ("release", "🚀", "Updated", "", "The bot runs the stability release."),
    ("queued:run_q", "🔁", "New version queued", "Easter Island", "Starts after the current run."),
    ("job:32", "🧰", "Music found", "Derinkuyu", "3 documentary tracks found."),
]


def post_all(db, needs=NEEDS, info=INFO, t0=T0):
    from src import notifications as n
    ids = {}
    for k, (key, emoji, title, subject, body) in enumerate(info):
        ids[key] = n.post(db, n.INFO, key, title, body, emoji=emoji, subject=subject, now=t0 + k)["id"]
    for k, (key, emoji, title, subject, body, actions, extra) in enumerate(needs):
        ids[key] = n.post(db, n.NEEDS, key, title, body, emoji=emoji, subject=subject, actions=actions,
                          now=t0 + 100 + k, **extra)["id"]
    return ids
