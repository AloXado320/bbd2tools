from __future__ import annotations

import argparse
import json
import os
import re
import struct
import sys
import traceback

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from parser import read_archive_bytes, write_archive_bytes


HEX_TOKEN_RE = re.compile(r"<HEX:([0-9A-Fa-f]{2})>")


def scan_string_end_offsets(text_blob: bytes) -> list[int]:
    """Replicate j.l(int) from code.java: find 0x00 terminators while skipping 0x01/0x02 param bytes."""
    end_offsets: list[int] = []
    i = 0
    n = len(text_blob)
    while i < n:
        b = text_blob[i]
        if b in (1, 2):
            i += 2
            continue
        if b == 0:
            end_offsets.append(i + 1)
        i += 1
    return end_offsets


def decode_game_string(raw: bytes) -> str:
    """Decode UTF-8 string while preserving 0x01/0x02 control tags and raw bytes as <HEX:XX>."""
    parts: list[str] = []
    i = 0
    n = len(raw)
    while i < n:
        b = raw[i]
        if b in (1, 2):
            parts.append(f"<HEX:{b:02X}>")
            if i + 1 < n:
                parts.append(f"<HEX:{raw[i + 1]:02X}>")
                i += 2
            else:
                i += 1
            continue

        if b < 0x20 and b not in (0x09, 0x0A, 0x0D):
            parts.append(f"<HEX:{b:02X}>")
            i += 1
            continue

        for length in (4, 3, 2, 1):
            if i + length <= n:
                chunk = raw[i : i + length]
                if length > 1 and any(c in (0, 1, 2) for c in chunk):
                    continue
                try:
                    parts.append(chunk.decode("utf-8"))
                    i += length
                    break
                except UnicodeDecodeError:
                    continue
        else:
            parts.append(f"<HEX:{b:02X}>")
            i += 1

    return "".join(parts)


def encode_game_string(text: str) -> bytes:
    """Encode string back to UTF-8 bytes, restoring <HEX:XX> control tokens."""
    chunks: list[bytes] = []
    pos = 0
    for match in HEX_TOKEN_RE.finditer(text):
        if match.start() > pos:
            chunks.append(text[pos : match.start()].encode("utf-8"))
        chunks.append(bytes.fromhex(match.group(1)))
        pos = match.end()
    if pos < len(text):
        chunks.append(text[pos:].encode("utf-8"))
    return b"".join(chunks)


def decode_string_archive_bytes(raw_archive: bytes) -> tuple[list[str], bool]:
    """Decode a /s archive byte buffer into (strings, had_index_table)."""
    entries = read_archive_bytes(raw_archive)
    if len(entries) == 2:
        text_blob, index_blob = entries
        str_count = struct.unpack("<H", index_blob[:2])[0]
        end_offsets = list(struct.unpack(f"<{str_count}H", index_blob[2 : 2 + str_count * 2]))
        has_index_table = True
    elif len(entries) == 1:
        text_blob = entries[0]
        end_offsets = scan_string_end_offsets(text_blob)
        has_index_table = False
    else:
        raise ValueError(f"Expected 1 or 2 entries in /s archive, got {len(entries)}.")

    strings: list[str] = []
    start = 0
    for end in end_offsets:
        raw = text_blob[start : end - 1]
        strings.append(decode_game_string(raw))
        start = end
    return strings, has_index_table


def encode_string_archive_bytes(strings: list[str], include_index_table: bool = False) -> bytes:
    """Encode a list of strings back into a /s container archive byte buffer."""
    blob_parts: list[bytes] = []
    end_offsets: list[int] = []
    current_len = 0

    for idx, item in enumerate(strings):
        if not isinstance(item, str):
            raise ValueError(f"String at index {idx} must be a string, got {type(item).__name__}.")
        encoded = encode_game_string(item) + b"\x00"
        blob_parts.append(encoded)
        current_len += len(encoded)
        if current_len > 0xFFFF:
            raise ValueError(f"String pool exceeds 16-bit limit ({current_len} > 65535 bytes).")
        end_offsets.append(current_len)

    text_blob = b"".join(blob_parts)
    if not include_index_table:
        return write_archive_bytes([text_blob])

    index_blob = struct.pack("<H", len(strings)) + struct.pack(f"<{len(strings)}H", *end_offsets)
    return write_archive_bytes([text_blob, index_blob])


def decode_strings_file(s_archive_path: str, output_json_path: str) -> None:
    with open(s_archive_path, "rb") as f:
        strings, has_idx = decode_string_archive_bytes(f.read())
    os.makedirs(os.path.dirname(os.path.abspath(output_json_path)), exist_ok=True)
    with open(output_json_path, "w", encoding="utf-8") as out_f:
        json.dump(strings, out_f, ensure_ascii=False, indent=2)
    fmt = "2-entry (with index table)" if has_idx else "1-entry (raw pool)"
    print(f"Done: decoded {len(strings)} strings ({fmt}) to '{output_json_path}'.")


def encode_strings_file(input_json_path: str, output_s_path: str, include_index_table: bool = False) -> None:
    with open(input_json_path, "r", encoding="utf-8") as f:
        strings = json.load(f)
    if not isinstance(strings, list):
        raise ValueError("Input JSON must be an array of strings.")
    blob = encode_string_archive_bytes(strings, include_index_table=include_index_table)
    os.makedirs(os.path.dirname(os.path.abspath(output_s_path)), exist_ok=True)
    with open(output_s_path, "wb") as out_f:
        out_f.write(blob)
    print(f"Done: encoded {len(strings)} strings into '{output_s_path}' ({len(blob)} bytes).")


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="string_codec.py",
        description="Block Breaker Deluxe 2 - /s String Table Codec (Binary <-> JSON)",
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--decode", metavar="S_ARCHIVE", help="Decode a /s archive into a JSON string array.")
    group.add_argument("--encode", metavar="STRINGS_JSON", help="Encode a JSON string array into a /s archive.")
    parser.add_argument("-o", "--output", required=True, metavar="PATH", help="Output JSON or /s archive path.")
    parser.add_argument(
        "--with-index",
        action="store_true",
        help="Include a 2nd uint16 offset-table entry when encoding (default: 1-entry format).",
    )
    return parser


def main() -> None:
    parser = build_arg_parser()
    args = parser.parse_args()
    try:
        if args.decode:
            decode_strings_file(args.decode, args.output)
        elif args.encode:
            encode_strings_file(args.encode, args.output, include_index_table=args.with_index)
    except Exception as exc:
        print(f"Error: {exc}")
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
