from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from parser import read_archive_bytes
from src.class_analyzer import analyze_jar_session
from src.jar_io import JarSession
from src.level_codec import (
    EXTRA_MODE_OFFSETS,
    POWERUP_NAMES,
    LevelArchiveModel,
    decode_levels_bytes,
)
from src.sprite_loader import (
    SI_BRICK_TILESET_ENTRY,
    BrickTilesetResolver,
    detect_tile_px_from_si,
)


# ---------------------------------------------------------------------------
# Archive metadata & Power-up / Event catalogs
# ---------------------------------------------------------------------------

BBD2_KNOWN_ARCHIVES: tuple[str, ...] = (
    "snd",
    "l",
    "s",
    "sm",
    "sm1",
    "smap1",
    "smap2",
    "sb",
    "si",
    "si1",
    "si2",
    "bg",
    "d1",
    "d2",
    "dF",
)

BBD2_SPRITE_ARCHIVES: tuple[str, ...] = (
    "bg",
    "si",
    "si1",
    "si2",
    "sm",
    "sm1",
    "smap1",
    "smap2",
    "sb",
    "d1",
    "d2",
    "df",
)

POWERUP_CATEGORIES: tuple[str, ...] = (
    "All",
    "Paddle / Weapons",
    "Ball Modifiers",
    "Status / Debuffs",
    "Stars / Collectibles",
    "Other",
)


def resolve_tileset_entry(class_profile: Any | None) -> int:
    """Return the /si brick tileset entry index from class_profile or default (8)."""
    ts_src = getattr(class_profile, "brick_tileset_source", None) if class_profile is not None else None
    if ts_src is not None and ts_src[0] == "si":
        return int(ts_src[1])
    return SI_BRICK_TILESET_ENTRY


def classify_powerup_id(item_id: int) -> str:
    """Return the category name for a decoded BBD2 power-up/item ID."""
    if item_id >= 51:
        return "Stars / Collectibles"
    if item_id in (4, 5, 7, 9, 10, 11, 12, 13, 20):
        return "Paddle / Weapons"
    if item_id in (2, 3, 6, 14, 15, 16, 17, 18, 21, 22, 23, 24, 25, 26, 28):
        return "Ball Modifiers"
    if item_id in (27, 29, 30, 31):
        return "Status / Debuffs"
    if item_id > 0:
        return "Other"
    return "None"


def describe_powerup_id(item_id: int) -> str:
    """Return a human-readable label for a BBD2 power-up or star/gift ID."""
    if item_id in POWERUP_NAMES:
        return POWERUP_NAMES[item_id]
    if item_id > 51:
        return f"Collectible Gift #{item_id - 51}"
    return f"Item #{item_id}"


def describe_level_entry(level_data: dict[str, Any]) -> str:
    """Return a consistent display label for a decoded campaign level."""
    idx = int(level_data.get("level_index", 0))
    world = int(level_data.get("world", 1))
    stage = int(level_data.get("stage", 1))
    arch_idx = int(level_data.get("archive_index", idx + 2))
    return f"L{idx:02d} (W{world}-{stage}) [/l[{arch_idx}]]"


def describe_extra_mode(mode_offset: int, archive_index: int) -> str:
    """Return a human-readable label for an extra mode entry."""
    return EXTRA_MODE_OFFSETS.get(mode_offset, f"Extra Mode #{archive_index}")


# ---------------------------------------------------------------------------
# Structured event listing helper
# ---------------------------------------------------------------------------

@dataclass
class BBD2EventEntry:
    """Normalized view of a single event from a BBD2 level or sub-grid."""

    index: int
    event_type: str
    col: int | None
    row: int | None
    item_id: int | None
    category: str
    description: str


def list_level_events(level_data: dict[str, Any]) -> list[BBD2EventEntry]:
    """Extract all events from a decoded BBD2 level/sub-grid in stream order."""
    out: list[BBD2EventEntry] = []
    for idx, ev in enumerate(level_data.get("events", [])):
        ev_type = str(ev.get("type", "unknown"))
        if ev_type in ("powerup", "star"):
            item_id = int(ev.get("item_id", 0))
            out.append(
                BBD2EventEntry(
                    index=idx,
                    event_type=ev_type,
                    col=int(ev.get("x", 0)),
                    row=int(ev.get("y", 0)),
                    item_id=item_id,
                    category=classify_powerup_id(item_id),
                    description=describe_powerup_id(item_id),
                )
            )
        elif ev_type == "boss_spawn":
            out.append(
                BBD2EventEntry(
                    index=idx,
                    event_type=ev_type,
                    col=int(ev.get("x", 0)),
                    row=int(ev.get("y", 0)),
                    item_id=None,
                    category="Boss / Minigame",
                    description=f"Boss Spawn (param={ev.get('param', 0)})",
                )
            )
        elif ev_type == "moving_group":
            params = ev.get("params", [])
            sub_id = params[2] if len(params) > 2 else "?"
            out.append(
                BBD2EventEntry(
                    index=idx,
                    event_type=ev_type,
                    col=int(ev.get("x", 0)),
                    row=int(ev.get("y", 0)),
                    item_id=None,
                    category="Moving Group",
                    description=f"Moving Group (subgrid={sub_id})",
                )
            )
        else:
            out.append(
                BBD2EventEntry(
                    index=idx,
                    event_type=ev_type,
                    col=ev.get("x"),
                    row=ev.get("y"),
                    item_id=None,
                    category="Other",
                    description=ev_type,
                )
            )
    return out


# ---------------------------------------------------------------------------
# Unified JAR loading helper
# ---------------------------------------------------------------------------

@dataclass
class BBD2Context:
    """Loaded BBD2 JAR session with analyzed profile, decoded levels, and resolver."""

    session: JarSession
    profile: Any | None = None
    si_entries: list[bytes] | None = None
    si1_entries: list[bytes] | None = None
    level_model: LevelArchiveModel | None = None
    resolver: BrickTilesetResolver | None = None
    archives: dict[str, list[bytes]] = field(default_factory=dict)


def load_bbd2_jar(jar_path: str, load_all_archives: bool = False) -> BBD2Context:
    """Open a BBD2 JAR and run class analysis, /l decoding, and tileset resolution."""
    session = JarSession(jar_path)
    profile = analyze_jar_session(session)

    archives: dict[str, list[bytes]] = {}
    if load_all_archives:
        for logical in BBD2_KNOWN_ARCHIVES:
            real_name = session.resolve_name(logical)
            if real_name:
                try:
                    archives[real_name] = read_archive_bytes(session.read_file(real_name))
                except Exception:
                    continue

    si_name = session.resolve_name("si")
    si_entries = (
        archives.get(si_name)
        if (si_name and si_name in archives)
        else (read_archive_bytes(session.read_file(si_name)) if si_name else None)
    )
    si1_name = session.resolve_name("si1")
    si1_entries = (
        archives.get(si1_name)
        if (si1_name and si1_name in archives)
        else (read_archive_bytes(session.read_file(si1_name)) if si1_name else None)
    )

    l_name = session.resolve_name("l")
    level_model: LevelArchiveModel | None = None
    resolver: BrickTilesetResolver | None = None
    if l_name:
        ts_entry = resolve_tileset_entry(profile)
        si_tp = detect_tile_px_from_si(si_entries, tileset_entry=ts_entry)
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

    return BBD2Context(
        session=session,
        profile=profile,
        si_entries=si_entries,
        si1_entries=si1_entries,
        level_model=level_model,
        resolver=resolver,
        archives=archives,
    )
