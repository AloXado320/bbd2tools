from __future__ import annotations

import argparse
import glob
import json
import os
import sys
from typing import Any

from parser import read_archive_bytes
from src.class_analyzer import analyze_jar_session
from src.jar_io import JarSession
from src.level_codec import decode_levels_bytes
from src.sprite_loader import BrickTilesetResolver, detect_tile_px_from_si


def inspect_jar(jar_path: str) -> dict[str, Any]:
    """Run the full analysis + decode pipeline on a single JAR and return its fingerprint."""
    try:
        session = JarSession(jar_path)
        profile = analyze_jar_session(session)

        si_name = session.resolve_name("si")
        si_entries = read_archive_bytes(session.read_file(si_name)) if si_name else None
        si1_name = session.resolve_name("si1")
        si1_entries = read_archive_bytes(session.read_file(si1_name)) if si1_name else None

        l_name = session.resolve_name("l")
        level_model = None
        resolver = None
        if l_name:
            si_tp = detect_tile_px_from_si(si_entries)
            level_model = decode_levels_bytes(
                session.read_file(l_name),
                tile_px=si_tp,
                class_profile=profile,
            )
            if si_entries:
                resolver = BrickTilesetResolver(
                    si_entries=si_entries,
                    brick_attributes=level_model.brick_attributes,
                    brick_properties=level_model.brick_properties,
                    tileset_map=level_model.tileset_map,
                    tile_px=level_model.tile_px,
                    si1_entries=si1_entries,
                    class_profile=profile,
                )

        pdict = profile.to_dict() if profile else {}
        l_lay = pdict.get("l_layout", {})
        si_lay = pdict.get("si_layout", {})
        font_lay = pdict.get("font_layout", {})
        bg_lay = pdict.get("bg_layout", {})

        return {
            "status": "OK",
            "canvas_class": pdict.get("canvas_class"),
            "sprite_class": pdict.get("sprite_class"),
            "tile_px": resolver.tile_px if resolver else (level_model.tile_px if level_model else None),
            "levels_count": len(level_model.levels) if level_model else 0,
            "subgrids_count": len(level_model.moving_subgrids) if level_model else 0,
            "tileset_index": l_lay.get("tileset_index"),
            "compact_brick_defs": resolver.compact_brick_defs if resolver else None,
            "brick_cols": list(resolver.get_brick_col_indices()) if resolver else None,
            "si_overlay_base": resolver.si_overlay_base if resolver else None,
            "si_switch_entry": resolver.si_switch_entry if resolver else None,
            "si1_base_offset": resolver._si1_base_offset if (resolver and si1_entries) else None,
            "loaded_si_count": len(si_lay.get("loaded_si_entries", [])),
            "glyph_map_entry": font_lay.get("glyph_map_entry"),
            "bg_mode": bg_lay.get("mode"),
            "bg_crop_offset": bg_lay.get("bg_crop_offset"),
        }
    except Exception as exc:
        return {"status": f"ERROR: {type(exc).__name__}: {exc}"}


def scan_folder(folder: str) -> dict[str, dict[str, Any]]:
    jar_paths = sorted(glob.glob(os.path.join(folder, "**", "*.jar"), recursive=True))
    results: dict[str, dict[str, Any]] = {}
    for path in jar_paths:
        rel = os.path.relpath(path, folder).replace("\\", "/")
        results[rel] = inspect_jar(path)
    return results


def compare_results(baseline: dict[str, Any], current: dict[str, Any]) -> int:
    all_jars = sorted(set(baseline.keys()) | set(current.keys()))
    diffs = 0
    for name in all_jars:
        if name not in baseline:
            print(f"[NEW]     {name}")
            continue
        if name not in current:
            print(f"[MISSING] {name}")
            diffs += 1
            continue

        old, new = baseline[name], current[name]
        if old == new:
            continue

        diffs += 1
        print(f"[CHANGED] {name}")
        for key in sorted(set(old.keys()) | set(new.keys())):
            if old.get(key) != new.get(key):
                print(f"    {key}: {old.get(key)!r} -> {new.get(key)!r}")

    if diffs == 0:
        print(f"ALL OK: {len(current)} JAR(s) match baseline identically.")
    else:
        print(f"\nSummary: {diffs} JAR(s) differed from baseline.")
    return diffs


def main() -> None:
    parser = argparse.ArgumentParser(description="Regression verifier for bbd2tools JAR corpus.")
    parser.add_argument("folder", nargs="?", default="jar", help="Folder containing .jar files (default: jar)")
    parser.add_argument("--save", metavar="FILE", help="Save current scan as JSON baseline.")
    parser.add_argument("--compare", metavar="FILE", help="Compare current scan against JSON baseline.")
    args = parser.parse_args()

    current = scan_folder(args.folder)
    if not current:
        print(f"No .jar files found in '{args.folder}'.")
        sys.exit(1)

    if args.save:
        with open(args.save, "w", encoding="utf-8") as f:
            json.dump(current, f, indent=2)
        ok_cnt = sum(1 for v in current.values() if v.get("status") == "OK")
        print(f"Saved baseline for {len(current)} JAR(s) ({ok_cnt} OK) to '{args.save}'.")
        return

    if args.compare:
        with open(args.compare, "r", encoding="utf-8") as f:
            baseline = json.load(f)
        diffs = compare_results(baseline, current)
        sys.exit(1 if diffs > 0 else 0)

    # Default: print compact summary table
    for name, info in current.items():
        if info["status"] != "OK":
            print(f"[ERR] {name} -> {info['status']}")
        else:
            print(
                f"[OK]  {name} | {info['tile_px']}px | lvls={info['levels_count']} "
                f"sub={info['subgrids_count']} | ov={info['si_overlay_base']} "
                f"sw={info['si_switch_entry']} | bg={info['bg_mode']}"
            )


if __name__ == "__main__":
    main()
