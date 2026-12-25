"""The twenty topics of rc93: facts, sources, sensitivity, planned days and photo searches. No network."""
import json
from datetime import date
from pathlib import Path

import pytest

from src import anniversaries as an, config, photo_queries, topic_policy, url_guard
from src.commons import normalize
from src.topic_proposer import near_duplicate

ROOT = Path(__file__).resolve().parents[1]
BANK = json.loads((ROOT / "data/topics/topic_bank.json").read_text(encoding="utf-8"))
QUERIES = json.loads((ROOT / "data/topics/image_queries.json").read_text(encoding="utf-8"))
NEW = [t for t in BANK["topics"]
       if (t.get("added") or {}).get("via") == "second fact-checked list approved by the operator"]


def test_twenty_topics_with_five_or_six_facts_two_sources_and_no_wikipedia():
    assert len(NEW) == 20
    for t in NEW:
        sites = {an.site(s["url"]) for s in t["sources"]}
        assert len(sites) >= 2 and not sites & set(an.WIKIMEDIA_SITES), t["id"]
        assert all(url_guard.checked(s["url"], lambda _h: True, resolve=False) for s in t["sources"]), t["id"]
        assert 5 <= len(t["key_facts"]) <= 6 and topic_policy.has_concrete_fact(t), t["id"]
        assert len(t["hook"].split()) <= 12 and t["hook"].count("?") == 1, t["id"]
        assert t["region_group"] != topic_policy.UNCLASSIFIED, t["id"]


def test_what_the_fact_check_warned_of_is_not_said():
    """One case for each warning that a script would most easily fall into."""
    text = {t["id"]: json.dumps({k: t[k] for k in ("title", "hook", "key_facts")}, ensure_ascii=False).lower()
            for t in NEW}
    never = {"new_madrid_river_backwards": ("for hours", "killed"),
             "missing_faberge_eggs": ("murder", "execut", "found two"),
             "joyeuse_charlemagne_sword": ("oldest part", "fake"), "mary_anning_seashells": ("proved false", "cancer"),
             "washington_empty_tomb": ("1826",), "tulip_mania_ruin": ("bitcoin", "drown", "invest"),
             "baalbek_giant_stones": ("alien", "crack"), "baghdad_battery": ("looted", "2003"),
             "muisca_raft_el_dorado": ("proves", "skull", "treasure"), "wheeled_animals_mexico": ("primitive", "grave"),
             "sequoyah_syllabary": ("could not read", "couldn't read", "witch", "bible"),
             "unicorn_throne_denmark": ("fooled",), "ponce_de_leon_fountain": ("impoten", "landed at st. augustine"),
             "lenox_globe_dragons": ("the only map", "only two"),
             "hadrosaurus_missing_skull": ("nearly complete", "stolen"),
             "pompeii_woman_not_sappho": ("eruption", "who is this woman"), "baja_painted_giants": ("solved",),
             "skellig_michael_monks": ("waterproof", "viking", "549")}
    assert [(tid, w) for tid, words in never.items() for w in words if w in text[tid]] == []


def test_only_the_earthquakes_are_marked_sensitive():
    """An empty tomb holds nobody, and Baalbek is told as a stone in a quarry."""
    assert {t["id"] for t in NEW if t["sensitivity"]} == {"new_madrid_river_backwards"}


def test_the_planned_days_are_free_and_keep_sensitive_topics_apart():
    planned = {t["id"]: an.season_day(t, date(2027, 1, 1)) for t in BANK["topics"] if t.get("season")}
    assert {t["id"]: planned[t["id"]] for t in NEW if t["id"] in planned} == {
        "new_madrid_river_backwards": date(2027, 2, 7), "popes_stone_theft": date(2027, 3, 5),
        "skellig_michael_monks": date(2027, 3, 17), "missing_faberge_eggs": an.easter(2027)}
    assert len(set(planned.values())) == len(planned)
    grave = sorted(planned[t["id"]] for t in BANK["topics"] if t["id"] in planned and t["sensitivity"])
    assert all((b - a).days > config.SENSITIVE_TOPIC_GAP_DAYS for a, b in zip(grave, grave[1:], strict=False))


@pytest.mark.parametrize("tid", [t["id"] for t in NEW])
def test_each_topics_photo_search_can_be_planned_and_never_shuts_out_its_own_pictures(tid):
    spec = QUERIES[tid]
    searches = photo_queries.query_plan(spec, anchor={})[0]
    photo_queries.require_identity(spec, {})
    assert spec["wikidata_title"] and len(searches) <= 16
    assert not [x for x in spec["exclude"] if len(x) < 5]
    own = normalize(" | ".join([*spec["queries"], *(s["query"] for s in spec["shot_queries"]),
                                *spec["commons_categories"]]))
    assert not [x for x in spec["exclude"] if normalize(x) in own]
    assert photo_queries.naming_keywords(spec), "no keyword names it, so no museum is asked"


def test_no_topic_is_another_under_a_new_id():
    titles = [t["title"] for t in BANK["topics"] if t not in NEW]
    assert [t["id"] for t in NEW if near_duplicate(t["title"], titles)] == []
