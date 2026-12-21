"""rc86, carousel part 2, fix round 3 (the third review's required fix, ruling R-A).

A FACEBOOK_CAROUSEL_DAYS value that cannot be read is set aside (carousels go to Facebook on every carousel day):
Status names it in one line, as written, beside the line it shows while the setting narrows Facebook. Unset,
Status is as it was; a narrowed value's line is unchanged."""
import html
import json
import os
import subprocess
import sys

import pytest
import test_rc86_carousel_fix2 as fix2

from src import config

bench = fix2.bench
WEEK = fix2.WEEK
MIDWEEK = fix2.MIDWEEK
ROOT = fix2.ROOT
SETTING = fix2.SETTING
SET_ASIDE = ["tue;wed;thu", "tue,someday", "tuex", "tues,weds,thurs"]
INSTEAD = " not used: carousels go to Facebook on every carousel day"


def _read(monkeypatch, raw, carousel):
    """The setting as src/config.py reads `raw` at import: the days, the note and the value as written."""
    days, note = config.facebook_carousel_days(raw, carousel)
    monkeypatch.setattr(config, "FACEBOOK_CAROUSEL_DAYS_RAW", raw or "", raising=False)
    monkeypatch.setattr(config, "facebook_carousel_days_note", note)
    return days


def _status_with(bench, monkeypatch, carousel, raw, booked=()):
    """Status with FACEBOOK_CAROUSEL_DAYS read from `raw`, and Status with it unset, as lists of lines."""
    _read(monkeypatch, None, carousel)
    unset = fix2._status(bench, monkeypatch, carousel, None, booked)
    days = _read(monkeypatch, raw, carousel)
    return fix2._status(bench, monkeypatch, carousel, days, booked), unset


@pytest.mark.parametrize("raw", SET_ASIDE)
@pytest.mark.parametrize("carousel", [WEEK, MIDWEEK])
def test_a_value_set_aside_is_one_line_of_status_naming_it_as_written(bench, monkeypatch, carousel, raw):
    """It was a pipeline.log line only: Status was byte-identical to unset. Now exactly one line names the value
    and says it is not used; every other line is the line it is with the setting unset."""
    shown, unset = _status_with(bench, monkeypatch, carousel, raw, booked=fix2.M.TODAY)
    line = "• " + html.escape(f'{SETTING} "{raw}"{INSTEAD}')
    assert [x for x in shown if x not in unset] == [line] and len(shown) == len(unset) + 1
    assert [x for x in shown if x != line] == unset
    assert [x for x in shown if raw in html.unescape(x) and "not used" in x] == [line]
    assert shown.index(line) < shown.index("<b>Recent runs</b>")


@pytest.mark.parametrize("raw, written", [
    ("tue,<b>wed</b>&thu", "tue,&lt;b&gt;wed&lt;/b&gt;&amp;thu"),
    ("tue  wed\tthu\n", "tue wed thu"),
    ("tue;" * 30, "tue;" * 9 + "tue…"),
    ("monday tuesday wednesday thursday friday saturday", "monday tuesday wednesday thursday…"),
])
def test_the_value_named_is_escaped_whitespace_collapsed_and_clipped(bench, monkeypatch, raw, written):
    """Operator text: html-escaped, its whitespace collapsed to one space, clipped at 40 characters."""
    shown, unset = _status_with(bench, monkeypatch, WEEK, raw)
    new = [x for x in shown if x not in unset]
    assert new == [f"• {SETTING} &quot;{written}&quot;{INSTEAD}"]
    assert "<" not in new[0] and len(html.unescape(written)) <= 40


@pytest.mark.parametrize("raw, carousel, line", [
    ("fri", MIDWEEK, "• Carousels go to Facebook on no day (FACEBOOK_CAROUSEL_DAYS)"),
    ("mon,tue", MIDWEEK, "• Carousels on Facebook: Tue (FACEBOOK_CAROUSEL_DAYS)"),
    ("tue,wed,thu", WEEK, "• Carousels on Facebook: Tue, Wed, Thu (FACEBOOK_CAROUSEL_DAYS)"),
])
def test_a_narrowed_value_shows_the_line_it_showed_before(bench, monkeypatch, raw, carousel, line):
    """A value read (some of it set aside as outside CAROUSEL_DAYS, so its note is not empty) narrows Facebook:
    the narrowed line as before, no set-aside line."""
    shown, unset = _status_with(bench, monkeypatch, carousel, raw)
    assert [x for x in shown if x not in unset] == [line] and not [x for x in shown if "not used" in x]


@pytest.mark.parametrize("raw", [None, "", " , ", "tue,wed,thu", "Tuesday,WED,thu,tue"])
def test_unset_empty_or_every_carousel_day_leaves_status_as_it_was(bench, monkeypatch, raw):
    shown, unset = _status_with(bench, monkeypatch, MIDWEEK, raw, booked=fix2.M.TODAY)
    assert shown == unset and not [x for x in shown if SETTING in x or "Carousels" in x]


STATUS = """
import json, sys
from pathlib import Path
from src import config, control
from src.db import PipelineDatabase
work = Path(sys.argv[1])
work.mkdir()
bank = work / "topics.json"
bank.write_text(json.dumps({"total": 0, "topics": []}), encoding="utf-8")
print(json.dumps(control.status_text(PipelineDatabase(work / "s.db", bank), None)))
"""


def _fresh_status(tmp_path, raw):
    """Status from a fresh process whose src.config read these settings at import (CAROUSEL_DAYS all seven days)."""
    work = tmp_path / f"w-{len(list(tmp_path.iterdir()))}"
    clean = {k: v for k, v in os.environ.items() if k not in ("CAROUSEL_DAYS", SETTING)}
    env = {**clean, "CAROUSEL_DAYS": ",".join(WEEK), **({SETTING: raw} if raw is not None else {})}
    done = subprocess.run([sys.executable, "-c", STATUS, str(work)], cwd=ROOT, env=env, capture_output=True,
                          text=True, timeout=300, check=True)
    return json.loads(done.stdout.strip().splitlines()[-1]).splitlines()


@pytest.mark.parametrize("raw", SET_ASIDE)
def test_read_at_import_a_value_set_aside_is_named_on_status(tmp_path, raw):
    unset = _fresh_status(tmp_path, None)
    shown = _fresh_status(tmp_path, raw)
    assert [x for x in shown if x not in unset] == ["• " + html.escape(f'{SETTING} "{raw}"{INSTEAD}')]
    assert len(shown) == len(unset) + 1 and not [x for x in unset if SETTING in x]
