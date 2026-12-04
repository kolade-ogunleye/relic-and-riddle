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
