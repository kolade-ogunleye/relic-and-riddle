"""A contact (COMMONS_CONTACT) goes only to a service whose policy asks for it, Wikimedia's; every other service gets
the client's name and purpose only (operator, 2026-12-04)."""
import importlib

import pytest

CONTACT = "someone@example.org"


@pytest.fixture
def commons(monkeypatch):
    from src import commons as mod
    from src import config
    monkeypatch.setattr(config, "COMMONS_CONTACT", CONTACT)
    mod = importlib.reload(mod)
    yield mod
    monkeypatch.undo()
    importlib.reload(mod)


@pytest.mark.parametrize("url", ["https://commons.wikimedia.org/w/api.php", "https://upload.wikimedia.org/a.jpg",
                                 "https://en.wikipedia.org/w/api.php", "https://www.wikidata.org/w/api.php"])
def test_wikimedia_hosts_get_the_contact(commons, url):
    assert CONTACT in commons.headers_for(url)["User-Agent"]


@pytest.mark.parametrize("url", ["https://api.europeana.eu/record/v2/search.json", "https://collectionapi.metmuseum.org/x",
                                 "https://images-api.nasa.gov/search", "https://api.openalex.org/works",
                                 "https://www.loc.gov/photos/", "https://notwikimedia.org/x", "https://wikimedia.org.evil.example/x",
                                 "https://live.staticflickr.com/a.jpg", "", "not a url"])
def test_other_hosts_get_no_contact(commons, url):
    ua = commons.headers_for(url)["User-Agent"]
    assert CONTACT not in ua and "@" not in ua and ua.startswith("RelicAndRiddleBot/1.0")


def test_museum_sources_send_no_contact(monkeypatch):
    from src import commons, museum_sources
    assert museum_sources.HEADERS == commons.PLAIN_HEADERS   # Met, NASA, Smithsonian, Europeana, LoC, Openverse, AIC
    sent = {}

    class Reply:
        status_code = 200
        headers = {"Content-Type": "application/json"}

        def json(self):
            return {}

    def fake_get(url, params=None, headers=None, timeout=None):
        sent["headers"] = headers
        return Reply()

    monkeypatch.setattr(museum_sources.requests, "get", fake_get)
    monkeypatch.setattr(museum_sources, "PAUSE", 0)
    museum_sources._get("https://api.europeana.eu/record/v2/search.json", headers={"X-Api-Key": "k"})
    assert sent["headers"]["User-Agent"] == commons.PLAIN_HEADERS["User-Agent"] and sent["headers"]["X-Api-Key"] == "k"


def test_archive_org_gets_no_contact():
    from src import archive_film
    assert "@" not in archive_film.UA["User-Agent"]


class _Stop:
    status_code = 404
    is_redirect = False
    headers: dict = {}

    def raise_for_status(self):
        raise RuntimeError("stop")

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.mark.parametrize("url,provider", [("https://images.metmuseum.org/x.jpg", "met"),
                                          ("https://images-assets.nasa.gov/x.jpg", "nasa"),
                                          ("https://live.staticflickr.com/x.jpg", "openverse"),
                                          ("https://tile.loc.gov/x.jpg", "loc")])
def test_image_downloads_from_museum_hosts_send_no_contact(commons, monkeypatch, tmp_path, url, provider):
    # Review of 3d24ef05 (S1): the photo download path (download_jpeg -> _get) sent the contact to every host.
    sent = []
    monkeypatch.setattr(commons.time, "sleep", lambda s: None)
    monkeypatch.setattr(commons.requests, "get",
                        lambda u, **kw: sent.append((u, kw["headers"]["User-Agent"])) or _Stop())
    with pytest.raises(RuntimeError, match="stop"):
        commons.download_jpeg(url, tmp_path / "x.png", provider=provider, max_wait=0)
    assert sent and all(CONTACT not in ua for _, ua in sent)


def test_a_wikimedia_download_keeps_the_contact(commons, monkeypatch, tmp_path):
    sent = []
    monkeypatch.setattr(commons.time, "sleep", lambda s: None)
    monkeypatch.setattr(commons.requests, "get", lambda u, **kw: sent.append(kw["headers"]["User-Agent"]) or _Stop())
    with pytest.raises(RuntimeError, match="stop"):
        commons.download_jpeg("https://upload.wikimedia.org/a.jpg", tmp_path / "x.png", max_wait=0)
    assert sent and CONTACT in sent[0]


def test_a_redirect_off_wikimedia_drops_the_contact_on_that_hop(commons, monkeypatch, tmp_path):
    # Review S2: the reference download chose its header once, for the first URL, and kept it across redirects.
    from src import image_gen
    sent = []

    class Hop:
        status_code, is_redirect = 302, True
        headers = {"Location": "https://live.staticflickr.com/b.jpg"}

        def close(self):
            pass

        def raise_for_status(self):   # commons._get asks every answer (rc89: the Wikimedia hop goes through it)
            pass

    def fake(u, **kw):
        sent.append((u, kw["headers"]["User-Agent"]))
        return Hop() if "wikimedia" in u else _Stop()
    monkeypatch.setattr(image_gen.requests, "get", fake)
    monkeypatch.setattr(commons.time, "sleep", lambda s: None)
    image_gen._download_reference({"download_url": "https://upload.wikimedia.org/a.jpg", "provider": "openverse"},
                                  tmp_path)
    assert [u.split("/")[2] for u, _ in sent] == ["upload.wikimedia.org", "live.staticflickr.com"]
    assert CONTACT in sent[0][1] and CONTACT not in sent[1][1]


def test_archive_org_gets_no_contact_even_with_one_configured(monkeypatch):
    # Review S3-2: with no contact set (as in CI) the old code passed too; set one and reload.
    from src import archive_film, config
    monkeypatch.setattr(config, "BRAND_CONTACT", "press@example.org", raising=False)
    monkeypatch.setattr(config, "COMMONS_CONTACT", CONTACT)
    try:
        mod = importlib.reload(archive_film)
        assert "@" not in mod.UA["User-Agent"]
    finally:
        monkeypatch.undo()
        importlib.reload(archive_film)
