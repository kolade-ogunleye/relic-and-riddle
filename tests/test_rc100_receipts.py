"""rc100: what a receipt says is read from its own channel and its own day (an independent review of the publications
table, 27 December 2026)."""
from types import SimpleNamespace

import pytest

from tests.test_reel_followers_kept import co  # noqa: F401 - the coordinator fixture

MASKS = [("facebook:cover", "failed", {"error": "Please retry your request later"}),
         ("facebook:captions", "failed", {"error": "Please retry your request later"}),
         ("youtube:thumbnail", "failed", {"error": "quota: retry tomorrow"}),
         ("youtube-shorts", "failed", {"error": "no", "retry_of": "first"}),
         ("youtube-shorts", "published", {"retry_of": "first"})]


@pytest.mark.parametrize("channel, status, said", [("", "", {}), *MASKS])
def test_an_unknown_reel_retry_is_never_sent_again_whatever_receipt_came_after(co, tmp_path, monkeypatch,  # noqa: F811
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
