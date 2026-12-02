"""Photo labels feed only the photo callouts (src/callouts.py, off unless CALLOUTS_ENABLED). While the flag is off the
writer was still asked for them, and they were validated and fact-checked like any on-screen text: model calls and
tokens spent on a graphic that is never drawn. Off: the graphics request neither asks for them nor has a field for them,
a model that sends them anyway is not kept, and neither validation nor the fact check sees them. On: unchanged."""
import pytest

from src import config, fact_checker
from src import script_engine as se
from src.models import GraphicsPlan, ScriptCore

LABELS = ["quartz lintel ops1", "basalt sill ops1"]   # words no curated copy says


def _mentions_labels(prompt: str, schema) -> bool:
    return ("photo_labels" in prompt or "Photo labels" in prompt
            or "photo_labels" in schema.model_json_schema().get("properties", {}))


@pytest.fixture
def writer(monkeypatch):
    """A mocked model client for the writer: records each request and answers with photo labels (as a model that
    ignores the schema could) plus an emphasis word."""
    calls = []

    def structured(system, prompt, schema, **kw):
        calls.append((prompt, schema))
        return GraphicsPlan(photo_labels=list(LABELS), emphasis_words=["Derinkuyu"])
    monkeypatch.setattr(se, "_structured", structured)
    return calls


def _core(curated_payload):
    return ScriptCore.model_validate({k: v for k, v in curated_payload.items() if k in ScriptCore.model_fields})


@pytest.mark.parametrize("enabled", [False, True])
def test_the_writer_asks_for_photo_labels_only_while_callouts_are_on(monkeypatch, writer, curated_payload, enabled):
    monkeypatch.setattr(config, "CALLOUTS_ENABLED", enabled)
    engine = se.ScriptEngine.__new__(se.ScriptEngine)
    pkg = engine._with_graphics(_core(curated_payload), "notes", [], "")
    asked = sum(_mentions_labels(prompt, schema) for prompt, schema in writer)
    assert len(writer) == 1 and asked == (1 if enabled else 0)
    assert pkg.photo_labels == (LABELS if enabled else None)
    assert pkg.emphasis_words == ["Derinkuyu"]                 # every other graphic is planned as before
    prompt, _ = writer[0]
    for field in ("emphasis_words:", "timeline:", "scale_fact:", "stat_cards:", "cross_section:", "route:"):
        assert field in prompt


@pytest.fixture
def checker_client(monkeypatch):
    """A mocked model client for the fact check: records what each call is sent."""
    sent = []

    def research(system, material, **kw):
        sent.append(material)
        return "notes", []

    def structured_call(system, prompt, schema, **kw):
        sent.append(prompt)
        return fact_checker.FactCheckReport.model_construct()
    monkeypatch.setattr(fact_checker, "research", research)
    monkeypatch.setattr(fact_checker, "structured_call", structured_call)
    return sent


@pytest.mark.parametrize("enabled", [False, True])
def test_the_fact_check_sees_photo_labels_only_while_callouts_are_on(monkeypatch, checker_client, curated_payload,
                                                                     enabled):
    monkeypatch.setattr(config, "CALLOUTS_ENABLED", enabled)
    fact_checker.ClaimFactChecker()._check_with_claude({**curated_payload, "photo_labels": LABELS})
    with_labels = [m for m in checker_client if "Photo labels" in m or LABELS[0] in m]
    assert len(checker_client) == 2 and len(with_labels) == (1 if enabled else 0)


@pytest.mark.parametrize("enabled", [False, True])
def test_photo_labels_are_validated_only_while_callouts_are_on(monkeypatch, curated_payload, enabled):
    monkeypatch.setattr(config, "CALLOUTS_ENABLED", enabled)
    pkg = se.ScriptPackage.model_validate({**curated_payload, "photo_labels": ["one label only"]})
    flagged = [p for p in se.validate_structure(pkg) if "photo_labels" in p]
    assert bool(flagged) is enabled
