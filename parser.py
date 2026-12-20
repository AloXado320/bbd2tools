from __future__ import annotations

import argparse
import json
import os
import struct
import sys
import traceback
import zipfile


MANIFEST_FILENAME = "manifest.json"
JAR_MANIFEST_FILENAME = "jar_manifest.json"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

# Contenedores conocidos (solo para ordenar la salida; el escaneo autodetecta cualquier otro)
KNOWN_ARCHIVES: tuple[str, ...] = (
    "/l",
    "/s",
    "/snd",
    "/d1",
    "/d2",
    "/df",
    "/si",
    "/si1",
    "/si2",
    "/sm",
    "/sm1",
    "/smg",
    "/smap1",
    "/smap2",
    "/sb",
    "/sl",
    "/bg",
)


def detect_extension(data: bytes) -> str:
    """Detect common media headers; fallback to .bin for proprietary Gameloft data."""
    if data.startswith(b"MThd"):
        return ".mid"
    if data.startswith(b"RIFF"):
        return ".wav"
    if data.startswith(b"#!AMR"):
        return ".amr"
    if data.startswith(PNG_SIGNATURE):
        return ".png"
    return ".bin"


def read_archive_bytes(raw: bytes) -> list[bytes]:
    """Parse an in-memory Gameloft container archive into its list of entry payloads."""
    total_size = len(raw)
    if total_size < 2:
        raise ValueError("Archive buffer is too small to contain a valid header.")

    num_offsets = struct.unpack("<H", raw[:2])[0]
    header_size = 2 + (num_offsets * 4)

    if num_offsets < 2 or total_size < header_size:
        raise ValueError(f"Invalid offset table (count={num_offsets}, size={total_size}).")

    offsets = struct.unpack(f"<{num_offsets}I", raw[2:header_size])
    entries: list[bytes] = []

    for idx in range(num_offsets - 1):
        rel_start = offsets[idx]
        rel_end = offsets[idx + 1]
        size = rel_end - rel_start

        if size < 0:
            raise ValueError(f"Negative entry size at index {idx}: {rel_start} -> {rel_end}")

        abs_start = header_size + rel_start
        abs_end = header_size + rel_end
        if abs_end > total_size:
            raise ValueError(f"Entry {idx} exceeds archive bounds ({hex(abs_start)}..{hex(abs_end)}).")

        entries.append(raw[abs_start:abs_end] if size > 0 else b"")

    return entries


def write_archive_bytes(payloads: list[bytes]) -> bytes:
    """Serialize a list of payloads into a Gameloft container archive byte buffer."""
    num_entries = len(payloads)
    num_offsets = num_entries + 1
    offsets: list[int] = [0]
    current_offset = 0

    for data in payloads:
        current_offset += len(data)
        offsets.append(current_offset)

    out = bytearray()
    out.extend(struct.pack("<H", num_offsets))
    out.extend(struct.pack(f"<{num_offsets}I", *offsets))
    for data in payloads:
        out.extend(data)
    return bytes(out)


def read_archive_entries(archive_path: str) -> list[bytes]:
    """Read a Gameloft container archive file from disk."""
    with open(archive_path, "rb") as f:
        return read_archive_bytes(f.read())


def write_archive_entries(output_archive: str, payloads: list[bytes]) -> int:
    """Write payloads into a Gameloft container archive file on disk."""
    blob = write_archive_bytes(payloads)
    parent_dir = os.path.dirname(os.path.abspath(output_archive))
    if parent_dir:
        os.makedirs(parent_dir, exist_ok=True)
    with open(output_archive, "wb") as out_f:
        out_f.write(blob)
    return len(blob)


def is_gameloft_archive(raw: bytes) -> bool:
    """Return True if raw bytes look like a valid Gameloft offset-table archive."""
    if len(raw) < 10 or raw.startswith(PNG_SIGNATURE):
        return False
    try:
        entries = read_archive_bytes(raw)
        return len(entries) > 0
    except Exception:
        return False


def discover_jar_archives(jar_path: str) -> list[str]:
    """List logical archive names (e.g. '/l', '/si', '/smg') found inside a Gameloft JAR."""
    found: list[str] = []
    seen: set[str] = set()
    with zipfile.ZipFile(jar_path, "r") as zf:
        names = zf.namelist()
        by_logical = {"/" + n.lstrip("/").lower(): n for n in names if not n.endswith("/")}

        for logical in KNOWN_ARCHIVES:
            actual = by_logical.get(logical.lower())
            if actual is None:
                continue
            raw = zf.read(actual)
            if is_gameloft_archive(raw):
                found.append("/" + actual.lstrip("/"))
                seen.add(actual)

        for name in names:
            if name.endswith("/") or name in seen:
                continue
            if name.lower().endswith((".class", ".png", ".mf", ".sf", ".rsa", ".dsa")):
                continue
            raw = zf.read(name)
            if is_gameloft_archive(raw):
                found.append("/" + name.lstrip("/"))
                seen.add(name)
    return found


def extract_archive(archive_path: str, output_dir: str | None = None) -> None:
    """Extract a single container archive into individual files + manifest.json."""
    entries = read_archive_entries(archive_path)

    if output_dir is None:
        output_dir = f"{os.path.splitext(archive_path)[0]}_extracted"
    os.makedirs(output_dir, exist_ok=True)

    num_entries = len(entries)
    pad_width = max(2, len(str(max(0, num_entries - 1))))
    file_list: list[str | None] = []
    extracted_count = 0

    for idx, entry_data in enumerate(entries):
        size = len(entry_data)
        if size == 0:
            file_list.append(None)
            print(f"[{idx:0{pad_width}d}] Empty placeholder (null)")
            continue

        ext = detect_extension(entry_data)
        out_name = f"entry_{idx:0{pad_width}d}{ext}"
        out_path = os.path.join(output_dir, out_name)
        with open(out_path, "wb") as out_f:
            out_f.write(entry_data)

        file_list.append(out_name)
        extracted_count += 1
        print(f"[{idx:0{pad_width}d}] Extracted: {out_name} ({size} bytes)")

    manifest_path = os.path.join(output_dir, MANIFEST_FILENAME)
    with open(manifest_path, "w", encoding="utf-8") as mf:
        json.dump(file_list, mf, indent=2)

    print(f"\nDone: {extracted_count} non-empty files extracted to '{output_dir}'.")
    print(f"File list saved to '{manifest_path}'.")


def extract_jar(jar_path: str, output_dir: str | None = None) -> None:
    """Extract all Gameloft container archives and standalone PNGs from a .jar file."""
    if not os.path.isfile(jar_path):
        raise FileNotFoundError(f"JAR file not found: '{jar_path}'")

    if output_dir is None:
        output_dir = f"{os.path.splitext(jar_path)[0]}_extracted"
    os.makedirs(output_dir, exist_ok=True)

    archives_dir = os.path.join(output_dir, "archives")
    images_dir = os.path.join(output_dir, "images")
    os.makedirs(archives_dir, exist_ok=True)
    os.makedirs(images_dir, exist_ok=True)

    jar_manifest: dict[str, object] = {
        "source_jar": os.path.basename(jar_path),
        "archives": [],
        "images": [],
    }

    with zipfile.ZipFile(jar_path, "r") as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            name = info.filename
            low = name.lower()
            if low.endswith((".class", ".mf", ".sf", ".rsa", ".dsa")):
                continue
            raw = zf.read(name)

            if raw.startswith(PNG_SIGNATURE):
                rel = name.lstrip("/")
                if not rel.lower().endswith(".png"):
                    rel += ".png"
                target = os.path.join(images_dir, rel)
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with open(target, "wb") as f:
                    f.write(raw)
                jar_manifest["images"].append({"jar_name": name, "file": os.path.join("images", rel)})
                print(f"[PNG] {name} -> {rel} ({len(raw)} bytes)")
                continue

            if is_gameloft_archive(raw):
                clean = name.lstrip("/")
                entries = read_archive_bytes(raw)
                sub_dir = os.path.join(archives_dir, clean)
                os.makedirs(sub_dir, exist_ok=True)

                pad = max(2, len(str(max(0, len(entries) - 1))))
                flist: list[str | None] = []
                for idx, blob in enumerate(entries):
                    if not blob:
                        flist.append(None)
                        continue
                    ext = detect_extension(blob)
                    fname = f"entry_{idx:0{pad}d}{ext}"
                    with open(os.path.join(sub_dir, fname), "wb") as ef:
                        ef.write(blob)
                    flist.append(fname)

                with open(os.path.join(sub_dir, MANIFEST_FILENAME), "w", encoding="utf-8") as mf:
                    json.dump(flist, mf, indent=2)

                jar_manifest["archives"].append({
                    "jar_name": name,
                    "dir": os.path.join("archives", clean),
                    "count": len(entries),
                })
                print(f"[ARC] /{clean} -> {len(entries)} entries")

    mf_path = os.path.join(output_dir, JAR_MANIFEST_FILENAME)
    with open(mf_path, "w", encoding="utf-8") as f:
        json.dump(jar_manifest, f, indent=2)

    print(
        f"\nDone: extracted {len(jar_manifest['archives'])} archives and "
        f"{len(jar_manifest['images'])} PNGs to '{output_dir}'."
    )


def pack_archive(input_target: str, output_archive: str) -> None:
    """Repack an extracted folder or manifest.json array into a Gameloft container archive."""
    if os.path.isdir(input_target):
        base_dir = input_target
        manifest_path = os.path.join(base_dir, MANIFEST_FILENAME)
    elif os.path.isfile(input_target):
        manifest_path = input_target
        base_dir = os.path.dirname(os.path.abspath(manifest_path))
    else:
        raise FileNotFoundError(f"Directory or manifest not found: '{input_target}'")

    if not os.path.isfile(manifest_path):
        raise FileNotFoundError(f"Manifest file not found: '{manifest_path}'")

    with open(manifest_path, "r", encoding="utf-8") as mf:
        items = json.load(mf)

    if not isinstance(items, list) or not items:
        raise ValueError(f"'{manifest_path}' must contain a non-empty JSON array.")

    payloads: list[bytes] = []
    for idx, entry in enumerate(items):
        if entry is None or entry == "":
            payloads.append(b"")
            continue

        if not isinstance(entry, str):
            raise ValueError(f"Invalid entry at index {idx}: expected filename string or null.")

        file_path = entry if os.path.isabs(entry) else os.path.join(base_dir, entry)
        if not os.path.isfile(file_path):
            raise FileNotFoundError(f"Missing file for index {idx}: '{file_path}'")

        with open(file_path, "rb") as entry_f:
            payloads.append(entry_f.read())

    total_size = write_archive_entries(output_archive, payloads)
    print(f"Done: packed {len(payloads)} entries into '{output_archive}' ({total_size} bytes).")


def list_jar_contents(jar_path: str) -> None:
    """List detected Gameloft archives and entry counts inside a .jar file."""
    archives = discover_jar_archives(jar_path)
    with zipfile.ZipFile(jar_path, "r") as zf:
        for logical in archives:
            name = logical.lstrip("/")
            if name not in zf.namelist():
                name = logical
            raw = zf.read(name)
            entries = read_archive_bytes(raw)
            non_empty = sum(1 for e in entries if e)
            print(f"{logical:8s}  {len(entries):3d} entries ({non_empty:3d} active)  {len(raw):7d} bytes")


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="parser.py",
        description="Universal Gameloft Container Archive & JAR Extractor/Repacker (BBD1, BBD2, etc.)",
    )
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--extract", metavar="ARCHIVE", help="Extract a single container archive to files + manifest.json.")
    action.add_argument("--extract-jar", metavar="JAR", help="Extract all Gameloft archives and root PNGs from a .jar.")
    action.add_argument("--list-jar", metavar="JAR", help="List detected Gameloft container archives inside a .jar.")
    action.add_argument("--pack", metavar="INPUT", help="Pack a directory or manifest.json into an archive.")
    parser.add_argument("-o", "--output", metavar="PATH", help="Output directory (extract/extract-jar) or archive file (pack).")
    return parser


def main() -> None:
    parser = build_arg_parser()
    args = parser.parse_args()
    try:
        if args.extract:
            extract_archive(args.extract, args.output)
        elif args.extract_jar:
            extract_jar(args.extract_jar, args.output)
        elif args.list_jar:
            list_jar_contents(args.list_jar)
        elif args.pack:
            if not args.output:
                parser.error("--pack requires -o / --output <output_archive>.")
            pack_archive(args.pack, args.output)
    except Exception as exc:
        print(f"Error: {exc}")
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
