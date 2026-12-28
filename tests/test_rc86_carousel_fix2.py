"""rc86, carousel part 2, fix round 2 (the second review's required fixes 1 to 6 and optional items 3, 4 and 6).

FACEBOOK_CAROUSEL_DAYS narrows the carousel days on which the carousel also goes to Facebook; unset, every output
and every call is as before the setting existed. The fixtures are the lane's own: the bench of
docs/reviews/rc86-carousel-2026-12-20/measure.py and the real upload path of tests/test_rc86_carousel_platforms.py
(the real slot loop, _post_photos, MetaPublisher and Upload-Post client; only the HTTP call is a stand-in)."""
import ast
import json
import os
import subprocess
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path

import pytest
import test_qf68_run_cost as qf68
import test_rc86_carousel_order as order
import test_rc86_carousel_platforms as plat

from src import config, content_ledger, control, fact_sheet, post_schedule

M = order.M
bench = order.bench
qf68_db = qf68.db                    # QF-68's own database fixture, for its slot-loop test run on every weekday
WEEK = plat.WEEK
MIDWEEK = plat.MIDWEEK
MONDAY = date(2026, 12, 21)
ROOT = Path(__file__).resolve().parent.parent
SETTING = "FACEBOOK_CAROUSEL_DAYS"


# ------------------------------------------------------------------ fix 1. unset, the poster is called as before

def _asked_by_weekday(bench, monkeypatch, carousel, facebook):
    """What the real slot loop passes to _post_photos beside (post, run, kind), by the weekday of the slot. A day
    outside CAROUSEL_DAYS has no slot of its own: there the loop is given a stand-in slot, the only way it gets
    to such a day (tests/test_qf68_run_cost.py does the same)."""
    plat._days(monkeypatch, carousel, facebook)
    real = post_schedule.carousel_time

    def every_day(day):
        return real(day) or datetime.combine(day, time(18), post_schedule.tz())
    monkeypatch.setattr(post_schedule, "carousel_time", every_day)
    asked = {}
    for n, name in enumerate(WEEK):
        slot = every_day(MONDAY + timedelta(days=n))
        episode = {"run": "ep", "title": "Episode", "made": "2026-12-10T20:00:00+00:00",
                   "reel": ("posted", slot - timedelta(hours=49))}
        db, ids = bench.build(name, [episode], slot)
        coord = bench.coordinator(db)
        calls = []

        def post_photos(post, run, kind, *more, _calls=calls, _db=db, **named):
            _calls.append((more, named))
            _db.update_scheduled_post(post["id"], "published")
            return "published"
        coord._post_photos = post_photos
        coord._post_carousel_if_due(slot)
        assert len(calls) == 1, (name, calls)                 # the loop did post in that slot
        asked[name] = calls[0]
    return asked


@pytest.mark.parametrize("carousel", [MIDWEEK, WEEK])
def test_unset_the_poster_gets_no_platforms_argument_on_any_weekday(bench, monkeypatch, carousel):
    """With the setting unset the slot loop calls the poster as it did before the setting existed: three
    arguments and no `platforms`, on 7 of 7 weekdays, with the default carousel days and with all seven."""
    asked = _asked_by_weekday(bench, monkeypatch, carousel, None)
    assert asked == {name: ((), {}) for name in WEEK}


@pytest.mark.parametrize("carousel, facebook, narrowed", [
    (WEEK, MIDWEEK, ["mon", "fri", "sat", "sun"]),            # production's days with the recommended value
    (MIDWEEK, ["tue"], ["wed", "thu"]),                       # Mon, Fri, Sat, Sun: no carousel day, no argument
    (WEEK, [], WEEK),
])
def test_only_a_carousel_day_outside_the_facebook_days_narrows_the_call(bench, monkeypatch, carousel, facebook,
                                                                        narrowed):
    asked = _asked_by_weekday(bench, monkeypatch, carousel, facebook)
    assert asked == {name: ((), {"platforms": ["instagram"]} if name in narrowed else {}) for name in WEEK}


@pytest.mark.parametrize("ahead", range(7))
def test_the_run_cost_slot_test_passes_on_every_weekday(qf68_db, tmp_path, monkeypatch, ahead):
    """tests/test_qf68_run_cost.py::test_carousel_draws_bind_run_id, unchanged, with its clock on today and on each
    of the six days after: it gives the loop a slot of its own at "now" and a poster that takes three arguments,
    so it failed on every day outside the default CAROUSEL_DAYS (4 of 7)."""
    real = qf68.datetime

    class Ahead(real):
        @classmethod
        def now(cls, tz=None):
            return real.now(tz) + timedelta(days=ahead)
    monkeypatch.setattr(qf68, "datetime", Ahead)
    qf68.test_carousel_draws_bind_run_id(qf68_db, tmp_path, monkeypatch)


# ------------------------------------------------------------------ fix 2. the ledger rows of a copy never sent

CAPTIONS = {"gol_gumbaz": "A whisper crosses the dome and comes back seven times before it fades away.",
            "richat": "From orbit the desert shows a bullseye forty kilometres wide that nobody dug.",
            "voynich": "Two hundred vellum pages in an alphabet that no reader has ever managed to decode.",
            "colossi": "Two seated kings of quartzite have watched the Nile flood plain for thirty four centuries."}


def _sheet(topic):
    return {"facts": [{"id": "f1", "statement": f"{topic}: the slides state this measured fact."},
                      {"id": "f2", "statement": f"{topic}: only the Reel states this other fact."},
                      {"id": "f3", "statement": f"{topic}: no post has stated this third fact."}]}


def _slide_fact(topic):
    return _sheet(topic)["facts"][0]["statement"]


def _ledger_four(bench, monkeypatch, facebook):
    """The lane's four bookings on production's seven carousel days, with the real upload path AND the real
    ledger: each carousel's slides state a fact of its topic's sheet, its rows are booked with its booking as
    main._book_followers books them (every ledger platform), and the slot's own check and record
    (_carousel_repeat) run for real. Then the setting is set to `facebook` (a restart)."""
    plat._days(monkeypatch, WEEK, None)
    monkeypatch.setattr(fact_sheet, "used_sheet", lambda topic, *a, **k: _sheet(topic))
    db, ids = bench.build("ledger", M.TODAY, M.TODAY_NOW)
    coord = plat._live(bench, db, ids, monkeypatch)
    del coord._carousel_repeat                                # the lane's stand-in: the real one from here on
    coord._carousel_request = lambda run_id, payload, slides: (payload["carousel_caption"], "")   # as written
    for name, one in ids.items():
        run = db.get_run(one["run_id"])
        db.update_run(one["run_id"], run["status"], script_payload={
            **run["script_payload"], "topic_id": name, "carousel_caption": CAPTIONS[name], "final_fact_audits": [
                {"where": "[slide] 2", "fact_ids": ["f1"]}, {"where": "[narration]", "fact_ids": ["f2"]}]})
        plan = content_ledger.run_plans(db.get_run(one["run_id"]), coord._ledger_platforms(),
                                        kinds=("carousel",))["carousel"]
        assert plan.facts == [_slide_fact(name)] and set(plan.platforms) >= {"facebook", "instagram"}
        assert content_ledger.record_booked(db, plan, one["car"]) == 2 * len(plan.platforms)   # a fact, a caption
    plat._days(monkeypatch, WEEK, facebook)
    return db, ids, coord


def _carousel_rows(db, one, platform=None):
    """The carousel's ledger rows as stored: (platform, item, hash, state, booking)."""
    with db._conn() as conn:
        rows = conn.execute("SELECT platform, item, item_hash, state, booking_id FROM content_ledger "
                            "WHERE post_key = ? ORDER BY platform, item, item_hash",
                            (one["run_id"] + ":carousel",)).fetchall()
    return [tuple(r) for r in rows if platform in (None, r[0])]


def _unused(db, topic, platform):
    return [f["id"] for f in content_ledger.unused_facts(db, topic, platform, sheet=_sheet(topic))]


def _text_post(db, topic):
    """The gate's answer for a Facebook text post stating the fact the topic's carousel slides state."""
    return content_ledger.check(db, content_ledger.PostPlan(
        topic_id=topic, kind="fb_text", platforms=["facebook"], facts=[_slide_fact(topic)],
        post_key=f"text:{topic}"))


def _without_its_facebook_rows(db, one, topic):
    """unused_facts for Facebook once that carousel's Facebook rows are taken out of the ledger (the review's
    measure, partB/b5.py): what Facebook may state when the copy that was never sent does not count."""
    with db._conn() as conn:
        conn.execute("DELETE FROM content_ledger WHERE post_key = ? AND platform = 'facebook'",
                     (one["run_id"] + ":carousel",))
    return _unused(db, topic, "facebook")


def test_an_instagram_only_carousel_leaves_facebook_free_to_state_what_it_showed(bench, monkeypatch):
    """Gol Gumbaz (Fri) and Colossi (Sat) went to Instagram only. Since rc99 their Facebook gallery is booked for a
    later day, and what it will show is held for it; once you cancel it, no ledger row says Facebook was shown their
    slides' fact or caption, so Facebook's unused facts are what they are without those rows and a Facebook text post
    stating the fact is not refused. Instagram's rows are published, as for any carousel. Richat (Tue) and
    Voynich (Thu) went to both: their Facebook rows are published and do count."""
    db, ids, coord = _ledger_four(bench, monkeypatch, MIDWEEK)
    booked = {name: _carousel_rows(db, one) for name, one in ids.items()}
    posted = bench.daemon(coord, ids, M.TODAY, M.TODAY_NOW, plat.END)
    assert {n: M.abt(s) for n, s in posted.items()} == plat.PLAN and len(coord.sent) == 6
    galleries = {p["run_id"]: p for p in db.list_scheduled_posts(("pending",)) if p["kind"] == "fb_gallery"}
    for name in ("gol_gumbaz", "colossi"):
        gallery = galleries[ids[name]["run_id"]]
        assert {(r[3], r[4]) for r in _carousel_rows(db, ids[name], "facebook")} == {("booked", gallery["id"])}
        assert _unused(db, name, "facebook") == ["f2", "f3"] and not _text_post(db, name).ok
        assert "cancelled" in coord.cancel_post(gallery["id"])
    for name, one in ids.items():
        rows = _carousel_rows(db, one)
        only = name in ("gol_gumbaz", "colossi")
        assert {r[3] for r in rows if r[0] == "instagram"} == {"published"}, name
        assert len(_carousel_rows(db, one, "instagram")) == 2
        if only:
            # the rows are the booked ones, with the two sent to Instagram promoted; Facebook's are the gallery's
            assert [r[:3] for r in rows] == [r[:3] for r in booked[name]]
        else:
            assert [r[:3] for r in rows] == [r[:3] for r in booked[name]]   # sent to both: every row is kept
            assert {r[3] for r in rows if r[0] == "facebook"} == {"published"}, name
        assert _unused(db, name, "instagram") == ["f2", "f3"]
        assert _unused(db, name, "facebook") == (["f1", "f2", "f3"] if only else ["f2", "f3"]), name
        assert _text_post(db, name).ok is only, name
    for name in ("gol_gumbaz", "colossi"):                    # the review's measure: equal to "rows removed"
        was = _unused(db, name, "facebook")
        assert _without_its_facebook_rows(db, ids[name], name) == was


def test_unset_every_ledger_row_of_a_posted_carousel_is_as_it_always_was(bench, monkeypatch):
    """The guard (it passes before the fix too, by design): with the setting unset both copies go out, every row
    booked with the carousel is still there, and Facebook's and Instagram's are published."""
    db, ids, coord = _ledger_four(bench, monkeypatch, None)
    booked = {name: _carousel_rows(db, one) for name, one in ids.items()}
    bench.daemon(coord, ids, M.TODAY, M.TODAY_NOW, plat.END)
    assert len(coord.sent) == 8
    for name, one in ids.items():
        rows = _carousel_rows(db, one)
        assert [r[:3] + r[4:] for r in rows] == [r[:3] + r[4:] for r in booked[name]]
        assert [r[3] for r in rows] == ["published" if r[0] in ("facebook", "instagram") else "booked" for r in rows]
        assert _unused(db, name, "facebook") == _unused(db, name, "instagram") == ["f2", "f3"]
        assert _text_post(db, name).ok is False


class _Stopped(BaseException):
    """The process ends here (a stop, a power cut): nothing after this line runs."""


@pytest.mark.parametrize("where", ["between the claim and the release", "during the upload"])
def test_a_stop_at_the_slot_leaves_no_facebook_row_of_a_copy_never_sent(bench, monkeypatch, where):
    """The release is written at the claim, before the request is made, so there is no moment between the send
    and the release. A process that ends during the upload has already released the rows; one that ends between
    the claim and the release leaves the booking "posting", and the daemon's own recovery of such a claim (at
    start and on every pass) releases them when it settles it. Either way no Facebook text post is refused for
    Gol Gumbaz's fact afterwards."""
    db, ids, coord = _ledger_four(bench, monkeypatch, MIDWEEK)
    one = ids["gol_gumbaz"]
    if where == "during the upload":
        answer = plat.requests.post

        def cut(url, headers, *a, **k):
            if headers["Idempotency-Key"].startswith(one["run_id"] + "-"):
                raise _Stopped
            return answer(url, headers, *a, **k)
        monkeypatch.setattr(plat.requests, "post", cut)
    else:
        def cut(post):
            raise _Stopped
        coord._release_unsent_rows = cut
    with pytest.raises(_Stopped):
        bench.daemon(coord, ids, M.TODAY, M.TODAY_NOW, plat.END)
    assert bench.clock.at == M.at("2026-12-25 11:00")         # Gol Gumbaz's slot, an Instagram-only day
    assert bench.carousel(db, one)["status"] == "posting"
    if where == "during the upload":
        assert _carousel_rows(db, one, "facebook") == []      # released before the request was made
    else:
        assert len(_carousel_rows(db, one, "facebook")) == 2  # the stop came first: still booked
        del coord._release_unsent_rows                        # that process is gone; the next one is whole
    coord._recover_photo_claims()                             # the next start
    booking = bench.carousel(db, one)
    assert booking["status"] == "unknown" and booking["detail"][plat.pv.SENT_TO] == ["instagram"]
    assert _carousel_rows(db, one, "facebook") == [] and len(_carousel_rows(db, one, "instagram")) == 2
    assert _unused(db, "gol_gumbaz", "facebook") == ["f1", "f2", "f3"] and _text_post(db, "gol_gumbaz").ok


# ------------------------------------------------------------------ fix 3. the start line and Status

START = """
import contextlib, io, json, logging, sys
from pathlib import Path
seen = io.StringIO()
with contextlib.redirect_stderr(seen):
    import main                          # as the daemon: src.config is read here, before logging is set up
    from src import config, ops, post_schedule
    at_import = seen.getvalue()
    config.LOG_DIR = Path(sys.argv[1])
    ops.setup_logging()
    post_schedule.log_carousel_days()    # the daemon's start line (main.main, "daemon")
    for handler in logging.getLogger().handlers:
        handler.flush()
print(json.dumps({"days": config.FACEBOOK_CAROUSEL_DAYS, "at_import": at_import, "console": seen.getvalue()}))
"""


def _daemon_start(tmp_path, carousel="tue,wed,thu", facebook=None):
    """A fresh process started as the daemon starts, with these settings: (FACEBOOK_CAROUSEL_DAYS as read, the
    lines naming it at import, in pipeline.log and on the console)."""
    logs = tmp_path / f"logs-{len(list(tmp_path.iterdir()))}"
    clean = {k: v for k, v in os.environ.items() if k not in ("CAROUSEL_DAYS", SETTING)}
    env = {**clean, "CAROUSEL_DAYS": carousel, **({SETTING: facebook} if facebook is not None else {})}
    done = subprocess.run([sys.executable, "-c", START, str(logs)], cwd=ROOT, env=env, capture_output=True,
                          text=True, timeout=300, check=True)
    out = json.loads(done.stdout.strip().splitlines()[-1])

    def naming(text):
        return [line for line in text.splitlines() if SETTING in line]
    return out["days"], naming(out["at_import"]), naming(
        (logs / "pipeline.log").read_text(encoding="utf-8")), naming(out["console"])


@pytest.mark.parametrize("facebook, days, says", [
    ("fri", [], "names fri, which CAROUSEL_DAYS does not"),
    ("mon,tue", ["tue"], "names mon, which CAROUSEL_DAYS does not"),
    ("tue,someday", None, "the setting is not used"),
])
def test_what_the_setting_set_aside_is_one_line_of_the_pipeline_log_at_start(tmp_path, facebook, days, says):
    """The operator reads pipeline.log, and the log's file exists only once the daemon has set logging up: the
    line is said then, once, and nothing is logged while the settings are read."""
    got, at_import, logged, console = _daemon_start(tmp_path, facebook=facebook)
    assert got == days and at_import == []
    assert len(logged) == 1 and says in logged[0] and "WARNING" in logged[0]
    assert len(console) == 1                                  # the console's copy of the same line, no second one


@pytest.mark.parametrize("facebook", [None, " Tuesday , THU,tue "])
def test_a_setting_read_whole_or_unset_adds_no_line_at_start(tmp_path, facebook):
    got, at_import, logged, console = _daemon_start(tmp_path, facebook=facebook)
    assert got == (["tue", "thu"] if facebook else None) and at_import == logged == console == []


def test_the_daemon_says_the_start_line_beside_its_other_start_lines():
    """main.main's daemon branch calls post_schedule.log_carousel_days right after local_time.log_zone (the
    other once-per-start line), and nothing else in the application does."""
    tree = ast.parse((ROOT / "main.py").read_text(encoding="utf-8"))
    entry = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main")
    daemon = next(n for n in ast.walk(entry) if isinstance(n, ast.If) and ast.unparse(n.test)
                  == "args.command == 'daemon'")
    said = [ast.unparse(n.value) for n in daemon.body if isinstance(n, ast.Expr)]
    assert said[said.index("log_zone()") + 1] == "post_schedule.log_carousel_days()"
    calls = {path.name: path.read_text(encoding="utf-8").count(".log_carousel_days()")
             for path in [ROOT / "main.py", *sorted((ROOT / "src").glob("*.py"))]}
    assert {name: n for name, n in calls.items() if n} == {"main.py": 1}
    read = (ROOT / "src" / "config.py").read_text(encoding="utf-8").split(
        "def facebook_carousel_days")[1].split("CAROUSEL_GAP_HOURS")[0]
    assert "getLogger" not in read and ".warning(" not in read   # the settings' reading logs nothing itself


def _status(bench, monkeypatch, carousel, facebook, booked=()):
    plat._days(monkeypatch, carousel, facebook)
    db, _ = bench.build("status", list(booked), M.TODAY_NOW)
    return control.status_text(db, None).splitlines()


@pytest.mark.parametrize("carousel, facebook, line", [
    (WEEK, MIDWEEK, "• Carousels on Facebook: Tue, Wed, Thu (FACEBOOK_CAROUSEL_DAYS)"),
    (MIDWEEK, ["tue"], "• Carousels on Facebook: Tue (FACEBOOK_CAROUSEL_DAYS)"),
    (MIDWEEK, [], "• Carousels go to Facebook on no day (FACEBOOK_CAROUSEL_DAYS)"),
    (WEEK, [], "• Carousels go to Facebook on no day (FACEBOOK_CAROUSEL_DAYS)"),
])
def test_status_names_the_facebook_carousel_days_in_one_line_while_the_setting_narrows(bench, monkeypatch, carousel,
                                                                                    facebook, line):
    """One line, in Production, whenever some carousel day is Instagram only; every other line of Status is the
    line it is with the setting unset."""
    unset = _status(bench, monkeypatch, carousel, None)
    narrowed = _status(bench, monkeypatch, carousel, facebook)
    assert [x for x in narrowed if x not in unset] == [line] and len(narrowed) == len(unset) + 1
    assert [x for x in narrowed if x != line] == unset
    assert narrowed.index(line) < narrowed.index("<b>Recent runs</b>") and line.count(" · ") <= 3
    assert [x for x in narrowed if "Carousels" in x and "Facebook" in x] == [line]


@pytest.mark.parametrize("carousel, facebook", [(WEEK, None), (MIDWEEK, None), (MIDWEEK, list(MIDWEEK)),
                                                (WEEK, list(WEEK)), (MIDWEEK, ["thu", "tue", "wed"])])
def test_status_is_unchanged_while_the_setting_is_unset_or_names_every_carousel_day(bench, monkeypatch, carousel,
                                                                                   facebook):
    """With the four bookings on it: no line names the setting or the Facebook carousel days."""
    unset = _status(bench, monkeypatch, carousel, None, booked=M.TODAY)
    same = _status(bench, monkeypatch, carousel, facebook, booked=M.TODAY)
    assert same == unset and not [x for x in same if SETTING in x or "Carousels on Facebook" in x
                                  or "Carousels go to Facebook" in x]


# ------------------------------------------------------------------ fix 4. a wrong separator is not a day

WRONG = ["tue;wed;thu", "tue wed thu", "tue-thu", "tue/wed/thu", "tue.wed.thu", "tuesday wednesday", "mon..sun",
         "tuex"]


@pytest.mark.parametrize("raw", WRONG)
@pytest.mark.parametrize("carousel", [MIDWEEK, WEEK])
def test_a_value_that_is_not_days_between_commas_is_not_used_and_its_token_is_named(raw, carousel):
    """Each was read as its first three letters, Tuesday (or Monday) alone, without a word: Wednesday's and
    Thursday's carousels would have gone to Instagram only though the operator named them. The whole value is set
    aside, as any value naming something that is not a day, and the one line names the token as written."""
    days, note = config.facebook_carousel_days(raw, carousel)
    assert days is None
    assert note.count("\n") == 0 and f'names "{raw}", which is not a weekday' in note
    assert "the setting is not used" in note and note.startswith(SETTING)


@pytest.mark.parametrize("raw, token", [("tue, wed;thu", "wed;thu"), ("Tuesday,Wednesdy", "Wednesdy"),
                                        ("tue,weds", "weds"), ("tues", "tues"), ("tue,thu day", "thu day"),
                                        ("tue,\twed  thu ", "wed thu"), ("1,2", "1")])
def test_one_token_that_is_not_a_day_sets_the_whole_value_aside(raw, token):
    days, note = config.facebook_carousel_days(raw, WEEK)
    assert days is None and f'"{token}"' in note and note.count("\n") == 0


@pytest.mark.parametrize("raw, days", [
    ("tue,wed,thu", MIDWEEK), (" Tuesday , THU,tue ", ["tue", "thu"]), ("tue,,tue,TUE", ["tue"]),
    ("MONDAY,tuesday,Wednesday,thursday,friday,saturday,sunday", WEEK), ("Sun, sat", ["sun", "sat"]),
    (",tue,", ["tue"]),
])
def test_days_between_commas_are_read_as_before(raw, days):
    """A three-letter abbreviation or the full English name, any case, spaces around it ignored, empty places
    between commas skipped: no line."""
    assert config.facebook_carousel_days(raw, WEEK) == (days, "")


def test_how_carousel_days_itself_is_read_has_not_changed():
    """CAROUSEL_DAYS keeps its reading (production's value is in use): the first three letters of each place."""
    read = (ROOT / "src" / "config.py").read_text(encoding="utf-8")
    assert ('CAROUSEL_DAYS = [d.strip().lower()[:3] for d in os.getenv("CAROUSEL_DAYS", "tue,wed,thu").split(",") '
            "if d.strip()]") in read.splitlines()


def test_a_wrong_separator_is_one_line_of_the_pipeline_log_at_start(tmp_path):
    got, at_import, logged, console = _daemon_start(tmp_path, carousel=",".join(WEEK), facebook="tue;wed;thu")
    assert got is None and at_import == [] and len(logged) == len(console) == 1
    assert 'names "tue;wed;thu", which is not a weekday' in logged[0]


# ------------------------------------------------------------------ fixes 5 and 6. the restart-only recipe

NOTE = "# never hides the installer's own error"


def test_the_restart_recipe_carries_no_comment_about_an_installer_and_no_unverified_claim():
    """The recipe installs nothing, so the install block's "never hides the installer's own error" refers to
    nothing in it: that one line is the install block's line with the trailing comment taken off, and each of the
    other 39 is a line of the install block as written. The document no longer says it worked first time."""
    doc = (ROOT / "docs" / "deployment.md").read_text(encoding="utf-8")
    assert "worked first time" not in doc
    blocks = doc.split("```powershell\n")
    recipe = next(b.split("```")[0] for b in blocks if "# restart only" in b.splitlines()[0]).splitlines()
    install = next(b.split("```")[0] for b in blocks if "Install-ContentReleaseDeployer.ps1 -Repository $repo" in b
                   and "$stoppedBefore" in b).splitlines()
    assert recipe[0] == "# restart only" and not [line for line in recipe if NOTE in line]
    commented = [line for line in install if line.endswith(NOTE)]
    assert len(commented) == 1                                # the install block keeps its comment
    bare = commented[0].removesuffix(NOTE).rstrip()
    assert bare.strip().startswith("try { Start-ScheduledTask -TaskName $task }") and bare != commented[0]
    own = [line for line in recipe[1:] if line not in install]
    assert own == [bare] and len(recipe) == 40 and len([line for line in recipe[1:] if line in install]) == 38


# ------------------------------------------------------------------ optional items 4, 6 and 3

def _facebook_failed(bench, monkeypatch, facebook):
    """Richat's carousel reached Instagram and not Facebook on its Tuesday (a partial publish, as recorded); then
    FACEBOOK_CAROUSEL_DAYS is `facebook`, and it is Friday."""
    plat._days(monkeypatch, WEEK, None)
    db, ids = bench.build("retry", M.TODAY, M.TODAY_NOW)
    coord = plat._live(bench, db, ids, monkeypatch)
    db.update_scheduled_post(ids["richat"]["car"], "unknown", detail={
        "status": "unknown", "error": "Partial publish", "failed": {"facebook": "refused"}, "posted_parts": 1})
    plat._days(monkeypatch, WEEK, facebook)
    bench.clock.at = M.at("2026-12-25 09:00")
    return db, coord, bench.carousel(db, ids["richat"])


def test_where_the_setting_leaves_no_facebook_day_the_retry_refusal_says_so_and_what_to_change(bench, monkeypatch):
    """It named "a Facebook carousel day" to retry on, though there was none. The question and the reply say the
    same, and nothing is sent."""
    db, coord, richat = _facebook_failed(bench, monkeypatch, [])
    why = plat.pv.carousel_feed_refusal(db, richat)
    assert why == ("Friday is not a Facebook carousel day (FACEBOOK_CAROUSEL_DAYS): the setting leaves none. To "
                   "retry the carousel on Facebook, name a carousel day in it and restart.")
    assert plat.pv._ask_consequence(db, "retrypost", str(richat["id"]))[2] == why
    assert coord.retry_post(richat["id"]) == "🔁 Not retried: " + why and coord.sent == []
    assert len("🔁 Not retried: " + why.replace("Friday", "Wednesday")) <= 200


def test_where_a_facebook_day_is_left_the_retry_refusal_reads_as_it_did(bench, monkeypatch):
    db, _, richat = _facebook_failed(bench, monkeypatch, MIDWEEK)
    assert plat.pv.carousel_feed_refusal(db, richat) == (
        "Friday is not a Facebook carousel day (FACEBOOK_CAROUSEL_DAYS): carousels go to Instagram only then. "
        "Retry the carousel on a Facebook carousel day.")


def test_the_spacing_notice_asks_the_one_reader_whether_its_slot_is_instagram_only():
    """main._watch_carousel_spacing compared two formatted slot texts to learn it; posting_view.carousel_reach is
    the reader every screen uses."""
    source = (ROOT / "main.py").read_text(encoding="utf-8")
    assert "!= post_schedule.fmt(" not in source
    assert 'if outcome["slot"] and carousel_reach(self.db, slot=outcome["slot"]):' in source


def test_the_document_says_that_widening_the_setting_later_can_move_a_waiting_carousel():
    doc = " ".join((ROOT / "docs" / "deployment.md").read_text(encoding="utf-8").split())
    assert ("Removing or widening `FACEBOOK_CAROUSEL_DAYS` later can move a waiting carousel") in doc
    assert "one \"Carousel waits\" notice" in doc
