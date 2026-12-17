from __future__ import annotations

import argparse
import json
import os
import struct
import sys
import traceback
from dataclasses import dataclass, field
from typing import Any

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from parser import read_archive_bytes, write_archive_bytes, write_archive_entries


LEVELS_MANIFEST = "levels_manifest.json"
CAMPAIGN_START_INDEX = 2
CAMPAIGN_LEVEL_COUNT = 64  # Standard 8 worlds x 8 stages
TILESET_MAP_INDEX = 67
MOVING_SUBGRID_START = 68  # Standard /l[68..86]; N80 uses /l[60..78]
MOVING_SUBGRID_END = 87    # Exclusive

EXTRA_MODE_OFFSETS: dict[int, str] = {
    0: "Survival / Time Attack / Speed",
    1: "Duel - Outer Strips (6-row pairs)",
    2: "Duel - Center Strips (3-row strips)",
    3: "Brick Rush - Row Pool",
}

EXTRA_MODE_NAMES: dict[int, str] = {87 + k: v for k, v in EXTRA_MODE_OFFSETS.items()}

POWERUP_NAMES: dict[int, str] = {
    1: "Extra Life (+1UP)",
    2: "Ball Speed Up",
    3: "Ball Slow Down",
    4: "Expand Paddle",
    5: "Shrink Paddle",
    6: "Multi-Ball",
    7: "Twin Helper Paddle",
    8: "Bonus Points",
    9: "Magnet / Catch",
    10: "Safety Floor Shield",
    11: "Laser Cannons",
    12: "Power Shield",
    13: "Guided Missile",
    14: "Fireball (Thru-Brick)",
    15: "Mega Ball",
    16: "Ball Mod 128",
    17: "Split Balls",
    18: "Ball Mod 256",
    19: "Boss Minigame Trigger",
    20: "Auto Turret",
    21: "Ball Mod 32",
    22: "Ball Mod 1",
    23: "Ball Mod 2",
    24: "Ball Mod 4",
    25: "Ball Mod 16",
    26: "Phase Ball",
    27: "Reverse Controls",
    28: "Ball Mod 64",
    29: "Freeze Paddle",
    30: "Electric Stun",
    31: "Slow Paddle",
    32: "Extra Time (+10s)",
    51: "Secret Star",
}


@dataclass
class LevelArchiveModel:
    """In-memory representation of a complete /l archive (91-entry, 83-entry, and SGHE250i Lite layouts)."""
    brick_attributes: list[dict[str, int]]
    brick_properties: list[dict[str, Any]]
    levels: list[dict[str, Any]]
    tileset_map: dict[str, Any] | None
    moving_subgrids: dict[int, dict[str, Any]] = field(default_factory=dict)
    extra_modes: dict[int, dict[str, Any]] = field(default_factory=dict)
    raw_entries: list[bytes] = field(default_factory=list)
    tile_px: int = 10
    campaign_start: int = CAMPAIGN_START_INDEX
    tileset_index: int = TILESET_MAP_INDEX
    subgrid_start: int = MOVING_SUBGRID_START
    extra_mode_start: int = MOVING_SUBGRID_END
    stages_per_world: int = 8


def _is_plain_grid_entry(raw: bytes) -> bool:
    return len(raw) >= 4 and raw[0] > 0 and raw[1] > 0 and len(raw) == 4 + raw[0] * raw[1]


def detect_l_archive_layout(entries: list[bytes], class_profile: Any | None = None) -> dict[str, Any]:
    """Auto-detect /l entry indices (standard 91-entry, N80 83-entry, and SGHE250i Lite layouts)."""
    n = len(entries)

    if (
        class_profile is not None
        and getattr(class_profile, "l_campaign_start", None) is not None
        and getattr(class_profile, "l_tileset_index", None) is not None
    ):
        c_start = int(class_profile.l_campaign_start)
        ts_idx = int(class_profile.l_tileset_index)
        has_sub = bool(getattr(class_profile, "l_has_subgrids", False))
        sub_start = int(class_profile.l_subgrid_start) if (has_sub and class_profile.l_subgrid_start is not None) else (ts_idx + 1)
        extras = list(getattr(class_profile, "l_extra_mode_entries", []))
        extra_start = min(extras) if extras else (sub_start + 19 if has_sub else n)
        sub_end = extra_start if has_sub else sub_start
        spw = int(class_profile.l_stages_per_world) if getattr(class_profile, "l_stages_per_world", None) in (7, 8) else (7 if ts_idx <= 60 or c_start > 2 else 8)
        c_end = (c_start + CAMPAIGN_LEVEL_COUNT) if (spw == 8 and ts_idx == TILESET_MAP_INDEX and c_start == 2) else ts_idx
        if 0 <= ts_idx < n and 0 <= c_start < ts_idx:
            return {
                "campaign_start": c_start,
                "campaign_end": c_end,
                "tileset_index": ts_idx,
                "subgrid_start": sub_start,
                "subgrid_end": min(n, sub_end),
                "extra_mode_start": extra_start,
                "extra_mode_entries": sorted(int(e) for e in extras if 0 <= int(e) < n),
                "stages_per_world": spw,
            }

    # Lite 128x160 layout (e.g. sghe250i): /l[2] is a tag-11 config table, levels start at /l[13], tileset at /l[80]
    if (
        n > 80
        and len(entries[2]) >= 2
        and entries[2][0] == 11
        and entries[2][1] <= 8
        and len(entries[80]) >= 4
        and entries[80][0] > 0
        and entries[80][1] > 0
        and len(entries[80]) >= 4 + entries[80][0] * entries[80][1]
    ):
        return {
            "campaign_start": 13,
            "campaign_end": 80,
            "tileset_index": 80,
            "subgrid_start": 81,
            "subgrid_end": 81,
            "extra_mode_start": n,
            "stages_per_world": 7,
        }

    cand_tileset = n - 24  # 1 tileset + 19 moving sub-grids + 4 extra modes = 24 tail entries

    if cand_tileset >= 10 and _is_plain_grid_entry(entries[cand_tileset]):
        tileset_idx = cand_tileset
    elif n > TILESET_MAP_INDEX and _is_plain_grid_entry(entries[TILESET_MAP_INDEX]):
        tileset_idx = TILESET_MAP_INDEX
    else:
        tileset_idx = min(TILESET_MAP_INDEX, max(2, cand_tileset))

    stages_per_world = 7 if tileset_idx <= 60 else 8
    if stages_per_world == 8 and tileset_idx == TILESET_MAP_INDEX:
        campaign_end = CAMPAIGN_START_INDEX + CAMPAIGN_LEVEL_COUNT  # 66 (entries 2..65; entry 66 unused)
    else:
        campaign_end = tileset_idx  # e.g. N80: entries 2..58 (levels 0..56)

    subgrid_start = tileset_idx + 1
    extra_mode_start = tileset_idx + 20
    return {
        "campaign_start": CAMPAIGN_START_INDEX,
        "campaign_end": campaign_end,
        "tileset_index": tileset_idx,
        "subgrid_start": subgrid_start,
        "subgrid_end": extra_mode_start,
        "extra_mode_start": extra_mode_start,
        "stages_per_world": stages_per_world,
    }


def decode_tile_byte(raw_byte: int) -> int:
    """Replicate a(byte): 0xFF -> 0 (empty), 0x00..0xFE -> 1..255."""
    return 0 if raw_byte == 0xFF else ((raw_byte + 1) & 0xFF)


def encode_tile_value(tile_id: int) -> int:
    """Inverse of a(byte): 0 -> 0xFF (empty), 1..255 -> 0x00..0xFE."""
    if tile_id == 0:
        return 0xFF
    if 1 <= tile_id <= 255:
        return (tile_id - 1) & 0xFF
    raise ValueError(f"Tile ID out of range (0..255): {tile_id}")


def decode_grid(raw: bytes, width: int, height: int) -> list[list[int]]:
    if len(raw) != width * height:
        raise ValueError(f"Grid buffer size mismatch: expected {width * height}, got {len(raw)}.")
    return [
        [decode_tile_byte(raw[y * width + x]) for x in range(width)]
        for y in range(height)
    ]


def encode_grid(grid: list[list[int]], width: int, height: int) -> bytes:
    if len(grid) != height:
        raise ValueError(f"Grid height mismatch: expected {height}, got {len(grid)}.")
    out = bytearray(width * height)
    for y in range(height):
        row = grid[y]
        if len(row) != width:
            raise ValueError(f"Grid row {y} width mismatch: expected {width}, got {len(row)}.")
        for x in range(width):
            out[y * width + x] = encode_tile_value(int(row[x]))
    return bytes(out)


def decode_brick_attributes(raw: bytes) -> list[dict[str, int]]:
    return [
        {
            "tile_id": idx + 1,
            "raw_byte": val,
            "material_type": val & 0x0F,
            "shape_variant": (val >> 4) & 0x0F,
        }
        for idx, val in enumerate(raw)
    ]


def encode_brick_attributes(attrs: list[dict[str, int]]) -> bytes:
    out = bytearray(len(attrs))
    for idx, item in enumerate(attrs):
        if "raw_byte" in item:
            out[idx] = int(item["raw_byte"]) & 0xFF
        else:
            out[idx] = ((int(item["shape_variant"]) & 0x0F) << 4) | (int(item["material_type"]) & 0x0F)
    return bytes(out)


def decode_brick_properties(raw: bytes) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    pos = 0
    n = len(raw)
    while pos < n:
        tag = raw[pos]
        pos += 1
        prefix: list[int] = []
        if tag == 9:
            prefix = list(struct.unpack("<2H", raw[pos : pos + 4]))
            pos += 4
        count = raw[pos]
        pos += 1
        val_count = max(0, count - 2) if tag == 9 else count
        byte_len = val_count * 2
        values = list(struct.unpack(f"<{val_count}h", raw[pos : pos + byte_len])) if val_count > 0 else []
        pos += byte_len
        rec: dict[str, Any] = {"tag": tag, "count": count, "values": values}
        if prefix:
            rec["prefix"] = prefix
        records.append(rec)
    return records


def encode_brick_properties(records: list[dict[str, Any]]) -> bytes:
    out = bytearray()
    for rec in records:
        tag = int(rec["tag"]) & 0xFF
        count = int(rec["count"]) & 0xFF
        values = [int(v) for v in rec.get("values", [])]
        out.append(tag)
        if tag == 9:
            prefix = [int(p) for p in rec.get("prefix", [0, 0])]
            out.extend(struct.pack("<2H", *prefix[:2]))
        out.append(count)
        if values:
            out.extend(struct.pack(f"<{len(values)}h", *values))
    return bytes(out)


def decode_event_stream(raw: bytes, tile_px: int = 10) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    pos = 0
    n = len(raw)
    tp = max(1, int(tile_px))

    while pos < n:
        opcode = raw[pos]
        if opcode in (20, 21) and pos + 9 <= n:
            unk1 = raw[pos + 1]
            raw_x, raw_y = struct.unpack("<2h", raw[pos + 2 : pos + 6])
            unk2 = raw[pos + 6]
            raw_id = struct.unpack("<H", raw[pos + 7 : pos + 9])[0]
            item_id = raw_id + 1 + (50 if opcode == 21 else 0)
            events.append({
                "type": "star" if opcode == 21 else "powerup",
                "opcode": opcode,
                "x": raw_x // tp,
                "y": raw_y // tp,
                "raw_x": raw_x,
                "raw_y": raw_y,
                "item_id": item_id,
                "unk1": unk1,
                "unk2": unk2,
            })
            pos += 9

        elif opcode == 30 and pos + 11 <= n:
            unk1 = raw[pos + 1]
            raw_x, raw_y = struct.unpack("<2h", raw[pos + 2 : pos + 6])
            unk_mid = list(raw[pos + 6 : pos + 9])
            param = struct.unpack("<H", raw[pos + 9 : pos + 11])[0]
            events.append({
                "type": "boss_spawn",
                "opcode": 30,
                "x": raw_x,
                "y": raw_y,
                "param": param,
                "unk1": unk1,
                "unk_mid": unk_mid,
            })
            pos += 11

        elif opcode == 22 and pos + 25 <= n:
            unk1 = raw[pos + 1]
            x, y = struct.unpack("<2H", raw[pos + 2 : pos + 6])
            unk2 = raw[pos + 6]
            params = list(struct.unpack("<9H", raw[pos + 7 : pos + 25]))
            events.append({
                "type": "moving_group",
                "opcode": 22,
                "x": x,
                "y": y,
                "unk1": unk1,
                "unk2": unk2,
                "params": params,
            })
            pos += 25

        elif opcode == 31 and pos + 25 <= n:
            unk1 = raw[pos + 1]
            raw_x, raw_y = struct.unpack("<2h", raw[pos + 2 : pos + 6])
            unk2 = raw[pos + 6]
            params = list(struct.unpack("<9H", raw[pos + 7 : pos + 25]))
            events.append({
                "type": "minigame_config",
                "opcode": 31,
                "x": raw_x,
                "y": raw_y,
                "unk1": unk1,
                "unk2": unk2,
                "params": params,
            })
            pos += 25

        elif opcode == 32 and pos + 17 <= n:
            header = list(raw[pos + 1 : pos + 7])
            params = list(struct.unpack("<5H", raw[pos + 7 : pos + 17]))
            events.append({
                "type": "rush_config",
                "opcode": 32,
                "header": header,
                "params": params,
            })
            pos += 17

        elif opcode == 33 and pos + 15 <= n:
            header = list(raw[pos + 1 : pos + 7])
            params = list(struct.unpack("<4H", raw[pos + 7 : pos + 15]))
            events.append({
                "type": "speed_config",
                "opcode": 33,
                "header": header,
                "params": params,
            })
            pos += 15

        elif opcode == 8 and pos + 2 <= n:
            count = raw[pos + 1]
            byte_len = 2 + count * 2
            if pos + byte_len > n:
                events.append({"type": "raw_tail", "hex": raw[pos:].hex()})
                break
            waypoints = list(struct.unpack(f"<{count}h", raw[pos + 2 : pos + byte_len])) if count > 0 else []
            events.append({
                "type": "waypoint_path",
                "opcode": 8,
                "values": waypoints,
            })
            pos += byte_len

        elif opcode == 1 and pos + 3 <= n:
            events.append({
                "type": "control_marker",
                "opcode": 1,
                "args": [raw[pos + 1], raw[pos + 2]],
            })
            pos += 3

        else:
            events.append({"type": "raw_tail", "hex": raw[pos:].hex()})
            break

    return events


def encode_event_stream(events: list[dict[str, Any]], tile_px: int = 10) -> bytes:
    out = bytearray()
    tp = max(1, int(tile_px))
    for ev in events:
        ev_type = ev.get("type")
        if ev_type in ("powerup", "star"):
            is_star = ev_type == "star"
            opcode = 21 if is_star else 20
            unk1 = int(ev.get("unk1", 7)) & 0xFF
            unk2 = int(ev.get("unk2", 0)) & 0xFF
            raw_x = int(ev["x"]) * tp if "x" in ev else int(ev.get("raw_x", 0))
            raw_y = int(ev["y"]) * tp if "y" in ev else int(ev.get("raw_y", 0))
            item_id = int(ev["item_id"])
            raw_id = item_id - (51 if is_star else 1)
            if raw_id < 0:
                raise ValueError(f"Invalid item_id {item_id} for {ev_type}.")
            out.append(opcode)
            out.append(unk1)
            out.extend(struct.pack("<2h", raw_x, raw_y))
            out.append(unk2)
            out.extend(struct.pack("<H", raw_id))

        elif ev_type == "boss_spawn":
            out.append(30)
            out.append(int(ev.get("unk1", 0)) & 0xFF)
            out.extend(struct.pack("<2h", int(ev["x"]), int(ev["y"])))
            unk_mid = [int(b) & 0xFF for b in ev.get("unk_mid", [0, 0, 0])]
            out.extend(bytes(unk_mid[:3]))
            out.extend(struct.pack("<H", int(ev["param"])))

        elif ev_type == "moving_group":
            out.append(22)
            out.append(int(ev.get("unk1", 0)) & 0xFF)
            out.extend(struct.pack("<2H", int(ev["x"]), int(ev["y"])))
            out.append(int(ev.get("unk2", 0)) & 0xFF)
            params = [int(p) & 0xFFFF for p in ev["params"]]
            out.extend(struct.pack("<9H", *params[:9]))

        elif ev_type == "minigame_config":
            out.append(31)
            out.append(int(ev.get("unk1", 0)) & 0xFF)
            out.extend(struct.pack("<2h", int(ev["x"]), int(ev["y"])))
            out.append(int(ev.get("unk2", 0)) & 0xFF)
            params = [int(p) & 0xFFFF for p in ev["params"]]
            out.extend(struct.pack("<9H", *params[:9]))

        elif ev_type == "rush_config":
            out.append(32)
            header = [int(b) & 0xFF for b in ev.get("header", [0] * 6)]
            while len(header) < 6:
                header.append(0)
            out.extend(bytes(header[:6]))
            params = [int(p) & 0xFFFF for p in ev.get("params", [0] * 5)]
            while len(params) < 5:
                params.append(0)
            out.extend(struct.pack("<5H", *params[:5]))

        elif ev_type == "speed_config":
            out.append(33)
            header = [int(b) & 0xFF for b in ev.get("header", [0] * 6)]
            while len(header) < 6:
                header.append(0)
            out.extend(bytes(header[:6]))
            params = [int(p) & 0xFFFF for p in ev.get("params", [0] * 4)]
            while len(params) < 4:
                params.append(0)
            out.extend(struct.pack("<4H", *params[:4]))

        elif ev_type == "waypoint_path":
            values = [int(v) for v in ev["values"]]
            out.append(8)
            out.append(len(values) & 0xFF)
            if values:
                out.extend(struct.pack(f"<{len(values)}h", *values))

        elif ev_type == "control_marker":
            args = [int(a) & 0xFF for a in ev.get("args", [0, 0])]
            out.append(1)
            out.extend(bytes(args[:2]))

        elif ev_type == "raw_tail":
            out.extend(bytes.fromhex(ev["hex"]))

        else:
            raise ValueError(f"Unknown event type: '{ev_type}'")

    return bytes(out)


def detect_tile_px_from_l_entries(entries: list[bytes], class_profile: Any | None = None) -> int:
    """Fallback heuristic to detect tile_px (7, 10, 15, or 20) from /l event streams when /si is unavailable."""
    layout = detect_l_archive_layout(entries, class_profile=class_profile)
    campaign_start = layout.get("campaign_start", CAMPAIGN_START_INDEX)
    item_coords: list[int] = []
    all_coords: list[int] = []

    for idx in range(campaign_start, min(len(entries), layout["campaign_end"])):
        raw = entries[idx]
        if len(raw) < 4:
            continue
        w, h, nw, nm = raw[0], raw[1], raw[2], raw[3]
        grids_end = 4 + w * h * (1 + nw + nm)
        if len(raw) <= grids_end + 3 or raw[grids_end] in (32, 33):
            continue
        ev_raw = raw[grids_end + 3 :]
        pos = 0
        while pos < len(ev_raw):
            op = ev_raw[pos]
            if op in (20, 21) and pos + 9 <= len(ev_raw):
                rx, ry = struct.unpack_from("<2h", ev_raw, pos + 2)
                for c in (rx, ry):
                    if c > 0:
                        item_coords.append(c)
                        all_coords.append(c)
                pos += 9
            elif op in (22, 31) and pos + 25 <= len(ev_raw):
                rx, ry = struct.unpack_from("<2H", ev_raw, pos + 2)
                for c in (rx, ry):
                    if c > 0:
                        all_coords.append(c)
                pos += 25
            elif op == 30 and pos + 11 <= len(ev_raw):
                pos += 11
            elif op == 32 and pos + 17 <= len(ev_raw):
                pos += 17
            elif op == 33 and pos + 15 <= len(ev_raw):
                pos += 15
            elif op == 8 and pos + 2 <= len(ev_raw):
                pos += 2 + ev_raw[pos + 1] * 2
            elif op == 1 and pos + 3 <= len(ev_raw):
                pos += 3
            else:
                break

    sample = item_coords[:40]
    if all_coords and max(all_coords) > 250 and (not sample or all(c % 20 == 0 for c in sample)):
        return 20
    if sample and all(c % 15 == 0 for c in sample) and not all(c % 10 == 0 for c in sample):
        return 15
    if sample and all(c % 13 == 0 for c in sample) and not all(c % 10 == 0 for c in sample):
        return 13
    if sample and all(c % 7 == 0 for c in sample) and not all(c % 10 == 0 for c in sample):
        return 7
    if sample and all(c % 5 == 0 for c in sample) and not all(c % 10 == 0 for c in sample):
        return 5
    if sample and all(c % 4 == 0 for c in sample) and not all(c % 10 == 0 for c in sample):
        return 4
    return 10


def decode_campaign_level(
    raw: bytes,
    level_index: int,
    tile_px: int = 10,
    stages_per_world: int = 8,
    archive_index: int | None = None,
) -> dict[str, Any]:
    if len(raw) < 4:
        raise ValueError(f"Level {level_index} buffer too small ({len(raw)} bytes).")

    width, height, num_waves, num_moving = raw[0], raw[1], raw[2], raw[3]
    grid_bytes = width * height
    total_grids = 1 + num_waves + num_moving
    grids_end = 4 + (grid_bytes * total_grids)

    if len(raw) < grids_end:
        raise ValueError(f"Level {level_index} truncated: expected >= {grids_end} bytes, got {len(raw)}.")

    base_grid = decode_grid(raw[4 : 4 + grid_bytes], width, height)
    waves = [
        decode_grid(raw[4 + grid_bytes * (1 + w) : 4 + grid_bytes * (2 + w)], width, height)
        for w in range(num_waves)
    ]
    moving_layers = [
        decode_grid(raw[4 + grid_bytes * (1 + num_waves + m) : 4 + grid_bytes * (2 + num_waves + m)], width, height)
        for m in range(num_moving)
    ]

    tail_pad: list[int] = []
    events: list[dict[str, Any]] = []
    if len(raw) > grids_end:
        if raw[grids_end] in (32, 33):
            events = decode_event_stream(raw[grids_end:], tile_px=tile_px)
        else:
            pad_end = min(len(raw), grids_end + 3)
            tail_pad = list(raw[grids_end:pad_end])
            if len(raw) > pad_end:
                events = decode_event_stream(raw[pad_end:], tile_px=tile_px)

    if stages_per_world == 7 and level_index == 56:
        world, stage = 8, 8
    else:
        world = (level_index // stages_per_world) + 1
        stage = (level_index % stages_per_world) + 1

    return {
        "level_index": level_index,
        "archive_index": archive_index if archive_index is not None else (CAMPAIGN_START_INDEX + level_index),
        "world": world,
        "stage": stage,
        "width": width,
        "height": height,
        "base_grid": base_grid,
        "waves": waves,
        "moving_layers": moving_layers,
        "tail_pad": tail_pad,
        "events": events,
    }


def encode_campaign_level(level_data: dict[str, Any], tile_px: int = 10) -> bytes:
    width = int(level_data["width"])
    height = int(level_data["height"])
    base_grid = level_data["base_grid"]
    waves = level_data.get("waves", [])
    moving_layers = level_data.get("moving_layers", [])
    tail_pad = [int(b) & 0xFF for b in level_data.get("tail_pad", [])]
    events = level_data.get("events", [])

    out = bytearray([width & 0xFF, height & 0xFF, len(waves) & 0xFF, len(moving_layers) & 0xFF])
    out.extend(encode_grid(base_grid, width, height))
    for wave_grid in waves:
        out.extend(encode_grid(wave_grid, width, height))
    for mov_grid in moving_layers:
        out.extend(encode_grid(mov_grid, width, height))

    event_bytes = encode_event_stream(events, tile_px=tile_px)
    if tail_pad:
        out.extend(bytes(tail_pad[:3]))
        out.extend(event_bytes)
    elif event_bytes:
        if event_bytes[0] not in (32, 33):
            out.extend(b"\x00\x00\x00")
        out.extend(event_bytes)
    return bytes(out)


def decode_moving_subgrid(
    raw: bytes,
    sub_id: int,
    tile_px: int = 10,
    subgrid_start: int = MOVING_SUBGRID_START,
) -> dict[str, Any]:
    if len(raw) < 4:
        raise ValueError(f"Sub-grid {sub_id} buffer too small ({len(raw)} bytes).")
    width, height = raw[0], raw[1]
    header_pad = [raw[2], raw[3]]
    grid_end = 4 + width * height
    if width <= 0 or height <= 0 or len(raw) < grid_end:
        raise ValueError(f"Sub-grid {sub_id} truncated: {width}x{height} requires {grid_end} bytes, got {len(raw)}.")

    grid = decode_grid(raw[4:grid_end], width, height)
    events = decode_event_stream(raw[grid_end:], tile_px=tile_px) if len(raw) > grid_end else []
    return {
        "subgrid_id": sub_id,
        "archive_index": subgrid_start + sub_id,
        "width": width,
        "height": height,
        "header_pad": header_pad,
        "grid": grid,
        "events": events,
    }


def encode_moving_subgrid(data: dict[str, Any], tile_px: int = 10) -> bytes:
    width = int(data["width"])
    height = int(data["height"])
    pad = [int(b) & 0xFF for b in data.get("header_pad", [0, 0])]
    while len(pad) < 2:
        pad.append(0)

    out = bytearray([width & 0xFF, height & 0xFF, pad[0], pad[1]])
    out.extend(encode_grid(data["grid"], width, height))
    events = data.get("events", [])
    if events:
        out.extend(encode_event_stream(events, tile_px=tile_px))
    return bytes(out)


def decode_extra_mode_entry(
    raw: bytes,
    entry_idx: int,
    tile_px: int = 10,
    mode_offset: int = 0,
) -> dict[str, Any]:
    if len(raw) < 4:
        raise ValueError(f"Extra mode entry {entry_idx} too small ({len(raw)} bytes).")
    width, height = raw[0], raw[1]
    header_pad = [raw[2], raw[3]]
    grid_end = 4 + width * height
    if width <= 0 or height <= 0 or len(raw) < grid_end:
        raise ValueError(
            f"Extra mode entry {entry_idx} truncated: {width}x{height} requires {grid_end} bytes, got {len(raw)}."
        )

    grid = decode_grid(raw[4:grid_end], width, height)
    events = decode_event_stream(raw[grid_end:], tile_px=tile_px) if len(raw) > grid_end else []
    return {
        "archive_index": entry_idx,
        "mode_offset": mode_offset,
        "mode_name": EXTRA_MODE_OFFSETS.get(mode_offset, f"Extra Mode #{entry_idx}"),
        "width": width,
        "height": height,
        "header_pad": header_pad,
        "grid": grid,
        "events": events,
    }


def encode_extra_mode_entry(data: dict[str, Any], tile_px: int = 10) -> bytes:
    return encode_moving_subgrid(data, tile_px=tile_px)


def decode_tileset_entry(raw: bytes) -> dict[str, Any]:
    width, height = raw[0], raw[1]
    pad = [raw[2], raw[3]]
    grid = decode_grid(raw[4 : 4 + width * height], width, height)
    return {"width": width, "height": height, "header_pad": pad, "grid": grid}


def encode_tileset_entry(data: dict[str, Any]) -> bytes:
    width = int(data["width"])
    height = int(data["height"])
    pad = [int(b) & 0xFF for b in data.get("header_pad", [0, 0])]
    out = bytearray([width & 0xFF, height & 0xFF, pad[0], pad[1]])
    out.extend(encode_grid(data["grid"], width, height))
    return bytes(out)


def decode_levels_bytes(
    raw_l_archive: bytes,
    tile_px: int | None = None,
    class_profile: Any | None = None,
) -> LevelArchiveModel:
    """Decode an in-memory /l archive into a structured LevelArchiveModel (handles sparse N80 & full builds)."""
    entries = read_archive_bytes(raw_l_archive)
    if len(entries) < 26:
        raise ValueError(f"Expected at least 26 entries in /l archive, got {len(entries)}.")

    layout = detect_l_archive_layout(entries, class_profile=class_profile)
    campaign_start = layout.get("campaign_start", CAMPAIGN_START_INDEX)
    prof_tp = getattr(class_profile, "tile_px", None) if class_profile is not None else None
    resolved_tile_px = (
        tile_px
        if tile_px is not None
        else (prof_tp if prof_tp is not None else detect_tile_px_from_l_entries(entries, class_profile=class_profile))
    )

    brick_attrs = decode_brick_attributes(entries[0]) if entries[0] else []
    brick_props = decode_brick_properties(entries[1]) if entries[1] else []

    levels: list[dict[str, Any]] = []
    for entry_idx in range(campaign_start, min(len(entries), layout["campaign_end"])):
        raw = entries[entry_idx]
        if not raw:
            # Low-memory builds (e.g. N80) leave cut worlds as 0-byte placeholders; preserve on save
            continue
        lvl_idx = entry_idx - campaign_start
        try:
            levels.append(
                decode_campaign_level(
                    raw,
                    lvl_idx,
                    tile_px=resolved_tile_px,
                    stages_per_world=layout["stages_per_world"],
                    archive_index=entry_idx,
                )
            )
        except ValueError:
            if campaign_start != CAMPAIGN_START_INDEX:
                continue
            raise

    tileset_idx = layout["tileset_index"]
    tileset_map = None
    if 0 <= tileset_idx < len(entries) and entries[tileset_idx]:
        tileset_map = decode_tileset_entry(entries[tileset_idx])

    subgrid_start = layout["subgrid_start"]
    subgrid_end = min(layout["subgrid_end"], len(entries))
    moving_subgrids: dict[int, dict[str, Any]] = {}
    for entry_idx in range(subgrid_start, subgrid_end):
        raw = entries[entry_idx]
        if not raw:
            continue
        sub_id = entry_idx - subgrid_start
        try:
            moving_subgrids[sub_id] = decode_moving_subgrid(
                raw,
                sub_id,
                tile_px=resolved_tile_px,
                subgrid_start=subgrid_start,
            )
        except ValueError:
            continue

    extra_start = layout["extra_mode_start"]
    extra_modes: dict[int, dict[str, Any]] = {}
    explicit_extras = layout.get("extra_mode_entries")
    extra_pairs = (
        [(entry_idx, idx) for idx, entry_idx in enumerate(explicit_extras)]
        if explicit_extras
        else [(extra_start + offset, offset) for offset in sorted(EXTRA_MODE_OFFSETS.keys())]
    )
    for entry_idx, offset in extra_pairs:
        if 0 <= entry_idx < len(entries) and entries[entry_idx]:
            try:
                extra_modes[entry_idx] = decode_extra_mode_entry(
                    entries[entry_idx],
                    entry_idx,
                    tile_px=resolved_tile_px,
                    mode_offset=offset,
                )
            except ValueError:
                continue

    return LevelArchiveModel(
        brick_attributes=brick_attrs,
        brick_properties=brick_props,
        levels=levels,
        tileset_map=tileset_map,
        moving_subgrids=moving_subgrids,
        extra_modes=extra_modes,
        raw_entries=list(entries),
        tile_px=resolved_tile_px,
        campaign_start=campaign_start,
        tileset_index=tileset_idx,
        subgrid_start=subgrid_start,
        extra_mode_start=extra_start,
        stages_per_world=layout["stages_per_world"],
    )


def encode_levels_bytes(model: LevelArchiveModel) -> bytes:
    """Serialize an updated LevelArchiveModel back into its exact original /l entry slots."""
    tp = model.tile_px
    payloads = list(model.raw_entries)
    payloads[0] = encode_brick_attributes(model.brick_attributes)
    payloads[1] = encode_brick_properties(model.brick_properties)

    for lvl_data in model.levels:
        entry_idx = int(lvl_data.get("archive_index", model.campaign_start + int(lvl_data["level_index"])))
        if 0 <= entry_idx < len(payloads):
            payloads[entry_idx] = encode_campaign_level(lvl_data, tile_px=tp)

    if model.tileset_map is not None and 0 <= model.tileset_index < len(payloads):
        payloads[model.tileset_index] = encode_tileset_entry(model.tileset_map)

    for sub_id, sub_data in model.moving_subgrids.items():
        entry_idx = model.subgrid_start + sub_id
        if 0 <= entry_idx < len(payloads):
            payloads[entry_idx] = encode_moving_subgrid(sub_data, tile_px=tp)

    for entry_idx, mode_data in model.extra_modes.items():
        if 0 <= entry_idx < len(payloads):
            payloads[entry_idx] = encode_extra_mode_entry(mode_data, tile_px=tp)

    return write_archive_bytes(payloads)


def decode_levels_archive(l_archive_path: str, output_dir: str) -> None:
    with open(l_archive_path, "rb") as f:
        model = decode_levels_bytes(f.read())

    os.makedirs(output_dir, exist_ok=True)
    manifest_entries: list[dict[str, Any]] = []
    levels_by_entry = {
        int(lvl.get("archive_index", model.campaign_start + int(lvl["level_index"]))): lvl
        for lvl in model.levels
    }

    for idx, raw in enumerate(model.raw_entries):
        if len(raw) == 0:
            manifest_entries.append({"index": idx, "kind": "empty", "file": None})
            continue

        if idx == 0:
            filename = "brick_attributes.json"
            with open(os.path.join(output_dir, filename), "w", encoding="utf-8") as f:
                json.dump(model.brick_attributes, f, indent=2)
            manifest_entries.append({"index": idx, "kind": "brick_attributes", "file": filename})

        elif idx == 1:
            filename = "brick_properties.json"
            with open(os.path.join(output_dir, filename), "w", encoding="utf-8") as f:
                json.dump(model.brick_properties, f, indent=2)
            manifest_entries.append({"index": idx, "kind": "brick_properties", "file": filename})

        elif idx in levels_by_entry:
            lvl = levels_by_entry[idx]
            filename = f"level_{lvl['level_index']:02d}_w{lvl['world']}_s{lvl['stage']}.json"
            with open(os.path.join(output_dir, filename), "w", encoding="utf-8") as f:
                json.dump(lvl, f, indent=2)
            manifest_entries.append({"index": idx, "kind": "campaign_level", "file": filename, "tile_px": model.tile_px})

        elif idx == model.tileset_index and model.tileset_map is not None:
            filename = "tileset_map.json"
            with open(os.path.join(output_dir, filename), "w", encoding="utf-8") as f:
                json.dump(model.tileset_map, f, indent=2)
            manifest_entries.append({"index": idx, "kind": "tileset_map", "file": filename})

        elif (idx - model.subgrid_start) in model.moving_subgrids:
            sub_id = idx - model.subgrid_start
            filename = f"subgrid_{sub_id:02d}_l{idx}.json"
            with open(os.path.join(output_dir, filename), "w", encoding="utf-8") as f:
                json.dump(model.moving_subgrids[sub_id], f, indent=2)
            manifest_entries.append({"index": idx, "kind": "moving_subgrid", "file": filename, "tile_px": model.tile_px})

        elif idx in model.extra_modes:
            filename = f"mode_l{idx:02d}.json"
            with open(os.path.join(output_dir, filename), "w", encoding="utf-8") as f:
                json.dump(model.extra_modes[idx], f, indent=2)
            manifest_entries.append({"index": idx, "kind": "extra_mode", "file": filename, "tile_px": model.tile_px})

        else:
            filename = f"extra_{idx:02d}.bin"
            with open(os.path.join(output_dir, filename), "wb") as f:
                f.write(raw)
            manifest_entries.append({"index": idx, "kind": "raw_bin", "file": filename})

    with open(os.path.join(output_dir, LEVELS_MANIFEST), "w", encoding="utf-8") as mf:
        json.dump(manifest_entries, mf, indent=2)

    print(
        f"Done: decoded {len(model.raw_entries)} entries ({len(model.levels)} active levels, {model.tile_px}px) "
        f"from '{l_archive_path}' into '{output_dir}'."
    )


def encode_levels_archive(input_dir: str, output_l_archive: str) -> None:
    manifest_path = os.path.join(input_dir, LEVELS_MANIFEST)
    if not os.path.isfile(manifest_path):
        raise FileNotFoundError(f"Levels manifest not found: '{manifest_path}'")

    with open(manifest_path, "r", encoding="utf-8") as mf:
        manifest_entries = json.load(mf)

    payloads: list[bytes] = []
    for item in manifest_entries:
        kind = item["kind"]
        rel_file = item.get("file")
        tp = int(item.get("tile_px", 10))

        if kind == "empty" or not rel_file:
            payloads.append(b"")
            continue

        full_path = os.path.join(input_dir, rel_file)
        if kind == "raw_bin":
            with open(full_path, "rb") as f:
                payloads.append(f.read())
            continue

        with open(full_path, "r", encoding="utf-8") as jf:
            data = json.load(jf)

        if kind == "brick_attributes":
            payloads.append(encode_brick_attributes(data))
        elif kind == "brick_properties":
            payloads.append(encode_brick_properties(data))
        elif kind == "campaign_level":
            payloads.append(encode_campaign_level(data, tile_px=tp))
        elif kind == "tileset_map":
            payloads.append(encode_tileset_entry(data))
        elif kind == "moving_subgrid":
            payloads.append(encode_moving_subgrid(data, tile_px=tp))
        elif kind == "extra_mode":
            payloads.append(encode_extra_mode_entry(data, tile_px=tp))
        else:
            raise ValueError(f"Unsupported entry kind '{kind}' in manifest.")

    total_size = write_archive_entries(output_l_archive, payloads)
    print(f"Done: compiled {len(payloads)} entries into '{output_l_archive}' ({total_size} bytes).")


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="level_codec.py",
        description="Block Breaker Deluxe 2 - /l Level & Brick Data Codec (Binary <-> JSON)",
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--decode", metavar="L_ARCHIVE", help="Decode a /l archive into editable JSON files.")
    group.add_argument("--encode", metavar="JSON_DIR", help="Compile a decoded JSON directory back into /l.")
    parser.add_argument("-o", "--output", required=True, metavar="PATH", help="Output directory or file path.")
    return parser


def main() -> None:
    parser = build_arg_parser()
    args = parser.parse_args()
    try:
        if args.decode:
            decode_levels_archive(args.decode, args.output)
        elif args.encode:
            encode_levels_archive(args.encode, args.output)
    except Exception as exc:
        print(f"Error: {exc}")
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
