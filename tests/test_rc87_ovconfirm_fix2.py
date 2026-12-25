"""rc87 "ovconfirm", fix round 2 (second independent review of c10b0474): the rule that lets a source's statement
stand over a release's entry of the same photo (credits._confirmation_stands). Two findings, each as tests that were
red there: a release that changes a confirmed photo's entry and a later one that changes it back (fix 1), and a
release that removes a key of the entry (fix 2). The source's answers are the fixtures of
tests/test_rc87_ovconfirm.py; no test makes a request.
"""
import json

import pytest

from scripts import fetch_commons_images as fetch
from src import config, credits, host_state
from src import museum_sources as museums
from tests import test_rc87_ovconfirm as source
from tests import test_rc87_ovconfirm_fix1 as round1

Commons, held, page, BY_SA = source.Commons, source.held, source.page, source.BY_SA
ship, reads, BY_SA_3 = round1.ship, round1.reads, round1.BY_SA_3
BY = "https://creativecommons.org/licenses/by/4.0"
FIELDS = credits.SOURCE_STATED_FIELDS
REPLACED, STATED = "license_verification_replaced", "license_verification_stated"
STAMP = {"license_verified_at": "2026-12-21T00:00:00+00:00", "license_verification_source": held(1)["source_url"]}


@pytest.fixture(autouse=True)
def share_alike(monkeypatch):
    monkeypatch.setattr("src.credits.share_alike_kept", lambda run_id=None: True)   # as where the held records are


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    """A stand-in app root: this host's copies go under its data/host/, the shipped record stays under assets/."""
    repo = tmp_path / "app"
    (repo / "data").mkdir(parents=True)
    monkeypatch.setattr(config, "BASE_DIR", repo)
    monkeypatch.setattr(config, "HOST_STATE_DIR", repo / "data" / "host", raising=False)
    return repo


def confirm(checkout, monkeypatch, *pages):
    """The Fetch's first step on the set, with the source answering `pages`: the number of photos confirmed."""
    Commons(monkeypatch, list(pages))
    return fetch.reconfirm_held({"id": "t"}, checkout / "assets")["confirmed"]


def view(folder):
    """What every reader sees of the set's first photo: author, licence, link, its rights gap and its credit line."""
    entry, gap, withdrawn = reads(folder)
    return {**{k: entry.get(k) for k in FIELDS}, "gap": gap, "withdrawn": bool(withdrawn),
            "line": credits.asset_attribution(entry)}


def stored(folder):
    """This host's copy of the set's photo rows, as saved."""
    return host_state.read_json(folder / "credits.json")["images"]


def save(folder):
    credits.save_credits(folder, credits.load_credits(folder))   # any writer of the set: an approve, a keep, a fetch


def confirmed_entry(licence, link, author):
    """held(1) as a confirmation leaves it when its source states `licence`, `link` and `author`."""
    record = held(1)
    assert museums._record_confirmation(record, {"license": licence, "license_url": link, "artist": author, **STAMP})
    return record


def merged(tmp_path, host, shipped):
    """`host` (this host's entry) as it reads beside the release's entry `shipped` of the same photo."""
    path = tmp_path / "credits.json"
    path.write_text(json.dumps({"images": [shipped]}), encoding="utf-8", newline="\n")
    return credits.with_shipped_attribution({"images": [dict(host)]}, path)["images"][0]


def without(key):
    return {k: v for k, v in held(1).items() if k != key}


# -------------------------------------------- fix 1: a release changes a confirmed photo's entry, a later one changes
# it back. What the source states, release B's change to the entry, and the rights gap B's entry reads with.
SEQUENCES = {
    "B mis-states CC0 and no author": (("CC BY 4.0", BY, "Author 1"),
                                       {"license": "CC0", "license_url": "", "artist": ""}, ""),
    "B names another author": (("CC BY-SA 4.0", BY_SA, "Author 1"), {"artist": "Wrong Person"}, ""),
    "B withdraws to CC BY-NC": (("CC BY 4.0", BY, "Author 1"), {"license": "CC BY-NC 4.0"}, "licence not accepted"),
    # the source's statement replaced the author only; B changes the licence, which the confirmation left as stored
    "B changes a field the source left as stored": (("CC BY-SA 4.0", BY_SA, "Author 1"),
                                                    {"license": "CC BY 4.0", "license_url": BY + "/"}, ""),
}


@pytest.mark.parametrize("case", list(SEQUENCES))
def test_fix1_changed_and_changed_back_reads_as_right_after_the_confirmation(checkout, monkeypatch, case):
    (licence, link, author), change, gap_at_b = SEQUENCES[case]
    a, b = held(1), {**held(1), **change}
    folder = ship(checkout, [a])                                  # release A
    assert confirm(checkout, monkeypatch, page(1, licence, link, artist=author)) == 1
    confirmed = view(folder)
    assert (confirmed["artist"], confirmed["license"], confirmed["gap"]) == (author, licence, "")
    kept = stored(folder)[0].get(STATED)

    ship(checkout, [b])                                           # release B: its entry, whole, as on the base
    at_b = view(folder)
    assert {k: at_b[k] for k in FIELDS} == {k: b[k] for k in FIELDS}
    assert (at_b["gap"], at_b["withdrawn"]) == (gap_at_b, bool(gap_at_b))
    ship(checkout, [a])                                           # release C puts A's entry back; nothing was saved
    assert view(folder) == confirmed

    ship(checkout, [b])
    save(folder)                                                  # a save on this host while B is installed
    assert view(folder) == at_b                                   # B's entry still, whole
    ship(checkout, [a])                                           # release C puts A's entry back
    assert view(folder) == confirmed                              # not what B stated, and not what the save left
    save(folder)
    assert view(folder) == confirmed
    assert kept and stored(folder)[0][STATED] == kept             # no save or release rewrote the statement


def test_fix1_the_statement_is_written_under_its_own_key_once_and_only_when_it_differs(checkout, monkeypatch):
    folder = ship(checkout, [held(1), held(2), held(3)])
    assert confirm(checkout, monkeypatch, page(1, "CC BY-SA 3.0", BY_SA_3, artist="Another Name"),
                   page(2, artist="Uploader 2"), page(3)) == 3
    other, same, author_only = stored(folder)
    assert other[STATED] == {"artist": "Another Name", "license": "CC BY-SA 3.0", "license_url": BY_SA_3}
    assert other[REPLACED] == {k: held(1)[k] for k in FIELDS}
    assert STATED not in same and REPLACED not in same            # the same author and licence: neither key
    # another author only: what the record read right after the confirmation, its own licence and link as stored
    assert author_only[STATED] == {"artist": "Author 3", "license": "CC BY-SA 4.0", "license_url": BY_SA + "/"}
    assert author_only[REPLACED] == {"artist": "Uploader 3"}
    fields = [{k: row.get(k) for k in (*FIELDS, REPLACED, STATED)} for row in (other, same, author_only)]
    ship(checkout, [held(1, artist="A. Person (corrected)"), held(2), held(3)])
    save(folder)                                                  # under a release that changed the first entry
    after = stored(folder)
    assert [row.get(STATED) for row in after] == [row[STATED] for row in fields]
    assert [row.get(REPLACED) for row in after] == [row[REPLACED] for row in fields]


def test_fix1_the_standing_values_are_read_from_the_key_never_from_the_ordinary_fields(tmp_path):
    host = confirmed_entry("CC BY 4.0", BY, "Author 1")
    host.update(artist="", license="CC0", license_url="")        # as a save under another release left them
    entry = merged(tmp_path, host, held(1))
    assert {k: entry[k] for k in FIELDS} == {"artist": "Author 1", "license": "CC BY 4.0", "license_url": BY}
    assert credits.rights_gap(entry) == "" and credits.asset_attribution(entry).startswith("\U0001f4f7 Author 1 | ")


@pytest.mark.parametrize("key", ["absent", "artist", ["artist"], {}])
def test_fix1_a_record_that_does_not_keep_the_statement_reads_as_the_release_states(tmp_path, key):
    host = confirmed_entry("CC BY 4.0", BY, "Author 1")
    host.pop(STATED, None)
    if key != "absent":
        host[STATED] = key
    entry = merged(tmp_path, host, held(1))                       # the release's entry, unchanged
    assert {k: entry[k] for k in FIELDS} == {k: held(1)[k] for k in FIELDS}

# ----------------------------------------------------------- fix 2: a release removes a key of a confirmed photo
REMOVED = [("artist", "author unknown"), ("license_url", "no licence link")]


@pytest.mark.parametrize("removed, gap", REMOVED)
def test_fix2_a_release_that_removes_a_key_reads_as_the_release_states(checkout, monkeypatch, removed, gap):
    folder = ship(checkout, [held(1)])
    assert confirm(checkout, monkeypatch, page(1, "CC BY-SA 3.0", BY_SA_3, artist="Another Name")) == 1
    assert view(folder)["gap"] == ""
    ship(checkout, [without(removed)])                            # the next release drops the key
    entry, said, _ = reads(folder)
    assert removed not in entry and said == gap                   # as before this host could confirm a photo
    assert {k: entry.get(k) for k in FIELDS} == {k: without(removed).get(k) for k in FIELDS}


@pytest.mark.parametrize("stated", [("CC BY-SA 4.0", BY_SA, "Author 1"), ("CC BY 4.0", BY, "Author 1")],
                         ids=["another author", "another licence and author"])
@pytest.mark.parametrize("removed, gap", REMOVED)
def test_fix2_the_merge_reads_a_removed_key_as_a_changed_entry(tmp_path, stated, removed, gap):
    entry = merged(tmp_path, confirmed_entry(*stated), without(removed))
    assert removed not in entry and credits.rights_gap(entry) == gap
    assert {k: entry.get(k) for k in FIELDS} == {k: without(removed).get(k) for k in FIELDS}


@pytest.mark.parametrize("never", ["artist", "license_url"])
def test_fix2_a_key_the_release_never_had_keeps_the_sources_statement(checkout, monkeypatch, never):
    # must stay true: the entry had no such key when the photo was confirmed and has none now, so it is unchanged
    folder = ship(checkout, [without(never)])
    assert confirm(checkout, monkeypatch, page(1, "CC BY-SA 3.0", BY_SA_3, artist="Another Name")) == 1
    confirmed = view(folder)
    assert (confirmed["artist"], confirmed["license"], confirmed["license_url"], confirmed["gap"]) == (
        "Another Name", "CC BY-SA 3.0", BY_SA_3, "")
    ship(checkout, [without(never)])                              # the next release ships the same entry
    assert view(folder) == confirmed
    save(folder)
    assert view(folder) == confirmed
