"""rc100: what a receipt says is read from its own channel and its own day (an independent review of the publications
table, 27 December 2026)."""
import ast
import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.provider_watch import voice_provider_change
from src.topic_policy import TOO_CLOSE, UNCONFIRMED, UPKEEP_CHANNELS
from tests import test_qf73_topic_bank, test_reel_followers_kept

co, sensitive_db = test_reel_followers_kept.co, test_qf73_topic_bank.sensitive_db   # their fixtures
ROOT = Path(__file__).resolve().parents[1]

MASKS = [("facebook:cover", "failed", {"error": "Please retry your request later"}),
         ("facebook:captions", "failed", {"error": "Please retry your request later"}),
         ("youtube:thumbnail", "failed", {"error": "quota: retry tomorrow"}),
         ("youtube-shorts", "failed", {"error": "no", "retry_of": "first"}),
         ("youtube-shorts", "published", {"retry_of": "first"})]


@pytest.mark.parametrize("channel, status, said", [("", "", {}), *MASKS])
def test_an_unknown_reel_retry_is_never_sent_again_whatever_receipt_came_after(co, tmp_path, monkeypatch,
                                                                               channel, status, said):
    db, sent = co.db, []
    topic = db.get_run(co.run_id)["topic_id"]
    still = tmp_path / co.run_id / "cover.jpg"
    db.update_run(co.run_id, "failed", thumbnail_cover_path=still, thumbnail_grid_path=still)
    db.record_publication(topic, co.run_id, "upload-post", "failed", {"error": "HTTP 500"})
    db.record_publication(topic, co.run_id, "reel-retry", "unknown", {"retry": "retry1-instagram",
                                                                      "platforms": ["instagram"]})
    if channel:
        db.record_publication(topic, co.run_id, channel, status, said)
    co.publisher = SimpleNamespace(build_envelope=lambda *a, platforms=None: {"platforms": platforms},
                                   publish_reel=lambda envelope, dry_run=False: sent.append(envelope) or {
                                       "status": "published", "post_urls": {}})
    monkeypatch.setattr("src.release.require_release", lambda *a, **k: {"status": "pass"})
    monkeypatch.setattr(co, "_binding_problem", lambda *a, **k: "")
    assert "outcome is unknown" in co.retry_reel(co.run_id) and sent == []


def _retry(co, tmp_path, monkeypatch, publish):
    db = co.db
    still = tmp_path / co.run_id / "cover.jpg"
    db.update_run(co.run_id, "failed", thumbnail_cover_path=still, thumbnail_grid_path=still)
    db.record_publication(db.get_run(co.run_id)["topic_id"], co.run_id, "upload-post", "failed", {"error": "HTTP 500"})
    co.publisher = SimpleNamespace(build_envelope=lambda *a, platforms=None: {"platforms": platforms},
                                   publish_reel=publish, voice_gate_off=lambda *a: "")
    monkeypatch.setattr("src.release.require_release", lambda *a, **k: {"status": "pass"})
    monkeypatch.setattr(co, "_binding_problem", lambda *a, **k: "")
    return [p for p in db.list_publications(co.run_id) if p["channel"] == "reel-retry"]


class Died(BaseException):
    """The process ends here: nothing after it runs."""


def test_a_process_that_dies_on_the_way_never_leads_to_a_second_send(co, tmp_path, monkeypatch):
    sent = []

    def dies(envelope, dry_run=False):
        rows = [p for p in co.db.list_publications(co.run_id) if p["channel"] == "reel-retry"]
        assert [r["status"] for r in rows] == ["unknown"]          # on record before anything goes out
        sent.append(envelope)
        raise Died
    _retry(co, tmp_path, monkeypatch, dies)
    with pytest.raises(Died):
        co.retry_reel(co.run_id)
    assert "outcome is unknown" in co.retry_reel(co.run_id) and len(sent) == 1


@pytest.mark.parametrize("status", ["failed", "published"])
def test_the_answer_goes_on_the_receipt_that_was_written_first(co, tmp_path, monkeypatch, status):
    _retry(co, tmp_path, monkeypatch, lambda envelope, dry_run=False: {"status": status, "error": "HTTP 400",
                                                                       "post_urls": {"facebook": "f"}})
    monkeypatch.setattr(co, "post_youtube_short", lambda run_id: "")
    co.retry_reel(co.run_id)
    (row,) = [p for p in co.db.list_publications(co.run_id) if p["channel"] == "reel-retry"]
    said = json.loads(row["response_payload_json"])
    assert row["status"] == status and said["retry"].startswith("retry1-") and said["error"] == "HTTP 400"


# ------------------------------------------------------------------ B: an answer has the day of the upload it is about
def _receipt(db, run_id, channel, status, said, days_ago):
    db.record_publication("0", run_id, channel, status, said)
    with db._conn() as conn:
        conn.execute("UPDATE publications SET created_at = ? WHERE id = (SELECT MAX(id) FROM publications)",
                     ((datetime.now(UTC) - timedelta(days=days_ago)).isoformat(),))


ANSWERS = {   # the attempt's own receipt, then the answer's
    "it posted": (("upload-post", "unknown", {}), ("manual-confirmation", "published", {"confirmed_by": "human"})),
    "it raised, it posted": (("coordinator", "unknown", {}),
                             ("manual-confirmation", "published", {"confirmed_by": "human"})),
    "the status, looked at again": (("youtube-shorts", "failed", {"request_id": "a"}),
                                    ("youtube-shorts", "published", {"request_id": "a",
                                                                     "confirmed_by": "status-recheck"})),
    "taken back": (("youtube-shorts", "unknown", {"request_id": "a"}),
                   ("youtube-shorts", "unknown", {"request_id": "a", "undid": 3}))}


@pytest.mark.parametrize("which", list(ANSWERS))
def test_an_answer_today_about_an_old_upload_leaves_tomorrow_free(sensitive_db, which):
    db, (attempt, answer) = sensitive_db, ANSWERS[which]
    db.update_run("r0", "published")
    _receipt(db, "r0", *attempt, days_ago=6)
    _receipt(db, "r0", *answer, days_ago=0)
    assert db.topic_problem("1", run_id="r1", spacing_only=True) == ""


@pytest.mark.parametrize("status", ["failed", "unknown"])
def test_a_person_may_have_posted_the_short_by_hand_since(sensitive_db, status):
    """Review of rc100: the attempt was days ago and "It's on YouTube" is said today: both days hold."""
    db, today, old = sensitive_db, datetime.now(UTC), datetime.now(UTC) - timedelta(days=6)
    db.update_run("r0", "published")
    _receipt(db, "r0", "youtube-shorts", status, {"request_id": "a"}, 6)
    _receipt(db, "r0", "youtube-shorts", "published", {"request_id": "a", "confirmed_by": "operator"}, 0)
    for day in (today, old):
        assert db.topic_problem("1", day, run_id="r1", spacing_only=True) == TOO_CLOSE
    assert db.topic_problem("1", today - timedelta(days=3), run_id="r1", spacing_only=True) == ""


def test_a_request_nobody_recorded_is_not_dated_by_another_upload(sensitive_db):
    db = sensitive_db
    db.update_run("r0", "published")
    _receipt(db, "r0", "youtube-shorts", "unknown", {"request_id": "a"}, 6)
    _receipt(db, "r0", "youtube-shorts", "published", {"request_id": "b", "confirmed_by": "status-recheck"}, 0)
    assert db.topic_problem("1", run_id="r1", spacing_only=True) == TOO_CLOSE


@pytest.mark.parametrize("which", list(ANSWERS))
def test_an_answer_about_yesterdays_upload_or_one_nobody_recorded_still_counts(sensitive_db, which):
    db, (attempt, answer) = sensitive_db, ANSWERS[which]
    db.update_run("r0", "published")
    _receipt(db, "r0", *answer, days_ago=0)                       # no attempt on record: its own day, as before
    assert db.topic_problem("1", run_id="r1", spacing_only=True) == TOO_CLOSE
    with db._conn() as conn:
        conn.execute("DELETE FROM publications")
    _receipt(db, "r0", *attempt, days_ago=1)
    _receipt(db, "r0", *answer, days_ago=0)
    assert db.topic_problem("1", run_id="r1", spacing_only=True) == TOO_CLOSE


def test_another_surfaces_attempt_does_not_date_the_answer_and_a_sent_retry_is_a_new_post(sensitive_db):
    db = sensitive_db
    db.update_run("r0", "published")
    _receipt(db, "r0", "upload-post", "unknown", {}, 6)
    _receipt(db, "r0", "youtube-shorts", "published", {"request_id": "b", "confirmed_by": "operator"}, 0)
    assert db.topic_problem("1", run_id="r1", spacing_only=True) == TOO_CLOSE
    with db._conn() as conn:
        conn.execute("DELETE FROM publications")
    _receipt(db, "r0", "youtube-shorts", "unknown", {"request_id": "a"}, 6)
    _receipt(db, "r0", "youtube-shorts", "published", {"request_id": "c", "confirmed_by": "retry"}, 0)
    assert db.topic_problem("1", run_id="r1", spacing_only=True) == TOO_CLOSE


def test_a_retry_nobody_knows_the_end_of_holds_the_next_sensitive_reel(sensitive_db):
    """Review of rc100: its run had failed, so it was not looked at at all."""
    db = sensitive_db
    db.update_run("r0", "failed")
    _receipt(db, "r0", "upload-post", "failed", {"error": "HTTP 400"}, 9)
    assert db.topic_problem("1", run_id="r1", spacing_only=True) == ""
    _receipt(db, "r0", "reel-retry", "unknown", {"retry": "retry1-facebook", "platforms": ["facebook"]}, 8)
    assert db.topic_problem("1", run_id="r1", spacing_only=True) == UNCONFIRMED
    assert db.answer_retry("r0", 1, posted=False) is None
    assert db.topic_problem("1", run_id="r1", spacing_only=True) == ""


def test_the_answered_retry_of_a_process_that_died_has_the_day_it_was_sent(sensitive_db):
    db, sent = sensitive_db, (datetime.now(UTC) - timedelta(days=6)).isoformat()
    db.update_run("r0", "publish_unknown")
    _receipt(db, "r0", "upload-post", "unknown", {}, 7)
    assert db.settle_upload_answer("r0", posted=False)["settled"]
    assert db.choose_not_posted("r0", db.CHOICE_RETRYING, retry={"n": 1, "platforms": ["instagram"]}) is None
    with db._conn() as conn:
        conn.execute("UPDATE settings SET updated_at = ? WHERE key = ?", (sent, db.RETRY_CLAIM_PREFIX + "r0"))
    assert db.answer_retry("r0", 1, posted=True) is None
    assert db.topic_problem("1", run_id="r1", spacing_only=True) == ""


# ------------------------------------------------------------------ C and the upkeep channels
@pytest.mark.parametrize("channel", UPKEEP_CHANNELS)
def test_a_cover_set_on_an_old_episode_does_not_make_its_narrator_the_last_one(sensitive_db, channel):
    db = sensitive_db
    db.update_run("r0", "published", script_payload={"voice_provider": "azure"})
    db.update_run("r2", "published", script_payload={"voice_provider": "elevenlabs"})
    db.record_publication("0", "r0", "upload-post", "published", {})
    db.record_publication("2", "r2", "upload-post", "published", {})
    db.record_upkeep("0", "r0", channel, "published", {})
    assert voice_provider_change(db, "r1", "elevenlabs") is None
    assert voice_provider_change(db, "r1", "azure") == {"previous": "elevenlabs", "current": "azure"}


POSTS = {"upload-post", "instagram-graph", "facebook-page", "reel-retry", "youtube-shorts", "upload-post:tiktok",
         "upload-post:fb_photo", "upload-post:fb_text", "upload-post:carousel", "manual-confirmation", "coordinator",
         "dry-run"}
PASSED_ON = {"publisher.py: pub.name", "publisher.py: channel", "db.py: channel"}   # given to them: a publisher's own
                                                                                    # name, a companion's kind


def _written() -> dict[str, str]:
    """Each channel a receipt is written with in the app, as the code names it -> where."""
    from src import fb_photo_card, publisher
    names = {"SHORT_CHANNEL": publisher.SHORT_CHANNEL, "TIKTOK_CHANNEL": publisher.TIKTOK_CHANNEL,
             "CHANNEL": fb_photo_card.CHANNEL}
    out = {}
    for path in [ROOT / "main.py", *sorted((ROOT / "src").glob("*.py"))]:
        source = path.read_text(encoding="utf-8")
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "record_publication":
                said = {k.arg: k.value for k in node.keywords}
                arg = said.get("channel") or node.args[2]
                name = ast.unparse(arg)
                key = arg.value if isinstance(arg, ast.Constant) else names.get(name, f"{path.name}: {name}")
                out[key] = f"{path.name}:{node.lineno}"
        for sql in re.findall(r"INSERT INTO publications.*?now?\)", source, re.S | re.I):
            out.update({c: path.name for c in re.findall(r"VALUES \(\?, \?, '([^']+)'", sql)})
    return out


def test_every_receipt_is_a_post_or_upkeep_by_name():
    """A new kind of work on a post already out goes through db.record_upkeep, which takes UPKEEP_CHANNELS only; any
    channel written another way must be a post of its own, and named here. Else its date would count as a day the
    audience was shown the episode."""
    written = _written()
    assert {"youtube-shorts", "dry-run", "coordinator", "reel-retry"} <= set(written)       # the scan does read them
    unknown = {c: at for c, at in written.items() if c not in POSTS | PASSED_ON}
    assert not unknown, f"upkeep goes through db.record_upkeep with its channel in UPKEEP_CHANNELS: {unknown}"
    assert not POSTS & set(UPKEEP_CHANNELS)


# What each file writes about a post that is already out, and how many times it does
UPKEEP_FILES = {"main.py": 5, "short_cover.py": 1}


@pytest.mark.parametrize("path", [ROOT / "main.py", *sorted((ROOT / "src").glob("*.py"))], ids=lambda p: p.name)
def test_no_file_writes_upkeep_as_a_publication(path):
    """The Facebook captions and cover, the Short's cover: each through db.record_upkeep."""
    from src import short_cover
    names = {"COVER_CHANNEL": short_cover.COVER_CHANNEL}
    calls = [node for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))) if isinstance(node, ast.Call)
             and getattr(node.func, "attr", "") in ("record_publication", "record_upkeep")]
    wrong = [node.lineno for node in calls if node.func.attr == "record_publication" and any(
        (arg.value if isinstance(arg, ast.Constant) else names.get(ast.unparse(arg).rpartition(".")[2]))
        in UPKEEP_CHANNELS for arg in [*node.args, *(k.value for k in node.keywords)])]
    assert wrong == [] and sum(n.func.attr == "record_upkeep" for n in calls) == UPKEEP_FILES.get(path.name, 0)


def test_a_cover_youtube_has_not_taken_yet_is_upkeep_too_and_no_receipt_keeps_a_token(sensitive_db):
    db, token = sensitive_db, "EAA" + "b7Zq" * 12
    db.record_upkeep("0", "r0", "youtube:thumbnail", "pending", {"error": f"it said {token}"})
    receipt = db.record_publication("0", "r0", "reel-retry", "unknown", {"error": f"it said {token}"})
    db.settle_receipt(receipt, "failed", {"error": f"then {token}"})
    rows = db.list_publications("r0")
    assert [r["status"] for r in rows] == ["pending", "failed"]
    assert not any("EAA" in r["response_payload_json"] for r in rows)


def test_upkeep_is_written_only_with_a_channel_the_others_leave_out(sensitive_db):
    with pytest.raises(ValueError, match="UPKEEP_CHANNELS"):
        sensitive_db.record_upkeep("0", "r0", "youtube:cover", "published", {})
    assert sensitive_db.list_publications("r0") == []
