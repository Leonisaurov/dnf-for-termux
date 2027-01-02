"""Minimal bounded reader for RPM lead and header indexes used by audits.

The reader intentionally does not parse payload cpio/compression or authenticate
signatures. For release decisions use the native RPM verifier plus this reader
only after the exact RPM SHA-256 has been bound to a trusted manifest.
"""
from __future__ import annotations

from pathlib import Path
import struct


RPM_HEADER_MAGIC = b"\x8e\xad\xe8\x01\x00\x00\x00\x00"
MAX_HEADER_ENTRIES = 100_000
MAX_HEADER_STORE = 128 * 1024 * 1024


class RPMHeaderError(ValueError):
    pass


def _header(data: bytes, offset: int) -> tuple[dict[int, tuple[int, int, int, int]], bytes, int]:
    if offset < 0 or data[offset:offset + 8] != RPM_HEADER_MAGIC:
        raise RPMHeaderError(f"invalid RPM header magic at offset {offset}")
    if offset + 16 > len(data):
        raise RPMHeaderError("truncated RPM header prefix")
    entries, store_size = struct.unpack_from(">II", data, offset + 8)
    if entries > MAX_HEADER_ENTRIES or store_size > MAX_HEADER_STORE:
        raise RPMHeaderError("RPM header exceeds bounded parser limits")
    table_start = offset + 16
    store_start = table_start + entries * 16
    end = store_start + store_size
    if end > len(data):
        raise RPMHeaderError("truncated RPM header index or store")
    index = {}
    for number in range(entries):
        tag, kind, item_offset, count = struct.unpack_from(">IIII", data, table_start + number * 16)
        if item_offset > store_size:
            raise RPMHeaderError(f"RPM header tag {tag} points outside its store")
        if tag in index:
            raise RPMHeaderError(f"duplicate RPM header tag {tag}")
        index[tag] = (kind, item_offset, count, store_size)
    return index, data[store_start:end], end


def _strings(index: dict[int, tuple[int, int, int, int]], store: bytes, tag: int) -> list[str]:
    record = index.get(tag)
    if record is None:
        return []
    kind, offset, count, _ = record
    if kind not in (6, 8, 9):
        raise RPMHeaderError(f"RPM header tag {tag} is not string data (type {kind})")
    if offset >= len(store) and count:
        raise RPMHeaderError(f"RPM header string tag {tag} starts outside its store")
    if kind != 6 and count > len(store) - offset:
        raise RPMHeaderError(f"RPM header string tag {tag} count exceeds its store")
    result = []
    cursor = offset
    for _ in range(1 if kind == 6 else count):
        end = store.find(b"\x00", cursor)
        if end < 0:
            raise RPMHeaderError(f"RPM header string tag {tag} is unterminated")
        result.append(store[cursor:end].decode("utf-8", errors="strict"))
        cursor = end + 1
    return result


def _ints(index: dict[int, tuple[int, int, int, int]], store: bytes, tag: int) -> list[int]:
    record = index.get(tag)
    if record is None:
        return []
    kind, offset, count, _ = record
    sizes = {3: 2, 4: 4, 5: 8}
    if kind not in sizes:
        raise RPMHeaderError(f"RPM header tag {tag} is not integer data (type {kind})")
    size = sizes[kind]
    if count > len(store) // size:
        raise RPMHeaderError(f"RPM header integer tag {tag} count exceeds its store")
    end = offset + count * size
    if end > len(store):
        raise RPMHeaderError(f"RPM header integer tag {tag} is truncated")
    code = {2: "H", 4: "I", 8: "Q"}[size]
    return list(struct.unpack(f">{count}{code}", store[offset:end]))


def read_rpm_header(path: Path) -> dict:
    data = path.read_bytes()
    if len(data) < 112 or data[:4] != b"\xed\xab\xee\xdb":
        raise RPMHeaderError("not an RPM file or truncated RPM lead")
    _sig_index, _sig_store, sig_end = _header(data, 96)
    main_offset = (sig_end + 7) & ~7
    index, store, _end = _header(data, main_offset)
    names = _strings(index, store, 1049)
    versions = _strings(index, store, 1050)
    flags = _ints(index, store, 1048)
    provides = _strings(index, store, 1047)
    provide_versions = _strings(index, store, 1113)
    provide_flags = _ints(index, store, 1112)
    requires = []
    for number, name in enumerate(names):
        requires.append({"name": name,
                         "version": versions[number] if number < len(versions) else "",
                         "flags": flags[number] if number < len(flags) else 0})
    provided = []
    for number, name in enumerate(provides):
        provided.append({"name": name,
                         "version": provide_versions[number] if number < len(provide_versions) else "",
                         "flags": provide_flags[number] if number < len(provide_flags) else 0})
    return {
        "name": (_strings(index, store, 1000) or [""])[0],
        "version": (_strings(index, store, 1001) or [""])[0],
        "release": (_strings(index, store, 1002) or [""])[0],
        "architecture": (_strings(index, store, 1022) or [""])[0],
        "requires": requires,
        "provides": provided,
    }
