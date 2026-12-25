"""29 Oct production: one review card per run (a cover lock sent a second), country names cut at the map's
edge during the zoom, and "Vote: orbit or on foot?" passing the engagement-bait check."""

import pytest
from omission_ledger import omission_ledger  # noqa: F401  (autouse: the ledger round each test, as make_all)

from src import graphics
from src.script_engine import engagement_bait
from src.telegram_bot import TelegramApprovalBot


# ---------------------------------------------------------------- 1. one review card per run
def _bot(db, monkeypatch):
    bot = TelegramApprovalBot(db=db, bot_token="123:offline", chat_id="555", approver_ids={"555"})
    calls = []
    def api(method, **kwargs):
        calls.append((method, kwargs))
        return {"message_id": kwargs["data"].get("message_id", 1760)}
    monkeypatch.setattr(bot, "_api", api)
    return bot, calls


def _approve(mid):
    return {"id": "q", "data": "approve:review", "from": {"id": 555}, "message": {"message_id": mid, "chat": {"id": 555}}}


# ---------------------------------------------------------------- 2. no country name cut at the frame's edge
def test_every_map_label_is_wholly_inside_the_safe_box_on_every_frame(monkeypatch):
    from src import geo
    if not geo.available():
        pytest.skip("Natural Earth data not installed")
    plans = []
    real = graphics.map_label_plan
    monkeypatch.setattr(graphics, "map_label_plan", lambda *a, **k: plans.append(real(*a, **k)) or plans[-1])
    monkeypatch.setattr(graphics, "_encode", lambda frames, out, n, width, height: [next(iter(frames))] and out)
    place = {"lat": 38.373403, "lon": 34.735034, "country": "Turkey", "label": "Derinkuyu Underground City"}
    # freeze lane A cycle 3: the omission ledger open round the render, as graphics.make_all opens it (a name or the
    # scale bar left out is recorded there); the last plan is the drawn framing's
    from src.refusal import collecting
    with collecting():
        graphics.render_locator(place, graphics.Path("unused.mp4"))
    plan = plans[-1]
    w, h = graphics.VIDEO_WIDTH, graphics.VIDEO_HEIGHT
    x0, y0, x1, y1 = graphics.get_text_box(w, h)
    assert len(plan) == int(graphics.CLIP_SECONDS * graphics.VIDEO_FPS)
    names = {lab["name"] for frame in plan for lab in frame}
    assert {lab["name"] for lab in plan[0]}                                 # names are still drawn in the wide view
    # FX-MOTION F03 (lander ruling 2026-12-04): a name the zoom cuts is drawn only for at least its own reading time
    # at the fastest the build may play (graphics.transient_frames); a name that holds to rest is always kept
    for name in names:
        up = sum(any(lab["name"] == name for lab in frame) for frame in plan)
        assert up == len(plan) or up >= graphics.transient_frames(name), (name, up)
    for i, frame in enumerate(plan):
        for lab in frame:
            l, t, r, b = lab["box"]
            assert 0 <= l and r <= w and 0 <= t and b <= h, (i, lab["name"], lab["box"])
            assert x0 <= l and r <= x1 and y0 <= t and b <= y1, (i, lab["name"], lab["box"])
    # a name that leaves fades out, and never comes back once gone
    for name in names:
        shown = [any(lab["name"] == name for lab in frame) for frame in plan]
        if not all(shown):
            assert shown == sorted(shown, reverse=True), name


# ---------------------------------------------------------------- 3. vote baiting
VOTE_BAIT = ["Vote: orbit or on foot?", "Vote now!", "Cast your vote below.", "Vote for your favourite wonder.",
             "Vote A or B.", "Which was harder? Vote in the comments.", "Vote below: Rome or Greece?",
             "🗳️ Vote: tunnels or towers?", "So vote now, before it ends."]
NOT_VOTE_BAIT = ["The Romans would vote with stones.", "Athenians would vote in the assembly once a year.",
                 "Would you vote for Rome or Greece?", "Which would you choose: orbit or on foot?",
                 "Vote counts were scratched onto pottery shards.", "Citizens lined up to vote at dawn.",
                 "Send this to a friend who loves lost cities, and follow for the next one."]


@pytest.mark.parametrize("text", VOTE_BAIT)
def test_an_order_to_vote_is_engagement_bait(text):
    assert engagement_bait(text), text


@pytest.mark.parametrize("text", NOT_VOTE_BAIT)
def test_a_vote_told_a_question_or_the_share_and_follow_line_is_not_bait(text):
    assert engagement_bait(text) == [], text
