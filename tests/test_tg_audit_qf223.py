"""QF-223: Audience never equates a post whose figures are missing with no publication, and never calls a post it
only checked a measured one: "1 recent post · figures unavailable" and "2 checked · 1 measured"."""

import re
from datetime import timedelta

from src import control
from src.control import make_command_handler
from tests.test_analytics_dashboard_2026_10_28 import NOW, metric, run

UNAVAILABLE = {"unavailable": "Instagram Graph: HTTP 400: no insights for this media"}


def plain(text):
    return re.sub(r"<[^>]+>", "", text).replace("&amp;", "&")


def test_a_recent_post_without_figures_is_a_recent_post(db):
    old, new = NOW - timedelta(days=40), NOW - timedelta(days=2)
    run(db, "run_old", "An older Reel", old)
    run(db, "run_new", "A Reel from this week", new)
    metric(db, "run_old", "instagram", "28d", "instagram-graph", {"views": 900}, old + timedelta(days=28))
    metric(db, "run_new", "instagram", "1d", "instagram-graph", UNAVAILABLE, new + timedelta(days=1))
    body = plain(control.analytics_overview(db, NOW)[0])
    assert "📸 Instagram: 1 recent post · figures unavailable" in body
    assert "nothing posted" not in body


def test_a_published_post_with_no_figures_collected_is_not_nothing_posted(db):
    run(db, "run_quiet", "A Reel not measured yet", NOW - timedelta(days=1))    # published, no audience row at all
    run(db, "run_old", "An older Reel", NOW - timedelta(days=40))
    metric(db, "run_old", "youtube", "28d", "upload-post", {"views": 900}, NOW - timedelta(days=12))
    body = plain(control.analytics_overview(db, NOW)[0])
    assert "7 days (1 video): figures unavailable" in body and "nothing posted" not in body
    assert "▶️ YouTube Shorts — no figures in 28 days" in body


def test_a_platform_page_says_checked_and_measured_apart(db):
    """Production's Instagram on 2026-10-28: Kailasa measured, Göbekli checked and unavailable."""
    kailasa, gobekli = NOW - timedelta(days=3, hours=2), NOW - timedelta(days=1, hours=3)
    run(db, "run_kailasa", "Kailasa: the temple carved from one rock", kailasa)
    run(db, "run_gobekli", "Göbekli Tepe: older than farming", gobekli)
    metric(db, "run_kailasa", "instagram", "1d", "instagram-graph", {"views": 121, "shares": 3},
           kailasa + timedelta(days=1))
    metric(db, "run_gobekli", "instagram", "1d", "upload-post", UNAVAILABLE, gobekli + timedelta(days=1))
    text, _ = control.analytics_platform(db, "ig", now=NOW)
    assert "2 checked · 1 measured, newest first" in plain(text) and "2 videos measured" not in plain(text)
    text, _ = make_command_handler(db, lambda: None, lambda: "")("caplat", "ig")
    assert "2 checked · 1 measured" in plain(text)
    body = plain(control.analytics_overview(db, NOW)[0])
    assert "📸 Instagram — 1 video: 121 views, 3 shares · 1 without figures" in body
