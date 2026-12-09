"""Validated, privately stored attachments for the synthetic dossier slice."""
from base64 import b64decode, b64encode
from binascii import crc32
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from hashlib import sha256
from itertools import islice
import os
from pathlib import Path
import re
import stat
from struct import unpack
from unicodedata import category
from urllib.parse import quote
from uuid import UUID
import zlib

from .material_requests import MaterialError, _short

if os.name == "posix":
    import fcntl


MAX_FILE_BYTES = 16 * 1024
MAX_ENCODED_BYTES = 4 * ((MAX_FILE_BYTES + 2) // 3)
# Per-project attachment quota, enforced against revision file rows in dossiers.change.
MAX_OBJECTS = 256
# Schema-global filesystem backstop for the shared object directory; well above
# one project's quota so a full project cannot deny another project's uploads.
MAX_STORE_OBJECTS = 4096
MAX_PNG_DIMENSION = 512
EXTENSIONS = {"text/plain": ".txt", "image/png": ".png"}
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
PNG_LAYOUTS = {0: (1, (1, 2, 4, 8, 16)), 2: (3, (8, 16)), 3: (1, (1, 2, 4, 8)),
               4: (2, (8, 16)), 6: (4, (8, 16))}


@dataclass(frozen=True)
class Upload:
    filename: str
    media_type: str
    content: bytes
    digest: bytes


def valid_png(content):
    """Check PNG structure and bound decoded data for small non-interlaced synthetic images."""
    if not content.startswith(PNG_MAGIC):
        return False
    position = len(PNG_MAGIC)
    layout = None
    compressed = bytearray()
    has_palette = has_data = data_ended = False
    while position + 12 <= len(content):
        length, kind = unpack(">I4s", content[position:position + 8])
        end = position + length + 12
        if end > len(content) or not re.fullmatch(rb"[A-Za-z]{2}[A-Z][A-Za-z]", kind):
            return False
        chunk = content[position + 8:end - 4]
        if crc32(kind + chunk) != int.from_bytes(content[end - 4:end], "big"):
            return False
        position = end
        if layout is None:
            if kind != b"IHDR" or length != 13:
                return False
            layout = unpack(">IIBBBBB", chunk)
            width, height, depth, color, compression, filtering, interlace = layout
            channels, depths = PNG_LAYOUTS.get(color, (0, ()))
            if (not 1 <= width <= MAX_PNG_DIMENSION or not 1 <= height <= MAX_PNG_DIMENSION
                    or depth not in depths or (compression, filtering, interlace) != (0, 0, 0)):
                return False
            continue
        if kind == b"IDAT":
            if data_ended or (color == 3 and not has_palette):
                return False
            has_data = True
            compressed.extend(chunk)
            continue
        if kind == b"IEND":
            if not has_data or length != 0 or end != len(content):
                return False
            stride = 1 + (width * depth * channels + 7) // 8
            expected = height * stride
            decoder = zlib.decompressobj()
            try:
                pixels = decoder.decompress(compressed, expected + 1)
            except zlib.error:
                return False
            return (decoder.eof and not decoder.unused_data and len(pixels) == expected
                    and all(value <= 4 for value in pixels[::stride]))
        if kind == b"PLTE":
            if (has_palette or has_data or color in (0, 4) or not 3 <= length <= 768
                    or length % 3 or (color == 3 and length // 3 > 2**depth)):
                return False
            has_palette = True
        elif kind[:1].isupper():
            return False
        data_ended = has_data
    return False


def upload(record):
    if not isinstance(record, dict) or set(record) != {"filename", "media_type", "content"}:
        raise MaterialError(400, "Invalid attachment fields")
    filename = _short(record["filename"], 96)
    media_type = record["media_type"]
    if (not isinstance(media_type, str) or media_type not in EXTENSIONS or filename.startswith(".")
            or not filename.lower().endswith(EXTENSIONS[media_type])
            or any(ch in '/\\<>:"|?*' or category(ch).startswith("C") for ch in filename)):
        raise MaterialError(400, "Invalid attachment name or type")
    encoded = record["content"]
    if not isinstance(encoded, str):
        raise MaterialError(400, "Base64 attachment required")
    if len(encoded) > MAX_ENCODED_BYTES:
        raise MaterialError(413, "Attachment too large")
    try:
        content = b64decode(encoded, validate=True)
    except ValueError as error:
        raise MaterialError(400, "Invalid base64 attachment") from error
    if len(content) > MAX_FILE_BYTES:
        raise MaterialError(413, "Attachment too large")
    if not content or b64encode(content).decode("ascii") != encoded:
        raise MaterialError(400, "Invalid base64 attachment")
    if media_type == "text/plain":
        try:
            body = content.decode("utf-8")
        except UnicodeDecodeError as error:
            raise MaterialError(400, "Use a UTF-8 text attachment") from error
        if any(category(ch) == "Cc" and ch not in "\t\r\n" for ch in body):
            raise MaterialError(400, "Invalid text attachment")
    elif not valid_png(content):
        raise MaterialError(400, "Use a valid small PNG attachment")
    return Upload(filename, media_type, content, sha256(content).digest())


def take_metadata(row):
    identifier = row.pop("file_id")
    filename = row.pop("file_name")
    media_type = row.pop("file_media_type")
    size = row.pop("file_size")
    digest = row.pop("file_sha256")
    if identifier is not None:
        return {"id": identifier, "filename": filename, "media_type": media_type,
                "size": size, "sha256": digest.hex()}
    return None


def attachment_header(meta):
    fallback = "download" + EXTENSIONS[meta["media_type"]]
    return f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(meta['filename'], safe='')}"


class ObjectStore:
    """Bounded filesystem adapter for a dedicated, private POSIX sandbox directory."""

    def __init__(self, root):
        root = Path(root)
        checkout = Path(__file__).resolve().parent.parent
        if os.name != "posix" or not root.is_absolute() or root.is_symlink():
            raise ValueError("Use a private absolute POSIX object directory outside the checkout")
        try:
            self.root = root.resolve(strict=True)
            if (self.root == checkout or checkout in self.root.parents or self.root in checkout.parents):
                raise ValueError("Use a private object directory outside the checkout")
            self._identity = None
            with self._directory() as directory:
                info = os.fstat(directory)
                self._identity = (info.st_dev, info.st_ino)
        except OSError as error:
            raise ValueError("Use an existing mode-0700 object directory owned by the runtime user") from error

    @contextmanager
    def _directory(self):
        directory = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            info = os.fstat(directory)
            if (info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700
                    or self._identity not in (None, (info.st_dev, info.st_ino))):
                raise OSError("Unexpected private object directory")
            yield directory
        finally:
            os.close(directory)

    def put(self, identifier, content):
        if not isinstance(identifier, UUID) or not 1 <= len(content) <= MAX_FILE_BYTES:
            raise ValueError("Attachment identifier or size out of bounds")
        name = f"{identifier}.blob"
        try:
            with self._directory() as directory:
                # All sandbox replicas configured for this store share the directory lock and cap.
                fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
                with os.scandir(directory) as entries:
                    if sum(1 for _ in islice(entries, MAX_STORE_OBJECTS)) == MAX_STORE_OBJECTS:
                        raise MaterialError(503, "Private attachment store is full")
                descriptor = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                                     0o600, dir_fd=directory)
                try:
                    with os.fdopen(descriptor, "wb") as stored:
                        os.fchmod(stored.fileno(), 0o600)
                        stored.write(content)
                        stored.flush()
                        os.fsync(stored.fileno())
                    os.fsync(directory)
                except OSError:
                    with suppress(OSError):
                        os.unlink(name, dir_fd=directory)
                        os.fsync(directory)
                    raise
        except OSError as error:
            raise MaterialError(503, "Private attachment store unavailable") from error

    def read(self, identifier, size, digest):
        if not isinstance(identifier, UUID):
            raise ValueError("Use an attachment UUID")
        try:
            with self._directory() as directory:
                descriptor = os.open(f"{identifier}.blob", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                                     dir_fd=directory)
                with os.fdopen(descriptor, "rb") as stored:
                    info = os.fstat(stored.fileno())
                    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                            or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1
                            or not 1 <= size <= MAX_FILE_BYTES or info.st_size != size):
                        raise OSError("Unexpected private object metadata")
                    content = stored.read(size + 1)
            if len(content) != size or sha256(content).hexdigest() != digest:
                raise OSError("Private object failed integrity check")
            return content
        except OSError as error:
            raise MaterialError(503, "Private attachment store unavailable") from error
