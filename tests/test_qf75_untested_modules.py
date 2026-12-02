"""QF-75: focused tests for three modules that had none of their own (choice and reasons in
C:/tmp/qf-handoff/queue/HANDBACK-ci1.md):

- src/trusted_image.py: the decompression-bomb guard for our own large rasters; no test imported it.
- src/backup_checkpoints.py: the predicates that decide whether a backup counts as a recovery point; only prune and
  database_profile were exercised.
- src/source_policy.py: the excluded-source gate every ingested record passes; only its ESA branch was tested.
"""
import hashlib
from datetime import UTC, datetime

import pytest
from PIL import Image

from src import backup_checkpoints, config, source_policy, trusted_image

# --- trusted_image -------------------------------------------------------------------------------------------------


def _raster(path, fmt, size=(40, 30)):
    im = Image.new("RGB", size)
    im.putdata([((x * 7) % 256, (y * 11) % 256, (x + y) % 256) for y in range(size[1]) for x in range(size[0])])
    im.save(path, format=fmt)
    return im


@pytest.mark.parametrize("fmt, suffix", [("PNG", ".png"), ("TIFF", ".tif")])
def test_a_trusted_raster_decodes_to_the_same_pixels(tmp_path, fmt, suffix):
    path = tmp_path / f"r{suffix}"
    original = _raster(path, fmt)
    with trusted_image.open_trusted(path, max_pixels=40 * 30) as im:
        assert im.size == (40, 30)
        assert im.tobytes() == original.tobytes()


@pytest.mark.parametrize("fmt, suffix", [("PNG", ".png"), ("TIFF", ".tif")])
def test_the_call_s_own_limit_decides_not_the_global_one(tmp_path, monkeypatch, fmt, suffix):
    path = tmp_path / f"r{suffix}"
    original = _raster(path, fmt)
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 100)     # 1200 px is over twice the global limit
    with pytest.raises(Image.DecompressionBombError):
        Image.open(path).load()
    with trusted_image.open_trusted(path, max_pixels=1200) as im:   # within this call's limit: decoded
        assert im.tobytes() == original.tobytes()
    assert Image.MAX_IMAGE_PIXELS == 100                    # and the process-wide limit was never touched


def test_a_raster_over_the_call_s_limit_is_refused(tmp_path):
    path = tmp_path / "r.png"
    _raster(path, "PNG")
    with pytest.raises(Image.DecompressionBombError, match="exceeds 1,199 px"):
        trusted_image.open_trusted(path, max_pixels=1199)


def test_only_the_named_formats_are_opened(tmp_path):
    jpeg, tif = tmp_path / "r.jpg", tmp_path / "r.tif"
    _raster(jpeg, "JPEG")
    _raster(tif, "TIFF")
    with pytest.raises(Image.UnidentifiedImageError):
        trusted_image.open_trusted(jpeg, max_pixels=10**6)
    with pytest.raises(Image.UnidentifiedImageError, match="not PNG"):
        trusted_image.open_trusted(tif, max_pixels=10**6, formats=("PNG",))
    garbage = tmp_path / "x.png"
    garbage.write_bytes(b"not an image at all")
    with pytest.raises(Image.UnidentifiedImageError):
        trusted_image.open_trusted(garbage, max_pixels=10**6)


# --- backup_checkpoints --------------------------------------------------------------------------------------------

SHA = "a" * 64


@pytest.fixture
def environment(monkeypatch):
    monkeypatch.setattr(config, "BACKUP_ENVIRONMENT", "development")
    return "development"


def _cloud_job(**over):
    job = {"environment": "development", "kind": "full", "state": "verified", "sha256": SHA, "size": 10,
           "receipt": {"verification": "download-sha256", "sha256": SHA, "size": 10}}
    job.update(over)
    return job


def _local_job(**over):
    job = {"environment": "development", "kind": "database", "state": "local-verified", "sha256": SHA, "size": 10,
           "receipt": {"verification": "isolated-restore", "sha256": SHA, "size": 10}}
    job.update(over)
    return job


def test_a_cloud_recovery_point_needs_its_own_download_receipt(environment):
    assert backup_checkpoints.cloud_verified(_cloud_job())
    assert backup_checkpoints.cloud_verified(_cloud_job(kind=None)) is False     # an explicit null kind is not full
    for bad in (_cloud_job(environment="production"), _cloud_job(kind="database"), _cloud_job(state="uploaded"),
                _cloud_job(receipt={"verification": "upload", "sha256": SHA, "size": 10}),
                _cloud_job(receipt={"verification": "download-sha256", "sha256": "b" * 64, "size": 10}),
                _cloud_job(receipt={"verification": "download-sha256", "sha256": SHA, "size": 11}),
                _cloud_job(receipt=None)):
        assert not backup_checkpoints.cloud_verified(bad), bad
    job = _cloud_job()
    del job["kind"]                                                               # an old record: full by default
    assert backup_checkpoints.cloud_verified(job)


def test_an_hourly_copy_counts_only_after_its_isolated_restore(environment):
    assert backup_checkpoints.locally_verified(_local_job())
    for bad in (_local_job(kind="full"), _local_job(state="failed"), _local_job(environment="production"),
                _local_job(receipt={"verification": "download-sha256", "sha256": SHA, "size": 10}),
                _local_job(receipt={"verification": "isolated-restore", "sha256": SHA, "size": 9}),
                _local_job(receipt={})):
        assert not backup_checkpoints.locally_verified(bad), bad


def _drill(**over):
    report = {"snapshot_id": "s1", "source": "onedrive-api", "state": "restore-tested", "database_integrity": "ok",
              "publishing_disabled": True, "checksums_verified": 3, "tested_at": "2026-11-30T10:00:00+00:00"}
    report.update(over)
    return {"snapshot_id": "s1", "restore_test": report}


def test_a_restore_drill_needs_every_part_of_its_receipt():
    assert backup_checkpoints.valid_drill(_drill())
    for bad in (_drill(snapshot_id="s2"), _drill(source="local"), _drill(state="failed"),
                _drill(database_integrity="corrupt"), _drill(publishing_disabled="yes"),
                _drill(publishing_disabled=False), _drill(checksums_verified=0), _drill(tested_at="yesterday"),
                _drill(tested_at="2026-11-30T10:00:00"), {"snapshot_id": "s1"}):
        assert not backup_checkpoints.valid_drill(bad), bad


def test_stamp_reads_only_aware_iso_times():
    assert backup_checkpoints.stamp("2026-11-30T11:00:00+01:00") == datetime(2026, 11, 30, 10, tzinfo=UTC)
    for bad in ("2026-11-30T10:00:00", "", None, 5, "soon"):
        assert backup_checkpoints.stamp(bad) is None


def test_an_archive_is_intact_only_with_its_size_and_hash(tmp_path):
    snapshot_id = "development-20261130T100000Z-0123456789ab"
    directory = tmp_path / snapshot_id
    directory.mkdir()
    data = b"encrypted bytes"
    (directory / "snapshot.enc").write_bytes(data)
    job = {"snapshot_id": snapshot_id, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    assert backup_checkpoints.archive_intact(job, tmp_path)
    assert not backup_checkpoints.archive_intact({**job, "size": len(data) + 1}, tmp_path)
    assert not backup_checkpoints.archive_intact({**job, "sha256": SHA}, tmp_path)
    assert not backup_checkpoints.archive_intact({**job, "snapshot_id": "../escape"}, tmp_path)   # refused id
    (directory / "snapshot.enc").unlink()
    assert not backup_checkpoints.archive_intact(job, tmp_path)                                    # missing file


# --- source_policy -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("record, source", [
    ({"source_url": "https://www.davidrumsey.com/luna/servlet/detail/RUMSEY~8~1"}, "David Rumsey Map Collection"),
    ({"source_url": "https://davidrumsey.com/x"}, "David Rumsey Map Collection"),
    ({"credit": "<a href=\"//www.davidrumsey.com/maps1\">source</a>"}, "David Rumsey Map Collection"),
    ({"collection": "David Rumsey Historical Map Collection"}, "David Rumsey Map Collection"),
    ({"collections": ["Other", "David_Rumsey"]}, "David Rumsey Map Collection"),
    ({"download_url": "https://sound-effects.bbcrewind.co.uk/07070123"}, "BBC Sound Effects (RemArc)"),
    ({"provider": "BBC Sound Effects"}, "BBC Sound Effects (RemArc)"),
    ({"artist": "RemArc"}, "BBC Sound Effects (RemArc)"),
    ({"source_url": "https://www.esa.int/ESA_Multimedia/Images/2020/01/x"}, "ESA"),
    ({"credit": "European Space Agency"}, "ESA"),
])
def test_an_excluded_source_is_refused_by_host_or_by_name(record, source):
    reason = source_policy.blocked_source({"title": "A map", **record})
    assert reason.startswith(f"{source}: "), reason
    with pytest.raises(ValueError, match="Not accepted: this source is excluded"):
        source_policy.refuse_blocked(record)


@pytest.mark.parametrize("record", [
    {"title": "The BBC Broadcasting House at night", "description": "A photo of the BBC sound effects library"},
    {"source_url": "https://notdavidrumsey.com/x"},                    # a host that only ends with the name
    {"source_url": "https://davidrumsey.com.example.org/x"},           # nor one that only starts with it
    {"credit": "Map by David Rumseyfield"},                            # a phrase matches whole words only
    {"source_url": "https://commons.wikimedia.org/wiki/File:Map.jpg", "credit": "Esa Saarinen"},
    {"source_url": "https://www.esa.int/x", "license": "CC BY-SA 3.0 IGO"},   # ESA's one open licence
    {},
])
def test_a_record_from_elsewhere_is_let_through(record):
    assert source_policy.blocked_source(record) == ""
    source_policy.refuse_blocked(record)


def test_a_record_that_is_not_a_dict_is_not_blocked():
    for value in (None, "https://www.davidrumsey.com/x", ["davidrumsey.com"]):
        assert source_policy.blocked_source(value) == ""
