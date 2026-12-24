"""Streaming authenticated backup encryption; keys never enter the backup itself."""
import base64
import csv
import hashlib
import io
import os
import shutil
import subprocess
import tempfile
import struct
from pathlib import Path

MAGIC = b"RRBACKUP1\x00"
BLOCK = 1024 * 1024


class BackupError(RuntimeError):
    """An operator-safe error; never include token-bearing URLs or response bodies."""


def _private_dacl(path, sid):
    """Replace the file's whole DACL with a protected one (inheritance off) granting full control to `sid` and
    SYSTEM alone. Built from SDDL and set in one call, so no entry the file already carried (inherited, or explicit
    like an elevated creator's Administrators ACE) survives; editing the ACL with icacls kept such entries."""
    import ctypes
    from ctypes import wintypes
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
    advapi.GetSecurityDescriptorDacl.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(wintypes.BOOL), ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.BOOL)]
    advapi.SetNamedSecurityInfoW.argtypes = [
        wintypes.LPWSTR, ctypes.c_int, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
        ctypes.c_void_p]
    advapi.SetNamedSecurityInfoW.restype = wintypes.DWORD
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    descriptor = ctypes.c_void_p()
    if not advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            f"D:P(A;;FA;;;{sid})(A;;FA;;;SY)", 1, ctypes.byref(descriptor), None):
        raise BackupError("Could not restrict access to the backup secret file")
    try:
        present, defaulted, dacl = wintypes.BOOL(), wintypes.BOOL(), ctypes.c_void_p()
        if not advapi.GetSecurityDescriptorDacl(descriptor, ctypes.byref(present), ctypes.byref(dacl),
                                                ctypes.byref(defaulted)) or not present:
            raise BackupError("Could not restrict access to the backup secret file")
        dacl_information, protected_dacl, se_file_object = 0x4, 0x80000000, 1
        if advapi.SetNamedSecurityInfoW(str(path), se_file_object, dacl_information | protected_dacl,
                                        None, None, dacl, None):
            raise BackupError("Could not restrict access to the backup secret file")
    finally:
        kernel.LocalFree(descriptor)


def protect_file(path):
    path = Path(path)
    if os.name == "nt":
        result = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"],
                                capture_output=True, text=True, encoding="utf-8", errors="replace",
                                timeout=15, check=True)
        sid = next(csv.reader(result.stdout.strip().splitlines()))[-1]
        if not sid.startswith("S-1-"):
            raise BackupError("Could not restrict access to the backup secret file")
        _private_dacl(path, sid)
    else:
        path.chmod(0o600)


def private_write(path, data, *, exclusive=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if exclusive and path.exists():
        raise BackupError("Secret file already exists; refusing to replace it")
    handle, name = tempfile.mkstemp(dir=path.parent, prefix=".private-")
    temporary = Path(name)
    try:
        os.close(handle)
        protect_file(temporary)
        with temporary.open("wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if exclusive:
            # An atomic hard link creates the destination only if it is absent.
            os.link(temporary, path)
        else:
            os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def generate_key(path):
    private_write(path, base64.urlsafe_b64encode(os.urandom(32)) + b"\n", exclusive=True)


def load_key(path):
    try:
        key = base64.b64decode(Path(path).read_bytes().strip(), altchars=b"-_", validate=True)
    except (OSError, ValueError):
        raise BackupError("Backup recovery key unavailable; run the explicit keygen command first") from None
    if len(key) != 32:
        raise BackupError("Backup recovery key must contain 32 random bytes, base64 encoded")
    return key


def key_id(key):
    return hashlib.sha256(key).hexdigest()[:16]


def sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(BLOCK), b""):
            digest.update(block)
    return digest.hexdigest()


FRAME = 4 + 12 + 16  # length field, nonce and GCM tag around each block


def _aad(context, index):
    return context.encode("utf-8") + b"\x00" + struct.pack(">Q", index)


def encrypted_size(plain_size):
    """Exact size of the encrypted file for `plain_size` bytes: full blocks, a last partial one, the end frame."""
    return len(MAGIC) + plain_size + (-(-plain_size // BLOCK) + 1) * FRAME


class EncryptedWriter:
    """A write-only, unseekable file that encrypts as it is written, so no plaintext copy ever reaches the disk.

    Same bytes layout decrypt_file has always read: MAGIC, then a frame [length][nonce][AES-GCM(block, aad = context
    NUL index)] per full 1 MiB block, the last partial block, and an authenticated empty end frame written by a
    clean close. Leaving the `with` block on an exception, or any failed frame write (a full disk), closes the file
    without the end frame, so a partial archive always fails authentication."""

    def __init__(self, target, key, *, context):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        self._cipher, self._context = AESGCM(key), context
        self._buffer, self._index, self._written, self._failed = bytearray(), 0, 0, False
        self._dest = Path(target).open("xb")
        self._dest.write(MAGIC)

    def _frame(self, block):
        self._failed = True  # Until the whole frame is written: a frame cut short ends the archive for good.
        nonce = os.urandom(12)
        encrypted = self._cipher.encrypt(nonce, bytes(block), _aad(self._context, self._index))
        self._dest.write(struct.pack(">I", len(encrypted)) + nonce + encrypted)
        self._index += 1
        self._failed = False

    def write(self, data):
        if self._dest.closed:
            raise ValueError("write to a closed encrypted archive")
        if self._failed:
            raise OSError("Encrypted archive is incomplete after a failed write")
        before = len(self._buffer)
        self._buffer += data
        added = len(self._buffer) - before
        self._written += added
        while len(self._buffer) >= BLOCK:
            self._frame(self._buffer[:BLOCK])
            del self._buffer[:BLOCK]
        return added

    def tell(self):
        return self._written

    def flush(self):
        self._dest.flush()

    def close(self):
        if self._dest.closed:
            return
        with self._dest:
            if self._failed:
                return
            if self._buffer:
                self._frame(self._buffer)
            self._frame(b"")  # Authenticated terminator detects truncation at a chunk boundary.

    def __enter__(self):
        return self

    def __exit__(self, kind, value, traceback):
        if kind is None:
            self.close()
        else:
            self._dest.close()


class EncryptedReader(io.RawIOBase):
    """A read-only, seekable view of an encrypted archive that never writes the plaintext: every frame before the
    last data frame is full, so frame i starts at a known offset. Checks the end frame on open; one decrypted frame
    is cached. Built for archives of this layout (EncryptedWriter, encrypt_file); restores use decrypt_file."""

    def __init__(self, source, key, *, context):
        super().__init__()
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        self._cipher, self._context = AESGCM(key), context
        self._src = Path(source).open("rb")
        try:
            if self._src.read(len(MAGIC)) != MAGIC:
                raise BackupError("Unsupported encrypted backup format")
            body = os.fstat(self._src.fileno()).st_size - len(MAGIC) - FRAME
            self._full, last = divmod(body, BLOCK + FRAME) if body >= 0 else (0, -1)
            if not (last == 0 or last > FRAME):
                raise BackupError("Encrypted backup is incomplete")
            self._last = last - FRAME if last else 0
            self.length, self._pos, self._cached = self._full * BLOCK + self._last, 0, (None, b"")
            self._block(self._full + bool(self._last))  # The end frame.
        except BaseException:
            self._src.close()
            raise

    def _block(self, index):
        if self._cached[0] == index:
            return self._cached[1]
        from cryptography.exceptions import InvalidTag
        size = BLOCK if index < self._full else self._last if index == self._full else 0
        offset = len(MAGIC) + min(index, self._full) * (BLOCK + FRAME)
        if index > self._full:  # The end frame, after a partial last block.
            offset += self._last + FRAME
        self._src.seek(offset)
        frame = self._src.read(FRAME + size)
        if len(frame) != FRAME + size or struct.unpack(">I", frame[:4])[0] != size + 16:
            raise BackupError("Invalid encrypted chunk size")
        try:
            block = self._cipher.decrypt(frame[4:16], frame[16:], _aad(self._context, index))
        except InvalidTag:
            raise BackupError("Backup authentication failed: wrong key, wrong snapshot, or corrupted data") from None
        self._cached = (index, block)
        return block

    def readable(self):
        return True

    def seekable(self):
        return True

    def _check_open(self):
        if self.closed:
            raise ValueError("I/O operation on a closed encrypted archive")

    def tell(self):
        self._check_open()
        return self._pos

    def seek(self, offset, whence=io.SEEK_SET):
        self._check_open()
        if whence not in (io.SEEK_SET, io.SEEK_CUR, io.SEEK_END):
            raise ValueError(f"Invalid whence ({whence!r}) for an encrypted archive")
        position = offset + (0, self._pos, self.length)[whence]
        if position < 0:
            raise OSError("Negative seek position in encrypted archive")
        self._pos = position
        return position

    def readinto(self, buffer):
        self._check_open()
        view, done = memoryview(buffer).cast("B"), 0
        while done < len(view) and self._pos < self.length:
            index, offset = divmod(self._pos, BLOCK)
            chunk = self._block(index)[offset:offset + len(view) - done]
            view[done:done + len(chunk)] = chunk
            done += len(chunk)
            self._pos += len(chunk)
        return done

    def close(self):
        self._src.close()
        super().close()


def encrypt_file(source, target, key, *, context):
    with Path(source).open("rb") as src, EncryptedWriter(target, key, context=context) as dest:
        shutil.copyfileobj(src, dest, BLOCK)


def decrypt_file(source, target, key, *, context):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.exceptions import InvalidTag
    source, target = Path(source), Path(target)
    created = False
    try:
        with source.open("rb") as src:
            if src.read(len(MAGIC)) != MAGIC:
                raise BackupError("Unsupported encrypted backup format")
            cipher, index = AESGCM(key), 0
            with target.open("xb") as dest:
                created = True
                while True:
                    length = src.read(4)
                    if len(length) != 4:
                        raise BackupError("Encrypted backup is incomplete")
                    length = struct.unpack(">I", length)[0]
                    if not 16 <= length <= BLOCK + 16:
                        raise BackupError("Invalid encrypted chunk size")
                    nonce, encrypted = src.read(12), src.read(length)
                    if len(nonce) != 12 or len(encrypted) != length:
                        raise BackupError("Encrypted backup is incomplete")
                    aad = context.encode("utf-8") + b"\x00" + struct.pack(">Q", index)
                    block = cipher.decrypt(nonce, encrypted, aad)
                    index += 1
                    if not block:
                        if src.read(1):
                            raise BackupError("Unexpected bytes after encrypted backup")
                        break
                    dest.write(block)
    except (InvalidTag, BackupError):
        if created:
            target.unlink(missing_ok=True)
        raise BackupError("Backup authentication failed: wrong key, wrong snapshot, or corrupted data") from None
    except Exception:
        if created:
            target.unlink(missing_ok=True)
        raise


def encrypt_json(value, key, context):
    import json
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    nonce = os.urandom(12)
    return nonce + AESGCM(key).encrypt(nonce, json.dumps(value).encode("utf-8"), context.encode("utf-8"))


def decrypt_json(data, key, context):
    import json
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.exceptions import InvalidTag
    try:
        return json.loads(AESGCM(key).decrypt(data[:12], data[12:], context.encode("utf-8")))
    except (ValueError, InvalidTag):
        raise BackupError("Encrypted credential/session cache could not be authenticated") from None
