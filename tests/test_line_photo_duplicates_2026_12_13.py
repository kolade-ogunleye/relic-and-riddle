"""First release, line photos (2026-12-13): a search for a line's photo never keeps a copy of a photo the video already
has.

Dev run of 2026-12-10: the search downloaded two photos the topic's pool already held (one under a museum's title in
the pool and its Commons title in the search, the same file address). The copies had new paths, so the planner took
them for other pictures and placed a pool photo and its copy on neighbouring lines; the coverage check, which compares
bytes and near duplicates, refused the plan on attempt 1, about 45 minutes in ("a photo shown again").

Commons, the download and the look are stubbed: no network. The pool and its record are real files in tmp_path.
"""
import io
import json
import logging
from pathlib import Path

import pytest
from PIL import Image

from src import beat_images, config
from src.models import BeatQuery
from src.scene_planner import reel_photo_coverage

TOPIC = {"id": "a_topic", "title": "A city"}
ITEM = BeatQuery(beat=3, query="grain storage jar", keywords=["grain"])


def _photo(seed: int, size=(96, 72), quality=90) -> bytes:
    """A JPEG with its own structure (blocks of grey from `seed`): another seed is another picture to every hash."""
    image = Image.new("RGB", (8, 6))
    image.putdata([((seed * 37 + i * (seed + 11) * 53) % 256,) * 3 for i in range(48)])
    out = io.BytesIO()
    image.resize(size, Image.Resampling.NEAREST).save(out, "JPEG", quality=quality)
    return out.getvalue()


def _row(n: int, **more) -> dict:
    return {"file": f"{n:02d}_commons.jpg", "title": f"File:Pool {n}.jpg", "source_url": f"https://c/wiki/Pool_{n}",
            "download_url": f"https://up/pool_{n}.jpg?utm_source=pool", "license": "CC0",
            "vision_review": {"shows_topic": "yes", "usable": True, "safe": True, "reason": "shows it"}, **more}


def _cand(name: str, **more) -> dict:
    return {"title": f"File:{name}.jpg", "download_url": f"https://up/{name}.jpg?utm_source=search",
            "source_url": f"https://c/wiki/{name}", "license": "CC0", "description": "grain jar", "categories": [],
            "width": 2000, "height": 1500, **more}


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A topic with two usable photos (seeds 1 and 2), and a search whose answers and downloads the test sets:
    world.found (candidates, in order), world.bytes (file address without its query -> bytes)."""
    monkeypatch.setattr(config, "ASSETS_DIR", tmp_path / "assets")
    monkeypatch.setattr(config, "MUSEUM_LINE_SEARCH", False)
    folder = tmp_path / "assets" / TOPIC["id"]
    folder.mkdir(parents=True)

    class World:
        found: list = []
        bytes: dict = {}
        fetched: list = []
        looked: list = []
        work = tmp_path / "run" / "beat_images"
        record = {"reviewed": True, "images": [_row(1), _row(2)]}

        def save(self):
            (folder / "credits.json").write_text(json.dumps(self.record), encoding="utf-8")

        def search(self, items=(ITEM,), seen=None):
            return beat_images._download(list(items), TOPIC, self.work, set() if seen is None else seen, "line")

        def files(self):
            return sorted(p.name for p in self.work.iterdir()) if self.work.is_dir() else []

    w = World()
    for n in (1, 2):
        (folder / f"{n:02d}_commons.jpg").write_bytes(_photo(n))
    w.folder = folder
    w.save()
    monkeypatch.setattr(beat_images.commons, "search_widened", lambda q, anchor, kw, **k: ([], [(q, 0)]))
    monkeypatch.setattr(beat_images.commons, "candidates", lambda results, kws, sa: iter([dict(c) for c in w.found]))
    monkeypatch.setattr(beat_images.commons, "best_first", lambda cands, kw=None, place=None: [
        {**c, "relevance": 5.0} for c in cands])   # the search's own order

    def fetch(url, dest, **k):
        w.fetched.append(url)
        kept = Path(dest).with_suffix(".jpg")   # a JPEG source keeps its own bytes beside the .png name (QF-13)
        kept.write_bytes(w.bytes[url.split("?")[0]])
        Path(str(kept) + ".quality.json").write_text("{}", encoding="utf-8")   # the download's own record
    monkeypatch.setattr(beat_images.commons, "download_jpeg", fetch)

    def screen(path, query):
        w.looked.append(Path(path).name)
        return True, "a storage jar for grain", Path(path)
    monkeypatch.setattr(beat_images, "screened_picture", screen)
    return w


def _new(world, *names, start=10):
    """Candidates that are no photo of the topic's, each its own picture."""
    cands = [_cand(name) for name in names]
    world.bytes.update({f"https://up/{name}.jpg": _photo(start + i) for i, name in enumerate(names)})
    return cands


def test_a_photo_the_topic_has_is_not_downloaded_again_whatever_its_title(world):
    # the real case: the pool's record carries a museum's title, the search answers with the Commons title; the file
    # address is the same but for its query
    again = _cand("Another title", download_url="https://up/pool_2.jpg?utm_source=search")
    by_title = {**_cand("x"), "title": "File:Pool 1.jpg"}
    by_page = {**_cand("y"), "source_url": "https://c/wiki/Pool_1"}
    world.found = [again, by_title, by_page, *_new(world, "New jar")]
    paths, credits = world.search()
    assert world.fetched == ["https://up/New jar.jpg?utm_source=search"]      # nothing spent on the three
    assert [c["title"] for c in credits] == ["File:New jar.jpg"] and world.looked == ["line03_1.jpg"]
    assert [p.name for p in paths] == ["line03_1.jpg"]                           # the line still has its photo


def test_the_same_bytes_under_another_name_are_discarded_with_their_record(world):
    world.found = [_cand("Mirror of pool 1"), *_new(world, "New jar")]
    world.bytes["https://up/Mirror of pool 1.jpg"] = (world.folder / "01_commons.jpg").read_bytes()
    paths, credits = world.search()
    assert len(world.fetched) == 2                                              # only its bytes could tell
    assert [c["title"] for c in credits] == ["File:New jar.jpg"] and world.looked == ["line03_1.jpg"]   # no look paid
    assert world.files() == ["credits.json", "line03_1.jpg", "line03_1.jpg.quality.json"]   # the copy left nothing
    assert (world.work / "line03_1.jpg").read_bytes() == world.bytes["https://up/New jar.jpg"]
    record = json.loads((world.work / "credits.json").read_text(encoding="utf-8"))["images"]
    assert [(r["title"], r["file"]) for r in record] == [("File:New jar.jpg", "line03_1.jpg")]


def test_the_same_picture_at_another_size_is_the_same_photo_as_the_coverage_check_reads_it(world):
    smaller = _photo(1, size=(80, 60), quality=70)          # pool photo 1 again, other bytes
    assert smaller != (world.folder / "01_commons.jpg").read_bytes()
    world.found = [_cand("Pool 1 smaller"), *_new(world, "New jar")]
    world.bytes["https://up/Pool 1 smaller.jpg"] = smaller
    paths, credits = world.search()
    assert [c["title"] for c in credits] == ["File:New jar.jpg"]
    # the check the run failed at: the topic's photos and the line's, one beat each, show no photo twice
    scenes = [world.folder / "01_commons.jpg", world.folder / "02_commons.jpg", *paths]
    assert not [p for p in reel_photo_coverage(scenes, [3.0] * len(scenes))["problems"] if "shown again" in p]


def test_two_answers_with_the_same_bytes_are_one_photo_of_the_search(world):
    world.found = [*_new(world, "Jar"), _cand("Jar reupload"), *_new(world, "Other jar", start=20)]
    world.bytes["https://up/Jar reupload.jpg"] = world.bytes["https://up/Jar.jpg"]
    second_line = BeatQuery(beat=5, query="grain storage jar again", keywords=["grain"])
    paths, credits = world.search(items=(ITEM, second_line))
    assert [(c["beat"], c["title"]) for c in credits] == [(3, "File:Jar.jpg"), (3, "File:Other jar.jpg")]
    assert [p.name for p in paths] == ["line03_1.jpg", "line03_2.jpg"]           # and no copy for the next line


def test_copies_ahead_of_a_new_photo_do_not_use_up_the_lines_search(world):
    # more copies in a row than set-asides end a line's search (SET_ASIDE_IN_A_ROW), then more new photos than a line
    # keeps: the line gets its full share, all new
    copies = [_cand(f"Copy {i}", download_url="https://up/pool_1.jpg") for i in range(beat_images.SET_ASIDE_IN_A_ROW)]
    mirrors = [_cand(f"Mirror {i}") for i in range(beat_images.SET_ASIDE_IN_A_ROW)]
    world.bytes.update({f"https://up/Mirror {i}.jpg": (world.folder / "02_commons.jpg").read_bytes()
                        for i in range(len(mirrors))})
    world.found = [*copies, *mirrors, *_new(world, "Jar a", "Jar b", "Jar c", "Jar d")]
    paths, credits = world.search()
    assert [c["title"] for c in credits] == ["File:Jar a.jpg", "File:Jar b.jpg", "File:Jar c.jpg"]
    assert [p.name for p in paths] == ["line03_1.jpg", "line03_2.jpg", "line03_3.jpg"] == world.looked


def test_a_search_that_repeats_nothing_keeps_the_same_files_names_order_and_records(world):
    world.found = _new(world, "Jar a", "Jar b")
    seen = set()
    paths, credits = world.search(seen=seen)
    assert world.fetched == ["https://up/Jar a.jpg?utm_source=search", "https://up/Jar b.jpg?utm_source=search"]
    assert [p.name for p in paths] == ["line03_1.jpg", "line03_2.jpg"] == world.looked
    assert world.files() == ["credits.json", "line03_1.jpg", "line03_1.jpg.quality.json", "line03_2.jpg",
                             "line03_2.jpg.quality.json"]
    assert seen == {"File:Jar a.jpg", "File:Jar b.jpg"}
    expected = [{**_cand(name), "relevance": 5.0, "file": f"line03_{i}.jpg", "beat": 3,
                 "looked": "a storage jar for grain"} for i, name in enumerate(("Jar a", "Jar b"), 1)]
    assert json.loads((world.work / "credits.json").read_text(encoding="utf-8")) == {"reviewed": False,
                                                                                     "images": expected}
    assert [{**c, "file": Path(c["file"]).name} for c in credits] == expected    # nothing added to a record
    assert json.loads((world.folder / "credits.json").read_text(encoding="utf-8")) == world.record   # the pool's own


def test_a_photo_the_operator_dropped_does_not_come_back_as_a_line_photo(world):
    dropped = _row(7, operator_drop="rev-1", undo_until=0, source_sha256="", phash="", dhash="",
                   vision_review={"reason": "dropped by the operator", "kept": False})
    gone = _photo(7)                                         # its file left the folder with the drop
    from src.photo_pool import signature
    (world.work.parent / "gone.jpg").parent.mkdir(parents=True)
    (world.work.parent / "gone.jpg").write_bytes(gone)
    dropped.update(signature(world.work.parent / "gone.jpg"))   # the record keeps the photo's hashes
    world.record["rejected_by_review"] = [dropped]
    world.save()
    world.found = [{**_cand("z"), "title": "File:Pool 7.jpg"}, _cand("Pool 7 mirror"), *_new(world, "New jar")]
    world.bytes["https://up/Pool 7 mirror.jpg"] = gone
    paths, credits = world.search()
    assert world.fetched == ["https://up/Pool 7 mirror.jpg?utm_source=search",       # by its title: not even fetched
                             "https://up/New jar.jpg?utm_source=search"]
    assert [c["title"] for c in credits] == ["File:New jar.jpg"]


def test_a_photo_the_screening_rejected_or_rated_weak_is_still_the_lines_own_look_to_judge(world):
    # unchanged: such a photo is not in the video, so a line that finds it loses nothing it has, and what the screening
    # said of it for the topic (off the subject, a file turned on its side) is not what the line's look asks
    rejected = _row(8, vision_review={"shows_topic": "no", "usable": False, "safe": True, "reason": "another site"})
    weak = _row(9, vision_review={"shows_topic": "no", "usable": True, "safe": True, "reason": "another site"})
    (world.folder / "09_commons.jpg").write_bytes(_photo(9))
    world.record["rejected_by_review"] = [rejected]
    world.record["images"].append(weak)
    world.save()
    world.found = [{**_cand("r"), "title": "File:Pool 8.jpg"}, {**_cand("w"), "title": "File:Pool 9.jpg"}]
    world.bytes.update({"https://up/r.jpg": _photo(8), "https://up/w.jpg": _photo(9)})
    paths, credits = world.search()
    assert [c["title"] for c in credits] == ["File:Pool 8.jpg", "File:Pool 9.jpg"] and len(world.looked) == 2


@pytest.mark.parametrize("damage", ["record", "photo", "download"])
def test_what_cannot_be_compared_is_one_warning_and_the_search_as_it_was(world, caplog, damage):
    world.found = [_cand("Another title", download_url="https://up/pool_2.jpg"), *_new(world, "New jar")]
    world.bytes["https://up/pool_2.jpg"] = (world.folder / "02_commons.jpg").read_bytes()
    if damage == "record":
        (world.folder / "credits.json").write_text('{"images": "none"}', encoding="utf-8")
    elif damage == "photo":
        (world.folder / "01_commons.jpg").write_bytes(b"not a picture")
    else:
        world.found = _new(world, "Jar a", "Jar b")
        world.bytes["https://up/Jar a.jpg"] = b"not a picture"
    with caplog.at_level(logging.WARNING, logger="src.beat_images"):
        paths, credits = world.search()                      # does not raise
    kept = ["Jar a", "Jar b"] if damage == "download" else ["Another title", "New jar"]
    assert [c["title"] for c in credits] == [f"File:{k}.jpg" for k in kept]
    assert [p.name for p in paths] == ["line03_1.jpg", "line03_2.jpg"]
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1 and "compared" in warnings[0]


# ------------------------------------------------------------------ rc93: a later search never writes over a find
def _records(world):
    rows = json.loads((world.work / "credits.json").read_text(encoding="utf-8"))["images"]
    return [(r["title"], r["file"]) for r in rows]


def test_a_second_search_for_a_beat_keeps_the_first_finds_file(world):
    """Before: both searches named their find line03_1, so the second replaced the first's file, two records named it,
    and withdrawing the one (the video check flagged it) took the other with it."""
    jar, urn = _new(world, "Jar", "Urn")
    world.found = [jar]
    first, _ = world.search()
    world.found = [urn]
    second, _ = world.search(seen={"File:Jar.jpg"})
    assert [p.name for p in first + second] == ["line03_1.jpg", "line03_2.jpg"]
    assert first[0].read_bytes() == world.bytes["https://up/Jar.jpg"]
    assert second[0].read_bytes() == world.bytes["https://up/Urn.jpg"]
    assert _records(world) == [("File:Jar.jpg", "line03_1.jpg"), ("File:Urn.jpg", "line03_2.jpg")]
    from src.scene_planner import withdrawals
    offered = [*first, *second, *(world.folder / f"{n:02d}_commons.jpg" for n in (1, 2))]
    assert withdrawals([first[0]], [1], offered, floor=2) == {first[0]}


def test_a_resumed_search_that_finds_the_same_photo_keeps_its_name_and_one_record(world):
    jar, urn, cup = _new(world, "Jar", "Urn", "Cup")
    world.found = [jar, urn]
    world.search()
    world.found = [cup, urn]                                                    # a fresh process: nothing is `seen`
    paths, _ = world.search()
    assert [p.name for p in paths] == ["line03_3.jpg", "line03_2.jpg"]
    assert sorted(_records(world)) == [("File:Cup.jpg", "line03_3.jpg"), ("File:Jar.jpg", "line03_1.jpg"),
                                       ("File:Urn.jpg", "line03_2.jpg")]


def test_a_name_two_records_share_is_reused_by_neither(world):
    """A folder from before rc93: the second search wrote Urn over Jar's file. Both found again: a file each."""
    jar, urn = _new(world, "Jar", "Urn")
    world.work.mkdir(parents=True)
    (world.work / "line03_1.jpg").write_bytes(world.bytes["https://up/Urn.jpg"])
    (world.work / "credits.json").write_text(json.dumps({"images": [
        {**c, "file": "line03_1.jpg", "beat": 3} for c in (jar, urn)]}), encoding="utf-8")
    world.found = [jar, urn]
    paths, _ = world.search()
    assert [p.name for p in paths] == ["line03_2.jpg", "line03_3.jpg"]
    assert [p.read_bytes() for p in paths] == [world.bytes[f"https://up/{n}.jpg"] for n in ("Jar", "Urn")]
    assert (world.work / "line03_1.jpg").read_bytes() == world.bytes["https://up/Urn.jpg"]


def test_a_name_a_record_or_a_file_holds_is_never_taken(world):
    world.work.mkdir(parents=True)
    (world.work / "line03_1.png").write_bytes(b"a picture with no record")
    (world.work / "credits.json").write_text(json.dumps({"images": [
        {"title": "File:Gone.jpg", "file": "line03_2.jpg"}, "broken"]}), encoding="utf-8")
    world.found = _new(world, "Jar")
    paths, _ = world.search()
    assert [p.name for p in paths] == ["line03_3.jpg"]
    assert (world.work / "line03_1.png").read_bytes() == b"a picture with no record"


# ------------------------------------------------------------------ rc93: a refused plan's search, once a day per line
BEATS = [{"text": "The opening."}, {"text": "They stored grain in jars."}, {"text": "They  stored grain in jars."},
         {"text": "It lasted."}]


@pytest.fixture()
def once(world, monkeypatch):
    """source_gaps_once on the offline world; `asked` are the beats each planned search was for."""
    from types import SimpleNamespace

    from src import free_llm
    asked: list = []

    def plan(beats, gaps, topic, notes=""):
        asked.append(list(gaps))
        return SimpleNamespace(items=[SimpleNamespace(**{**vars(ITEM), "beat": b}) for b in gaps])
    monkeypatch.setattr(beat_images, "plan_gap_queries", plan)
    monkeypatch.setattr(free_llm, "ready", lambda *a, **k: True)
    monkeypatch.setattr(beat_images.config, "BEAT_IMAGES_ENABLED", True)
    world.asked = asked
    world.once = lambda gaps, seen=(), beats=BEATS: beat_images.source_gaps_once(beats, list(gaps), TOPIC, world.work,
                                                                                 set(seen))
    return world


def test_a_resumed_run_gets_what_the_search_found_without_asking_again(once):
    once.found = _new(once, "Jar")
    paths, credits = once.once([2])
    assert once.asked == [[2]] and [c["title"] for c in credits] == ["File:Jar.jpg"]
    once.found = _new(once, "Urn", start=20)
    again, credits = once.once([3])                                              # the same words on another beat
    assert once.asked == [[2]] and again == paths
    assert [(c["title"], c["beat"]) for c in credits] == [("File:Jar.jpg", 3)]
    assert once.once([2], seen={"File:Jar.jpg"}) == ([], [])                      # the run has it already
    paths[0].unlink()
    assert once.once([2]) == ([], []) and once.asked == [[2]]                     # gone: not offered, not asked again


def test_a_search_that_found_nothing_is_not_repeated_within_a_day_only_for_that_line(once, monkeypatch):
    import time
    once.found = []
    assert once.once([2]) == ([], []) and once.once([2, 4]) == ([], [])
    assert once.asked == [[2], [4]]
    later = time.time() + beat_images.GATE_SEARCH_SECONDS + 1
    monkeypatch.setattr(time, "time", lambda: later)
    once.once([2])
    assert once.asked == [[2], [4], [2]]


def test_a_search_that_could_not_run_is_not_remembered(once, monkeypatch):
    from src import free_llm
    once.found = []
    monkeypatch.setattr(free_llm, "ready", lambda *a, **k: False)
    once.once([2])
    monkeypatch.setattr(free_llm, "ready", lambda *a, **k: True)

    def busy(*a, **k):
        raise beat_images.requests.ConnectionError("held")
    monkeypatch.setattr(beat_images.commons, "search_widened", busy)
    once.once([2])
    once.once([2])
    assert once.asked == [[2], [2]] and not (once.work / beat_images.GATE_SEARCH_FILE).exists()


def test_a_search_cut_short_by_a_held_download_or_a_look_nobody_could_make_is_not_remembered(once, monkeypatch):
    def held(*a, **k):
        raise beat_images.commons.RateLimited("429")
    once.found = _new(once, "Jar")
    with monkeypatch.context() as m:
        m.setattr(beat_images.commons, "download_jpeg", held)
        assert once.once([2]) == ([], [])
    with monkeypatch.context() as m:
        m.setattr(beat_images, "screened_picture", lambda p, q: (False, beat_images.UNAVAILABLE, Path(p)))
        assert once.once([2]) == ([], [])
    assert not (once.work / beat_images.GATE_SEARCH_FILE).exists()
    assert [c["title"] for c in once.once([2])[1]] == ["File:Jar.jpg"]


@pytest.mark.parametrize("title", ["Jar", "The museum's own title"])
def test_a_remembered_find_the_topic_has_as_its_own_since_is_not_offered(once, title):
    """By its names, or (another title) by its pixels, as a fresh find is compared."""
    once.found = _new(once, "Jar")
    once.once([2])
    (once.folder / "03_commons.jpg").write_bytes(once.bytes["https://up/Jar.jpg"])
    once.record["images"].append({**_row(1), **_cand(title), "file": "03_commons.jpg"})
    once.save()
    assert once.once([2]) == ([], []) and once.asked == [[2]]


def test_two_beats_with_the_same_words_are_one_search_and_one_offer(once):
    once.found = _new(once, "Jar")
    first, _ = once.once([2, 3])
    again, credits = once.once([2, 3])
    assert once.asked == [[2]] and first == again and [c["beat"] for c in credits] == [2]


@pytest.mark.parametrize("bad", ["{", "[]", '{"They stored grain in jars.": 3}', '{"They stored grain in jars.": {}}'])
def test_a_broken_search_record_is_read_as_none(once, bad):
    once.work.mkdir(parents=True)
    (once.work / beat_images.GATE_SEARCH_FILE).write_text(bad, encoding="utf-8")
    once.found = []
    assert once.once([2]) == ([], []) and once.asked == [[2]]
