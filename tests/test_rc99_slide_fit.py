"""rc99 (production, 27 December 2026): a carousel text that no size sets whole held a finished deck at its slot.

It is said shorter before the deck is drawn: one rewrite of that slide's text, fact-checked. No model and no network;
the fit is the renderer's own."""
import json
from types import SimpleNamespace

import pytest

from src import carousel_lazy, multi_format, script_engine
from src.models import ScriptPackage

LONG = ("Beneath the forest canopy archaeologists measured at least 380 square miles, or 1,000 square kilometers, of "
        "linked reservoirs, embankments, canals and raised house mounds that once supplied water through every dry "
        "season of the year.")
SHORT = "At least 380 square miles of reservoirs, canals and house mounds lay under the forest."


def cards(payload, n, body):
    return [dict(c, **({"body": body} if i == n - 1 else {})) for i, c in enumerate(payload["carousel_slides"])]


def test_the_renderer_itself_says_which_slide_does_not_hold_its_text(curated_payload):
    assert multi_format.slides_that_do_not_fit(curated_payload) == {}
    found = multi_format.slides_that_do_not_fit({**curated_payload, "carousel_slides": cards(curated_payload, 3, LONG)})
    assert list(found) == [3] and "does not fit" in found[3]


@pytest.fixture
def stage(db, monkeypatch, tmp_path, curated_payload):
    """`stage(cards)`: main._fit_slides on a planned run whose third slide is too long; the writer answers `cards`."""
    import main
    coord = main.PipelineCoordinator(db)
    monkeypatch.setattr(multi_format, "slides_that_do_not_fit", lambda p: {
        n: "it does not fit" for n, c in enumerate(p["carousel_slides"], 1) if len(c["body"]) > 200})
    photo = tmp_path / "p.jpg"
    photo.write_bytes(b"photo")
    payload = {**curated_payload, "carousel_slides": cards(curated_payload, 3, LONG)}
    carousel_lazy.plan(tmp_path, [photo], payload)
    checked = []

    def run(answer, verify=lambda *a, **k: checked.append(k["approved"]["carousel_slides"][2]["body"])):
        monkeypatch.setattr(coord, "script_engine", SimpleNamespace(shorten_slides=lambda topic, p, long: answer(p)))
        monkeypatch.setattr(coord, "_verify_final_copy", verify)
        coord._fit_slides({"id": "t"}, tmp_path, payload)
        return payload
    return SimpleNamespace(run=run, payload=payload, checked=checked, folder=tmp_path, plan=lambda: json.loads(
        (tmp_path / carousel_lazy.PLAN).read_text(encoding="utf-8"))["fields_sha256"])


def test_it_is_said_shorter_checked_and_the_plan_draws_the_new_words(stage):
    payload = stage.run(lambda p: cards(p, 3, SHORT))
    assert payload["carousel_slides"][2]["body"] == SHORT and stage.checked == [LONG]
    assert stage.plan() == carousel_lazy._fields(payload)            # else the slot holds it: "its cards changed"
    assert SHORT in payload["slide_fit_note"]
    from src.review_card import NOTE_KEYS
    assert "slide_fit_note" in NOTE_KEYS


def test_who_shortened_the_slide_is_a_writer_of_the_episode_too(stage):
    """rc102: else Claude's own words could be checked by Claude alone, and nothing said so."""
    from src import llm
    stage.payload["llm_models"] = {"writer": ["gemini-3-pro"], "order": "claude-first"}

    def by_claude(payload):
        llm.note_served("claude-opus-5-6")
        return cards(payload, 3, SHORT)
    assert stage.run(by_claude)["llm_models"]["writer"] == ["gemini-3-pro", "claude-opus-5-6"]


def refused(*a, **k):
    raise ValueError("the fact check refused it")


@pytest.mark.parametrize("answer, verify", [
    (lambda p: cards(p, 3, SHORT), refused), (lambda p: cards(p, 3, LONG[:-10]), None), (lambda p: None, None),
    (refused, None)])
def test_words_that_are_refused_or_still_too_long_leave_everything_as_it_was(stage, answer, verify):
    before = stage.plan()
    payload = stage.run(answer, **({"verify": verify} if verify else {}))
    assert payload["carousel_slides"][2]["body"] == LONG and "slide_fit_note" not in payload
    assert stage.plan() == before == carousel_lazy._fields(payload)


def test_the_one_rewrite_changes_that_slide_only_and_is_shorter(monkeypatch, curated_payload):
    engine = script_engine.ScriptEngine()
    payload = {**curated_payload, "fact_sheet": True, "carousel_slides": cards(curated_payload, 3, LONG)}
    monkeypatch.setattr(engine, "_sheet", lambda topic: {"facts": []})
    monkeypatch.setattr(script_engine, "_ready", lambda: True)
    asked = []

    def edit(body, other=None):
        def made(pkg, problems, sheet):
            asked.extend(problems)
            new = [c.model_copy(update={"body": body if n == 2 else other or c.body}) for n, c in enumerate(
                pkg.carousel_slides)]
            return pkg.model_copy(update={"carousel_slides": new})
        return made
    monkeypatch.setattr(engine, "_edit_copy", edit(SHORT, other="Other words."))
    got = engine.shorten_slides({"id": "t"}, payload, {3: "w"})
    assert got == cards(payload, 3, SHORT)                           # the other slides word for word, whatever came
    assert len(asked) == 1 and "slide 3" in asked[0]
    pkg = ScriptPackage.model_validate({k: payload.get(k) for k in ScriptPackage.model_fields})
    assert script_engine.copy_problem_fields(asked[0], pkg) == ("carousel_slides",)      # the copy edit takes it
    monkeypatch.setattr(engine, "_edit_copy", edit(LONG + " And more."))
    assert engine.shorten_slides({"id": "t"}, payload, {3: "w"}) is None
    monkeypatch.setattr(engine, "_edit_copy", lambda *a: None)
    assert engine.shorten_slides({"id": "t"}, payload, {3: "w"}) is None


def test_the_render_stage_asks_before_the_deck_is_drawn():
    import inspect

    import main
    source = inspect.getsource(main.PipelineCoordinator._render_approve_publish)
    assert source.index("self._fit_slides(") < source.index("self._verify_final_copy(payload, topic)") < source.index(
        "self._draw_carousel_for_review(")


def test_a_span_too_wide_for_its_figure_line_is_left_to_the_body(tmp_path):
    """Production, 27 December 2026: "750,000–1,000,000 PEOPLE" held a finished deck. A figure no size sets is not
    drawn large; the body under it states the span whole. One that fits is still drawn."""
    from PIL import Image

    from src.multi_format import MultiFormatGenerator
    from src.still_layout import Layout
    ground = tmp_path / "ground.jpg"
    Image.new("RGB", (1440, 1800), (96, 92, 88)).save(ground)
    gen = MultiFormatGenerator()

    def stat(body):
        lay = Layout("carousel", (1440, 1800), (0, 0, 1440, 1800))
        gen._render_colossal_stat(ground, {"heading": "POPULATION SCALE", "body": body}, 4, 1440, 1800, lay=lay)
        return lay.meta
    wide = stat("While debated, researchers estimate between 750,000 and 1,000,000 people lived here.")
    assert "stat" not in wide and "does not fit" in wide["stat_figure"]["withheld"] and not wide["stat_figure"]["drawn"]
    kept = stat("Between 7,000 and 10,000 people lived here.")
    assert kept["stat"] and "withheld" not in kept["stat_figure"]
