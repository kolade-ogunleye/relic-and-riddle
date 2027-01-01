import json
from datetime import date

import pytest

from src import topic_proposer as tp
from src.models import ProposedLocation, Source, TopicProposal, TopicProposals


def _proposal(slug, url="https://real.org/a", title=None):
    return TopicProposal(
        slug=slug, title=title or slug.replace("_", " ").title(), sub_theme="Ancient Engineering",
        hook="A true hook.", location=ProposedLocation(name="Site", city="C", region="R", country="X"),
        key_facts=["f1", "f2", "f3", "f4", "f5", "f6"], answer="By hand.", hashtags=["#a"] * 7, image_queries=["site"],
        image_keywords=["Site"], why_it_works="Strong visuals.", sources=[Source(title="s", url=url)])


@pytest.fixture
def wired(db, monkeypatch, tmp_path):
    queries = tmp_path / "image_queries.json"
    queries.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(tp, "BANK", db.topic_bank_file)
    monkeypatch.setattr(tp, "QUERIES", queries)
    monkeypatch.setattr(tp, "claude_available", lambda: True)
    from src import free_llm
    monkeypatch.setattr(free_llm, "claude_engine", lambda: True)  # these tests exercise the Claude engine path
    monkeypatch.setattr(tp, "research", lambda *a, **k: ("notes", [Source(title="s", url="https://real.org/a")]))
    return db, queries


def test_propose_keeps_only_verified_new_ideas(wired, monkeypatch):
    db, _ = wired
    monkeypatch.setattr(tp, "structured_call", lambda *a, **k: TopicProposals(topics=[
        _proposal("baghdad_battery"),
        _proposal("made_up", url="https://hallucinated.example"),  # unverified source
        _proposal("topic", title="Duplicate slug of existing 01_topic"),  # collides with bank id suffix
    ]))
    fresh = tp.propose(db)
    assert [p.slug for p in fresh] == ["baghdad_battery"]
    assert set(tp.pending(db)) == {"baghdad_battery"}


def test_add_appends_to_bank_queries_and_db(wired, monkeypatch):
    db, queries = wired
    # rc87: the subject's page and name come from its own searches (the first its bare name), never its title
    proposal = _proposal("roman_dodecahedron").model_copy(update={"image_queries": ["Roman dodecahedron", "site"]})
    monkeypatch.setattr(tp, "structured_call", lambda *a, **k: TopicProposals(topics=[proposal]))
    tp.propose(db)
    with pytest.raises(ValueError, match="not checked yet"):   # rc93: a search's find is proven first (idea_pool)
        tp.add(db, "roman_dodecahedron")
    monkeypatch.setattr("src.idea_pool.gate", lambda *a, **k: "")                    # what is proven: test_rc93_ideas
    topic_id = tp.add(db, "roman_dodecahedron")
    assert topic_id == "roman_dodecahedron"
    assert db.get_topic_by_id(topic_id)["status"] == "queued"
    # batch 12-09 (L5): the proposed "site" is a generic word, so the name's own core admits files (by its stem:
    # "dodecahedra" too)
    assert json.loads(queries.read_text(encoding="utf-8"))[topic_id]["keywords"] == ["dodecahedr"]
    assert tp.pending(db) == {}
    assert tp.add(db, "roman_dodecahedron") == "roman_dodecahedron"          # a repeated tap: same topic...
    bank = json.loads(tp.BANK.read_text(encoding="utf-8"))
    assert sum(t["id"] == "roman_dodecahedron" for t in bank["topics"]) == 1   # ...never a duplicate
    with pytest.raises(ValueError):
        tp.add(db, "never_proposed")


def test_skip_removes_pending(wired, monkeypatch):
    db, _ = wired
    monkeypatch.setattr(tp, "structured_call", lambda *a, **k: TopicProposals(topics=[_proposal("x_topic")]))
    tp.propose(db)
    tp.skip(db, "x_topic")
    assert tp.pending(db) == {}


def test_proposal_text_escapes():
    text = tp.proposal_text(_proposal("a", title="<b>bad</b>"))
    assert "<b>bad</b>" not in text.replace("<b>&lt;b&gt;bad&lt;/b&gt;</b>", "") and "Verified facts" in text


@pytest.mark.parametrize("title, dup", [
    ("The Hidden City of Derinkuyu", True),
    ("Derinkuyu: Turkey's 18-Level Underground City", True),
    ("The Antikythera Mechanism Explained", True),
    ("The Tunnel of Eupalinos", False),
    ("Persian Yakhchal Ice Houses", False),
    ("The Roman Dodecahedron", False),           # shares only "roman" with Roman concrete
    ("Roman Self-Healing Concrete Explained", True),
])
def test_near_duplicate_titles(title, dup):
    existing = ["The Underground City of Derinkuyu", "The Antikythera Mechanism: 2,000-Year-Old Analog Computer",
                "Damascus Steel & Ancient Carbon Nanotubes", "The Mystery of Roman Self-Healing Concrete"]
    assert (tp.near_duplicate(title, existing) is not None) is dup


def test_propose_rejects_near_duplicate_of_bank(wired, monkeypatch):
    db, _ = wired
    monkeypatch.setattr(tp, "_bank", lambda: {"topics": [{"id": "01_derinkuyu", "title": "The Underground City of Derinkuyu"}]})
    monkeypatch.setattr(tp, "structured_call", lambda *a, **k: TopicProposals(topics=[
        _proposal("hidden_derinkuyu", title="The Hidden City of Derinkuyu"), _proposal("eupalinos", title="Tunnel of Eupalinos")]))
    assert [p.slug for p in tp.propose(db)] == ["eupalinos"]


@pytest.mark.parametrize("day", [date(2026, 12, 31), date(2027, 1, 1)])
def test_free_engine_research_never_calls_claude(wired, monkeypatch, day):
    from src import free_llm, gemini
    from src.operator_jobs import Refusal
    db, _ = wired
    monkeypatch.setattr(free_llm, "_today", lambda: day)
    monkeypatch.setattr("src.config.GEMINI_MODEL", "gemini-3.8-flash")
    monkeypatch.setattr("src.config.PAID_FALLBACK_HEAVY_MONTHLY_USD", 1.0)
    monkeypatch.setattr(free_llm, "_paid_spend", lambda task_class: 0.0)
    monkeypatch.setattr(free_llm, "claude_engine", lambda: False)      # SCRIPT_ENGINE=free with an Anthropic key present
    monkeypatch.setattr(tp, "research", lambda *a, **k: pytest.fail("Claude research on the free engine"))
    monkeypatch.setattr(tp, "structured_call", lambda *a, **k: pytest.fail("Claude structuring on the free engine"))
    monkeypatch.setattr(gemini, "available", lambda: True)
    monkeypatch.setattr(gemini, "research", lambda *a, **k: ("notes", [Source(title="s", url="https://real.org/a")]))
    monkeypatch.setattr(gemini, "structured", lambda *a, **k: TopicProposals(topics=[_proposal("eupalinos", title="Tunnel of Eupalinos")]))
    if day == date(2027, 1, 1):
        # The same three-request reservation rises from $0.85 to $1.70. Refuse before asking the provider.
        monkeypatch.setattr(gemini, "research", lambda *a, **k: pytest.fail("asked over the cap"))
        with pytest.raises(Refusal, match=r"\$1\.00 monthly cap.*\$1\.70"):
            tp.propose(db)
    else:
        assert [p.slug for p in tp.propose(db)] == ["eupalinos"]
