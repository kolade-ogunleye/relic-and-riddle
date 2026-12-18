import json
import os
import sqlite3
import zipfile
from pathlib import Path

import pytest

from src.backup_crypto import BackupError, encrypt_file, decrypt_file, sha256_file
from src.backup_snapshot import create_snapshot, restore_snapshot, relocated


def recovery_root(tmp_path):
    root = tmp_path / "source"
    (root / "data").mkdir(parents=True)
    (root / "output" / "run_a").mkdir(parents=True)
    (root / "assets" / "topic").mkdir(parents=True)
    (root / "src").mkdir()
    (root / "main.py").write_text("# application code\n")
    (root / ".env").write_text("TELEGRAM_BOT_TOKEN=secret-must-not-escape")
    (root / "assets" / "topic" / "photo.jpg").write_bytes(b"source image and rights evidence")
    video = root / "output" / "run_a" / "a_master.mp4"
    video.write_bytes(b"video")
    (video.parent / "provenance.json").write_text(json.dumps({"path": str(video), "sha256": sha256_file(video)}))
    db = sqlite3.connect(root / "data" / "pipeline.db")
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript("""
        CREATE TABLE runs(run_id TEXT PRIMARY KEY,status TEXT,master_video_path TEXT);
        CREATE TABLE publications(id INTEGER PRIMARY KEY,run_id TEXT,status TEXT,response_payload_json TEXT);
        CREATE TABLE llm_usage(id INTEGER PRIMARY KEY,cost_usd REAL);
        CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT);
    """)
    db.execute("INSERT INTO runs VALUES('run_a','published',?)", (str(video),))
    db.execute("INSERT INTO publications VALUES(1,'run_a','published','{\"platform_id\":\"keep-me\"}')")
    db.execute("INSERT INTO llm_usage VALUES(1,2.75)")
    db.execute("INSERT INTO settings VALUES('human_approver','123')")
    db.commit()  # Keep the connection alive: the online snapshot must include WAL state.
    return root, db


def test_encrypted_snapshot_restore_preserves_history_and_relocates_without_secrets(tmp_path):
    root, source_db = recovery_root(tmp_path)
    try:
        key = os.urandom(32)
        job = create_snapshot(root, tmp_path / "spool", key, environment="production")
        assert job["state"] == "staged" and not job.get("receipt")
        encrypted = Path(job["directory"]) / "snapshot.enc"
        assert b"secret-must-not-escape" not in encrypted.read_bytes()
        destination = tmp_path / "restored"
        report = restore_snapshot(encrypted, destination, key, snapshot_id=job["snapshot_id"])
        assert report["state"] == "restore-tested" and report["revalidation_required"]
        assert not (destination / ".env").exists()
        assert (destination / ".restore-isolated").is_file()
        assert (destination / ".recovery" / "main.original.py").read_bytes() == (root / "main.py").read_bytes()
        import subprocess
        import sys
        blocked = subprocess.run([sys.executable, str(destination / "main.py"), "daemon"], capture_output=True, text=True)
        assert blocked.returncode != 0 and "Isolated recovery copy" in blocked.stderr
        assert (destination / "assets" / "topic" / "photo.jpg").read_bytes().startswith(b"source image")
        with sqlite3.connect(destination / "data" / "pipeline.db") as db:
            assert db.execute("SELECT status,master_video_path FROM runs").fetchone() == (
                "published", str(destination / "output" / "run_a" / "a_master.mp4"))
            assert db.execute("SELECT SUM(cost_usd) FROM llm_usage").fetchone()[0] == 2.75
            assert db.execute("SELECT response_payload_json FROM publications").fetchone()[0] == '{"platform_id":"keep-me"}'
            assert db.execute("SELECT value FROM settings").fetchone()[0] == "123"
        original = destination / ".recovery" / "original-evidence" / "output" / "run_a" / "provenance.json"
        assert json.loads(original.read_text())["path"] == str(root / "output" / "run_a" / "a_master.mp4")
        assert json.loads((destination / "output" / "run_a" / "provenance.json").read_text())["path"] == str(
            destination / "output" / "run_a" / "a_master.mp4")
        assert (root / ".env").read_text().endswith("secret-must-not-escape")
    finally:
        source_db.close()


@pytest.mark.parametrize("damage", ["wrong-key", "tamper", "truncated", "wrong-context"])
def test_cipher_rejects_corruption_and_wrong_identity_without_leaving_plaintext(tmp_path, damage):
    plain, encrypted, output = (tmp_path / name for name in ("plain", "encrypted", "output"))
    plain.write_bytes(os.urandom(1200000))
    key = os.urandom(32)
    encrypt_file(plain, encrypted, key, context="snapshot-a")
    blob = encrypted.read_bytes()
    if damage == "tamper":
        encrypted.write_bytes(blob[:100] + bytes([blob[100] ^ 1]) + blob[101:])
    elif damage == "truncated":
        encrypted.write_bytes(blob[:-32])
    with pytest.raises(BackupError, match="authentication"):
        decrypt_file(encrypted, output, os.urandom(32) if damage == "wrong-key" else key,
                     context="snapshot-b" if damage == "wrong-context" else "snapshot-a")
    assert not output.exists()


def test_decrypt_never_deletes_an_existing_target(tmp_path):
    encrypted, target = tmp_path / "invalid.enc", tmp_path / "existing"
    encrypted.write_bytes(b"not a backup")
    target.write_bytes(b"keep me")
    with pytest.raises(BackupError):
        decrypt_file(encrypted, target, os.urandom(32), context="a")
    assert target.read_bytes() == b"keep me"


def test_restore_never_overwrites_existing_destination(tmp_path):
    target = tmp_path / "live"
    target.mkdir()
    (target / "production.db").write_bytes(b"live state")
    with pytest.raises(BackupError, match="must not exist"):
        restore_snapshot(tmp_path / "missing.enc", target, os.urandom(32), snapshot_id="x")
    assert (target / "production.db").read_bytes() == b"live state"


def test_unsafe_archive_paths_are_rejected_before_extraction(tmp_path):
    key = os.urandom(32)
    archive, encrypted = tmp_path / "evil.zip", tmp_path / "evil.enc"
    manifest = {"schema": 1, "snapshot_id": "evil", "files": [
        {"path": "../escape", "size": 1, "sha256": "bad"},
        {"path": "data/pipeline.db", "size": 1, "sha256": "bad"}]}
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("../escape", b"x")
        bundle.writestr("data/pipeline.db", b"x")
        bundle.writestr("backup-manifest.json", json.dumps(manifest))
    encrypt_file(archive, encrypted, key, context="evil")
    with pytest.raises(BackupError, match="Unsafe path"):
        restore_snapshot(encrypted, tmp_path / "target", key, snapshot_id="evil")
    assert not (tmp_path / "target").exists()
    assert not (tmp_path / "escape").exists()


def large_recovery_root(tmp_path, megabytes=12):
    """recovery_root plus incompressible media: P is dominated by files, as on a real spool."""
    root, db = recovery_root(tmp_path)
    for index in range(3):
        (root / "output" / "run_a" / f"clip_{index}.mp4").write_bytes(os.urandom(megabytes * 1024 * 1024 // 3 + index))
    return root, db


def spool_bytes(spool):
    total, names = 0, set()
    for folder, _, files in os.walk(spool):
        for name in files:
            total += os.path.getsize(os.path.join(folder, name))
            names.add(name)
    return total, names


def test_snapshot_needs_about_one_archive_of_disk_not_two(monkeypatch, tmp_path):
    """Stability row E: the plain snapshot.zip and snapshot.enc used to sit side by side (about 2 x payload)."""
    from src.backup_snapshot import SPACE_RESERVE, check_free_space, snapshot_files
    root, source_db = large_recovery_root(tmp_path)
    spool = tmp_path / "spool"
    samples, database = [], [0]
    real_stat, real_unlink = Path.stat, Path.unlink

    def sample():
        if os.path.isdir(spool):
            total, names = spool_bytes(spool)
            samples.append((total, names))
            for folder, _, files in os.walk(spool):
                if "database.db" in files:
                    database[0] = max(database[0], os.path.getsize(os.path.join(folder, "database.db")))

    def stat(self, *args, **kwargs):  # sampled after every source file (the capture loop stats each one twice)
        result = real_stat(self, *args, **kwargs)
        sample()
        return result

    def unlink(self, *args, **kwargs):  # sampled before each staging file is removed (the old peak)
        sample()
        return real_unlink(self, *args, **kwargs)

    try:
        files = sum(path.stat().st_size for _, path in snapshot_files(root))
        spool.mkdir()
        estimate = check_free_space(spool, root, root / "data" / "pipeline.db") - SPACE_RESERVE
        monkeypatch.setattr(Path, "stat", stat)
        monkeypatch.setattr(Path, "unlink", unlink)
        create_snapshot(root, spool, os.urandom(32), environment="production")
        monkeypatch.undo()
    finally:
        source_db.close()
    payload = files + database[0]
    peak = max(total for total, _ in samples)
    assert database[0] and payload > 12 * 1024 * 1024
    assert not any("snapshot.zip" in names for _, names in samples)
    assert peak <= 1.02 * payload + database[0] + 1024 * 1024, (peak, payload)
    assert peak <= 1.1 * payload, (peak, payload)
    assert peak <= estimate, (peak, estimate)  # the free-space check never under-asks


def test_snapshot_refuses_before_writing_when_the_disk_is_short(monkeypatch, tmp_path):
    import shutil
    from collections import namedtuple
    from src import backup_snapshot
    from src.backup_snapshot import snapshot_files
    root, source_db = large_recovery_root(tmp_path, megabytes=3)
    spool = tmp_path / "spool"
    try:
        payload = sum(path.stat().st_size for _, path in snapshot_files(root))
        usage = namedtuple("usage", "total used free")
        monkeypatch.setattr(backup_snapshot.shutil, "disk_usage", lambda _path: usage(10 ** 12, 0, payload - 1))
        with pytest.raises(BackupError, match=r"needs [\d,]+ MB.* [\d,]+ MB free") as refused:
            create_snapshot(root, spool, os.urandom(32), environment="production")
        monkeypatch.setattr(backup_snapshot.shutil, "disk_usage", shutil.disk_usage)
    finally:
        source_db.close()
    assert f"{(payload - 1) / 2 ** 20:,.0f} MB free" in str(refused.value)
    assert spool_bytes(spool) == (0, set()) and not list(spool.iterdir())


def test_snapshot_still_refuses_a_file_that_changes_during_capture(monkeypatch, tmp_path):
    root, source_db = recovery_root(tmp_path)
    spool = tmp_path / "spool"
    real_open = Path.open

    def growing_open(self, mode="r", *args, **kwargs):
        stream = real_open(self, mode, *args, **kwargs)
        if self.name == "a_master.mp4" and "r" in mode:
            with open(self, "ab") as writer:
                writer.write(b"more")
        return stream

    try:
        monkeypatch.setattr(Path, "open", growing_open)
        with pytest.raises(BackupError, match="changed while being captured"):
            create_snapshot(root, spool, os.urandom(32), environment="production")
    finally:
        monkeypatch.undo()
        source_db.close()
    assert not list(spool.iterdir())


def test_new_archive_restores_byte_identical_through_the_existing_restore(tmp_path):
    from src.backup_snapshot import snapshot_files
    root, source_db = large_recovery_root(tmp_path, megabytes=3)
    try:
        key = os.urandom(32)
        job = create_snapshot(root, tmp_path / "spool", key, environment="production")
        destination = tmp_path / "restored"
        report = restore_snapshot(Path(job["directory"]) / "snapshot.enc", destination, key,
                                  snapshot_id=job["snapshot_id"], relocate=False)
        assert report["checksums_verified"] == job["file_count"] and report["database_integrity"] == "ok"
        for name, path in snapshot_files(root):
            restored = destination / (".recovery/main.original.py" if name == "main.py" else name)
            assert restored.read_bytes() == path.read_bytes(), name
        with sqlite3.connect(destination / "data" / "pipeline.db") as db:
            assert db.execute("SELECT SUM(cost_usd) FROM llm_usage").fetchone()[0] == 2.75
    finally:
        source_db.close()


BASE_ARCHIVE = Path(__file__).parent / "fixtures" / "stab_backup_base_archive"


def test_archive_written_by_the_previous_release_still_restores(tmp_path):
    """snapshot.enc was made by the release before streaming encryption (plain zip, then encrypt_file)."""
    snapshot_id = json.loads((BASE_ARCHIVE / "snapshot.json").read_text())["snapshot_id"]
    destination = tmp_path / "restored"
    report = restore_snapshot(BASE_ARCHIVE / "snapshot.enc", destination, bytes(range(32)),
                              snapshot_id=snapshot_id, relocate=False)
    assert report["checksums_verified"] == 4 and report["database_integrity"] == "ok"
    assert (destination / "assets" / "topic" / "photo.jpg").read_bytes() == bytes(range(256)) * 64
    assert (destination / "output" / "run_a" / "a_master.mp4").read_bytes() == b"video" * 1000
    assert (destination / ".recovery" / "main.original.py").read_bytes() == b"# application code\n"
    with sqlite3.connect(destination / "data" / "pipeline.db") as db:
        assert db.execute("SELECT status FROM runs").fetchone()[0] == "published"


def test_streaming_reader_verifies_the_previous_release_archive():
    from src.backup_crypto import EncryptedReader
    from src.backup_snapshot import verify_archive
    snapshot_id = json.loads((BASE_ARCHIVE / "snapshot.json").read_text())["snapshot_id"]
    with EncryptedReader(BASE_ARCHIVE / "snapshot.enc", bytes(range(32)), context=snapshot_id) as stream:
        assert len(verify_archive(stream, expected_snapshot=snapshot_id)["files"]) == 4


@pytest.mark.parametrize("size", [0, 1, 1024 * 1024 - 1, 1024 * 1024, 1024 * 1024 + 1, 3 * 1024 * 1024])
def test_streaming_writer_keeps_the_frame_layout_and_reads_back(tmp_path, size):
    import struct
    from src.backup_crypto import BLOCK, MAGIC, EncryptedReader, EncryptedWriter
    plain, encrypted, output = (tmp_path / name for name in ("plain", "snapshot.enc", "output"))
    data = os.urandom(size)
    plain.write_bytes(data)
    key = os.urandom(32)
    with EncryptedWriter(encrypted, key, context="snapshot-a") as stream:
        for start in range(0, size, 300001):  # odd-sized writes cross frame boundaries
            assert stream.write(data[start:start + 300001]) == len(data[start:start + 300001])
        assert stream.tell() == size
    blob, offset, lengths = encrypted.read_bytes(), len(MAGIC), []
    assert blob.startswith(MAGIC)
    while offset < len(blob):
        lengths.append(struct.unpack(">I", blob[offset:offset + 4])[0])
        offset += 16 + lengths[-1]
    full, last = divmod(size, BLOCK)
    assert lengths == [BLOCK + 16] * full + ([last + 16] if last else []) + [16]
    decrypt_file(encrypted, output, key, context="snapshot-a")
    assert output.read_bytes() == data
    # encrypt_file shares the writer: same layout from a file source.
    encrypt_file(plain, tmp_path / "copy.enc", key, context="snapshot-a")
    assert (tmp_path / "copy.enc").stat().st_size == len(blob)
    with EncryptedReader(encrypted, key, context="snapshot-a") as stream:
        assert stream.read() == data
        stream.seek(max(size - 5, 0))
        assert stream.read(10) == data[max(size - 5, 0):]
        assert stream.seek(0, 2) == size


@pytest.mark.parametrize("damage", ["flip", "cut", "swap"])
def test_streaming_reader_rejects_damaged_archives(tmp_path, damage):
    from src.backup_crypto import BLOCK, MAGIC, EncryptedReader
    plain, encrypted = tmp_path / "plain", tmp_path / "snapshot.enc"
    plain.write_bytes(os.urandom(3 * BLOCK + 7))
    key = os.urandom(32)
    encrypt_file(plain, encrypted, key, context="snapshot-a")
    blob, frame = encrypted.read_bytes(), BLOCK + 32
    start = len(MAGIC)
    if damage == "flip":
        blob = blob[:start + frame + 100] + bytes([blob[start + frame + 100] ^ 1]) + blob[start + frame + 101:]
    elif damage == "cut":
        blob = blob[:start + 2 * frame]  # cut at a frame boundary: the end frame and later frames lost
    else:
        first, second = blob[start:start + frame], blob[start + frame:start + 2 * frame]
        blob = blob[:start] + second + first + blob[start + 2 * frame:]
    encrypted.write_bytes(blob)
    with pytest.raises(BackupError, match="authentication|incomplete|Invalid"):
        with EncryptedReader(encrypted, key, context="snapshot-a") as stream:
            stream.read()


def test_snapshot_with_a_damaged_archive_fails_and_leaves_no_staging(monkeypatch, tmp_path):
    from src import backup_snapshot
    root, source_db = recovery_root(tmp_path)
    real_reader = backup_snapshot.EncryptedReader

    def damaging_reader(path, *args, **kwargs):
        blob = bytearray(Path(path).read_bytes())
        blob[40] ^= 1
        Path(path).write_bytes(bytes(blob))
        return real_reader(path, *args, **kwargs)

    try:
        monkeypatch.setattr(backup_snapshot, "EncryptedReader", damaging_reader)
        with pytest.raises(BackupError, match="authentication"):
            create_snapshot(root, tmp_path / "spool", os.urandom(32), environment="production")
    finally:
        source_db.close()
    assert not list((tmp_path / "spool").iterdir())


def test_an_interrupted_snapshot_leaves_no_staging_folder(monkeypatch, tmp_path):
    """Ctrl+C (or any BaseException) mid-archive used to leave .staging-*/ with a plaintext database copy."""
    root, source_db = large_recovery_root(tmp_path, megabytes=3)
    spool = tmp_path / "spool"
    real_open = Path.open

    def interrupting_open(self, mode="r", *args, **kwargs):
        if self.name == "clip_1.mp4" and "r" in mode:
            raise KeyboardInterrupt
        return real_open(self, mode, *args, **kwargs)

    try:
        monkeypatch.setattr(Path, "open", interrupting_open)
        with pytest.raises(KeyboardInterrupt):
            create_snapshot(root, spool, os.urandom(32), environment="production")
    finally:
        monkeypatch.undo()
        source_db.close()
    assert not list(spool.iterdir())


def _staging(spool, name, age_hours):
    import time
    folder = spool / name
    folder.mkdir(parents=True)
    (folder / "database.db").write_bytes(b"plaintext copy")
    (folder / "snapshot.enc").write_bytes(b"partial")
    when = time.time() - age_hours * 3600
    for path in (folder / "database.db", folder / "snapshot.enc", folder):
        os.utime(path, (when, when))
    return folder


def test_a_stale_staging_folder_is_swept_and_a_live_one_kept(tmp_path):
    import time
    root, source_db = recovery_root(tmp_path)
    spool = tmp_path / "spool"
    stale = _staging(spool, ".staging-killed", age_hours=13)
    live = _staging(spool, ".staging-running", age_hours=0)
    # An old folder that a running snapshot is still writing into: its newest file is fresh.
    writing = _staging(spool, ".staging-slow", age_hours=13)
    os.utime(writing / "snapshot.enc", (time.time(), time.time()))
    try:
        job = create_snapshot(root, spool, os.urandom(32), environment="production")
    finally:
        source_db.close()
    assert not stale.exists()
    assert live.is_dir() and writing.is_dir() and Path(job["directory"]).is_dir()


class _FullDisk:
    """A file that takes `limit` bytes, then fails like a full disk (part of the last write lands first)."""

    def __init__(self, real, limit):
        self.real, self.limit, self.total = real, limit, 0

    def write(self, data):
        if self.total + len(data) > self.limit:
            self.real.write(data[:self.limit - self.total])
            self.total = self.limit
            raise OSError(28, "No space left on device")
        self.total += len(data)
        return self.real.write(data)

    def __getattr__(self, name):
        return getattr(self.real, name)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.real.close()


def test_disk_full_mid_archive_empties_the_spool_and_the_partial_archive_never_reads(monkeypatch, tmp_path):
    import shutil
    from src import backup_snapshot
    from src.backup_crypto import EncryptedReader, EncryptedWriter
    root, source_db = large_recovery_root(tmp_path, megabytes=3)
    spool, partial, contexts = tmp_path / "spool", tmp_path / "partial.enc", []
    real_rmtree = shutil.rmtree

    class FullDiskWriter(EncryptedWriter):
        def __init__(self, target, key, *, context):
            super().__init__(target, key, context=context)
            self._dest = _FullDisk(self._dest, 2 * 1024 * 1024 + 5000)
            contexts.append(context)

    def keep_partial(path, *args, **kwargs):  # the partial archive, as the failed run left it
        if (Path(path) / "snapshot.enc").exists():
            shutil.copyfile(Path(path) / "snapshot.enc", partial)
        return real_rmtree(path, *args, **kwargs)

    key = os.urandom(32)
    try:
        monkeypatch.setattr(backup_snapshot, "EncryptedWriter", FullDiskWriter)
        monkeypatch.setattr(backup_snapshot.shutil, "rmtree", keep_partial)
        with pytest.raises(OSError):
            create_snapshot(root, spool, key, environment="production")
    finally:
        monkeypatch.undo()
        source_db.close()
    assert not list(spool.iterdir())
    assert partial.stat().st_size == 10 + 2 * 1024 * 1024 + 5000  # MAGIC, then what fit
    with pytest.raises(BackupError):
        decrypt_file(partial, tmp_path / "plain", key, context=contexts[0])
    with pytest.raises(BackupError):
        with EncryptedReader(partial, key, context=contexts[0]) as stream:
            stream.read()


def test_writer_never_finishes_an_archive_after_a_failed_frame(tmp_path):
    from src.backup_crypto import BLOCK, EncryptedReader, EncryptedWriter
    target, key = tmp_path / "snapshot.enc", os.urandom(32)
    writer = EncryptedWriter(target, key, context="a")
    real = writer._dest
    writer._dest = _FullDisk(real, 10 + 100)  # fails partway through the first frame
    with pytest.raises(OSError):
        writer.write(os.urandom(BLOCK))
    writer._dest = real  # the disk has room again: close must still not write the end frame
    with pytest.raises(OSError):
        writer.write(b"more")
    writer.close()
    for read in (lambda: decrypt_file(target, tmp_path / "plain", key, context="a"),
                 lambda: EncryptedReader(target, key, context="a").read()):
        with pytest.raises(BackupError):
            read()


def test_reader_rejects_a_bad_whence_and_use_after_close(tmp_path):
    from src.backup_crypto import EncryptedReader
    plain, encrypted, key = tmp_path / "plain", tmp_path / "snapshot.enc", os.urandom(32)
    plain.write_bytes(b"abcdef")
    encrypt_file(plain, encrypted, key, context="a")
    stream = EncryptedReader(encrypted, key, context="a")
    for whence in (-1, 3):
        with pytest.raises(ValueError):
            stream.seek(0, whence)
    assert stream.read(3) == b"abc"
    stream.close()
    with pytest.raises(ValueError):
        stream.seek(0)
    with pytest.raises(ValueError):
        stream.read(1)


def test_database_only_copy_goes_through_the_free_space_check(monkeypatch, tmp_path):
    from collections import namedtuple
    from src import backup_snapshot
    root, source_db = large_recovery_root(tmp_path, megabytes=3)
    spool = tmp_path / "spool"
    usage = namedtuple("usage", "total used free")
    try:
        monkeypatch.setattr(backup_snapshot.shutil, "disk_usage", lambda _path: usage(10 ** 12, 0, 1024))
        with pytest.raises(BackupError, match=r"needs [\d,]+ MB"):
            create_snapshot(root, spool, os.urandom(32), environment="production", database_only=True)
        # The estimate for a database-only copy leaves the media out.
        monkeypatch.undo()
        spool.mkdir(exist_ok=True)
        database_only = backup_snapshot.check_free_space(spool, root, root / "data" / "pipeline.db",
                                                         database_only=True)
        full = backup_snapshot.check_free_space(spool, root, root / "data" / "pipeline.db")
        assert full - database_only >= 3 * 1024 * 1024
    finally:
        source_db.close()
    assert not list(spool.iterdir())


def test_windows_path_relocation_is_host_independent():
    value = {r"C:\old\production\assets\a.jpg": {"path": r"C:\old\production\output\a.mp4"},
             "unrelated": r"C:\old\production-other\secret.txt"}
    updated = relocated(value, r"C:\old\production", Path("/new/production"))
    assert str(Path("/new/production/assets/a.jpg")) in updated
    assert updated["unrelated"] == value["unrelated"]


def test_restore_marker_blocks_runtime_and_direct_publishers(monkeypatch, tmp_path):
    from src import config, publisher
    import main
    monkeypatch.setattr(config, "BASE_DIR", tmp_path)
    (tmp_path / ".restore-isolated").write_text("isolated")
    assert main.main(["daemon"]) == 2
    with pytest.raises(publisher.PublishFailed, match="isolated"):
        publisher.UploadPostPublisher(api_key="test", user="test").publish({})
