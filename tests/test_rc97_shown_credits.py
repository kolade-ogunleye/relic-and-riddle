"""rc97: a caption credits the photos its video and its cover show, and no other.

Production, 2026-12-26: a caption closed on a credit line naming three photographers whose photos (CC BY-SA) today's
rule keeps out of new videos; every picture of the video was CC0. The line was written from the whole photo set, and
the companion file was written before the plan. The cover's photo, which need not be in the video, stood in that line
only. No paid call is made here."""
import copy
import json

import pytest

import main
from src import beat_images, credits, credits_page, short_caption
from src.credits import (
    COVER_ASSETS,
    COVER_UNTRACED,
    add_provenance_attributions,
    cover_rights_problem,
    generate_provenance_ledger,
    required_credits,
)

BY4 = "https://creativecommons.org/licenses/by/4.0/"
LINE = beat_images.CREDIT_PREFIX


def record(name, artist, licence, **more):
    return {"file": name, "title": f"File:{name}", "artist": artist, "license": licence, "license_url": BY4,
            "source_url": f"https://commons.wikimedia.org/wiki/File:{name}", "attribution_required": licence != "CC0",
            "license_verified_at": "2026-12-01", "reviewed": True, **more}


SET = [record("0.jpg", "Cee Zero", "CC0"), record("1.jpg", "Ann Lee", "CC BY 4.0"),
       record("2.jpg", "Bo Ray", "CC BY 4.0"),
       record("3.jpg", "Sam Alike", "CC BY-SA 4.0"), record("4.jpg", "Dee Zero", "CC0")]


@pytest.fixture
def folder(tmp_path, monkeypatch):
    """A topic's photo set, a run folder, and a master."""
    from src import config
    assets = tmp_path / "assets"
    topic = assets / "t"
    topic.mkdir(parents=True)
    for n in range(len(SET)):
        (topic / f"{n}.jpg").write_bytes(bytes([n]) * 32)
    (topic / "credits.json").write_text(json.dumps({"images": SET}), encoding="utf-8")
    monkeypatch.setattr(main, "ASSETS_DIR", assets)
    monkeypatch.setattr(config, "ASSETS_DIR", assets)
    run = tmp_path / "run"
    run.mkdir()
    (run / "t_master.mp4").write_bytes(b"master")
    return topic, run


def ledger(folder, shown, cover=None, payload=None):
    topic, run = folder
    return generate_provenance_ledger(run, {"id": "t"}, payload or {}, run / "t_master.mp4",
                                      media_items=[topic / f"{n}.jpg" for n in shown],
                                      cover_photo=topic / f"{cover}.jpg" if cover is not None else None)


def working_line(folder, shown, cover=None, base="Story."):
    topic, _ = folder
    return main.PipelineCoordinator._credit_caption(
        "t", base, [], None, [], [], [topic / f"{n}.jpg" for n in shown],
        cover=topic / f"{cover}.jpg" if cover is not None else None)[1]


# ------------------------------------------------------------------ the caption while the plan is made
@pytest.mark.parametrize("shown, cover, names", [
    ([0, 4], 0, []),                      # nothing shown asks for a credit: no line
    ([0, 1], 0, ["Ann Lee"]),
    ([0, 4], 2, ["Bo Ray"]),              # the cover's photo is not in the video
    ([0, 3], None, ["Sam Alike"]),        # an old run made again keeps its share-alike photo, and its credit
])
def test_the_line_names_the_photos_shown(folder, shown, cover, names):
    text = working_line(folder, shown, cover, base=f"Story.\n\n{LINE} Bo Ray (CC BY 4.0); Sam Alike (CC BY-SA 4.0)")
    assert [n for n in ("Ann Lee", "Bo Ray", "Sam Alike") if n in text] == names
    assert (LINE in text) is bool(names)


def test_a_photo_shown_through_a_copy_made_from_it_is_credited(folder):
    from src.lineage import record_derived
    topic, run = folder
    crop = run / "crop.png"
    crop.write_bytes(b"crop")
    record_derived(crop, [topic / "1.jpg"], "crop")
    assert [c["artist"] for c in beat_images.shown_credits(topic, [crop])["images"]] == ["Ann Lee"]


def test_a_picture_that_cannot_be_traced_credits_every_photo_that_may_be_shown(folder):
    from src.lineage import record_derived
    topic, run = folder
    crop = run / "crop.png"
    crop.write_bytes(b"crop")
    record_derived(crop, [topic / "1.jpg"], "crop")
    crop.write_bytes(b"another")
    artists = [c["artist"] for c in beat_images.shown_credits(topic, [crop])["images"]]
    assert "Ann Lee" in artists and "Bo Ray" in artists and "Sam Alike" not in artists


# ------------------------------------------------------------------ the ledger's last word
def test_a_video_of_cc0_photos_carries_no_photo_credit(folder):
    payload = {"caption": f"Story.\n\n{LINE} Sam Alike (CC BY-SA 4.0)", "description": ""}
    add_provenance_attributions(payload, ledger(folder, [0, 4], cover=0))
    assert payload["caption"] == "Story."


def test_the_cover_s_photo_is_credited_everywhere_though_the_video_does_not_show_it(folder):
    path = ledger(folder, [0, 1], cover=2)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert [a["artist"] for a in data["assets"]] == ["Cee Zero", "Ann Lee"]      # the master's own scenes, as before
    assert [a["artist"] for a in data[COVER_ASSETS]] == ["Bo Ray"]
    required = required_credits(data, path.parent)
    assert [i["record"]["artist"] for i in required if i["kind"] == "image"] == ["Ann Lee", "Bo Ray"]
    payload = {"caption": f"Story.\n\n{LINE} Sam Alike (CC BY-SA 4.0)", "description": "About."}
    add_provenance_attributions(payload, path)
    for item in required:
        assert credits.credit_carried(item, payload["caption"]) and credits.credit_carried(item, payload["description"])
    assert "Sam Alike" not in payload["caption"]
    assert f"{LINE} Ann Lee (CC BY 4.0); Bo Ray (CC BY 4.0)" in payload["caption"]
    again = copy.deepcopy(payload)
    assert add_provenance_attributions(again, path) == payload                    # a second pass changes nothing
    assert "Bo Ray" in short_caption.credit_of(required).line()
    assert "Bo Ray" in [p["author"] for p in credits_page.record_of("run_t_1", path.parent)["photos"]]


def test_a_photo_an_earlier_render_showed_loses_its_credit_and_the_new_one_gets_its_own(folder):
    payload = {"caption": "Story.", "description": ""}
    add_provenance_attributions(payload, ledger(folder, [0, 1], cover=0))
    assert "Ann Lee" in payload["caption"] and credits.ADAPTED_NOTICE in payload["caption"]
    add_provenance_attributions(payload, ledger(folder, [0, 2], cover=0))         # swapped, and rendered again
    assert "Ann Lee" not in payload["caption"] and "Bo Ray" in payload["caption"]
    add_provenance_attributions(payload, ledger(folder, [0, 4], cover=0))
    assert payload["caption"] == "Story."


def test_a_ledger_that_does_not_say_what_the_cover_shows_changes_nothing(folder):
    """Every ledger made before rc97: the line may name the cover's photo, so it stays, as does the whole post."""
    text = f"Story.\n\n{LINE} Bo Ray (CC BY 4.0)"
    for cover in (None, 9):   # 9: a cover file that is gone
        path = ledger(folder, [0, 4], cover=cover)
        data = json.loads(path.read_text(encoding="utf-8"))
        assert COVER_ASSETS not in data and data["issues"] == []
        assert add_provenance_attributions({"caption": text}, path)["caption"] == text


def test_the_companion_file_holds_the_final_credits(folder):
    from src.multi_format import write_companion
    _, run = folder
    payload = {"title": "The hill", "caption": "Story.", "narration_script": "It stands.", "first_comment": "Why?",
               "hashtags": ["#Hill"]}
    add_provenance_attributions(payload, ledger(folder, [0, 1], cover=0))
    write_companion(run, payload)
    made = json.loads((run / "companion_posting.json").read_text(encoding="utf-8"))["platforms"]
    line = credits.asset_attribution(SET[1])
    assert line in made["instagram_reels"]["caption"] and line in made["youtube_shorts"]["description"]


def test_the_render_writes_the_companion_file_after_the_credits_and_gives_the_ledger_its_cover():
    import inspect
    reel = inspect.getsource(main.PipelineCoordinator._render_approve_publish)
    assert reel.rindex("write_companion(run_dir, payload)") > reel.rindex("add_provenance_attributions(payload, ledger")
    assert "cover_photo=hero_img" in reel
    assert "cover_photo=cover_photo" in inspect.getsource(main.PipelineCoordinator._render_and_certify_deep_dive)


# ------------------------------------------------------------------ a cover whose photo is not known is held
def rewrite(folder, change):
    topic, _ = folder
    data = {"images": copy.deepcopy(SET)}
    change(data)
    (topic / "credits.json").write_text(json.dumps(data), encoding="utf-8")


def recorded(folder, cover, shown=(0, 4)):
    topic, run = folder
    path = generate_provenance_ledger(run, {"id": "t"}, {}, run / "t_master.mp4",
                                      media_items=[topic / f"{n}.jpg" for n in shown], cover_photo=cover)
    return json.loads(path.read_text(encoding="utf-8"))


def rights_check(run, data):
    from src.release import write_release_report
    (run / "provenance.json").write_text(json.dumps(data), encoding="utf-8")
    report = write_release_report({"run_id": "r", "topic_id": "t", "master_video_path": str(run / "t_master.mp4"),
                                   "script_payload": {"title": "T", "caption": "Story.", "description": ""}})
    return next(c for c in report["checks"] if c["name"] == "asset_rights")


def drawn(folder, name, *sources, sidecar=True):
    from src.lineage import record_derived
    _, run = folder
    out = run / name
    out.write_bytes(name.encode())
    if sidecar:
        record_derived(out, sources, "crop")
    return out


def test_every_way_a_cover_s_photo_is_kept_is_traced(folder):
    """46 of 46 covers of recorded runs were traced: none of these shapes may ever hold a run."""
    topic, run = folder
    crop = drawn(folder, "crop.png", topic / "2.jpg")
    twice = drawn(folder, "twice.png", crop)
    changed = drawn(folder, "changed.png", topic / "2.jpg")
    changed.write_bytes(b"made again since")                       # its record no longer fits its bytes
    gone = drawn(folder, "gone.png", topic / "2.jpg")
    gone.unlink()                                                  # freed after the covers were drawn
    copied = drawn(folder, "copied.jpg", sidecar=False)
    copied.write_bytes((topic / "2.jpg").read_bytes())             # the same bytes under another name
    for cover in (topic / "2.jpg", crop, twice, changed, gone, copied):
        data = recorded(folder, cover)
        assert COVER_UNTRACED not in data and data["issues"] == [], cover.name
        assert [a["artist"] for a in data[COVER_ASSETS]] == ["Bo Ray"], cover.name
        assert "Bo Ray" in short_caption.credit_of(required_credits(data, run)).line(), cover.name
    rewrite(folder, lambda d: d.update(rejected_by_review=[d["images"].pop(2)]))   # left the set since: still his
    assert [a["artist"] for a in recorded(folder, topic / "2.jpg")[COVER_ASSETS]] == ["Bo Ray"]


def test_a_cover_no_record_names_is_held_in_plain_words(folder):
    topic, run = folder
    rewrite(folder, lambda d: d["images"].pop(2))
    data = recorded(folder, topic / "2.jpg")
    assert data[COVER_UNTRACED] is True and COVER_ASSETS not in data and data["issues"] == []
    check = rights_check(run, data)
    assert check["status"] == "needs_review" and len(check["detail"]) == 1
    from src import hold_advice
    from src.release import check_problems
    [said] = check_problems(check, surface=hold_advice.REVIEW)
    assert "The cover's photo" in said and "its credit may be missing" in said and "New version makes one" in said
    assert "switch that photo off in Pictures" in said and str(topic) not in said


def test_a_cover_whose_rights_are_not_verified_is_held_and_still_credited(folder):
    topic, run = folder
    rewrite(folder, lambda d: d["images"][2].update(license_url=None))
    data = recorded(folder, topic / "2.jpg")
    assert data[COVER_UNTRACED] is True and data[COVER_ASSETS][0]["rights_status"] == "unverified"
    assert "Bo Ray" in [i["record"]["artist"] for i in required_credits(data, run) if i["kind"] == "image"]
    check = rights_check(run, data)
    assert check["status"] == "needs_review" and "its rights are not confirmed" in check["detail"][0]


def test_two_records_that_disagree_about_the_cover_settle_nothing(folder):
    topic, _ = folder
    rewrite(folder, lambda d: d["images"].append(record("2.jpg", "Someone Else", "CC BY 4.0")))
    assert recorded(folder, topic / "2.jpg")[COVER_UNTRACED] is True


def test_a_record_without_the_marker_is_never_held_for_its_cover(folder):
    topic, run = folder
    data = recorded(folder, None)                                   # as every run before rc97 has it
    assert cover_rights_problem(data) == "" and COVER_UNTRACED not in data and COVER_ASSETS not in data
    assert rights_check(run, data) == {"name": "asset_rights", "status": "pass", "detail": []}
    assert rights_check(run, recorded(folder, topic / "2.jpg"))["status"] == "pass"
