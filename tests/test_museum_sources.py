"""Museum and agency sources accept only clearly-licensed images and keep their provenance."""
from src import museum_sources as ms


def _replies(monkeypatch, mapping):
    def get(url, params=None, timeout=30, item=False):
        for key, value in mapping.items():
            if key in url:
                return value(params) if callable(value) else value
        return None
    monkeypatch.setattr(ms, "_get", get)


def test_met_keeps_only_public_domain_objects(monkeypatch):
    _replies(monkeypatch, {
        "v1.1/search": {"total": 2, "objectIDs": [1, 2]},
        "objects/1": {"isPublicDomain": True, "primaryImage": "https://images.metmuseum.org/1.jpg", "title": "Shamshir",
                      "objectDate": "18th century", "culture": "Iran", "medium": "Watered steel", "objectURL": "https://met/1"},
        "objects/2": {"isPublicDomain": False, "primaryImage": "https://images.metmuseum.org/2.jpg", "title": "Knife"},
    })
    got = ms.met_search("watered steel")
    assert [c["license"] for c in got] == ["CC0"] and "Watered steel" in got[0]["description"]
    assert got[0]["source_url"] == "https://met/1" and got[0]["provider"] == "met"


def test_nasa_skips_third_party_credits_and_takes_the_original(monkeypatch):
    item = lambda nid, creator: {"data": [{"nasa_id": nid, "title": nid, "center": "JPL", "date_created": "2002-01-01",
                                           **({"secondary_creator": creator} if creator else {})}]}
    _replies(monkeypatch, {
        "/search": {"collection": {"items": [item("A", "NASA/JPL"), item("B", "ESA/Hubble"), item("C", None)]}},
        "/asset/": {"collection": {"items": [{"href": "http://x/~large.jpg"}, {"href": "http://x/~orig.jpg"}]}},
    })
    got = ms.nasa_search("richat")
    assert [c["title"].split(" (")[0] for c in got] == ["A", "C"] and got[0]["download_url"] == "https://x/~orig.jpg"


def test_a_smithsonian_download_may_follow_its_redirect_to_the_open_access_bucket_and_no_other():
    """The search is gone (rc92); a photo a set still holds from it can be fetched again (photo_orientation)."""
    from src.footage import url_allowed
    bucket = "https://smithsonian-open-access.s3-us-west-2.amazonaws.com/media/chndm/A.jpg"
    assert url_allowed(bucket, "smithsonian") and url_allowed(bucket, None)
    for other in ("https://another-bucket.s3-us-west-2.amazonaws.com/A.jpg", "https://s3-us-west-2.amazonaws.com/A.jpg",
                  "https://smithsonian-open-access.s3-us-west-2.amazonaws.com.example.org/A.jpg",
                  "http://smithsonian-open-access.s3-us-west-2.amazonaws.com/media/A.jpg"):
        assert not url_allowed(other, "smithsonian") and not url_allowed(other, None), other
    assert not url_allowed(bucket, "met") and not url_allowed(bucket, "commons")


def test_only_open_rights_are_reusable():
    o = ms.open_licence
    assert o("http://creativecommons.org/publicdomain/mark/1.0/")[0] == "Public domain"
    assert o("http://creativecommons.org/publicdomain/zero/1.0/")[0] == "CC0"
    assert o("https://creativecommons.org/licenses/by/4.0/")[0] == "CC BY 4.0"
    assert o("http://creativecommons.org/licenses/by-sa/3.0/")[0] == "CC BY-SA 3.0"
    for closed in ("http://rightsstatements.org/vocab/InC/1.0/", "http://rightsstatements.org/vocab/InC-EDU/1.0/",
                   "http://creativecommons.org/licenses/by-nc/4.0/", "http://creativecommons.org/licenses/by-nd/4.0/",
                   "http://creativecommons.org/licenses/by-nc-nd/3.0/de/", ""):
        assert o(closed) is None, closed
