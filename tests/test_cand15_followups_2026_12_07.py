"""cand15 follow-ups (2026-12-07), ruled by the lander after the rc-notices, rc-provenance and dev-rehearsal reviews:

- R2-N1: a partial Upload-Post read carries forward only the findings the new answer lacks;
- R2-N3: "booked later" (missed:<run>) stays while its Reel booking is open in any way (db.OPEN_BOOKING_STATUSES);
- R2-N4: a forced account check waits at most FORCED_WAIT_SECONDS for the automatic one; a "Check again" tap never
  waits for it.

Every test drives the real code (accounts.check against a fake requests.get, notice_conditions.sync against the real
database); nothing reaches the network and tests/telegram_guard.py stays on."""
from __future__ import annotations

import threading
from datetime import UTC, datetime

import requests
from test_rc_notices_2026_12_07 import (  # noqa: F401 - fixtures: the clean chat (autouse), the publishers
    REAUTH,
    clean_chat,
    coordinator,
    open_item,
    publishers,
)

from test_rc_provenance_2026_12_07 import run  # noqa: F401 - fixture: a run with a graphic drawn faster

from src import accounts, notice_conditions

HEALTHY = {"success": True, "profile": {"social_accounts": {"instagram": {"username": "ig"},
                                                            "facebook": {"username": "fb"}},
                                        "facebook_page_id": "page"}}


# ------------------------------------------------------------------------------------------------ R2-N1
def test_r2_n1_a_partial_read_replaces_what_it_read_and_keeps_only_what_it_lacks(db, publishers):
    """The operator re-authenticated; the next check reads the profile (no re-auth now) and its Pages request times
    out. The fresh profile answers the re-auth; only the Pages findings it could not read are carried."""
    publishers.answers["users"] = [REAUTH]
    first = accounts.check(db, force=True)
    assert "Upload-Post needs you to re-authenticate: instagram." in first["problems"]
    publishers.answers["users"] = [HEALTHY]
    publishers.answers["pages"] = [requests.Timeout("read timed out")]
    result = accounts.check(db, force=True)
    up = result["upload_post"]
    assert up["reauth"] == [] and up["connected"] == ["facebook", "instagram"]       # read now
    assert up["facebook_pages"] == 1 and up["facebook_page_configured"] is True        # carried: not read now
    assert not any("re-authenticate" in p for p in result["problems"])
    assert result["transient"] == {"upload_post": 1}


def test_r2_n1_control_a_whole_timeout_still_keeps_the_open_reauth(db, publishers):
    publishers.answers["users"] = [REAUTH]
    accounts.check(db, force=True)
    publishers.answers["users"] = [requests.Timeout("read timed out")]
    result = accounts.check(db, force=True)
    assert "Upload-Post needs you to re-authenticate: instagram." in result["problems"]


def test_r2_n1_control_a_meta_outage_keeps_a_rejected_token(db, publishers):
    publishers.answers["meta"] = [{"_status": 400, "error": {"message": "Invalid OAuth access token"}}]
    assert accounts.check(db, force=True)["meta"]["valid"] is False
    publishers.answers["meta"] = [{"_status": 503}]
    result = accounts.check(db, force=True)
    assert result["meta"]["valid"] is False and result["meta"]["transient"] is True
    assert any("META_ACCESS_TOKEN is rejected" in p for p in result["problems"])


# ------------------------------------------------------------------------------------------------ R2-N3
def test_r2_n3_booked_later_stays_while_the_reel_booking_is_blocked(db, monkeypatch):
    """A blocked Reel booking is open (nothing has posted it: db.OPEN_BOOKING_STATUSES): its "booked later" item
    stays; it closes once the booking settles."""
    co, bot, _ = coordinator(db, monkeypatch)
    db.create_run("r_blocked", "01_topic")
    pid = db.add_scheduled_post("r_blocked", "reel", datetime.now(UTC).isoformat(), [])
    db.update_scheduled_post(pid, "blocked")
    co._alert("⏰ <b>Missed its first slot</b> (Mon 09:00): Topic 1 was approved too late for it, so it is booked "
              "for Tue 09:00.", section="needs", key="missed:r_blocked")
    notice_conditions.sync(db)
    assert open_item(db, "missed:r_blocked") is not None
    db.update_scheduled_post(pid, "cancelled")
    notice_conditions.sync(db)
    assert open_item(db, "missed:r_blocked") is None


# ------------------------------------------------------------------------------------------------ R2-N4
def test_r2_n4_a_forced_check_waits_a_bounded_time_then_checks_anyway(db, publishers, monkeypatch):
    """An automatic check that never ends (a server trickling bytes) holds the in-flight guard: the start's or the
    04:00 forced check waits at most FORCED_WAIT_SECONDS, then checks, and leaves the guard as it found it."""
    monkeypatch.setattr(accounts, "FORCED_WAIT_SECONDS", 0.2, raising=False)
    assert accounts._in_flight.acquire(blocking=False)            # the stuck automatic check
    try:
        forced = threading.Thread(target=accounts.forced_check, args=(db,), daemon=True)
        forced.start()
        forced.join(5)
        assert not forced.is_alive() and publishers.asked.count("users") == 1
        assert accounts._in_flight.locked()                       # still the automatic check's
    finally:
        accounts._in_flight.release()
    accounts.forced_check(db)                                     # a free guard: taken and given back
    assert not accounts._in_flight.locked()


def test_r2_n4_control_the_check_again_tap_never_waits_for_the_guard(db, publishers):
    """The operator's "Check again" (control.py, accounts.check(force=True)) stays outside the guard: a tap answers
    at once even while an automatic check is in flight."""
    from src.control import make_command_handler
    assert accounts._in_flight.acquire(blocking=False)
    try:
        handler = make_command_handler(db, lambda: None, lambda *a, **k: "")
        tap = threading.Thread(target=handler, args=("caccounts", ""), daemon=True)
        tap.start()
        tap.join(5)
        assert not tap.is_alive() and publishers.asked.count("users") >= 1
    finally:
        accounts._in_flight.release()


# ------------------------------------------------------------------------------------------------ rc-provenance nice
def _no_builder(path):
    """A lineage declaration with no builder named (settings.inputs has none), its media the run's photo."""
    from pathlib import Path

    from src import graphics, lineage
    return lambda media: lineage.record_graphic(path, Path(graphics.__file__), {}, media, [])


def test_provenance_a_declaration_with_no_builder_on_either_side_is_no_match(run):
    """R2-N1 (rc-provenance): both declarations lack a builder; None == None is not "drawn the same way", so the
    original's rights never carry over on it."""
    import json as _json

    from src import lineage
    photo, original = run["planned"]
    faster = run["rendered"][1]
    _no_builder(original)([photo])
    _no_builder(faster)([photo])
    lineage.record_derivation(faster, original, "retimed_draw", {"speed": 2.0})
    data = _json.loads(run["ledger"]().read_text(encoding="utf-8"))
    assert any(faster.name in i and "builder" in i for i in data["issues"]), data["issues"]
    asset = next(a for a in data["assets"] if a["path"] == str(faster.resolve()))
    assert asset["rights_status"] == "unverified" and "derived_from" not in asset


def test_provenance_control_one_side_without_a_builder_is_no_match(run):
    import json as _json

    from test_rc_provenance_2026_12_07 import _redeclare

    from src import lineage
    photo, original = run["planned"]
    faster = run["rendered"][1]
    _redeclare(original, [photo])
    _no_builder(faster)([photo])
    lineage.record_derivation(faster, original, "retimed_draw", {"speed": 2.0})
    data = _json.loads(run["ledger"]().read_text(encoding="utf-8"))
    assert any(faster.name in i for i in data["issues"]) and data["status"] == "failed"
