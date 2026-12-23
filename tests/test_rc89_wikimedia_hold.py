"""rc89: no way round the shared Wikimedia hold, and none that lasts for days.

rc88 keeps one hold for every process after a Wikimedia 429 (commons._get, the setting wikimedia-rate-limit-until).
The illustration tier's reference pictures (image_gen), the footage downloader and the cited-page reader asked with
requests directly, so they neither saw the hold nor kept a 429 they met; and the hold took any Retry-After as it
came. The network is a stand-in; no request leaves the process."""
import importlib
import io
from datetime import UTC, datetime, timedelta

import pytest
import requests
from PIL import Image

from src import commons, footage, free_evidence, image_gen
from src.db import PipelineDatabase

WIKI = "https://upload.wikimedia.org/a.jpg"
MUSEUM = "https://images.metmuseum.org/a.jpg"


def _png():
    out = io.BytesIO()
    Image.effect_noise((1200, 1200), 40).convert("RGB").save(out, "PNG")
    return out.getvalue()


class Resp:
    def __init__(self, status=200, headers=None, body=b""):
        self.status_code, self.headers, self.body = status, dict(headers or {}), body
        self.is_redirect = status in (301, 302)

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code), response=self)

    def iter_content(self, n):
        yield self.body

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@pytest.fixture
def net(monkeypatch):
    """`answers`: url -> Resp; every request made is in `asked` as (method, url, User-Agent)."""
    from src import asset_pipeline
    ap = importlib.reload(asset_pipeline)   # registers its store and reader on this test's database, no hold yet
    monkeypatch.setattr(commons, "_held_until", {})
    monkeypatch.setattr(commons.time, "sleep", lambda s: None)

    class Net:
        answers, asked = {}, []

        def one(self, method):
            def ask(url, headers=None, **kw):
                self.asked.append((method, url, (headers or {}).get("User-Agent")))
                return self.answers.get(url) or Resp(404)
            return ask
    n = Net()
    n.answers, n.asked, n.ap = {}, [], ap
    monkeypatch.setattr(requests, "get", n.one("GET"))
    monkeypatch.setattr(requests, "head", n.one("HEAD"))
    return n


def _stored():
    return PipelineDatabase().get_setting("wikimedia-rate-limit-until")


def _reference(tmp_path, url=WIKI, provider="openverse"):
    return image_gen._download_reference({"download_url": url, "provider": provider}, tmp_path)


def _film(tmp_path, url=WIKI, provider="commons"):
    return footage.download(url, provider, tmp_path / "clip.mp4")


def _page(tmp_path, url="https://en.wikisource.org/wiki/A", provider=None):
    return free_evidence.page_text(url)


def _hold(ap, seconds=900):
    PipelineDatabase().set_setting(ap.RATE_LIMIT_SETTING, (datetime.now(UTC) + timedelta(seconds=seconds)).isoformat())


@pytest.mark.parametrize("ask", [_reference, _film, _page])
def test_nothing_is_asked_of_wikimedia_while_another_process_s_hold_lasts(net, tmp_path, ask):
    _hold(net.ap)
    try:
        assert ask(tmp_path) is None
    except commons.RateLimited:
        assert ask is _film   # the film downloader's callers catch it as any failed download
    assert net.asked == []


@pytest.mark.parametrize("ask, url", [(_reference, WIKI), (_film, WIKI), (_page, "https://en.wikisource.org/wiki/A")])
def test_a_wikimedia_429_met_there_is_held_by_every_process(net, tmp_path, ask, url):
    net.answers[url] = Resp(429, {"Retry-After": "1800"})
    try:
        ask(tmp_path)
    except commons.RateLimited:
        assert ask is _film
    assert len(net.asked) == 1
    left = (datetime.fromisoformat(_stored()) - datetime.now(UTC)).total_seconds()
    assert 1790 < left <= 1800
    assert net.ap.rate_limit_hold() is not None   # no photo search either


def test_a_museum_s_429_never_pauses_wikimedia(net, tmp_path):
    net.answers[MUSEUM] = Resp(429, {"Retry-After": "1800"})
    assert _reference(tmp_path, MUSEUM, "met") is None
    assert not _stored() and net.ap.rate_limit_hold() is None and commons.wikimedia_held() == []
    net.answers[WIKI] = Resp(200, {"Content-Type": "image/png"}, _png())
    assert _reference(tmp_path).is_file()


def test_a_museum_is_still_asked_during_a_wikimedia_hold(net, tmp_path):
    _hold(net.ap)
    net.answers[MUSEUM] = Resp(200, {"Content-Type": "image/png"}, _png())
    assert _reference(tmp_path, MUSEUM, "met").is_file()


def test_a_redirect_into_wikimedia_meets_the_hold_and_the_contact_stays_with_wikimedia(net, tmp_path, monkeypatch):
    first = "https://live.staticflickr.com/a.jpg"
    net.answers[first] = Resp(302, {"Location": WIKI})
    _hold(net.ap)
    assert _reference(tmp_path, first) is None
    assert [u for _, u, _ in net.asked] == [first]
    assert net.asked[0][2] == commons.PLAIN_HEADERS["User-Agent"]


# --- the longest hold ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("header, held", [("", 600), ("5", 600), ("1800", 1800), ("7200", 7200), ("86400", 86400),
                                          ("86401", 86400), ("864000", 86400), ("9" * 40, 86400), ("-5", 600),
                                          ("\u00b2", 600), ("Wed, 30 Dec 2026 00:00:00 GMT", 600), (None, 600)])
def test_a_retry_after_is_honoured_between_ten_minutes_and_a_day(header, held):
    assert commons.hold_seconds(header, "upload.wikimedia.org") == held


def test_a_longer_header_is_logged_and_neither_this_process_nor_the_database_holds_past_the_cap(net, caplog):
    net.answers[WIKI] = Resp(429, {"Retry-After": "864000"})
    with pytest.raises(commons.RateLimited):
        commons.get(WIKI)
    assert "asked for a wait of 864000 s" in caplog.text
    soon = datetime.now(UTC) + timedelta(seconds=86401)
    assert datetime.fromisoformat(_stored()) < soon and commons.hold_ends() < soon


def test_a_fetch_script_s_longer_line_is_capped_too(net):
    net.ap._store_hold(datetime.now(UTC) + timedelta(days=10))
    assert net.ap.rate_limit_hold() < datetime.now(UTC) + timedelta(seconds=86401)


def _write(ap, value, written):
    db = PipelineDatabase()
    db.set_setting(ap.RATE_LIMIT_SETTING, value)
    with db._conn() as conn:
        conn.execute("UPDATE settings SET updated_at = ? WHERE key = ?", (written, ap.RATE_LIMIT_SETTING))


def test_an_over_long_hold_already_stored_ends_a_day_after_it_was_written(net, caplog):
    """rc88 stored it; read it never moves (a cap counted from now would hold for ever)."""
    now = datetime.now(UTC)
    _write(net.ap, (now + timedelta(days=10)).isoformat(), (now - timedelta(hours=23)).isoformat())
    ends = net.ap._stored_hold()
    assert ends == now + timedelta(hours=1) == net.ap._stored_hold()
    net.ap.clean_stored_hold()
    assert datetime.fromisoformat(_stored()) == ends and "longer than any kept" in caplog.text
    caplog.clear()
    net.ap.clean_stored_hold()   # the next start: nothing to say
    assert "longer than any kept" not in caplog.text and net.ap._stored_hold() == ends


def test_one_written_longer_ago_holds_nothing(net):
    now = datetime.now(UTC)
    _write(net.ap, (now + timedelta(days=10)).isoformat(), (now - timedelta(hours=25)).isoformat())
    assert net.ap.rate_limit_hold() is None and net.ap._fetch is not None
    net.ap.clean_stored_hold()
    assert datetime.fromisoformat(_stored()) < now


@pytest.mark.parametrize("written", ["", "garbage", "2999-01-01T00:00:00+00:00"])
def test_one_whose_writing_time_cannot_be_used_is_dropped(net, written):
    _write(net.ap, (datetime.now(UTC) + timedelta(days=10)).isoformat(), written)
    assert net.ap._stored_hold() is None
    net.ap.clean_stored_hold()
    assert _stored() == ""


def test_an_ordinary_hold_is_left_as_it_is(net):
    _hold(net.ap, 3600)
    before = _stored()
    net.ap.clean_stored_hold()
    assert _stored() == before and net.ap._stored_hold() == datetime.fromisoformat(before)


def test_the_programs_start_cleans_the_stored_hold(net, monkeypatch):
    import main
    called = []
    monkeypatch.setattr(net.ap, "clean_stored_hold", lambda: called.append(1))
    monkeypatch.setattr(main, "setup_logging", lambda: None)
    with pytest.raises(SystemExit):
        main.main(["--help"])
    assert called == [1]


# --- fix round 1: a wait of up to a day is said ----------------------------------------------------------------------

@pytest.fixture
def alberta(monkeypatch):
    from src import config
    monkeypatch.setattr(config, "TIMEZONE", "America/Edmonton")


@pytest.mark.usefixtures("alberta")
def test_a_wait_that_ends_on_another_day_is_said_with_its_day():
    from src.local_time import until_words
    now = datetime(2026, 12, 24, 3, 30, tzinfo=UTC)   # 21:30 on the 23rd in Alberta
    assert until_words(now + timedelta(hours=1), now) == "22:30 ABT"
    assert until_words(now + timedelta(hours=4), now) == "Thu 24 Dec 01:30 ABT"   # the same day in UTC


@pytest.mark.usefixtures("alberta")
def test_the_operators_fetch_names_the_day_also_for_a_429_it_meets_itself(net, tmp_path, monkeypatch):
    import scripts.fetch_commons_images as fetch
    from src import telegram_images
    from src.local_time import show_labelled
    monkeypatch.setattr(telegram_images, "topic_for", lambda db, ref: {"id": "t", "title": "T"})
    monkeypatch.setattr(telegram_images, "topic_ref", lambda tid: tid)
    monkeypatch.setattr(telegram_images, "_image_queries", lambda: {"t": {"queries": ["x"]}})
    monkeypatch.setattr(fetch, "reconfirm_held", lambda *a, **k: None)
    monkeypatch.setattr(fetch, "fetch_topic", lambda *a, **k: commons.get(WIKI))
    net.answers[WIKI] = Resp(429, {"Retry-After": "86400"})
    db = PipelineDatabase()
    for _ in range(2):   # the one that meets it, and the next, which asks nothing
        with pytest.raises(ValueError, match="Fetch again after") as said:
            telegram_images.fetch_images(db, tmp_path, "t")
        assert show_labelled(net.ap.rate_limit_hold(), "%a %d %b %H:%M") in str(said.value)
    assert len(net.asked) == 1


def _hold_items(db):
    with db._conn() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM notifications WHERE dedupe_key = 'cond:photo-hold' ORDER BY id")]


def test_a_hold_of_more_than_an_hour_is_one_needs_you_item_until_it_ends(net):
    from src import notice_conditions
    db = PipelineDatabase()   # the one every process reads
    from src.layout_repost import NEEDS_MARKS
    net.ap._store_hold(datetime.now(UTC) + timedelta(seconds=3500))
    notice_conditions.sync(db)
    assert _hold_items(db) == []                       # an hour or less: said by the screens alone
    net.ap._store_hold(datetime.now(UTC) + timedelta(hours=20))
    for _ in range(3):
        notice_conditions.sync(db)
    (item,) = _hold_items(db)
    assert item["state"] == "open" and item["section"] == "needs" and item["count"] == 1 and item["push_pending"]
    assert "Wikimedia asked us to slow down" in item["body"] and item["emoji"] in NEEDS_MARKS
    net.ap._held_until = None
    db.set_setting(net.ap.RATE_LIMIT_SETTING, (datetime.now(UTC) - timedelta(seconds=1)).isoformat())
    notice_conditions.sync(db)
    assert [i["state"] for i in _hold_items(db)] == ["resolved"]
    net.ap._store_hold(datetime.now(UTC) + timedelta(hours=3))   # another hold is another item
    notice_conditions.sync(db)
    assert [i["state"] for i in _hold_items(db)] == ["resolved", "open"]


def test_it_stays_said_when_a_shorter_429_is_stored_late_in_a_long_hold(net):
    from src import notice_conditions
    db = PipelineDatabase()   # the one every process reads
    now = datetime.now(UTC)
    _write(net.ap, (now + timedelta(minutes=30)).isoformat(), (now - timedelta(hours=5)).isoformat())
    notice_conditions.sync(db)
    net.ap._store_hold(now + timedelta(minutes=10))              # the later end stands, written now
    notice_conditions.sync(db)
    assert [i["state"] for i in _hold_items(db)] == ["open"]


def test_the_cited_page_check_leaves_no_response_open(net, tmp_path, monkeypatch):
    closed = []
    monkeypatch.setattr(Resp, "close", lambda self: closed.append(self))
    page = "https://en.wikisource.org/wiki/A"
    for kind in ("text/html", "application/pdf"):
        closed.clear()
        net.answers[page] = Resp(200, {"Content-Type": kind}, b"<p>words</p>")
        assert free_evidence.page_text(page) == ("words" if kind == "text/html" else None)
        assert closed, kind
