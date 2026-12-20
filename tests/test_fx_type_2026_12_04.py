"""FX-TYPE (pre-panel-10 type fixes, 2026-12-04): Fable pre-read findings S4, S2, S1, S7, S3, S11."""
from PIL import Image

from src import cover_design as cd


def _cover_rows(copy, style="badge"):
    im = Image.new("RGB", (1080, 1920))
    rec = {}
    rows, _ = cd._rows(im, copy, 912, style, False, lay_record=rec)
    return rows, rec


def test_s4_lockup_last_row_keeps_block_gap_when_one_heading_returns_under_line1():
    # the board's Amber reel cover words: the two fields set as ONE heading, every row under line1
    rows, rec = _cover_rows({"eyebrow": "HISTORICAL HEIST", "line1": "THE ROOM", "line2": "STOLEN IN 36 HOURS",
                             "tagline": "VANISHED IN 1944"})
    assert rec["lockup"].get("form") == "one heading"
    titles = [r for r in rows if r["name"].startswith("title")]
    start = max(i for i, r in enumerate(titles) if not r.get("same_line"))
    last_line = titles[start:]
    assert len(titles) > len(last_line)
    assert all(r["gap"] == cd.TITLE_BLOCK_GAP for r in last_line)
    # the rows inside the lockup keep its leading
    assert titles[0]["gap"] == 10


def test_s4_block_gap_is_one_value_for_both_lockup_forms():
    rows, rec = _cover_rows({"eyebrow": "SUBTERRANEAN MARVEL", "line1": "CARVED", "line2": "FROM SOLID SALT",
                             "tagline": "MASSIVE LABYRINTH"})
    titles = [r for r in rows if r["name"].startswith("title")]
    assert titles[-1]["gap"] == cd.TITLE_BLOCK_GAP == 26
    one, _ = _cover_rows({"eyebrow": "DESERT ANOMALY", "line1": "SAHARA EYE", "tagline": "CARVED BY NATURE"})
    t1 = [r for r in one if r["name"].startswith("title")]
    assert t1[-1]["gap"] == cd.TITLE_BLOCK_GAP


def _story_lay(tmp_path, slide, i=1):
    from src import multi_format
    photo = tmp_path / "p.jpg"
    Image.new("RGB", (1620, 2880), (120, 112, 100)).save(photo, quality=90)
    return multi_format.MultiFormatGenerator()._render_story_frame(photo, slide, i, 2, {})[1]


def test_s2_story_title_lone_last_row_is_rebroken_as_one_heading(tmp_path):
    # the board's Nazca Story reveal (run 1793247464): WOODEN STAKES / FOUND (a one-word last row, balance 0.38)
    lay = _story_lay(tmp_path, {"kicker": "SIMPLE TOOLS", "line1": "WOODEN STAKES", "line2": "FOUND",
                                "body": "Cords and stakes were enough."})
    title = next(b for b in lay.meta["line_records"] if b["role"] == "title")
    assert title["lines"] == ["WOODEN", "STAKES FOUND"]
    assert not title["faults"]
    assert lay.meta["title_rebreak"]["ruled"] == ["WOODEN STAKES", "FOUND"]
    # each word keeps its field's colour: the payoff field gold, the first bone
    fills = {p.text: tuple(p.fill)[:3] for k in ("title_1", "title_2") for p in lay.plates[k]}
    assert fills["WOODEN"] == fills["STAKES"] != fills["FOUND"]
    assert [p.text for p in lay.plates["title_2"]] == ["FOUND"]


def test_s2_a_balanced_two_field_title_is_not_rebroken(tmp_path):
    lay = _story_lay(tmp_path, {"kicker": "ORBITAL MYSTERY", "line1": "THE DESERT EYE", "line2": "SEEN FROM SPACE",
                                "body": "A ring seen from space."}, i=0)
    title = next(b for b in lay.meta["line_records"] if b["role"] == "title")
    assert title["lines"] == ["THE DESERT EYE", "SEEN FROM SPACE"]
    assert "title_rebreak" not in lay.meta


def test_s2_line_record_reports_a_display_blocks_lone_last_row():
    from src import line_policy
    blk = line_policy.line_block("title", ["WOODEN STAKES", "FOUND"])
    assert [f["fault"] for f in blk["faults"]] == [line_policy.LONE_LAST]
    # body copy keeps its own reading (no heading rule)
    assert not line_policy.line_block("body", ["WOODEN STAKES", "FOUND"])["faults"]
    # a name split stays reported on a title block
    assert line_policy.line_block("title", ["THE ROOM", "STOLEN"])["faults"] == []


# the real Richat deep dive's act titles (run 1792740961_long, verified_deep_dive.json)
RICHAT_ACTS = ["Introduction: A Desert Landmark from Space", "Documented Physical Architecture",
               "Origin Debates and Rock Dating", "Archaeological Evidence and Refuted Claims",
               "International Heritage Recognition"]
# doc-S1: chapter cards are drawn on the 16:9 documentary only, so the fit check reads 1920x1080 by default; the
# last resort below is the 1080x1920 card's, checked on that canvas when asked (formats=PORTRAIT)
PORTRAIT = ((1080, 1920),)
# a chapter title the 16:9 card cannot set at all (two lines at its type floor), sent back by the default check
UNSET_ACTS = RICHAT_ACTS[:3] + ["Archaeological Excavations and Unsubstantiated Speculations", RICHAT_ACTS[4]]


def test_s7_chapter_title_set_only_by_its_last_resort_goes_back_at_authoring():
    from src import design_cards as dc
    got = dc.chapter_fit_problems(RICHAT_ACTS, formats=PORTRAIT)
    assert len(got) == 1 and got[0].startswith(dc.CHAPTER_FIT_PROBLEM + "chapter 4 ")
    assert "EVIDENCE AND /" in got[0] and "AND" in got[0]


def test_s7_titles_with_a_legal_form_pass():
    from src import design_cards as dc
    assert dc.chapter_fit_problems([t for t in RICHAT_ACTS if "Refuted" not in t], formats=PORTRAIT) == []
    assert dc.chapter_fit_problems(RICHAT_ACTS[:3] + ["Archaeological Evidence", RICHAT_ACTS[4]],
                                   formats=PORTRAIT) == []
    assert dc.chapter_fit_problems(RICHAT_ACTS) == []   # the 16:9 card sets the Richat titles
    assert len(dc.chapter_fit_problems(UNSET_ACTS)) == 1


class _Stop(Exception):
    pass


GOOD_ACTS = RICHAT_ACTS[:3] + ["Archaeological Evidence", RICHAT_ACTS[4]]


def _deep_dive(db, tmp_path, monkeypatch, drafts):
    """main.produce_deep_dive's draft loop with the writer, verifier and cover stubbed (no LLM, no network). `drafts`:
    (passed, act titles) per draft. Returns (feedback per draft, the verified package written or None, result):
    result "STOP" when the run went on past the loop (it reached the next cover call), else "FAILED"."""
    import json

    import main
    from src import cover_fit
    monkeypatch.setattr("src.config.VIDEO_FORMATS", ["reel", "documentary"])
    feedbacks, state, it = [], {"passed": 0, "cover": 0}, iter(drafts)

    class Act:
        def __init__(self, t):
            self.act_title, self.narration_text = t, "x."

    class Visuals:
        def get_scene_sequence(self, topic):
            return []

        def hero_image(self, media, **_):
            return None

    class Writer:
        def documentary_length(self, topic, photos, graphics=0, footage=()):   # doc-S2: a topic with a documentary
            from src.documentary_length import plan
            return plan(54, None)

        def generate_deep_dive(self, topic, feedback=""):
            feedbacks.append(feedback)
            ok, titles = next(it)
            state["cur"] = ok
            def dump(self, **_k):
                return json.dumps([a.act_title for a in self.acts])
            return type("Pkg", (), {"full_narration": "x", "acts": [Act(t) for t in titles], "title": "T",
                                    "model_dump_json": dump})()

        def verify_deep_dive_act_by_act(self, pkg, topic):
            if state["cur"]:
                state["passed"] += 1
                return True, []
            return False, ["'X.' (Act 1; untraced)"]

    def cover(title, payload=None, hero=None):
        state["cover"] += 1
        if state["cover"] > state["passed"]:
            state["went_on"] = True   # the first cover call after the draft loop: the run went on
            raise _Stop
        return {}
    coordinator = object.__new__(main.PipelineCoordinator)
    coordinator.db = db
    coordinator.visual_engine, coordinator.script_engine = Visuals(), Writer()
    monkeypatch.setattr(main, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(main, "documentary_cover", cover)
    monkeypatch.setattr(main, "signed_youtube_headline", lambda h, thumb, ctx, hero, sheet: (thumb, []))
    monkeypatch.setattr(cover_fit, "fit_problems", lambda *a, **k: [])
    monkeypatch.setattr(cover_fit, "youtube_chain_problems", lambda *a, **k: [])
    try:
        coordinator.produce_deep_dive({"id": "01_topic", "title": "Topic 1"}, dry_run=True)
    except _Stop:
        pass
    result = "STOP" if state.get("went_on") else "FAILED"
    written = sorted(tmp_path.rglob("verified_deep_dive.json"))
    return feedbacks, (json.loads(written[0].read_text(encoding="utf-8")) if written else None), result


def test_s7_a_last_resort_chapter_is_retitled_and_the_clean_draft_kept(db, tmp_path, monkeypatch):
    fb, kept, result = _deep_dive(db, tmp_path, monkeypatch, [(True, UNSET_ACTS), (True, GOOD_ACTS)])
    assert len(fb) == 2 and fb[0] == "" and "Chapter fit: chapter 4" in fb[1]
    assert result == "STOP" and kept == GOOD_ACTS


def test_s7_the_retitle_is_bounded_at_three_drafts(db, tmp_path, monkeypatch):
    fb, kept, result = _deep_dive(db, tmp_path, monkeypatch, [(True, UNSET_ACTS)] * 3 + [(True, GOOD_ACTS)])
    assert len(fb) == 3 and result == "STOP" and kept == UNSET_ACTS   # the third goes on (its card is refused)


def test_s7_a_verified_draft_is_never_lost_to_a_chapter_retitle(db, tmp_path, monkeypatch):
    # draft 1 passes with only a chapter last resort; the retitled drafts 2 and 3 fail the fact check: the run goes
    # on with draft 1 (on d48ff78d it failed "Deep-dive fact verification failed")
    fb, kept, result = _deep_dive(db, tmp_path, monkeypatch, [(True, UNSET_ACTS), (False, GOOD_ACTS),
                                                              (False, GOOD_ACTS)])
    assert len(fb) == 3
    assert result == "STOP" and kept == UNSET_ACTS


# review round 2: the real Odessa Story (run 1792970549, verified_script.json story_slides), hook frame
ODESSA = [{"kicker": "SUBTERRANEAN ODESSA", "line1": "A HIDDEN LABYRINTH", "line2": "CARVED UNDERGROUND",
           "body": "Beneath Odesa lies an extensive and complicated labyrinth of subterranean tunnels."},
          {"kicker": "WARTIME SHELTER", "line1": "BOMBING DEFENSE", "line2": "SUBTERRANEAN HAVEN",
           "body": "The catacombs served as a natural underground shelter for civilians escaping aerial bombing."},
          {"kicker": "UNDERGROUND FRONT", "line1": "PARTISAN WARFARE", "line2": "TACTICAL CHOICES",
           "body": "Soviet partisan fighters waged combat operations while hiding inside the subterranean network."}]


def test_s2_a_long_last_row_and_an_unfitting_stack_are_never_rebroken(tmp_path):
    from src import multi_format
    photo = tmp_path / "p.jpg"
    Image.new("RGB", (1620, 2880), (120, 112, 100)).save(photo, quality=90)
    px = multi_format.story_title_px(ODESSA, poll={})
    lay = multi_format.MultiFormatGenerator()._render_story_frame(photo, ODESSA[0], 0, 3, {}, title_px=px)[1]
    title = next(b for b in lay.meta["line_records"] if b["role"] == "title")
    assert title["lines"] == ["A HIDDEN LABYRINTH", "CARVED", "UNDERGROUND"]
    assert "title_rebreak" not in lay.meta
