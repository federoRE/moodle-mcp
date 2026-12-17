"""On-disk cache of course files and their extracted text.

Layout: ``<cache dir>/files/<key>.bin`` holds the original bytes,
``<key>.<name>`` holds derived data (e.g. extracted text), and ``<key>.json``
records the SHA-256 and size of every one of them. Every read re-hashes the
entry and discards it on mismatch, so a corrupted or tampered file is fetched
again instead of being served.

The key is a hash of the file's token-free URL, path, size and modification
time: when the teacher replaces a file on Moodle, the key changes and the new
version is downloaded. Least recently used entries are evicted once the cache
exceeds its size limit.

Environment: ``MOODLE_MCP_CACHE_DIR`` (default ``~/.cache/moodle-mcp``) and
``MOODLE_MCP_CACHE_MAX_MB`` (default 1024).
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from . import downloads
from .logger import logger
from .utils import getenv

CACHE_DIR_ENV = "MOODLE_MCP_CACHE_DIR"
CACHE_MAX_ENV = "MOODLE_MCP_CACHE_MAX_MB"
DEFAULT_MAX_MB = 1024
_META = ".json"
_BLOB = ".bin"

_locks_guard = threading.Lock()
_locks: dict[str, threading.Lock] = {}
_evict_lock = threading.Lock()


@dataclass(frozen=True)
class CachedFile:
    key: str
    path: Path
    metadata: downloads.CourseFile
    sha256: str
    content_type: str


def cache_dir() -> Path:
    base = getenv(CACHE_DIR_ENV) or str(Path.home() / ".cache" / "moodle-mcp")
    return Path(base).expanduser().resolve() / "files"


def max_bytes() -> int:
    raw = (getenv(CACHE_MAX_ENV) or str(DEFAULT_MAX_MB)).strip()
    try:
        value = int(raw)
    except ValueError:
        raise ValueError(f"Invalid {CACHE_MAX_ENV} {raw!r}; expected a number of MiB") from None
    if value < 1:
        raise ValueError(f"Invalid {CACHE_MAX_ENV} {value}; expected at least 1")
    return value * 1024 * 1024


def cache_key(metadata: downloads.CourseFile, fileurl: str) -> str:
    """Stable key without authentication material; changes when the file does."""
    url = urlsplit(fileurl)
    query = sorted((k, v) for k, v in parse_qsl(url.query, keep_blank_values=True)
                   if k.lower() not in {"token", "wstoken"})
    source = [url.scheme, url.netloc, url.path, query, metadata["moduleid"],
              metadata["filepath"], metadata["filename"], metadata["filesize"],
              metadata.get("timemodified", 0)]
    return hashlib.sha256(json.dumps(source).encode()).hexdigest()


def _lock(key: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(key, threading.Lock())


def _hash_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_atomic(path: Path, data: bytes) -> None:
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".cache-", delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(data)
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _read_meta(root: Path, key: str) -> dict | None:
    try:
        meta = json.loads((root / (key + _META)).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return meta if isinstance(meta, dict) and isinstance(meta.get("entries"), dict) else None


def _write_meta(root: Path, key: str, meta: dict) -> None:
    _write_atomic(root / (key + _META), json.dumps(meta, ensure_ascii=False).encode("utf-8"))


def _entry_valid(root: Path, key: str, name: str, meta: dict) -> bool:
    entry = meta["entries"].get(name)
    path = root / (key + name)
    if not isinstance(entry, dict) or not path.is_file():
        return False
    try:
        if path.stat().st_size != entry.get("size"):
            return False
        return downloads._hash_file(path) == entry.get("sha256")
    except OSError:
        return False


def _remove_key(root: Path, key: str) -> None:
    for path in root.glob(key + ".*"):
        path.unlink(missing_ok=True)


def _touch(root: Path, key: str) -> None:
    """Mark an entry as recently used for LRU eviction."""
    now = time.time()
    try:
        os.utime(root / (key + _META), (now, now))
    except OSError:
        pass


def get_file(metadata: downloads.CourseFile, fileurl: str) -> CachedFile:
    """Return a verified cached copy of a course file, downloading it if needed."""
    limit = max_bytes()
    if metadata["filesize"] and metadata["filesize"] > limit:
        raise ValueError("File is larger than the cache size limit (MOODLE_MCP_CACHE_MAX_MB)")
    root = cache_dir()
    root.mkdir(parents=True, exist_ok=True)
    key = cache_key(metadata, fileurl)
    with _lock(key):
        meta = _read_meta(root, key)
        if meta and _entry_valid(root, key, _BLOB, meta):
            _touch(root, key)
            return CachedFile(key, root / (key + _BLOB), metadata,
                              meta["entries"][_BLOB]["sha256"], meta.get("content_type", ""))
        if meta:
            logger.warning("Discarding cache entry %s: missing or hash mismatch", key[:12])
        _remove_key(root, key)
        fetched = downloads.fetch_to_temporary(metadata, fileurl, root,
                                               Path(metadata["filename"]).suffix)
        try:
            if fetched["size"] > limit:
                raise ValueError("File is larger than the cache size limit (MOODLE_MCP_CACHE_MAX_MB)")
            os.replace(fetched["temporary"], root / (key + _BLOB))
        finally:
            fetched["temporary"].unlink(missing_ok=True)
        meta = {"filename": metadata["filename"], "content_type": fetched["content_type"],
                "entries": {_BLOB: {"sha256": fetched["sha256"], "size": fetched["size"]}}}
        _write_meta(root, key, meta)
    evict(keep={key})
    return CachedFile(key, root / (key + _BLOB), metadata, fetched["sha256"],
                      fetched["content_type"])


def read_derived(key: str, name: str) -> bytes | None:
    """Return verified derived data stored next to a cached file, or None."""
    root = cache_dir()
    name = "." + name
    with _lock(key):
        meta = _read_meta(root, key)
        if not meta or not _entry_valid(root, key, name, meta):
            return None
        _touch(root, key)
        return (root / (key + name)).read_bytes()


def write_derived(key: str, name: str, data: bytes) -> None:
    """Store derived data for an existing cache entry and record its hash."""
    root = cache_dir()
    name = "." + name
    with _lock(key):
        meta = _read_meta(root, key)
        if not meta:
            return  # The source entry was evicted meanwhile; nothing to attach to.
        _write_atomic(root / (key + name), data)
        meta["entries"][name] = {"sha256": _hash_bytes(data), "size": len(data)}
        _write_meta(root, key, meta)
    evict(keep={key})


def evict(keep: set[str] = frozenset()) -> None:
    """Delete least recently used entries until the cache fits its limit."""
    root = cache_dir()
    limit = max_bytes()
    with _evict_lock:
        groups: dict[str, list[Path]] = {}
        stale_before = time.time() - 3600
        for path in root.glob("*"):
            if not path.is_file():
                continue
            if path.name.startswith("."):
                # Temporary files left behind by a crash or a killed container.
                if path.stat().st_mtime < stale_before:
                    path.unlink(missing_ok=True)
                continue
            groups.setdefault(path.name.split(".", 1)[0], []).append(path)
        sizes = {key: sum(p.stat().st_size for p in paths) for key, paths in groups.items()}
        total = sum(sizes.values())
        if total <= limit:
            return

        def last_used(key: str) -> float:
            meta = root / (key + _META)
            return meta.stat().st_mtime if meta.exists() else 0.0

        for key in sorted(groups, key=last_used):
            if total <= limit:
                break
            if key in keep:
                continue
            with _lock(key):
                _remove_key(root, key)
            total -= sizes[key]
            logger.info("Evicted cache entry %s (%d bytes)", key[:12], sizes[key])
