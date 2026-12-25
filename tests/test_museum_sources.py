"""Museum and agency sources accept only clearly-licensed images and keep their provenance."""
from src import museum_sources as ms


def _replies(monkeypatch, mapping):
    def get(url, params=None, timeout=30, headers=None, item=False):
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


def test_smithsonian_takes_cc0_media_only(monkeypatch):
    row = lambda access: {"title": "Seal", "content": {"descriptiveNonRepeating": {"unit_code": "NMNH", "record_link": "r",
                          "online_media": {"media": [{"usage": {"access": access}, "content": "https://ids/1.jpg"}]}}}}
    _replies(monkeypatch, {"api.si.edu": {"response": {"rows": [row("CC0"), row("Usage conditions apply")]}}})
    assert [c["license"] for c in ms.smithsonian_search("x")] == ["CC0"]


def _si_row(media):
    return {"title": "Coin", "content": {"descriptiveNonRepeating": {"unit_code": "CHNDM", "record_link": "r",
            "online_media": {"media": [{"usage": {"access": "CC0"}, **media}]}}}}


SI_DOWNLOADS = [{"label": "High-resolution TIFF", "url": "https://ids.si.edu/ids/download?id=A.tif"},
                {"label": "High-resolution JPEG", "url": "https://ids.si.edu/ids/download?id=A.jpg"},
                {"label": "Screen Image", "url": "https://ids.si.edu/ids/download?id=A_screen"}]


def test_smithsonian_takes_the_delivery_services_own_jpeg_not_an_archival_download(monkeypatch):
    # Production, 14-20 Dec 2026: 331 found, 7 kept, and every "High-resolution" pick refused at its redirect
    # to the Open Access bucket; measured originals were TIFFs of up to 185 MB.
    delivery = "https://ids.si.edu/ids/deliveryService/id/ark:/65665/m3"
    rows = [_si_row({"content": delivery, "resources": SI_DOWNLOADS})]
    _replies(monkeypatch, {"api.si.edu": {"response": {"rows": rows}}})
    got = ms.smithsonian_search("x")
    assert [c["download_url"] for c in got] == [delivery] and ms._file_allowed(got[0]["download_url"], "smithsonian")


def test_smithsonian_without_a_delivery_address_takes_the_jpeg_download_never_the_tiff(monkeypatch):
    _replies(monkeypatch, {"api.si.edu": {"response": {"rows": [
        _si_row({"resources": SI_DOWNLOADS}), _si_row({"resources": SI_DOWNLOADS[:1] + SI_DOWNLOADS[2:]})]}}})
    assert [c["download_url"] for c in ms.smithsonian_search("x")] == ["https://ids.si.edu/ids/download?id=A.jpg"]


def test_a_smithsonian_download_may_follow_its_redirect_to_the_open_access_bucket_and_no_other():
    from src.footage import url_allowed
    bucket = "https://smithsonian-open-access.s3-us-west-2.amazonaws.com/media/chndm/A.jpg"
    assert url_allowed(bucket, "smithsonian") and url_allowed(bucket, None)
    for other in ("https://another-bucket.s3-us-west-2.amazonaws.com/A.jpg", "https://s3-us-west-2.amazonaws.com/A.jpg",
                  "https://smithsonian-open-access.s3-us-west-2.amazonaws.com.example.org/A.jpg",
                  "http://smithsonian-open-access.s3-us-west-2.amazonaws.com/media/A.jpg"):
        assert not url_allowed(other, "smithsonian") and not url_allowed(other, None), other
    assert not url_allowed(bucket, "met") and not url_allowed(bucket, "commons")


def test_smithsonian_key_travels_in_a_header_not_the_url(monkeypatch):
    seen = {}

    def get(url, params=None, timeout=30, headers=None):
        seen.update(params=params, headers=headers)
        return {"response": {"rows": []}}
    monkeypatch.setattr(ms, "_get", get)
    monkeypatch.setattr("src.config.SMITHSONIAN_API_KEY", "secret-key")  # read once, in config
    ms.smithsonian_search("x")
    assert seen["headers"] == {"X-Api-Key": "secret-key"} and "secret-key" not in str(seen["params"])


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
