"""A location in the topic bank need not describe where a research sample comes from."""
import pytest

from src import geo, graphics, script_engine, writer_visuals


SAMPLE = {"id": "empty_animal_mummies", "title": "Animal Mummies: The Empty Ones",
          "location": {"name": "Saqqara", "region": "Giza Governorate", "country": "Egypt"}}
SITE = {**SAMPLE, "id": "one_tomb", "title": "The step pyramid"}
PIN = {"lat": 29.87, "lon": 31.22, "qid": "", "label": "Saqqara", "country": "Egypt",
       "approximate": False, "matched": "name"}
SHEET = {"facts": [{"id": "f1", "statement": "The mummies are from Egypt.", "evidence": []}]}


@pytest.fixture
def located(monkeypatch):
    monkeypatch.setattr(geo, "available", lambda: True)
    monkeypatch.setattr(geo, "_load_cache", lambda: {"saqqara|egypt": PIN})
    monkeypatch.setattr(geo, "find_country", lambda *a, **kw: object())
    monkeypatch.setattr(geo, "in_country", lambda *a: True)


def test_cached_point_never_appears_in_inventory_or_final_map(located):
    assert not writer_visuals._graphics(SAMPLE, [])
    assert graphics.map_place(SAMPLE) is None
    assert graphics.beat_spec("map", {}, SAMPLE) is None
    assert writer_visuals._graphics(SITE, [])
    assert graphics.beat_spec("map", {}, SITE)["label"] == "Saqqara"


def test_fresh_and_stored_locations_are_omitted_before_lookup(located, monkeypatch):
    monkeypatch.setattr(geo, "_load_cache", lambda: {})
    calls = []
    monkeypatch.setattr(geo, "_wikidata_point", lambda *args: calls.append(args) or dict(PIN))
    assert geo.locate(SAMPLE) is None
    assert not calls
    stored = dict(SAMPLE["location"], latitude=29.87, longitude=31.22)
    assert geo.locate(dict(SAMPLE, location=stored), local_only=True) is None
    assert geo.locate(dict(SITE, location=stored), local_only=True)["label"] == "Saqqara"


def test_verified_sample_has_no_site_order_or_paid_opening_rewrite():
    narration = "A team scanned over 800 mummies. Some showed no bones."
    fields = script_engine.verified_place_fields(SAMPLE, SHEET)
    assert "sample" in fields["place_rule"]
    assert not fields["hook_place"] and not fields["caption_place"]
    assert not script_engine.place_problems(narration, SAMPLE, SHEET)
    assert not script_engine.place_problems(narration, SAMPLE, None)
    assert script_engine.place_problems(narration, SITE, SHEET)
    assert not script_engine.place_problems("The tomb is in Egypt.", SITE, SHEET)


def test_documentary_writer_also_gets_the_correct_scope():
    assert "no single site" in script_engine._place(SAMPLE)
    assert script_engine._place(SITE) == "Saqqara, Egypt"


def test_research_and_writer_are_never_told_to_place_the_sample_at_the_pin(monkeypatch):
    engine = script_engine.ScriptEngine()
    prompts = []
    monkeypatch.setattr(engine, "_sheet", lambda topic: None)
    monkeypatch.setattr(script_engine.free_llm, "enabled", lambda: False)
    monkeypatch.setattr(script_engine.improve, "learned_rules", lambda: "")

    def research(system, prompt, **kw):
        prompts.append(prompt)
        return "notes", [script_engine.Source(title="Report", url="https://example.org/study")]

    def inspect(system, prompt, schema, **kw):
        prompts.append(prompt)
        raise StopIteration

    monkeypatch.setattr(script_engine, "research", research)
    with pytest.raises(StopIteration):
        engine._generate_with_claude(SAMPLE, "", ask=inspect)
    assert len(prompts) == 2
    assert all("Saqqara" not in p and "Place the site" not in p for p in prompts)
    assert "sample" in prompts[1]


@pytest.mark.parametrize("in_context", [True, False])
def test_later_opening_and_caption_edits_keep_the_sample_scope(monkeypatch, in_context):
    engine = script_engine.ScriptEngine()
    systems = []

    def inspect(system, prompt, schema, **kw):
        systems.append(system)
        raise StopIteration

    monkeypatch.setattr(script_engine, "_structured", inspect)
    handle = script_engine._draft_topic.set(SAMPLE if in_context else None)
    sheet = {"facts": [], "topic_id": None if in_context else SAMPLE["id"]}
    try:
        with pytest.raises(StopIteration):
            engine._revise_surgically({"narration_script": "Some had no bones."}, "OPENING: shorten.", sheet)
        assert "place the site" not in systems[0] and "sample" in systems[0]
        assert "with the place worked" not in script_engine._field_rules(("caption",), sheet)
    finally:
        script_engine._draft_topic.reset(handle)
    assert "with the place worked" in script_engine._field_rules(("caption",), {"topic_id": "one_tomb"})
