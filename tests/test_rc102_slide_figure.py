"""A corrected slide says what was checked, its figures too (rc102): a correction is mostly about a figure, and the
figure gate, which knows only the wording of the episode's facts, drew "The trench is 75 centimetres wide and long." as
"The trench is and long.". The check (over stand-in models) and the gate are the real ones."""
import html
import json
import shutil
from pathlib import Path

import pytest
from PIL import Image

import main
from src import carousel_lazy, claude_first, config, notifications, second_check, slide_evidence, slide_fix
from src.multi_format import MultiFormatGenerator, gate_deck
from tests import test_rc102_slide_check as check
from tests.test_rc102_slide_fix import carousel, on_the_picture, send

coord, world, checked = check.coord, check.world, check.checked
WIDE = "The trench is 75 centimetres wide and long."
# only its source gives the width: the check reads the source, the figure gate the fact alone
TRENCH = {"id": "F2", "statement": "The trench is long and narrow.", "kind": "event", "disputed": False, "hedge": "",
          "evidence": [{"url": "https://example.org/trench", "quote": "The trench is 75 centimetres wide and long."}]}


@pytest.fixture
def gated(checked, monkeypatch):
    """r1, whose facts give the trench's width in their source only; its deck goes through the real figure gate, and
    `gated.take`: what a later step of the drawing takes off a slide."""
    c, c.take, c.unread = checked, {}, False
    main.fact_sheet_path("t").write_text(json.dumps({"topic_id": "01_topic", "facts": [*check.FACTS, TRENCH]}),
                                         encoding="utf-8")

    def draw(stills, payload, output_dir, facebook=False, graphics=None, strict_match=False):
        cards, _, _ = gate_deck(slide_evidence.marked(payload), {}, payload, "carousel", hedged=[])
        folder, record = Path(output_dir) / ("carousel_fb" if facebook else "carousel"), {}
        folder.mkdir(parents=True, exist_ok=True)
        for n, card in enumerate(cards, 1):
            name = f"carousel_slide_{n:02d}.jpg"
            Image.new("RGB", (64, 80), (n, 0, 0)).save(folder / name)
            taken = c.take.get((n, facebook), "")
            record[name] = on_the_picture(card["heading"], card["body"].replace(taken, "") if taken else card["body"])
        for (n, fb), taken in c.take.items():
            if not taken and fb == facebook:
                record.pop(f"carousel_slide_{n:02d}.jpg")
        if not c.unread:
            (folder / "still_layout.json").write_text(json.dumps(record), encoding="utf-8")
        return [folder / name for name in record]
    monkeypatch.setattr(c.multiformat_gen, "generate_carousel_sequence", draw)
    return c


def now(c):
    return slide_fix.new(c.db, c.db.get_run("r1"))


def drawn(c, n=4, copy="carousel"):
    kept = slide_fix.state(c.db, "r1")
    stage = c.dirs["r1"] / f"{carousel_lazy.CORRECTED}{(kept['new'] or kept['used'])['n']}" / carousel_lazy.STAGE
    record = json.loads((stage / copy / "still_layout.json").read_text(encoding="utf-8"))
    return record[f"carousel_slide_{n:02d}.jpg"]["elements"][2]["text"]


# ------------------------------------------------------------------ (1) a checked figure is drawn
def test_a_figure_both_checkers_supported_is_drawn_and_who_checked_it_is_kept(gated):
    c = gated
    said = send(c, "r1", f"slide 4: {WIDE}")
    assert said.startswith("✅"), said
    slide_fix.draw_new(c, "r1")
    fix = now(c)
    assert fix["status"] == "ready", fix["why"]
    assert drawn(c) == drawn(c, copy="carousel_fb") == WIDE
    kept = fix["evidence"]["4"]
    assert list(fix["evidence"]) == ["4"] and kept["signed"] == [WIDE] and kept["at"] == fix["at"]
    assert "claude-sonnet-5-5" in kept["by"][0] and "gemini-3.7-flash" in kept["by"][1]
    assert kept["facts"] == [{"id": "F1", "sources": ["https://example.org/x"]}]   # the fact the checker named
    # its slot draws it again with the same words, should its files be gone
    assert slide_fix.use(c, "r1", fix["seal"]).startswith("✅")
    shutil.rmtree(c.dirs["r1"] / f"{carousel_lazy.CORRECTED}{fix['n']}" / carousel_lazy.STAGE)
    c._draw_for_slot(c.db.get_run("r1"))
    assert drawn(c) == WIDE


def test_the_check_that_was_missing_is_named_once_it_was_made(gated, monkeypatch):
    c = gated
    c.approve(llm_models=c.models)
    monkeypatch.setattr(config, "SCRIPT_ENGINE", claude_first.ENGINE)
    c.by = "claude-fable-5-1"                                          # Gemini is out: Claude gives both
    assert send(c, "r1", f"slide 4: {WIDE}").startswith("✅")
    slide_fix.draw_new(c, "r1")
    assert now(c)["status"] == "second" and not any("gemini" in by for by in now(c)["evidence"]["4"]["by"])
    c.db.set_setting(f"{second_check.KEPT}r1:slides{now(c)['n']}", "")
    c.by = "gemini-3.7-flash"
    slide_fix.draw_new(c, "r1")
    assert now(c)["status"] == "ready" and drawn(c) == WIDE
    assert len(now(c)["evidence"]["4"]["by"]) == 3 and "gemini-3.7-flash" in now(c)["evidence"]["4"]["by"][2]


def test_it_signs_its_own_slide_only(gated):
    """The same figure on a slide you did not change was never yours: it is still held to the facts."""
    c = gated
    c.payload["carousel_slides"][5]["body"] = WIDE
    c.approve()
    said = send(c, "r1", f"slide 4: {WIDE}")
    assert said.startswith("❌ Not saved: 75 centimetres is in none of this episode's facts (slide 6). You did not "
                           "change that slide."), said
    assert send(c, "r1", f"slide 4: {WIDE}\nslide 6: The trench is long.").startswith("✅")


@pytest.mark.parametrize("silent", ["first", "second"])
def test_a_figure_one_checker_did_not_name_is_said_and_nothing_is_saved(gated, monkeypatch, silent):
    c, name = gated, {"first": "call", "second": "structured"}[silent]
    real = getattr(check.trace_check.free_llm, name)

    def without(*a, **k):
        report = real(*a, **k)
        report.claims = [claim for claim in report.claims if "75" not in claim.claim]
        return report
    monkeypatch.setattr(check.trace_check.free_llm, name, without)
    said = send(c, "r1", f"slide 4: {WIDE}")
    assert said.startswith("❌ Not saved: 75 centimetres is in none of this episode's facts (slide 4)."), said
    assert slide_fix.STOPPED in said and now(c)["status"] == "open"
    assert now(c)["cards"] == c.payload["carousel_slides"]             # the old slide


def test_a_figure_no_fact_has_is_refused_by_the_check_itself(gated):
    said = send(gated, "r1", "slide 4: The trench is 90 centimetres wide.")
    assert said.startswith("❌") and "90" in said and now(gated)["status"] == "open"


# ------------------------------------------------------------------ the drawn words are the saved ones
@pytest.mark.parametrize(("taken", "says"), [
    ({(4, False): "75 centimetres wide "}, "slide 4 would not say what was checked: “75 centimetres wide” is missing"),
    ({(2, True): "many "}, "slide 2 of Facebook's copy would not say what was checked: “many” is missing"),
    ({(5, False): ""}, "only 6 of its 7 slides were drawn"),
    (None, "could not be read back")])
def test_a_slide_that_lost_a_word_on_the_way_is_held_and_says_which(gated, taken, says):
    c = gated
    assert send(c, "r1", f"slide 4: {WIDE}").startswith("✅")
    c.take, c.unread = taken or {}, taken is None
    slide_fix.draw_new(c, "r1")
    fix = now(c)
    assert fix["status"] == "held" and says in fix["why"], fix["why"]
    assert "would not post" in c.alerts[-1] and says in html.unescape(c.alerts[-1])
    assert slide_fix.use(c, "r1", fix["seal"]).startswith("✋") and slide_fix.is_held(carousel(c))


def test_the_marks_of_the_type_are_no_difference(tmp_path):
    payload = {"narration_script": "", "carousel_slides": [
        {"heading": "The king's gate", "body": "It took 94 - 104 years, 7.5 a wall... \"Look\"."}]}
    folder = tmp_path / "carousel"
    folder.mkdir()

    def of(body, **recipe):
        (folder / "still_layout.json").write_text(json.dumps({"carousel_slide_01.jpg": on_the_picture(
            "THE KING’S GATE", body, **recipe)}), encoding="utf-8")
        return slide_evidence.differs(tmp_path, payload, carousel_lazy.COPIES)
    same = "It took 94–104 years, 7.5 a wall… “Look”."
    assert of(same) == ""
    line = "Drawn to scale beside the Statue of Liberty."
    assert of(f"{same} {line}", comparator={"line": line}) == ""       # what the drawing on it is compared with
    assert "was added" in of(f"{same} {line}")
    assert "“7.5” is missing" in of(same.replace("7.5", "75"))


def test_the_real_renderer_draws_the_checked_figure(tmp_path):
    """The whole Instagram copy, drawn: slide 4 keeps its figure, slide 5, which nobody corrected, loses the same one."""
    photos = []
    for n in range(3):
        photos.append(tmp_path / f"photo{n}.jpg")
        Image.effect_noise((1200, 1500), 60).convert("RGB").save(photos[-1])
    payload = {"narration_script": "The trench is long. It was cut by hand.", "poll": {},
               "fact_sheet": {"facts": [{"id": "F1", "statement": "The trench is long."}]},
               slide_evidence.KEY: {"4": {"signed": [WIDE]}},
               "carousel_slides": [{"heading": h, "body": b} for h, b in (
                   ("THE LONG TRENCH", "It was cut by hand."), ("CUT BY HAND", "Workers used stone tools."),
                   ("NO RECORD", "Nobody wrote down who ordered it."), ("ITS WIDTH", WIDE), ("AGAIN", WIDE),
                   ("WHO DUG IT?", "Who do you think dug it?"))]}
    generator = MultiFormatGenerator()
    generator._carousel_photos = lambda cards, stills, out, strict=False: [stills[i % 3] for i in range(len(cards))]
    generator.generate_carousel_sequence(photos, payload, tmp_path, graphics=[])
    record = json.loads((tmp_path / "carousel" / "still_layout.json").read_text(encoding="utf-8"))
    said = {n: " ".join(e["text"] for e in record[f"carousel_slide_{n:02d}.jpg"]["elements"] if e["name"] == "body")
            for n in (4, 5)}
    assert said == {4: WIDE, 5: "The trench is and long."}
    assert slide_evidence.differs(tmp_path, payload, carousel_lazy.COPIES).startswith(
        "slide 5 would not say what was checked: “75 centimetres wide” is missing")


# ------------------------------------------------------------------ (3) the Reel's cancel closes the message
def test_cancelling_the_reel_closes_the_message_about_its_slides(gated):
    c = gated
    assert send(c, "r1", f"slide 4: {WIDE}").startswith("✅")
    slide_fix.draw_new(c, "r1")
    notifications.post(c.db, "needs", "slide-fix:r1", "the corrected slides are ready")   # as its sender keeps it
    assert notifications.has_open(c.db, "slide-fix:r1")
    c.db.update_run("r1", "scheduled")
    with c.db._conn() as conn:
        conn.execute("UPDATE scheduled_posts SET status = 'pending' WHERE run_id = 'r1' AND kind = 'reel'")
        conn.execute("DELETE FROM publications WHERE run_id = 'r1'")
    reel = next(p for p in c.db.list_scheduled_posts(("pending",), run_id="r1") if p["kind"] == "reel")
    assert "Booking cancelled" in c.cancel_post(reel["id"])
    assert carousel(c)["status"] == "cancelled" and not notifications.has_open(c.db, "slide-fix:r1")
    # booked again, it is held for the correction again, and that is said again
    post = carousel(c)
    c.db.update_scheduled_post(post["id"], "waiting", detail={})
    said = len(c.alerts)
    assert slide_fix.follow(c.db, carousel(c)) and slide_fix.is_held(carousel(c))
    slide_fix.resume(c)
    slide_fix.resume(c)
    assert len(c.alerts) == said + 1 and "the corrected slides are ready" in c.alerts[-1]
