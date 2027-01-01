"""N22. Do not select a photograph whose printed credit drops an author supplied by the source."""

import json
import time
from pathlib import Path
from types import SimpleNamespace

from test_beat_images import BEATS, TOPIC, _cand, _picture
from test_r3_fixes_b import _CORBRIDGE, _VERDICT

from src import beat_images, credits, image_review
from src.models import BeatQueries, BeatQuery


def photo(title, artist):
    return {**_cand(title), "artist": artist, "file": f"{title}.jpg", "vision_review": dict(_VERDICT),
            "source_url": f"https://example.org/{title}", "license_url": "https://creativecommons.org/licenses/by/4.0/"}


BAD = photo("A", _CORBRIDGE["artist"])   # named in prose, lost by the credit formatter
GOOD = photo("B", "Ann")
FREE = {**photo("C", ""), "license": "CC0", "license_url": "", "attribution_required": False}


def test_ambiguous_credit_skipped_before_lookup_and_download(monkeypatch, tmp_path):
    seen, downloads = [], []
    monkeypatch.setattr("src.free_llm.ready", lambda: True)
    monkeypatch.setattr(beat_images, "verify_visual_relevance", lambda title, _: seen.append(title) or True)
    monkeypatch.setattr(beat_images, "screened_picture", lambda path, query: (True, "shows it", path))
    monkeypatch.setattr(beat_images.commons, "search_widened", lambda *a, **k: (["a"], []))
    monkeypatch.setattr(beat_images.commons, "candidates", lambda *a: iter(map(dict, [BAD, GOOD, FREE])))
    monkeypatch.setattr(beat_images.commons, "download_jpeg",
                        lambda url, dest, **kw: downloads.append(url) or _picture(url).save(dest, "PNG"))
    plan = BeatQueries(items=[BeatQuery(beat=2, query="Derinkuyu", keywords=["derinkuyu"])])
    paths, found = beat_images.source(BEATS, TOPIC, tmp_path, plan)
    assert [c["title"] for c in found] == ["B", "C"]
    assert seen == ["B", "C"] and downloads == [GOOD["download_url"], FREE["download_url"]]
    assert len(paths) == 2


def test_cached_line_cannot_reintroduce_a_missing_author(monkeypatch, tmp_path):
    folder = tmp_path / "beat_images"
    folder.mkdir()
    rows = []
    for rec in (BAD, GOOD, FREE):
        path = folder / rec["file"]
        _picture(rec["download_url"]).save(path)
        rows.append({**rec, "file": str(path)})
    saved = {BEATS[0]["text"]: {"at": time.time(), "found": rows}}
    (folder / beat_images.GATE_SEARCH_FILE).write_text(json.dumps(saved), encoding="utf-8")

    def no_search(beats, gaps, *args, **kwargs):
        assert gaps == []
        return [], []

    monkeypatch.setattr(beat_images, "source_gaps", no_search)
    for current, wanted in ((GOOD, rows[1:]), ({**GOOD, "artist": BAD["artist"]}, rows[2:])):
        credits.save_credits(folder, {"images": [BAD, current, FREE]})
        paths, found = beat_images.source_gaps_once(BEATS, [1], TOPIC, folder, set())
        assert paths == [Path(r["file"]) for r in wanted]
        assert [c["title"] for c in found] == [r["title"] for r in wanted]


def test_replacement_pool_and_cover_exclude_the_held_credit_without_losing_a_good_one(tmp_path):
    assert credits.rights_gap(BAD) == ""   # the source has a name
    assert "its author" in credits.incomplete_credit(
        {"kind": "image", "line": credits.asset_attribution(BAD), "record": BAD})
    pool = [dict(BAD), dict(GOOD), dict(FREE)]
    assert image_review.usable_photos(pool) == pool[1:]
    assert not image_review.readiness(pool, need=3)["ready"]
    assert image_review.rights_held_back(pool) == {"author missing from credit": 1}
    for row in pool:
        _picture(row["download_url"]).save(tmp_path / row["file"])
    credits.save_credits(tmp_path, {"images": pool})
    assert image_review.strong_stems(tmp_path) == {"B", "C"}
    context = [{**row, "vision_review": {**_VERDICT, "shows_topic": "partly"}} for row in pool]
    assert image_review.reserve_photos(context, context_max=0) == context[1:]


def test_resume_rereads_reserve_and_search_credits_and_keeps_eligible_neighbors(tmp_path, monkeypatch):
    import main
    from src import picture_sources, prevoice_lines

    topic = {"id": "test", "title": "An arch"}
    folder = tmp_path / "test"
    run = tmp_path / "run"
    found = run / "beat_images"
    found.mkdir(parents=True)
    folder.mkdir()
    records = [dict(BAD), dict(GOOD), dict(FREE)]
    side = {"reserve": [r["file"] for r in records], "found": [
        {**r, "file": str(found / r["file"]), "beat": 1} for r in records]}
    (run / prevoice_lines.SIDE_FILE).write_text(json.dumps(side), encoding="utf-8")
    coord = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    coord.visual_engine = SimpleNamespace(assets_dir=tmp_path)
    monkeypatch.setattr(main, "prepared_still", lambda p: p)
    monkeypatch.setattr(beat_images, "without_burned_in_text", lambda photos, *a, **kw: photos)

    for path in (folder, found):
        for row in records:
            _picture(row["download_url"]).save(path / row["file"])
        credits.save_credits(path, {"images": records})
    for expected in (["B.jpg", "C.jpg"], ["C.jpg"]):
        stills, searched = coord._picture_side_media(topic, run, BEATS, [])
        assert [p.name for p in stills] == [Path(c["file"]).name for c in searched] == expected
        assert not picture_sources._search_credit(run, side["found"][0])
        # The cache still says Ann. Both current records have changed since the first selection.
        for path in (folder, found):
            credits.save_credits(path, {"images": [BAD, {**GOOD, "artist": BAD["artist"]}, FREE]})
