"""Fetched photos are the best the source has, not the first it returns: Commons' own grades
(Featured > Quality > Valued) then resolution, alternating across shot queries; and fallback
sources obey the same licence rules."""
import contextlib
import io

import pytest
import requests

from scripts import fetch_commons_images as fetch
from src import commons


def page(title, w, h, grade_cat=None):
    cats = [{"title": grade_cat}] if grade_cat else []
    return {"title": f"File:{title}.jpg", "categories": cats, "imageinfo": [{
        "mime": "image/jpeg", "width": w, "height": h, "url": "u", "size": 1000, "descriptionurl": "d",
        "extmetadata": {"LicenseShortName": {"value": "CC BY 4.0"}, "Artist": {"value": "A. Photographer"}}}]}


def test_grade_then_resolution():
    # All ranking fixtures meet the crop floor; QF-52 tests refusal separately.
    pages = [page("temple wide small", 2000, 1920), page("temple wide huge", 8000, 6000),
             page("temple wide featured", 3000, 2000, "Category:Featured pictures on Wikimedia Commons"),
             page("temple wide quality", 2500, 2000, "Category:Quality images")]
    ranked = commons.best_first(list(commons.candidates(pages, ["temple"])))
    assert [c["title"] for c in ranked] == ["File:temple wide featured.jpg", "File:temple wide quality.jpg",
                                            "File:temple wide huge.jpg", "File:temple wide small.jpg"]


def test_queries_take_turns_so_every_shot_type_is_covered():
    wide, detail = ["w1", "w2", "w3"], ["d1"]
    assert fetch.interleave([wide, detail]) == ["w1", "d1", "w2", "w3"]


class _Resp:
    def __init__(self, status=200, body=None, headers=None):
        self.status_code, self._body = status, body or {}
        self.headers = {"Content-Type": "application/json", **(headers or {})}

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise commons.requests.HTTPError(str(self.status_code))


def test_api_calls_follow_wikimedia_etiquette(monkeypatch):
    calls, sleeps = [], []
    replies = [_Resp(body={"error": {"code": "maxlag"}}, headers={"Retry-After": "5"}), _Resp(body={"query": {}})]

    def get(url, params=None, headers=None, timeout=None):
        calls.append((params, headers))
        return replies.pop(0)
    monkeypatch.setattr(commons.requests, "get", get)
    monkeypatch.setattr(commons.time, "sleep", sleeps.append)
    commons._get(commons.API, params={"action": "query"})
    assert all(p["maxlag"] == commons.MAXLAG for p, _ in calls)          # maxlag on every API call
    assert len(calls) == 2 and 6 in sleeps                              # waited out Retry-After, then retried
    ua = calls[0][1]["User-Agent"]
    assert "Bot/" in ua and "python-requests/" in ua                    # policy-compliant User-Agent


def test_persistent_maxlag_is_an_error_not_an_empty_result(monkeypatch):
    monkeypatch.setattr(commons.requests, "get", lambda *a, **k: _Resp(body={"error": {"code": "maxlag"}},
                                                                        headers={"Retry-After": "999"}))
    monkeypatch.setattr(commons.time, "sleep", lambda s: None)
    import pytest
    with pytest.raises(commons.requests.RequestException):
        commons._get(commons.API, params={}, max_wait=10)


def test_a_search_that_is_too_busy_never_says_that_nothing_was_found(monkeypatch):
    """25 December 2026: Commons answered HTTP 200 with 'cirrussearch-too-busy-error', read as no picture at all."""
    busy = _Resp(body={"error": {"code": "cirrussearch-too-busy-error", "info": "Search is currently too busy."}})
    replies, asked = [busy, _Resp(body={"query": {"pages": {"1": {"title": "File:A.jpg", "index": 1}}}})], []
    monkeypatch.setattr(commons.requests, "get", lambda *a, **k: asked.append(k["params"]) or replies.pop(0))
    monkeypatch.setattr(commons.time, "sleep", lambda s: None)
    monkeypatch.setattr(commons, "_search_rests_until", {})
    assert [p["title"] for p in commons.search("Lalibela")] == ["File:A.jpg"]           # waited, and asked again

    replies[:] = [busy] * 9
    with pytest.raises(commons.requests.RequestException, match="too busy"):
        commons.search("Lalibela")
    asked.clear()
    with pytest.raises(commons.requests.RequestException, match="not asked again yet"):
        commons.search("Petra")                                                         # a run is not held up by each
    assert asked == []
    replies[:] = [_Resp(body={"query": {}})]
    commons._get(commons.API, params={"action": "query", "titles": "File:A.jpg"})       # only the search rests
    monkeypatch.setattr(commons, "_search_rests_until", {})
    replies[:] = [_Resp(body={"query": {}})]
    assert commons.search("Nowhere") == []                                              # a real "nothing found" stays


def test_downloads_take_the_original_unless_it_is_huge():
    # The cached rendition measured 32-37 dB PSNR against the original at final frame size.
    p = page("temple", 9000, 6000)
    p["imageinfo"][0].update(thumburl="https://upload.wikimedia.org/thumb/2880px.jpg", url="https://upload/original.jpg",
                             size=30_000_000)
    assert next(commons.candidates([p], ["temple"]))["download_url"].endswith("original.jpg")
    p["imageinfo"][0]["size"] = 60_000_000
    assert next(commons.candidates([p], ["temple"]))["download_url"].endswith("2880px.jpg")


def test_metadata_drives_relevance():
    on_site = {"title": "File:IMG_1234.jpg", "description": "Interior of the Kailasa temple", "categories": ["Ellora Caves"],
               "lat": 20.0237, "lon": 75.1790}
    elsewhere = {"title": "File:Kailasa temple replica.jpg", "description": "", "categories": [], "lat": 28.6, "lon": 77.2}
    place = {"lat": 20.0240, "lon": 75.1792}
    assert commons.relevance(on_site, ["kailasa", "ellora"], place) > commons.relevance(elsewhere, ["kailasa", "ellora"], place)
    assert commons.relevance({"title": "File:Kailasa souvenir shop.jpg"}, ["kailasa"]) < 0


def test_planner_sees_each_photos_archive_caption(tmp_path):
    import json
    from src import scene_planner as sp
    (tmp_path / "01_commons.jpg").write_bytes(b"x")
    (tmp_path / "credits.json").write_text(json.dumps({"images": [{
        "file": "01_commons.jpg", "title": "File:Kaymakli underground city tunnel.jpg",
        "description": "Tunnel in Kaymakli, not Derinkuyu", "year": 2012}]}), encoding="utf-8")
    sp._folder_credits.cache_clear()
    cap = sp._photo_caption(tmp_path / "01_commons.jpg")
    assert "Kaymakli" in cap and "2012" in cap
    assert sp._photo_caption(tmp_path / "unknown.jpg") == ""


def _downloaded(url, dest, **kwargs):
    dest.write_bytes(b"jpg")
    return 3000, 2500  # decoded dimensions returned by the downloader (native crop)


def test_namesakes_and_off_topic_fallbacks_are_refused(monkeypatch, tmp_path):
    # The old Zhang Heng set held prints of "Zhang Heng the Boatman" and the actress Zhang Ziyi.
    good = page("Zhang Heng seismoscope replica", 3000, 2500)
    boatman = page("Senkaji Choo (Zhang Heng) boatman print", 3000, 2500)
    monkeypatch.setattr(fetch, "search", lambda q, **k: [good, boatman])
    monkeypatch.setattr(fetch, "search_graded", lambda q, **k: [])
    monkeypatch.setattr("src.museum_sources.search_all", lambda q, kws: [])
    monkeypatch.setattr(fetch, "find_categories", lambda *a, **k: [])
    monkeypatch.setattr(fetch, "download_jpeg", _downloaded)
    monkeypatch.setattr("src.storyboard.generate_storyboard", lambda *a, **k: None)
    spec = {"queries": ["Zhang Heng"], "keywords": ["zhang heng", "seismoscope"], "exclude": ["boatman"]}
    fetch.fetch_topic({"id": "zhang", "title": "Zhang Heng"}, spec, allow_sa=False, target_images=5,
                      assets_dir=tmp_path)
    import json
    titles = [i["title"] for i in json.loads((tmp_path / "zhang" / "credits.json").read_text())["images"]]
    assert titles == ["File:Zhang Heng seismoscope replica.jpg"]


def test_share_alike_only_fills_what_open_licences_cannot(monkeypatch, tmp_path):
    from src import config
    monkeypatch.setattr(config, "IMAGES_ALLOW_SHARE_ALIKE", True)
    sa = page("Zhang Heng seismoscope share alike", 4000, 3000)
    sa["imageinfo"][0]["extmetadata"]["LicenseShortName"]["value"] = "CC BY-SA 4.0"
    open_ = page("Zhang Heng seismoscope open", 3000, 2500)
    monkeypatch.setattr(fetch, "search", lambda q, **k: [sa, open_])   # the BY-SA one ranks higher (bigger)
    monkeypatch.setattr(fetch, "search_graded", lambda q, **k: [])
    monkeypatch.setattr("src.museum_sources.search_all", lambda q, kws: [])
    monkeypatch.setattr(fetch, "find_categories", lambda *a, **k: [])
    monkeypatch.setattr(fetch, "download_jpeg", _downloaded)
    monkeypatch.setattr("src.storyboard.generate_storyboard", lambda *a, **k: None)
    spec = {"queries": ["Zhang Heng"], "keywords": ["zhang heng", "seismoscope"], "exclude": ["boatman"]}
    import json
    fetch.fetch_topic({"id": "z1", "title": "Zhang Heng"}, spec, allow_sa=True, target_images=1, assets_dir=tmp_path)
    one = [i["license"] for i in json.loads((tmp_path / "z1" / "credits.json").read_text())["images"]]
    assert one == ["CC BY 4.0"]                                         # open licence first, BY-SA not needed
    fetch.fetch_topic({"id": "z2", "title": "Zhang Heng"}, spec, allow_sa=True, target_images=2, assets_dir=tmp_path)
    two = [i["license"] for i in json.loads((tmp_path / "z2" / "credits.json").read_text())["images"]]
    assert two == ["CC BY 4.0", "CC BY-SA 4.0"]                         # BY-SA only fills the gap


# ------------------------------------------------------------------ rc92: The Met, for what Commons leaves short
def _met_fetch(monkeypatch, tmp_path, open_photos, sa_photos, target, met=4, essential=None, name="t", fail=None,
               run=None):
    """A fetch over `open_photos` CC BY and `sa_photos` CC BY-SA photos on Commons and `met` objects at The Met for each
    search it is asked. Returns (titles in the set, the searches The Met was asked, in order with Commons' own).
    `fail`: (n, error), Commons' n-th search raises it and so does every later one; the fetch must raise it too.
    `run`: makes the fetch itself, with the topic's search spec."""
    import json

    from src import config
    monkeypatch.setattr(config, "IMAGES_ALLOW_SHARE_ALIKE", True)
    pages = [page(f"Zhang Heng seismoscope {i}", 3000, 2500) for i in range(open_photos + sa_photos)]
    for share_alike in pages[open_photos:]:
        share_alike["imageinfo"][0]["extmetadata"]["LicenseShortName"]["value"] = "CC BY-SA 4.0"
    asked = []

    def search(q, **k):
        asked.append(("commons", q))
        if fail and sum(who == "commons" for who, _ in asked) >= fail[0]:
            raise fail[1]
        return pages
    monkeypatch.setattr(fetch, "search", search)
    monkeypatch.setattr(fetch, "search_graded", lambda q, **k: [])
    monkeypatch.setattr(fetch, "find_categories", lambda *a, **k: [])
    monkeypatch.setattr("src.museum_sources.search_all", lambda q, kws: asked.append(("met", q)) or [
        {"title": f"Seismoscope of Zhang Heng {q} (The Met {i})", "description": "", "categories": [], "license": "CC0",
         "download_url": f"https://images.metmuseum.org/{q}{i}.jpg", "width": 0, "height": 0, "provider": "met"}
        for i in range(met)])
    monkeypatch.setattr(fetch, "download_jpeg", _downloaded)
    monkeypatch.setattr("src.photo_pool.duplicate_of", lambda cand, images: None)
    monkeypatch.setattr("src.photo_pool.deduplicated", lambda images: (images, []))
    monkeypatch.setattr("src.photo_pool.author_quota_applies", lambda target: False)
    monkeypatch.setattr("src.photo_pool.provisional_shot_class", lambda cand: "unknown")
    monkeypatch.setattr("src.storyboard.generate_storyboard", lambda *a, **k: None)
    spec = {"queries": ["Zhang Heng", "seismoscope"], "keywords": ["zhang heng", "seismoscope"],
            "exclude": ["boatman"]}
    if essential:
        spec["essential_images"] = {essential: "the only picture of it"}
    if run:
        run(spec)
    with pytest.raises(type(fail[1])) if fail and not run else contextlib.nullcontext():
        if not run:
            fetch.fetch_topic({"id": name, "title": "Zhang Heng"}, spec, allow_sa=True, target_images=target,
                              assets_dir=tmp_path)
    images = json.loads((tmp_path / name / "credits.json").read_text(encoding="utf-8"))["images"]
    return [i["title"] for i in images], asked


def test_the_met_is_not_asked_when_commons_fills_the_set(monkeypatch, tmp_path):
    titles, asked = _met_fetch(monkeypatch, tmp_path, open_photos=3, sa_photos=2, target=3)
    assert len(titles) == 3 and {who for who, _ in asked} == {"commons"}


def test_the_met_comes_after_commons_open_licences_and_before_its_share_alike(monkeypatch, tmp_path):
    """Lander ruling, 2026-12-25: a CC BY-SA picture never takes the place of a CC0 one."""
    titles, asked = _met_fetch(monkeypatch, tmp_path, open_photos=2, sa_photos=3, target=4)
    who = [name for name, _ in asked]
    assert [q for name, q in asked if name == "met"] == ["Zhang Heng", "seismoscope"]      # each search once
    assert who == ["commons", "commons", "met", "met"]                                     # filled: no share-alike pass
    assert len(titles) == 4 and sum("The Met" in t for t in titles) == 2
    titles, asked = _met_fetch(monkeypatch, tmp_path, open_photos=2, sa_photos=3, target=6, met=1, name="u")
    assert len(titles) == 6 and sum("The Met" in t for t in titles) == 2  # CC BY-SA only fills the rest
    assert [name for name, _ in asked].count("met") == 2


def test_a_set_that_is_busy_at_the_second_pass_has_had_the_met(monkeypatch, tmp_path, capsys):
    taken, real = [], fetch.pool_lock

    def lock(*args, **kwargs):
        taken.append(args)
        if len(taken) == 2:
            raise fetch.PoolBusy("another writer")
        return real(*args, **kwargs)
    monkeypatch.setattr(fetch, "pool_lock", lock)
    titles, _ = _met_fetch(monkeypatch, tmp_path, open_photos=2, sa_photos=3, target=6, met=1)
    assert len(titles) == 4 and sum("The Met" in t for t in titles) == 2
    assert "the CC BY-SA pass was skipped" in capsys.readouterr().out


def test_a_topic_commons_has_nothing_for_is_filled_from_the_met(monkeypatch, tmp_path):
    titles, _ = _met_fetch(monkeypatch, tmp_path, open_photos=0, sa_photos=0, target=9, met=5)
    assert len(titles) == 9 and all("The Met" in t for t in titles)                        # as Damascus steel is


def test_a_full_set_asks_the_met_only_for_an_essential_picture_it_lacks(monkeypatch, tmp_path):
    essential = "Seismoscope of Zhang Heng, the original"
    titles, asked = _met_fetch(monkeypatch, tmp_path, open_photos=3, sa_photos=0, target=3, met=0, essential=essential)
    assert len(titles) == 3 and [q for name, q in asked if name == "met"] == [essential]


@pytest.mark.parametrize("error", [commons.RateLimited("HTTP 429"), requests.ConnectionError("no route")])
@pytest.mark.parametrize("at", [1, 2, 3, 4])
def test_a_commons_error_never_costs_a_set_the_mets_pictures(monkeypatch, tmp_path, capsys, error, at):
    """Review of rc92, finding 1: a 429 or a lost connection in Commons' search, its category search or its CC BY-SA
    pass ended the fetch before The Met was asked (5 pictures became 0 or 2). The error is still the fetch's."""
    titles, asked = _met_fetch(monkeypatch, tmp_path, open_photos=2, sa_photos=0, target=6, met=1, fail=(at, error))
    assert len(titles) == (2 if at < 3 else 4) and sum("The Met" in t for t in titles) == 2
    assert sum(who == "commons" for who, _ in asked) == at            # nothing more is asked of Commons after it
    assert "new [" in capsys.readouterr().out                         # the pass was finished: saved and told


@pytest.mark.parametrize("caller", ["script", "bot"])
def test_a_set_the_met_filled_is_no_failure_though_a_commons_request_failed(monkeypatch, tmp_path, capsys, caller):
    """Review of rc92, round 2: the script said "short of images" of a full set (exit 2), and the bot's Fetch told the
    operator it had failed and left the new pictures unchecked."""
    checked = []

    def run(spec):
        topic = {"id": "t", "title": "Zhang Heng"}
        real = fetch.fetch_topic
        monkeypatch.setattr(fetch, "fetch_topic", lambda t, s, *a, **k: real(t, s, *a, **{
            **k, "target_images": 9, "assets_dir": tmp_path}))
        monkeypatch.setattr(fetch, "reconfirm_held", lambda *a, **k: None)
        if caller == "script":
            import json
            (tmp_path / "image_queries.json").write_text(json.dumps({"t": spec}), encoding="utf-8")
            monkeypatch.setattr("src.asset_pipeline.register_holds", lambda: None)
            monkeypatch.setattr(fetch, "TOPICS_DIR", tmp_path)
            monkeypatch.setattr(fetch, "PipelineDatabase", lambda: type("Db", (), {
                "get_topic_by_id": staticmethod(lambda tid: topic)})())
            monkeypatch.setattr("sys.argv", ["fetch_commons_images.py", "--topic-id", "t", "--allow-share-alike"])
            assert fetch.main() == 0
            return
        from src import telegram_images
        from src.db import PipelineDatabase
        monkeypatch.setattr(telegram_images, "topic_for", lambda db, ref: topic)
        monkeypatch.setattr(telegram_images, "topic_ref", lambda tid: tid)
        monkeypatch.setattr(telegram_images, "_image_queries", lambda: {"t": spec})
        monkeypatch.setattr("src.asset_pipeline.rate_limit_hold", lambda: None)
        monkeypatch.setattr("src.image_review.screen_unchecked", lambda t, folder: checked.append(t["id"]))
        assert telegram_images.fetch_images(PipelineDatabase(db_path=tmp_path / "t.db"), tmp_path, "t")[1] == 9
    titles, _ = _met_fetch(monkeypatch, tmp_path, open_photos=2, sa_photos=0, target=9, met=6,
                           fail=(2, requests.ConnectionError("no route")), run=run)
    assert len(titles) == 9 and checked == (["t"] if caller == "bot" else [])
    assert "a Commons request failed" in capsys.readouterr().out      # the search itself was not whole


def test_a_refused_picture_download_then_category_search_still_reaches_the_met(monkeypatch, tmp_path):
    """The hold itself, through the real client: Commons refuses a picture (429), its category search is then held, no
    further request goes to a Wikimedia host, and The Met gives what it has."""
    import json
    sent = []

    def get(url, params=None, **kwargs):
        sent.append(url.split("/")[2])
        refused = requests.Response()
        refused.status_code, refused.url = 429, url
        refused.headers["Retry-After"], refused.raw = "3600", io.BytesIO()
        return refused
    monkeypatch.setattr(commons.requests, "get", get)
    monkeypatch.setattr(commons.time, "sleep", lambda s: None)
    monkeypatch.setattr(commons, "_held_until", {})
    monkeypatch.setattr(commons, "_shared_hold_ends", lambda: "held" if commons._held_until else None)
    pages = [page(f"Zhang Heng seismoscope {i}", 3000, 2500) for i in range(3)]
    for i, photo in enumerate(pages):
        photo["imageinfo"][0]["url"] = f"https://upload.wikimedia.org/{i}.jpg"
    monkeypatch.setattr(fetch, "search", lambda q, **k: (
        pages if q == "Zhang Heng" else commons._get(commons.API).json()))
    monkeypatch.setattr(fetch, "search_graded", lambda q, **k: [])
    monkeypatch.setattr("src.commons.topic_anchor", lambda *a, **k: {"kind": "category", "name": "Zhang Heng"})
    real = fetch.download_jpeg
    monkeypatch.setattr(fetch, "download_jpeg", lambda url, dest, **k: (
        _downloaded(url, dest) if "metmuseum" in url else real(url, dest, **k)))
    monkeypatch.setattr("src.museum_sources.search_all", lambda q, kws: [
        {"title": f"Seismoscope of Zhang Heng (The Met {i})", "description": "", "categories": [], "license": "CC0",
         "download_url": f"https://images.metmuseum.org/{i}.jpg", "provider": "met"} for i in range(4)])
    monkeypatch.setattr("src.photo_pool.duplicate_of", lambda cand, images: None)
    monkeypatch.setattr("src.photo_pool.deduplicated", lambda images: (images, []))
    monkeypatch.setattr("src.photo_pool.author_quota_applies", lambda target: False)
    monkeypatch.setattr("src.storyboard.generate_storyboard", lambda *a, **k: None)
    with pytest.raises(commons.RateLimited):
        fetch.fetch_topic({"id": "h", "title": "Zhang Heng"}, {"queries": ["Zhang Heng"], "keywords": ["zhang heng"],
                          "exclude": ["boatman"]}, allow_sa=False, target_images=5, assets_dir=tmp_path)
    images = json.loads((tmp_path / "h" / "credits.json").read_text(encoding="utf-8"))["images"]
    assert len(images) == 4 and all(i["provider"] == "met" for i in images)
    assert sent == ["upload.wikimedia.org"]                           # one request met the 429; none after it


def _http_error(code):
    answer = requests.Response()
    answer.status_code = code
    return requests.HTTPError(str(code), response=answer)


@pytest.mark.parametrize("error, url, unanswered", [
    (requests.ConnectionError("no route"), "https://upload.wikimedia.org/a.jpg", True),
    (commons.RateLimited("HTTP 429"), "https://upload.wikimedia.org/a.jpg", True),
    (_http_error(503), "https://upload.wikimedia.org/a.jpg", True),
    (_http_error(404), "https://upload.wikimedia.org/a.jpg", False),
    (ValueError("too small"), "https://upload.wikimedia.org/a.jpg", False),
    (requests.ConnectionError("down"), "https://images.metmuseum.org/a.jpg", False)])
def test_a_picture_no_answer_came_for_is_told_from_one_that_was_refused(error, url, unanswered):
    assert fetch.no_answer(error, url) is unanswered


def test_a_search_cut_short_says_so_and_a_whole_one_does_not(monkeypatch, tmp_path, capsys):
    _met_fetch(monkeypatch, tmp_path, open_photos=2, sa_photos=1, target=9)
    assert "cut short" not in capsys.readouterr().out                 # short of pictures, but every search was made

    def download(url, dest, **kwargs):
        raise requests.ConnectionError("no route")
    pages = [page("Zhang Heng seismoscope", 3000, 2500)]
    pages[0]["imageinfo"][0]["url"] = "https://upload.wikimedia.org/a.jpg"
    monkeypatch.setattr(fetch, "search", lambda q, **k: pages)
    monkeypatch.setattr(fetch, "download_jpeg", download)
    spec = {"queries": ["Zhang Heng"], "keywords": ["zhang heng"], "exclude": ["boatman"]}
    fetch.fetch_topic({"id": "cut", "title": "Zhang Heng"}, spec, False, target_images=9, assets_dir=tmp_path)
    assert "cut: the search was cut short (a picture was not answered for)" in capsys.readouterr().out
    fetch.fetch_topic({"id": "cap", "title": "Zhang Heng"}, spec, False, target_images=9, assets_dir=tmp_path,
                      max_downloads=1)
    assert "the download cap was reached" in capsys.readouterr().out
