from __future__ import annotations

import argparse
import json
import os
import re
import struct
import sys
import traceback
from dataclasses import dataclass, field

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from parser import read_archive_bytes, write_archive_bytes, write_archive_entries


HEX_TOKEN_RE = re.compile(r"<HEX:([0-9A-Fa-f]{2})>")
CONTROL_TOKEN_RE = re.compile(r"<HEX:[0-9A-Fa-f]{2}>")


@dataclass
class StringBank:
    """Single language/string table bank inside a /s archive."""
    bank_index: int
    pool_entry_index: int
    index_entry_index: int | None
    strings: list[str]
    preview: str = ""


@dataclass
class StringArchiveModel:
    """In-memory representation of single-language or multi-language /s archives."""
    banks: list[StringBank] = field(default_factory=list)
    raw_entries: list[bytes] = field(default_factory=list)


def decode_string_bytes(raw: bytes) -> str:
    """Decode raw Gameloft string bytes into UTF-8 while preserving control codes as <HEX:XX>."""
    out: list[str] = []
    i = 0
    n = len(raw)

    while i < n:
        b = raw[i]
        # Gameloft inline control codes: 0x01 <palette_idx>, 0x02 <raw_glyph_code>
        if b in (1, 2):
            out.append(f"<HEX:{b:02X}>")
            i += 1
            if i < n:
                out.append(f"<HEX:{raw[i]:02X}>")
                i += 1
            continue

        if b == 10:
            out.append("\n")
            i += 1
            continue

        if 32 <= b <= 126:
            out.append(chr(b))
            i += 1
            continue

        # Try 2-byte / 3-byte UTF-8 sequence (accented Latin, Cyrillic, etc.)
        if (b & 0xE0) == 0xC0 and i + 1 < n and (raw[i + 1] & 0xC0) == 0x80:
            try:
                out.append(raw[i : i + 2].decode("utf-8"))
                i += 2
                continue
            except UnicodeDecodeError:
                pass
        elif (b & 0xF0) == 0xE0 and i + 2 < n and (raw[i + 1] & 0xC0) == 0x80 and (raw[i + 2] & 0xC0) == 0x80:
            try:
                out.append(raw[i : i + 3].decode("utf-8"))
                i += 3
                continue
            except UnicodeDecodeError:
                pass

        out.append(f"<HEX:{b:02X}>")
        i += 1

    return "".join(out)


def encode_string_bytes(text: str) -> bytes:
    """Inverse of decode_string_bytes: convert text with <HEX:XX> tags back to raw bytes."""
    out = bytearray()
    pos = 0
    for match in HEX_TOKEN_RE.finditer(text):
        if match.start() > pos:
            out.extend(text[pos : match.start()].encode("utf-8"))
        out.append(int(match.group(1), 16))
        pos = match.end()
    if pos < len(text):
        out.extend(text[pos:].encode("utf-8"))
    return bytes(out)


def _is_matching_index_table(pool_blob: bytes, cand_blob: bytes) -> bool:
    """Return True if cand_blob is a valid uint16 end-offset table matching pool_blob."""
    if len(cand_blob) < 4 or (len(cand_blob) % 2) != 0:
        return False
    count = struct.unpack_from("<H", cand_blob, 0)[0]
    if count <= 0 or len(cand_blob) != 2 + count * 2:
        return False

    offsets = struct.unpack_from(f"<{count}H", cand_blob, 2)
    pool_len = len(pool_blob)
    if offsets[-1] != pool_len:
        return False

    prev = 0
    for off in offsets:
        if off <= prev or off > pool_len:
            return False
        prev = off
    return True


def _decode_pool_with_index(pool_blob: bytes, idx_blob: bytes) -> list[str]:
    count = struct.unpack_from("<H", idx_blob, 0)[0]
    offsets = struct.unpack_from(f"<{count}H", idx_blob, 2)
    strings: list[str] = []
    start = 0
    for end_off in offsets:
        # Each string ends with a 0x00 byte at end_off - 1
        chunk = pool_blob[start : max(start, end_off - 1)]
        strings.append(decode_string_bytes(chunk))
        start = end_off
    return strings


def _decode_pool_null_scan(pool_blob: bytes) -> list[str]:
    """Replicate i.o(n) / h.o(n): split on 0x00 while skipping 1 argument byte after 0x01 and 0x02."""
    strings: list[str] = []
    start = 0
    i = 0
    n = len(pool_blob)

    while i < n:
        b = pool_blob[i]
        if b in (1, 2):
            i += 2
            continue
        if b == 0:
            strings.append(decode_string_bytes(pool_blob[start:i]))
            start = i + 1
        i += 1

    if start < n:
        strings.append(decode_string_bytes(pool_blob[start:n]))
    return strings


def _encode_pool_and_index(strings: list[str]) -> tuple[bytes, bytes]:
    pool = bytearray()
    offsets: list[int] = []
    for text in strings:
        pool.extend(encode_string_bytes(text))
        pool.append(0)
        if len(pool) > 0xFFFF:
            raise ValueError(f"String pool exceeds uint16 limit (65535 bytes): {len(pool)} bytes.")
        offsets.append(len(pool))

    idx_table = bytearray()
    idx_table.extend(struct.pack("<H", len(offsets)))
    if offsets:
        idx_table.extend(struct.pack(f"<{len(offsets)}H", *offsets))
    return bytes(pool), bytes(idx_table)


def _make_bank_preview(strings: list[str]) -> str:
    """Build a short human-readable snippet to help identify a language bank."""
    samples: list[str] = []
    for s in strings:
        cleaned = CONTROL_TOKEN_RE.sub("", s).replace("\n", " ").strip()
        if len(cleaned) >= 2 and any(ch.isalpha() for ch in cleaned):
            samples.append(cleaned)
            if len(samples) >= 3:
                break
    text = " / ".join(samples)
    return text[:28] + ("..." if len(text) > 28 else "")


def decode_string_archive_model(raw_s_archive: bytes) -> StringArchiveModel:
    """Decode any /s archive (1, 2, or multi-language N entries) into a StringArchiveModel."""
    entries = read_archive_bytes(raw_s_archive)
    if not entries:
        raise ValueError("Empty /s archive.")

    banks: list[StringBank] = []
    i = 0
    n = len(entries)

    while i < n:
        blob = entries[i]
        if not blob:
            i += 1
            continue

        if i + 1 < n and entries[i + 1] and _is_matching_index_table(blob, entries[i + 1]):
            strings = _decode_pool_with_index(blob, entries[i + 1])
            banks.append(
                StringBank(
                    bank_index=len(banks),
                    pool_entry_index=i,
                    index_entry_index=i + 1,
                    strings=strings,
                    preview=_make_bank_preview(strings),
                )
            )
            i += 2
        else:
            strings = _decode_pool_null_scan(blob)
            banks.append(
                StringBank(
                    bank_index=len(banks),
                    pool_entry_index=i,
                    index_entry_index=None,
                    strings=strings,
                    preview=_make_bank_preview(strings),
                )
            )
            i += 1

    return StringArchiveModel(banks=banks, raw_entries=list(entries))


def encode_string_archive_model(model: StringArchiveModel) -> bytes:
    """Serialize all StringBanks back into their original /s entry slots."""
    payloads = list(model.raw_entries)
    for bank in model.banks:
        pool_bytes, idx_bytes = _encode_pool_and_index(bank.strings)
        if 0 <= bank.pool_entry_index < len(payloads):
            payloads[bank.pool_entry_index] = pool_bytes
        if bank.index_entry_index is not None and 0 <= bank.index_entry_index < len(payloads):
            payloads[bank.index_entry_index] = idx_bytes
    return write_archive_bytes(payloads)


def decode_string_archive_bytes(raw_s_archive: bytes) -> tuple[list[str], bool]:
    """Legacy wrapper returning the first bank's (strings, has_index_table)."""
    model = decode_string_archive_model(raw_s_archive)
    if not model.banks:
        return [], False
    first = model.banks[0]
    return list(first.strings), (first.index_entry_index is not None)


def encode_string_archive_bytes(strings: list[str], include_index_table: bool = True) -> bytes:
    """Legacy wrapper encoding a single string bank."""
    pool_bytes, idx_bytes = _encode_pool_and_index(strings)
    payloads = [pool_bytes, idx_bytes] if include_index_table else [pool_bytes]
    return write_archive_bytes(payloads)


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="string_codec.py",
        description="Block Breaker Deluxe 2 - /s Multi-Language String Archive Codec (Binary <-> JSON)",
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--decode", metavar="S_ARCHIVE", help="Decode a /s archive into JSON.")
    group.add_argument("--encode", metavar="JSON_FILE", help="Compile a JSON file back into /s.")
    parser.add_argument("-o", "--output", required=True, metavar="PATH", help="Output path.")
    args = parser.parse_args()

    try:
        if args.decode:
            with open(args.decode, "rb") as f:
                model = decode_string_archive_model(f.read())
            payload = {
                "entry_count": len(model.raw_entries),
                "banks": [
                    {
                        "bank_index": b.bank_index,
                        "pool_entry_index": b.pool_entry_index,
                        "index_entry_index": b.index_entry_index,
                        "strings": b.strings,
                    }
                    for b in model.banks
                ],
            }
            with open(args.output, "w", encoding="utf-8") as out_f:
                json.dump(payload, out_f, ensure_ascii=False, indent=2)
            print(f"Done: decoded {len(model.banks)} string bank(s) to '{args.output}'.")

        elif args.encode:
            with open(args.encode, "r", encoding="utf-8") as in_f:
                loaded = json.load(in_f)

            if isinstance(loaded, list):
                raw = encode_string_archive_bytes(loaded, include_index_table=True)
                with open(args.output, "wb") as out_f:
                    out_f.write(raw)
                print(f"Done: compiled {len(loaded)} strings into '{args.output}' ({len(raw)} bytes).")
            elif isinstance(loaded, dict) and "banks" in loaded:
                entry_count = int(loaded.get("entry_count", 0))
                banks: list[StringBank] = []
                for item in loaded["banks"]:
                    p_idx = int(item["pool_entry_index"])
                    i_idx = item.get("index_entry_index")
                    entry_count = max(entry_count, p_idx + 1, (int(i_idx) + 1) if i_idx is not None else 0)
                    banks.append(
                        StringBank(
                            bank_index=int(item.get("bank_index", len(banks))),
                            pool_entry_index=p_idx,
                            index_entry_index=int(i_idx) if i_idx is not None else None,
                            strings=[str(s) for s in item["strings"]],
                        )
                    )
                model = StringArchiveModel(banks=banks, raw_entries=[b""] * entry_count)
                payloads = read_archive_bytes(encode_string_archive_model(model))
                total = write_archive_entries(args.output, payloads)
                print(f"Done: compiled {len(banks)} bank(s) into '{args.output}' ({total} bytes).")
            else:
                raise ValueError("Unsupported JSON structure for string_codec.")
    except Exception as exc:
        print(f"Error: {exc}")
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
