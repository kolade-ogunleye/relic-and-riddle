"""rc92: six picture sources are gone from the code (the Library of Congress, the Art Institute of Chicago, Europeana,
the Smithsonian, NASA and Openverse with its Flickr check). A picture a set, a run, a booking or an approval already
holds from one of them stays as usable, credited and checked as it was: the values below were written by the release
before the removal. Settings an environment still has for them do nothing, and their keys stay masked in the logs."""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from src import config, credits, credits_page, footage, image_rights, museum_sources, ops, source_policy

ROOT = Path(__file__).resolve().parents[1]
CHECKED = "2026-11-06T00:00:00+00:00"


def _basis(kind, evidence, **details):
    return {"kind": kind, "evidence": evidence, "checked_at": CHECKED, **details}


CC0 = {"license": "CC0", "license_url": "https://creativecommons.org/publicdomain/zero/1.0/"}
CC_BY = {"license": "CC BY 4.0", "license_url": "https://creativecommons.org/licenses/by/4.0/",
         "attribution_required": True}
RECORDS = {
    "loc": {"title": "Aqueduct at Segovia (Library of Congress)", "artist": "Library of Congress",
            "license": "Public domain", "license_url": "https://www.loc.gov/legal/understanding-copyright/",
            "source_url": "https://www.loc.gov/item/1/",
            "download_url": "https://tile.loc.gov/storage-services/a/1r.jpg",
            "worldwide_basis": _basis("loc-no-known-restrictions", "https://www.loc.gov/item/1/",
                                      statement="No known restrictions on publication.", us_only=False)},
    "artic": {"title": "View of the Aqueduct (Art Institute of Chicago 1)", "artist": "Hubert Robert", **CC0,
              "source_url": "https://www.artic.edu/artworks/1", "download_url": "https://www.artic.edu/iiif/2/a.jpg",
              "worldwide_basis": _basis("cc0", "https://www.artic.edu/artworks/1")},
    "europeana": {"title": "Town map of Wieliczka (Europeana, Deutsche Fotothek)", "artist": "Johann Smith", **CC_BY,
                  "source_url": "https://www.europeana.eu/item/350/x",
                  "download_url": "https://fotothek.slub-dresden.de/fotos/x.jpg"},
    "smithsonian": {"title": "Seal (Smithsonian NMNH)", "artist": "NMNH - Anthropology Dept.", **CC0,
                    "source_url": "https://n2t.net/ark:/65665/x", "download_url": "https://ids.si.edu/ids/x",
                    "worldwide_basis": _basis("cc0", "https://n2t.net/ark:/65665/x")},
    "nasa": {"title": "Angkor from orbit (NASA PIA1)", "artist": "NASA/JPL", "license": "Public domain",
             "license_url": "https://www.nasa.gov/nasa-brand-center/images-and-media/",
             "source_url": "https://images.nasa.gov/details/PIA1",
             "download_url": "https://images-assets.nasa.gov/image/PIA1/PIA1~orig.jpg",
             "worldwide_basis": _basis("nasa-own-work", "https://www.nasa.gov/nasa-brand-center/images-and-media/",
                                       third_party=False, credit="NASA/JPL")},
    "openverse": {"title": "Odessa catacombs (Openverse, wikimedia)", "artist": "A. Person", **CC_BY,
                  "source_url": "https://commons.wikimedia.org/w/index.php?curid=1001",
                  "download_url": "https://upload.wikimedia.org/a.jpg", "license_verified_at": CHECKED,
                  "license_verification_source": "https://commons.wikimedia.org/w/index.php?curid=1001"},
    "openverse, not confirmed": {"title": "Odessa tunnel (Openverse, wikimedia)", "artist": "A. Person", **CC_BY,
                                 "provider": "openverse",
                                 "source_url": "https://commons.wikimedia.org/w/index.php?curid=1002",
                                 "download_url": "https://upload.wikimedia.org/b.jpg"},
}
RECORDS = {name: {"provider": name, "file": f"{n:02d}_commons.jpg", **record}
           for n, (name, record) in enumerate(RECORDS.items(), 1)}


def reading(record):
    """What each reader of a held picture's record says of it."""
    return {"basis": image_rights.recorded_basis_ok(record), "gap": credits.rights_gap(record),
            "held": image_rights.rights_held(record), "blocked": source_policy.blocked_source(record),
            "credit": credits.asset_attribution(record), "page": credits_page.photo_entry(record),
            "clip": footage.credit_line([{**record, "shows": footage.REAL}]),
            "asked_again": museum_sources.unconfirmed(record)}


BEFORE = json.loads((Path(__file__).parent / "fixtures" / "removed_sources_before_rc92.json").read_text(
    encoding="utf-8"))


@pytest.mark.parametrize("name", sorted(RECORDS))
def test_a_picture_of_a_removed_source_reads_as_it_did(name):
    assert reading(RECORDS[name]) == BEFORE["records"][name]


def test_a_set_that_holds_one_of_each_has_the_same_caption_line_and_approval_signature():
    from src import image_review
    images = list(RECORDS.values())
    assert credits.caption_credit_line({"images": images}) == BEFORE["caption"]
    assert image_review.pool_fingerprint(images) == BEFORE["signature"]


def test_a_picture_still_held_can_be_fetched_again_from_its_own_host():
    for name in ("smithsonian", "nasa", "openverse"):   # these had pictures before photos were stored upright
        assert footage.url_allowed(RECORDS[name]["download_url"], name), name


def test_nothing_asks_a_removed_source():
    hosts = re.compile(r"api\.openverse\.org/v1/images|api\.europeana\.eu|api\.si\.edu|images-api\.nasa\.gov|"
                       r"api\.artic\.edu|loc\.gov/photos|flickr\.com/services|flickr\.photos")
    for path in [ROOT / "main.py", *(ROOT / "src").glob("*.py"), *(ROOT / "scripts").glob("*.py")]:
        assert not hosts.search(path.read_text(encoding="utf-8")), path.name
    assert set(museum_sources.SOURCES) == {"met"}


def test_settings_left_in_an_environment_do_nothing(tmp_path):
    """A .env from before rc92, read as start-up reads it (made-up values): it loads, nothing is asked for, and the
    settings check offers none of the old names again."""
    from src import env_sync
    old = ("MUSEUM_LOC_ENABLED=true\nMUSEUM_ARTIC_ENABLED=true\nMUSEUM_OPENVERSE_ENABLED=true\n"
           "EUROPEANA_KEY_KIND=project\nEUROPEANA_API_KEY=eu-made-up-key\nSMITHSONIAN_API_KEY=si-made-up-key\n"
           "FLICKR_API_KEY=fl-made-up-key\n")
    (tmp_path / ".env").write_text(old, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k not in env_sync.names_and_values(tmp_path / ".env")
           and k != "RELIC_IGNORE_ENV_FILE"}
    env.update(RELIC_APP_ROOT=str(tmp_path), PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE="1")
    code = ("from src import config, museum_sources, ops; m = ops.SecretMasker(); "
            "print(sorted(museum_sources.SOURCES), hasattr(config, 'MUSEUM_LOC_ENABLED'), "
            "m.mask('eu-made-up-key si-made-up-key fl-made-up-key'))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, encoding="utf-8", env=env,
                         cwd=str(tmp_path), timeout=120, check=False)
    assert out.returncode == 0, out.stderr[-800:]
    assert out.stdout.startswith("['met'] False ") and "made-up" not in out.stdout
    template = env_sync.names_and_values(ROOT / ".env.example")
    assert not set(template) & set(env_sync.names_and_values(tmp_path / ".env"))


@pytest.mark.parametrize("name", ["EUROPEANA_API_KEY", "SMITHSONIAN_API_KEY", "FLICKR_API_KEY"])
def test_a_removed_sources_key_is_still_masked(monkeypatch, name):
    monkeypatch.setattr(config, name, "a-made-up-key-123")
    assert "a-made-up-key-123" not in ops.SecretMasker().mask("GET failed with a-made-up-key-123")
