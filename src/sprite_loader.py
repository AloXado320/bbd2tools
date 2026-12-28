from __future__ import annotations

import argparse
import math
import lzma
import os
import struct
import sys
import traceback
import zlib
from dataclasses import dataclass
from typing import Any

from Qt import QtCore, QtGui

QColor = QtGui.QColor
QFont = QtGui.QFont
QGuiApplication = QtGui.QGuiApplication
QImage = QtGui.QImage
QPainter = QtGui.QPainter
QPen = QtGui.QPen
QPixmap = QtGui.QPixmap
QTransform = QtGui.QTransform
Qt = QtCore.Qt

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from parser import read_archive_entries


SI_BUMPER_ENTRY = 6          # Rolling bumper spheres (t == 13)
SI_BRICK_TILESET_ENTRY = 8   # Base brick tileset
SI_FALLING_BLOCK_ENTRY = 12  # Falling / crushing blocks (t == 12)
SI_SWITCH_ENTRY = 29         # Switch bricks (behavior == 19)

VALID_PALETTE_FORMATS = (17476, 25861)  # 0x4444 (ARGB4444), 0x6505 (RGB565)
LZMA_N82_MAGIC = b"\x5d\x00\x80\x00\x00"
VALID_DATA_FORMATS = (25840, 10225, 22258, 5632, 1024, 512, 22018)

# Known (sprite_entry -> alpha_entry) pairs across s40v3a, s8000, vivaz & n6260s builds
KNOWN_ALPHA_PAIRS: dict[str, dict[int, int]] = {
    "df": {0: 1, 2: 3, 4: 5},
    "d1": {1: 2, 3: 4, 7: 8, 9: 10, 10: 11, 11: 12},
    "si": {
        2: 3, 4: 5,
        16: 17, 18: 19, 19: 20,
        27: 28, 29: 30, 30: 31,
        36: 37, 37: 38,
        42: 43, 43: 44, 44: 45, 45: 46,
        49: 50, 50: 51,
    },
    "si1": {0: 1, 12: 13, 25: 26},
    "sm": {3: 4, 11: 12, 12: 13, 43: 44},
    "smap1": {0: 1, 3: 4},
    "sb": {2: 3, 8: 9},
}


@dataclass(frozen=True)
class BrickSpriteRender:
    """Composed brick pixmap with native-pixel offset relative to the brick's top-left cell."""
    pixmap: QPixmap
    offset_x: int
    offset_y: int
    native_w: int
    native_h: int


def _qt_transform_for_flags(flags: int) -> QTransform:
    """Replicate Gameloft transform table {0, 2, 1, 3, 5, 7, 4, 6}."""
    t_code = flags & 0x07
    tr = QTransform()
    if t_code == 1:
        tr.scale(-1, 1)
    elif t_code == 2:
        tr.scale(1, -1)
    elif t_code == 3:
        tr.scale(-1, -1)
    elif t_code == 4:
        tr.rotate(90)
    elif t_code == 5:
        tr.scale(-1, 1)
        tr.rotate(90)
    elif t_code == 6:
        tr.scale(-1, 1)
        tr.rotate(270)
    elif t_code == 7:
        tr.rotate(270)
    return tr


def _read_u16(buf: bytes, pos: int) -> tuple[int, int]:
    return struct.unpack_from("<H", buf, pos)[0], pos + 2


def _read_u32(buf: bytes, pos: int) -> tuple[int, int]:
    return struct.unpack_from("<I", buf, pos)[0], pos + 4


def is_lzma_blob(raw: bytes) -> bool:
    """Detect Nokia N82 LZMA Alone entries (5-byte magic + 8-byte size + LZMA1 stream)."""
    return len(raw) > 13 and raw[:5] == LZMA_N82_MAGIC


def decompress_lzma_blob(raw: bytes) -> bytes:
    """Decompress an N82 LZMA Alone entry matching d_n82.java."""
    dec = lzma.LZMADecompressor(format=lzma.FORMAT_ALONE)
    return dec.decompress(raw)


def compress_lzma_blob(raw: bytes, prefix: bytes = LZMA_N82_MAGIC) -> bytes:
    """Re-compress into exact N82 LZMA Alone format with explicit uncompressed size."""
    hdr = prefix[:5] if len(prefix) >= 5 else LZMA_N82_MAGIC
    props = hdr[0]
    pb = props // 45
    rem = props % 45
    lp = rem // 9
    lc = rem % 9
    dict_size = max(4096, struct.unpack_from("<I", hdr, 1)[0])
    filters = [{"id": lzma.FILTER_LZMA1, "lc": lc, "lp": lp, "pb": pb, "dict_size": dict_size}]
    payload = lzma.compress(raw, format=lzma.FORMAT_RAW, filters=filters)
    return hdr + struct.pack("<Q", len(raw)) + payload

def is_valid_bsprite(raw: bytes) -> bool:
    """Quick structural check to distinguish real BSprite entries from alpha maps or raw tables."""
    if is_lzma_blob(raw):
        try:
            raw = decompress_lzma_blob(raw)
        except Exception:
            return False
    if len(raw) < 16 or raw[0] not in (0, 1):
        return False
    try:
        sp = BSprite(raw, strict=True)
        return sp.num_modules > 0 and sp.num_palettes > 0 and (
            (sp.flags & 0x1000000) != 0 or (sp.flags & 0x20000000) != 0
        )
    except Exception:
        return False


def detect_tile_px_from_si(
    si_entries: list[bytes] | None,
    tileset_entry: int = SI_BRICK_TILESET_ENTRY,
) -> int:
    """Auto-detect brick cell pixel size from /si[8] modules (5, 7, 10, 13, 15, 20)."""
    if not si_entries or len(si_entries) <= tileset_entry or not si_entries[tileset_entry]:
        return 10
    try:
        sp = BSprite(si_entries[tileset_entry])
    except Exception:
        return 10

    counts: dict[int, int] = {}
    for w, h in zip(sp.mod_w, sp.mod_h):
        if w == h and 4 <= w <= 40:
            counts[w] = counts.get(w, 0) + 1
    if counts:
        return max(counts.items(), key=lambda kv: kv[1])[0]
    return 10


def detect_alpha_map_index(
    archive_name: str,
    entries: list[bytes],
    sprite_idx: int,
    sprite: BSprite,
) -> int | None:
    """Detect whether a BSprite entry has a paired external alpha map in the same archive."""
    expected_len = sprite.expected_alpha_size()
    packed_len = sprite.expected_packed_alpha_size()
    if expected_len <= 0:
        return None

    # 1. Prefer exact byte-length match (full 1B/px or packed 4-bit) on the immediately following entry
    next_idx = sprite_idx + 1
    if (
        0 <= next_idx < len(entries)
        and len(entries[next_idx]) in (expected_len, packed_len)
        and not is_valid_bsprite(entries[next_idx])
    ):
        return next_idx

    # 2. Fallback to known pairs (>= expected_len) for builds with padded alpha maps
    logical = archive_name.lstrip("/").lower()
    known_idx = KNOWN_ALPHA_PAIRS.get(logical, {}).get(sprite_idx)
    min_len = min(expected_len, packed_len) if packed_len > 0 else expected_len
    if (
        known_idx is not None
        and 0 <= known_idx < len(entries)
        and len(entries[known_idx]) >= min_len
        and not is_valid_bsprite(entries[known_idx])
    ):
        return known_idx

    return None


class BSprite:
    """Multi-version decoder, renderer, editor, and re-encoder for Gameloft BSprite resources."""

    def __init__(self, raw: bytes, strict: bool = False, alpha_map: bytes | None = None) -> None:
        self.version: int = 0
        self.fmod_offset_bytes: int = 1  # 1 = int8 (s40v3a), 2 = int16 (s8000 / hi-res)
        self.aframe_offset_bytes: int = 1  # 1 = int8, 2 = int16 (n6260s)
        self.alpha_8bit: bool = False    # False = 4-bit nibble * 17, True = full 8-bit alpha
        self.alpha_packed_4bit: bool = False  # True when alpha_map packs 2 pixels per byte (n6260s)
        self.lzma_compressed: bool = False
        self._lzma_prefix: bytes = LZMA_N82_MAGIC
        self.num_modules: int = 0
        self.mod_x: list[int] = []
        self.mod_y: list[int] = []
        self.mod_w: list[int] = []
        self.mod_h: list[int] = []

        self.fmod_id: list[int] = []
        self.fmod_ox: list[int] = []
        self.fmod_oy: list[int] = []
        self.fmod_flags: list[int] = []

        self.frame_fmod_count: list[int] = []
        self.frame_fmod_start: list[int] = []

        self.aframe_id: list[int] = []
        self.aframe_dur: list[int] = []
        self.aframe_ox: list[int] = []
        self.aframe_oy: list[int] = []
        self.aframe_flags: list[int] = []

        self.anim_aframe_count: list[int] = []
        self.anim_aframe_start: list[int] = []

        self.pre_flags_bytes: bytes = b"\x00\x00"
        self.flags: int = 0
        self.pal_format: int = 0
        self.num_palettes: int = 0
        self.colors_per_palette: int = 0
        self.palettes: list[list[int]] = []
        self.data_format: int = 0
        self.rle_mask: int = 0
        self.rle_shift: int = 0
        self.module_chunks: list[bytes] = []

        self.png_header_41: bytes = b""
        self.png_trns_8: bytes = b""
        self.png_idat_iend: bytes = b""
        self.png_trns_lens: list[int] = []
        self.png_embedded_full: bool = False
        self.png_atlases: list[QImage] = []
        self.trailing_bytes: bytes = b""

        self.alpha_map: bytearray | None = None
        self.alpha_view_mode: str = "rgba"

        self._module_cache: dict[tuple[int, int], QImage] = {}
        self._frame_cache: dict[tuple[int, int, int, bool], QImage] = {}

        data = raw
        if is_lzma_blob(raw):
            data = decompress_lzma_blob(raw)
            self.lzma_compressed = True
            self._lzma_prefix = raw[:5]

        self._parse_auto(data, strict=strict)
        if alpha_map is not None:
            self.set_alpha_map(alpha_map)

    def _reset_parsed_fields(self) -> None:
        self.version = 0
        self.fmod_offset_bytes = 1
        self.aframe_offset_bytes = 1
        self.alpha_8bit = False
        self.alpha_packed_4bit = False
        self.num_modules = 0
        self.mod_x = []
        self.mod_y = []
        self.mod_w = []
        self.mod_h = []
        self.fmod_id = []
        self.fmod_ox = []
        self.fmod_oy = []
        self.fmod_flags = []
        self.frame_fmod_count = []
        self.frame_fmod_start = []
        self.aframe_id = []
        self.aframe_dur = []
        self.aframe_ox = []
        self.aframe_oy = []
        self.aframe_flags = []
        self.anim_aframe_count = []
        self.anim_aframe_start = []
        self.pre_flags_bytes = b"\x00\x00"
        self.flags = 0
        self.pal_format = 0
        self.num_palettes = 0
        self.colors_per_palette = 0
        self.palettes = []
        self.data_format = 0
        self.rle_mask = 0
        self.rle_shift = 0
        self.module_chunks = []
        self.png_header_41 = b""
        self.png_trns_8 = b""
        self.png_idat_iend = b""
        self.png_trns_lens = []
        self.png_embedded_full = False
        self.png_atlases = []
        self.trailing_bytes = b""

    def _parse_auto(self, buf: bytes, strict: bool = False) -> None:
        """Try (fmod, aframe) offset widths (1,1), (2,1), (2,2) and select the valid layout."""
        errors: list[str] = []
        best_pair: tuple[int, int] | None = None
        best_tail = 10**9

        for f_width, a_width in ((1, 1), (2, 1), (2, 2)):
            self._reset_parsed_fields()
            try:
                self._parse_attempt(buf, fmod_offset_bytes=f_width, aframe_offset_bytes=a_width)
                tail_len = len(self.trailing_bytes)
                if tail_len < best_tail:
                    best_tail = tail_len
                    best_pair = (f_width, a_width)
                if tail_len == 0:
                    break
            except Exception as exc:
                errors.append(f"{f_width}B-fm/{a_width}B-af: {exc}")

        if best_pair is not None:
            if (self.fmod_offset_bytes, self.aframe_offset_bytes) != best_pair:
                self._reset_parsed_fields()
                self._parse_attempt(buf, fmod_offset_bytes=best_pair[0], aframe_offset_bytes=best_pair[1])
            return

        if strict:
            raise ValueError("; ".join(errors))

        # Final best-effort fallback when strict=False
        self._reset_parsed_fields()
        self._parse_attempt(buf, fmod_offset_bytes=1, aframe_offset_bytes=1)

    def _parse_attempt(self, buf: bytes, fmod_offset_bytes: int, aframe_offset_bytes: int = 1) -> None:
        n = len(buf)
        if n < 12:
            raise ValueError(f"Buffer too small ({n} bytes).")

        pos = 0
        self.fmod_offset_bytes = fmod_offset_bytes
        self.aframe_offset_bytes = aframe_offset_bytes
        self.alpha_8bit = fmod_offset_bytes == 2
        self.version = buf[pos]
        pos += 1
        if self.version not in (0, 1):
            raise ValueError(f"Unsupported BSprite version: {self.version}")

        self.num_modules, pos = _read_u16(buf, pos)
        if self.num_modules > 4096:
            raise ValueError(f"Unreasonable module count: {self.num_modules}")

        if self.num_modules > 0:
            if self.version == 1:
                if pos + self.num_modules * 2 > n:
                    raise ValueError("Truncated module positions.")
                self.mod_x = list(buf[pos : pos + self.num_modules])
                pos += self.num_modules
                self.mod_y = list(buf[pos : pos + self.num_modules])
                pos += self.num_modules

            if pos + self.num_modules * 4 > n:
                raise ValueError("Truncated module dimensions.")
            self.mod_w = list(struct.unpack_from(f"<{self.num_modules}H", buf, pos))
            pos += self.num_modules * 2
            self.mod_h = list(struct.unpack_from(f"<{self.num_modules}H", buf, pos))
            pos += self.num_modules * 2

        if pos + 2 > n:
            raise ValueError("Truncated fmodule count.")
        num_fmodules, pos = _read_u16(buf, pos)
        if num_fmodules > 0:
            need = num_fmodules * (2 + 2 * fmod_offset_bytes)
            if pos + need > n:
                raise ValueError("Truncated fmodule table.")
            self.fmod_id = list(buf[pos : pos + num_fmodules])
            pos += num_fmodules
            off_fmt = f"<{num_fmodules}{'h' if fmod_offset_bytes == 2 else 'b'}"
            off_bytes = num_fmodules * fmod_offset_bytes
            self.fmod_ox = list(struct.unpack_from(off_fmt, buf, pos))
            pos += off_bytes
            self.fmod_oy = list(struct.unpack_from(off_fmt, buf, pos))
            pos += off_bytes
            self.fmod_flags = list(buf[pos : pos + num_fmodules])
            pos += num_fmodules

        if pos + 2 > n:
            raise ValueError("Truncated frame count.")
        num_frames, pos = _read_u16(buf, pos)
        if num_frames > 0:
            if pos + num_frames > n:
                raise ValueError("Truncated frame table.")
            self.frame_fmod_count = list(buf[pos : pos + num_frames])
            pos += num_frames
            acc = 0
            for cnt in self.frame_fmod_count:
                self.frame_fmod_start.append(acc)
                acc += cnt
            if acc > num_fmodules:
                raise ValueError(f"Frame fmod sum ({acc}) exceeds num_fmodules ({num_fmodules}).")

        if pos + 2 > n:
            raise ValueError("Truncated aframe count.")
        num_aframes, pos = _read_u16(buf, pos)
        if num_aframes > 0:
            need = num_aframes * (3 + 2 * aframe_offset_bytes)
            if pos + need > n:
                raise ValueError("Truncated aframe table.")
            self.aframe_id = list(buf[pos : pos + num_aframes])
            pos += num_aframes
            self.aframe_dur = list(buf[pos : pos + num_aframes])
            pos += num_aframes
            a_fmt = f"<{num_aframes}{'h' if aframe_offset_bytes == 2 else 'b'}"
            a_bytes = num_aframes * aframe_offset_bytes
            self.aframe_ox = list(struct.unpack_from(a_fmt, buf, pos))
            pos += a_bytes
            self.aframe_oy = list(struct.unpack_from(a_fmt, buf, pos))
            pos += a_bytes
            self.aframe_flags = list(buf[pos : pos + num_aframes])
            pos += num_aframes

        if pos + 2 > n:
            raise ValueError("Truncated animation count.")
        num_anims, pos = _read_u16(buf, pos)
        if num_anims > 0:
            if pos + num_anims > n:
                raise ValueError("Truncated animation table.")
            self.anim_aframe_count = list(buf[pos : pos + num_anims])
            pos += num_anims
            acc = 0
            for cnt in self.anim_aframe_count:
                self.anim_aframe_start.append(acc)
                acc += cnt
            if acc > num_aframes:
                raise ValueError(f"Anim aframe sum ({acc}) exceeds num_aframes ({num_aframes}).")

        if self.num_modules <= 0:
            self.trailing_bytes = buf[pos:]
            return

        if pos + 6 > n:
            raise ValueError("Truncated BSprite flags section.")

        self.pre_flags_bytes = buf[pos : pos + 2]
        pos += 2
        self.flags, pos = _read_u32(buf, pos)

        if (self.flags & 0x1000000) != 0:
            if pos + 4 > n:
                raise ValueError("Truncated indexed palette header.")
            self.pal_format, pos = _read_u16(buf, pos)
            if self.pal_format not in VALID_PALETTE_FORMATS:
                raise ValueError(f"Unsupported palette format: {self.pal_format}")
            self.num_palettes = buf[pos]
            pos += 1
            self.colors_per_palette = buf[pos]
            pos += 1
            if self.colors_per_palette == 0:
                self.colors_per_palette = 256
            if self.num_palettes <= 0:
                raise ValueError("Palette count is 0.")

            pal_bytes = self.num_palettes * self.colors_per_palette * 2
            if pos + pal_bytes + 2 > n:
                raise ValueError("Truncated palette data.")

            for _ in range(self.num_palettes):
                pal: list[int] = []
                for _ in range(self.colors_per_palette):
                    c16, pos = _read_u16(buf, pos)
                    if self.pal_format == 17476:  # ARGB4444
                        a = ((c16 >> 12) & 0xF) * 17
                        r = ((c16 >> 8) & 0xF) * 17
                        g = ((c16 >> 4) & 0xF) * 17
                        b = (c16 & 0xF) * 17
                        pal.append((a << 24) | (r << 16) | (g << 8) | b)
                    else:  # 25861: RGB565 with 0xF81F transparent key
                        if c16 == 63519:
                            pal.append(0x00000000)
                        else:
                            r = ((c16 >> 11) & 0x1F) << 3
                            g = ((c16 >> 5) & 0x3F) << 2
                            b = (c16 & 0x1F) << 3
                            pal.append(0xFF000000 | (r << 16) | (g << 8) | b)
                self.palettes.append(pal)

            self.data_format, pos = _read_u16(buf, pos)
            if self.data_format not in VALID_DATA_FORMATS:
                raise ValueError(f"Unsupported module data format: {self.data_format}")

            if self.data_format == 25840:
                tmp = self.colors_per_palette - 1
                self.rle_mask = 1
                self.rle_shift = 0
                while tmp != 0:
                    tmp >>= 1
                    self.rle_mask <<= 1
                    self.rle_shift += 1
                self.rle_mask -= 1

            for _ in range(self.num_modules):
                if pos + 2 > n:
                    raise ValueError("Truncated module chunk length.")
                chunk_len, pos = _read_u16(buf, pos)
                if pos + chunk_len > n:
                    raise ValueError(f"Truncated module chunk ({chunk_len} bytes at offset {pos}/{n}).")
                self.module_chunks.append(buf[pos : pos + chunk_len])
                pos += chunk_len

        elif (self.flags & 0x20000000) != 0:
            if pos + 10 <= n and buf[pos + 2 : pos + 10] == b"\x89PNG\r\n\x1a\n":
                # Full embedded PNG template + fixed palette table (e.g. SGH-B3000)
                self.png_embedded_full = True
                png_len, pos = _read_u16(buf, pos)
                if pos + png_len + 2 > n:
                    raise ValueError("Truncated embedded PNG atlas block.")
                png_template = buf[pos : pos + png_len]
                pos += png_len
                self.num_palettes = buf[pos]
                pos += 1
                self.colors_per_palette = buf[pos]
                pos += 1
                if self.colors_per_palette == 0:
                    self.colors_per_palette = 256
                if self.num_palettes <= 0:
                    raise ValueError("PNG atlas palette count is 0.")

                plte_data_len = self.colors_per_palette * 3 + 4
                trns_data_len = self.colors_per_palette + 4
                pal_block_len = plte_data_len + trns_data_len
                if png_len < 41 + plte_data_len + 8 + trns_data_len:
                    raise ValueError("Embedded PNG atlas template smaller than PLTE/tRNS offsets.")
                if pos + self.num_palettes * pal_block_len > n:
                    raise ValueError("Truncated embedded PNG atlas palette table.")

                self.png_header_41 = png_template[:41]
                trns_hdr_off = 41 + plte_data_len
                self.png_trns_8 = png_template[trns_hdr_off : trns_hdr_off + 8]
                idat_off = trns_hdr_off + 8 + trns_data_len
                self.png_idat_iend = png_template[idat_off:]

                for _ in range(self.num_palettes):
                    pal_block = buf[pos : pos + pal_block_len]
                    pos += pal_block_len
                    plte_part = pal_block[:plte_data_len]
                    plte_rgb = plte_part[: self.colors_per_palette * 3]
                    trns_part = pal_block[plte_data_len:pal_block_len]
                    trns_alpha = trns_part[: self.colors_per_palette]
                    trns_crc = trns_part[self.colors_per_palette : trns_data_len]
                    self.png_trns_lens.append(self.colors_per_palette)

                    pal: list[int] = []
                    for c_i in range(self.colors_per_palette):
                        r = plte_rgb[c_i * 3]
                        g = plte_rgb[c_i * 3 + 1]
                        b = plte_rgb[c_i * 3 + 2]
                        a = trns_alpha[c_i]
                        pal.append((a << 24) | (r << 16) | (g << 8) | b)
                    self.palettes.append(pal)

                    png_bytes = (
                        self.png_header_41 + plte_part + self.png_trns_8 + trns_alpha + trns_crc + self.png_idat_iend
                    )
                    atlas = QImage.fromData(png_bytes, "PNG")
                    self.png_atlases.append(atlas.convertToFormat(QImage.Format_ARGB32))
            else:
                if pos + 53 > n:
                    raise ValueError("Truncated PNG atlas header.")
                self.num_palettes = buf[pos]
                pos += 1
                self.colors_per_palette = buf[pos]
                pos += 1
                if self.colors_per_palette == 0:
                    self.colors_per_palette = 256
                if self.num_palettes <= 0:
                    raise ValueError("PNG atlas palette count is 0.")
                idat_iend_len, pos = _read_u16(buf, pos)
                if pos + 49 + idat_iend_len > n:
                    raise ValueError("Truncated PNG atlas IDAT/IEND block.")

                self.png_header_41 = buf[pos : pos + 41]
                pos += 41
                self.png_trns_8 = buf[pos : pos + 8]
                pos += 8
                self.png_idat_iend = buf[pos : pos + idat_iend_len]
                pos += idat_iend_len

                if not self.png_header_41.startswith(b"\x89PNG\r\n\x1a\n"):
                    raise ValueError("Invalid PNG atlas signature.")

                plte_data_len = self.colors_per_palette * 3 + 4
                for _ in range(self.num_palettes):
                    if pos + 1 > n:
                        raise ValueError("Truncated PNG atlas tRNS length.")
                    trns_len = buf[pos]
                    pos += 1
                    self.png_trns_lens.append(trns_len)
                    pal_block_len = plte_data_len + trns_len + 4
                    if pos + pal_block_len > n:
                        raise ValueError("Truncated PNG atlas palette block.")
                    pal_block = buf[pos : pos + pal_block_len]
                    pos += pal_block_len

                    plte_part = pal_block[:plte_data_len]
                    plte_rgb = plte_part[: self.colors_per_palette * 3]
                    trns_raw = pal_block[plte_data_len : plte_data_len + trns_len]
                    trns_crc = pal_block[plte_data_len + trns_len : pal_block_len]
                    padded_trns = trns_raw + (b"\xff" * max(0, self.colors_per_palette - trns_len))

                    pal: list[int] = []
                    for c_i in range(self.colors_per_palette):
                        r = plte_rgb[c_i * 3]
                        g = plte_rgb[c_i * 3 + 1]
                        b = plte_rgb[c_i * 3 + 2]
                        a = padded_trns[c_i]
                        pal.append((a << 24) | (r << 16) | (g << 8) | b)
                    self.palettes.append(pal)

                    png_bytes = self.png_header_41 + plte_part + self.png_trns_8 + padded_trns + trns_crc + self.png_idat_iend
                    atlas = QImage.fromData(png_bytes, "PNG")
                    self.png_atlases.append(atlas.convertToFormat(QImage.Format_ARGB32))
        else:
            raise ValueError(f"Unsupported BSprite flags: 0x{self.flags:08X}")

        self.trailing_bytes = buf[pos:]

    def expected_alpha_size(self) -> int:
        return sum(w * h for w, h in zip(self.mod_w, self.mod_h) if w > 0 and h > 0)

    def expected_packed_alpha_size(self) -> int:
        return sum((((w + 1) >> 1) * h) for w, h in zip(self.mod_w, self.mod_h) if w > 0 and h > 0)

    def set_alpha_map(self, raw: bytes | None) -> None:
        self.alpha_map = bytearray(raw) if raw is not None else None
        if raw is not None:
            full_sz = self.expected_alpha_size()
            packed_sz = self.expected_packed_alpha_size()
            self.alpha_packed_4bit = (len(raw) < full_sz) and (packed_sz > 0) and (len(raw) >= packed_sz)
        else:
            self.alpha_packed_4bit = False
        self.clear_caches()

    def get_alpha_map_bytes(self) -> bytes | None:
        return bytes(self.alpha_map) if self.alpha_map is not None else None

    def set_alpha_view_mode(self, mode: str) -> None:
        if mode not in ("rgba", "rgb_only", "alpha_only"):
            raise ValueError(f"Unsupported alpha view mode: '{mode}'")
        if self.alpha_view_mode != mode:
            self.alpha_view_mode = mode
            self.clear_caches()

    def get_module_alpha_slice(self, mod_idx: int) -> tuple[int, int]:
        def _mod_len(w: int, h: int) -> int:
            if w <= 0 or h <= 0:
                return 0
            if self.alpha_packed_4bit:
                return ((w + 1) >> 1) * h
            return w * h

        offset = 0
        for i in range(mod_idx):
            offset += _mod_len(self.mod_w[i], self.mod_h[i])
        size = _mod_len(self.mod_w[mod_idx], self.mod_h[mod_idx])
        return offset, offset + size

    def _read_module_alpha_values(self, mod_idx: int) -> list[int] | None:
        """Decode a module's external alpha map (1B/px or packed 4-bit nibbles per d_n6260s.java)."""
        if self.alpha_map is None or not (0 <= mod_idx < self.num_modules):
            return None
        w, h = self.mod_w[mod_idx], self.mod_h[mod_idx]
        if w <= 0 or h <= 0:
            return None

        if not self.alpha_packed_4bit:
            start, end = self.get_module_alpha_slice(mod_idx)
            if end > len(self.alpha_map):
                return None
            return [self._decode_alpha_byte(self.alpha_map[start + p_i]) for p_i in range(w * h)]

        # Packed 4-bit nibbles (2 pixels/byte, row padded to even nibble count)
        n9 = 0
        for i in range(mod_idx):
            mw, mh = self.mod_w[i], self.mod_h[i]
            if mw > 0 and mh > 0:
                n9 += ((mw + 1) & ~1) * mh

        out = [0] * (w * h)
        n13 = 0
        amap = self.alpha_map
        amap_len = len(amap)
        odd_w = (w & 1) != 0
        for p_i in range(w * h):
            b_pos = (n9 + p_i + n13) >> 1
            if 0 <= b_pos < amap_len:
                raw_b = amap[b_pos]
                nib = (raw_b & 0xF0) if ((n9 + p_i) & 1) == 0 else ((raw_b << 4) & 0xF0)
                out[p_i] = nib | (nib >> 4)
            if odd_w and (p_i % w) == 0:
                n13 += 1
        return out

    def _write_module_alpha_values(self, mod_idx: int, alpha_vals: list[int]) -> None:
        if self.alpha_map is None:
            return
        w, h = self.mod_w[mod_idx], self.mod_h[mod_idx]
        if not self.alpha_packed_4bit:
            start, end = self.get_module_alpha_slice(mod_idx)
            if end > len(self.alpha_map):
                self.alpha_map.extend(b"\xff" * (end - len(self.alpha_map)))
            self.alpha_map[start:end] = bytes(self._encode_alpha_byte(v) for v in alpha_vals[: w * h])
            return

        n9 = 0
        for i in range(mod_idx):
            mw, mh = self.mod_w[i], self.mod_h[i]
            if mw > 0 and mh > 0:
                n9 += ((mw + 1) & ~1) * mh
        need_bytes = (n9 + ((w + 1) & ~1) * h) >> 1
        if need_bytes > len(self.alpha_map):
            self.alpha_map.extend(b"\xff" * (need_bytes - len(self.alpha_map)))

        n13 = 0
        odd_w = (w & 1) != 0
        for p_i in range(w * h):
            b_pos = (n9 + p_i + n13) >> 1
            nib = (alpha_vals[p_i] >> 4) & 0x0F
            if ((n9 + p_i) & 1) == 0:
                self.alpha_map[b_pos] = (self.alpha_map[b_pos] & 0x0F) | (nib << 4)
            else:
                self.alpha_map[b_pos] = (self.alpha_map[b_pos] & 0xF0) | nib
            if odd_w and (p_i % w) == 0:
                n13 += 1

    def _decode_alpha_byte(self, raw_b: int) -> int:
        if self.alpha_8bit:
            return raw_b & 0xFF
        return ((raw_b >> 4) & 0x0F) * 17

    def _encode_alpha_byte(self, alpha_val: int) -> int:
        alpha_val &= 0xFF
        if self.alpha_8bit:
            return alpha_val
        return ((alpha_val >> 4) & 0x0F) * 17

    def get_module_alpha_image(self, mod_idx: int) -> QImage:
        alpha_vals = self._read_module_alpha_values(mod_idx)
        if alpha_vals is None:
            return QImage()
        w, h = self.mod_w[mod_idx], self.mod_h[mod_idx]

        buf = bytearray(w * h * 4)
        for p_i, a8 in enumerate(alpha_vals):
            argb = 0xFF000000 | (a8 << 16) | (a8 << 8) | a8
            struct.pack_into("<I", buf, p_i * 4, argb)
        raw_buf = bytes(buf)
        return QImage(raw_buf, w, h, w * 4, QImage.Format_ARGB32).copy()

    def replace_module_alpha(self, mod_idx: int, image: QImage) -> None:
        if self.alpha_map is None:
            raise ValueError("This sprite does not have a paired alpha map.")
        if not (0 <= mod_idx < self.num_modules):
            raise IndexError(f"Module index out of range: {mod_idx}")
        if image.isNull():
            raise ValueError("Replacement alpha image is empty or invalid.")

        w, h = self.mod_w[mod_idx], self.mod_h[mod_idx]
        if image.width() != w or image.height() != h:
            raise ValueError(
                f"Alpha image dimensions ({image.width()}x{image.height()}) "
                f"must match module #{mod_idx} size ({w}x{h})."
            )

        img = image.convertToFormat(QImage.Format_ARGB32)
        has_transparency = any(
            img.pixelColor(x, y).alpha() < 255 for y in range(h) for x in range(w)
        )

        new_alpha: list[int] = [0] * (w * h)
        for y in range(h):
            row_off = y * w
            for x in range(w):
                qc = img.pixelColor(x, y)
                val = qc.alpha() if has_transparency else ((qc.red() * 299 + qc.green() * 587 + qc.blue() * 114) // 1000)
                new_alpha[row_off + x] = val & 0xFF

        self._write_module_alpha_values(mod_idx, new_alpha)
        self.clear_caches()

    def format_summary(self) -> str:
        if self.aframe_offset_bytes == 2:
            off_tag = " [16b-fm/af]"
        elif self.fmod_offset_bytes == 2:
            off_tag = " [16b-fm]"
        else:
            off_tag = ""
        alpha_bits = "4-bit packed" if self.alpha_packed_4bit else ("8-bit" if self.alpha_8bit else "4-bit")
        alpha_tag = f" + {alpha_bits} AlphaMap" if self.alpha_map is not None else ""
        lzma_tag = " [LZMA]" if self.lzma_compressed else ""
        if (self.flags & 0x20000000) != 0:
            kind = "PNG Atlas Full" if self.png_embedded_full else "PNG Atlas"
            return f"{kind} ({self.num_palettes} pal x {self.colors_per_palette} col){off_tag}{alpha_tag}{lzma_tag}"
        pal_name = {17476: "ARGB4444", 25861: "RGB565"}.get(self.pal_format, f"Pal:{self.pal_format}")
        fmt_name = {
            25840: "BitRLE",
            10225: "RLE128",
            22258: "PackBits",
            5632: "4-bit",
            1024: "2-bit",
            512: "1-bit",
            22018: "Raw8",
        }.get(self.data_format, str(self.data_format))
        return f"{fmt_name} / {pal_name} ({self.num_palettes} pal x {self.colors_per_palette} col){off_tag}{alpha_tag}{lzma_tag}"

    def clear_caches(self) -> None:
        self._module_cache.clear()
        self._frame_cache.clear()

    def _build_png_atlas_bytes(self, pal_idx: int) -> tuple[bytes, bytes, bytes, bytes]:
        pal = self.palettes[pal_idx]
        plte_rgb = bytearray(self.colors_per_palette * 3)
        padded_trns = bytearray(self.colors_per_palette)
        for c_i in range(self.colors_per_palette):
            argb = pal[c_i] if c_i < len(pal) else 0
            padded_trns[c_i] = (argb >> 24) & 0xFF
            plte_rgb[c_i * 3] = (argb >> 16) & 0xFF
            plte_rgb[c_i * 3 + 1] = (argb >> 8) & 0xFF
            plte_rgb[c_i * 3 + 2] = argb & 0xFF

        plte_rgb_b = bytes(plte_rgb)
        padded_trns_b = bytes(padded_trns)
        plte_crc = struct.pack(">I", zlib.crc32(b"PLTE" + plte_rgb_b) & 0xFFFFFFFF)
        trns_crc = struct.pack(">I", zlib.crc32(b"tRNS" + padded_trns_b) & 0xFFFFFFFF)
        return plte_rgb_b, plte_crc, padded_trns_b, trns_crc

    def set_palette_color(self, palette_idx: int, color_idx: int, argb: int) -> None:
        if not (0 <= palette_idx < self.num_palettes):
            raise IndexError(f"Palette index out of range: {palette_idx}")
        if not (0 <= color_idx < self.colors_per_palette):
            raise IndexError(f"Color index out of range: {color_idx}")

        a = (argb >> 24) & 0xFF
        r = (argb >> 16) & 0xFF
        g = (argb >> 8) & 0xFF
        b = argb & 0xFF

        if (self.flags & 0x1000000) != 0:
            if self.pal_format == 17476:
                a = (a >> 4) * 17
                r = (r >> 4) * 17
                g = (g >> 4) * 17
                b = (b >> 4) * 17
                argb = (a << 24) | (r << 16) | (g << 8) | b
            elif self.pal_format == 25861:
                if a < 128:
                    argb = 0x00000000
                else:
                    r = (r >> 3) << 3
                    g = (g >> 2) << 2
                    b = (b >> 3) << 3
                    argb = 0xFF000000 | (r << 16) | (g << 8) | b

        self.palettes[palette_idx][color_idx] = argb
        self.clear_caches()

        if (self.flags & 0x20000000) != 0 and palette_idx < len(self.png_atlases):
            plte_rgb, plte_crc, padded_trns, trns_crc = self._build_png_atlas_bytes(palette_idx)
            png_bytes = (
                self.png_header_41 + plte_rgb + plte_crc + self.png_trns_8 + padded_trns + trns_crc + self.png_idat_iend
            )
            self.png_atlases[palette_idx] = QImage.fromData(png_bytes, "PNG").convertToFormat(QImage.Format_ARGB32)

    def replace_module_image(self, mod_idx: int, image: QImage, palette_idx: int = 0) -> None:
        if (self.flags & 0x1000000) == 0:
            raise ValueError("Direct module replacement is only supported for indexed (0x1000000) BSprite files.")
        if not (0 <= mod_idx < self.num_modules):
            raise IndexError(f"Module index out of range: {mod_idx}")
        if image.isNull():
            raise ValueError("Replacement image is empty or invalid.")

        img = image.convertToFormat(QImage.Format_ARGB32)
        new_w, new_h = img.width(), img.height()
        if new_w <= 0 or new_h <= 0 or new_w > 65535 or new_h > 65535:
            raise ValueError(f"Invalid module dimensions: {new_w}x{new_h}.")

        pal_idx = max(0, min(palette_idx, max(0, self.num_palettes - 1)))
        pal = self.palettes[pal_idx]
        use_external_alpha = self.alpha_map is not None

        self.ensure_raw8_modules()

        transparent_idx: int | None = None
        pal_rgba: list[tuple[int, int, int, int]] = []
        for idx, argb in enumerate(pal):
            a = (argb >> 24) & 0xFF
            r = (argb >> 16) & 0xFF
            g = (argb >> 8) & 0xFF
            b = argb & 0xFF
            pal_rgba.append((a, r, g, b))
            if a < 16 and transparent_idx is None:
                transparent_idx = idx

        color_cache: dict[tuple[int, int, int, int], int] = {}
        new_indices = bytearray(new_w * new_h)
        new_alpha: list[int] | None = ([0] * (new_w * new_h)) if use_external_alpha else None

        for y in range(new_h):
            row_off = y * new_w
            for x in range(new_w):
                qc = img.pixelColor(x, y)
                a, r, g, b = qc.alpha(), qc.red(), qc.green(), qc.blue()

                if new_alpha is not None:
                    new_alpha[row_off + x] = a & 0xFF
                    key = (255, r, g, b)
                else:
                    key = (a, r, g, b)

                best = color_cache.get(key)
                if best is None:
                    ka, kr, kg, kb = key
                    if not use_external_alpha and ka < 128 and transparent_idx is not None:
                        best = transparent_idx
                    else:
                        best = 0
                        best_dist = 10**12
                        for p_i, (pa, pr, pg, pb) in enumerate(pal_rgba):
                            dr = kr - pr
                            dg = kg - pg
                            db = kb - pb
                            if use_external_alpha:
                                dist = dr * dr + dg * dg + db * db
                            else:
                                da = ka - pa
                                dist = da * da * 2 + dr * dr + dg * dg + db * db
                            if dist < best_dist:
                                best_dist = dist
                                best = p_i
                    color_cache[key] = best
                new_indices[row_off + x] = best

        if self.alpha_map is not None and new_alpha is not None:
            self._write_module_alpha_values(mod_idx, new_alpha)

        self.mod_w[mod_idx] = new_w
        self.mod_h[mod_idx] = new_h
        self.module_chunks[mod_idx] = bytes(new_indices)
        self.clear_caches()

    def find_transparent_index(self, palette_idx: int = 0) -> int:
        if not self.palettes:
            return 0
        pal = self.palettes[max(0, min(palette_idx, len(self.palettes) - 1))]
        for idx, argb in enumerate(pal):
            if ((argb >> 24) & 0xFF) < 16:
                return idx
        return 0

    def ensure_raw8_modules(self) -> None:
        if (self.flags & 0x1000000) == 0:
            raise ValueError("Direct pixel editing is only supported for indexed (0x1000000) BSprite files.")
        if self.data_format == 22018:
            return
        raw_chunks: list[bytes] = []
        for idx in range(self.num_modules):
            w_i, h_i = self.mod_w[idx], self.mod_h[idx]
            if w_i > 0 and h_i > 0 and idx < len(self.module_chunks):
                raw_chunks.append(bytes(self._decode_indices(self.module_chunks[idx], w_i * h_i)))
            else:
                raw_chunks.append(b"")
        self.module_chunks = raw_chunks
        self.data_format = 22018

    def add_blank_module(self, width: int, height: int, fill_index: int = 0) -> int:
        self.ensure_raw8_modules()
        width = max(1, min(65535, int(width)))
        height = max(1, min(65535, int(height)))
        fill_byte = int(fill_index) & 0xFF

        if self.version == 1:
            self.mod_x.append(0)
            self.mod_y.append(0)
        self.mod_w.append(width)
        self.mod_h.append(height)
        self.module_chunks.append(bytes([fill_byte] * (width * height)))
        self.num_modules += 1
        self.clear_caches()
        return self.num_modules - 1

    def ensure_frame_count(self, min_frames: int) -> None:
        if min_frames <= len(self.frame_fmod_count):
            return
        while len(self.frame_fmod_count) < min_frames:
            self.frame_fmod_count.append(0)
        self._rebuild_frame_starts()
        self.clear_caches()

    def _count_module_references(self, mod_idx: int) -> int:
        refs = 0
        for i in range(len(self.fmod_id)):
            fm_flags = self.fmod_flags[i]
            if (fm_flags & 0x10) != 0:
                continue
            target = self.fmod_id[i] | ((fm_flags & 0xC0) << 2)
            if target == mod_idx:
                refs += 1
        return refs

    def ensure_dedicated_tile_module(
        self,
        frame_idx: int,
        palette_idx: int = 0,
        tile_w: int = 10,
        tile_h: int = 10,
    ) -> int:
        self.ensure_raw8_modules()
        self.ensure_frame_count(frame_idx + 1)

        entries = self.get_frame_entries(frame_idx)
        if len(entries) == 1:
            ent = entries[0]
            mod_id = int(ent["target"])
            if (
                not ent["is_subframe"]
                and int(ent["ox"]) == 0
                and int(ent["oy"]) == 0
                and int(ent["transform"]) == 0
                and 0 <= mod_id < self.num_modules
                and self.mod_w[mod_id] == tile_w
                and self.mod_h[mod_id] == tile_h
                and self._count_module_references(mod_id) == 1
            ):
                return mod_id

        prev_img = self.render_frame(frame_idx, palette_idx, preserve_origin=True)
        canvas = QImage(tile_w, tile_h, QImage.Format_ARGB32)
        canvas.fill(0x00000000)
        if not prev_img.isNull():
            p = QPainter(canvas)
            p.drawImage(0, 0, prev_img)
            p.end()

        new_mod = self.add_blank_module(tile_w, tile_h, fill_index=self.find_transparent_index(palette_idx))
        self.replace_module_image(new_mod, canvas, palette_idx)

        while self.frame_fmod_count[frame_idx] > 0:
            self.remove_frame_entry(frame_idx, 0)
        self.add_frame_entry(frame_idx, target=new_mod, ox=0, oy=0, transform=0, is_subframe=False)
        return new_mod

    def get_module_pixel_index(self, mod_idx: int, x: int, y: int) -> int:
        if not (0 <= mod_idx < self.num_modules):
            return 0
        w, h = self.mod_w[mod_idx], self.mod_h[mod_idx]
        if not (0 <= x < w and 0 <= y < h):
            return 0
        indices = self._decode_indices(self.module_chunks[mod_idx], w * h)
        return indices[y * w + x]

    def set_module_pixel_index(self, mod_idx: int, x: int, y: int, color_idx: int) -> bool:
        self.ensure_raw8_modules()
        if not (0 <= mod_idx < self.num_modules):
            return False
        w, h = self.mod_w[mod_idx], self.mod_h[mod_idx]
        if not (0 <= x < w and 0 <= y < h):
            return False
        color_byte = max(0, min(self.colors_per_palette - 1, int(color_idx)))
        buf = bytearray(self.module_chunks[mod_idx])
        pos = y * w + x
        if pos >= len(buf) or buf[pos] == color_byte:
            return False
        buf[pos] = color_byte
        self.module_chunks[mod_idx] = bytes(buf)
        self.clear_caches()
        return True

    def to_bytes(self) -> bytes:
        out = bytearray()
        out.append(self.version & 0xFF)
        out.extend(struct.pack("<H", self.num_modules))

        if self.num_modules > 0:
            if self.version == 1:
                out.extend(bytes(x & 0xFF for x in self.mod_x))
                out.extend(bytes(y & 0xFF for y in self.mod_y))
            out.extend(struct.pack(f"<{self.num_modules}H", *self.mod_w))
            out.extend(struct.pack(f"<{self.num_modules}H", *self.mod_h))

        num_fmod = len(self.fmod_id)
        out.extend(struct.pack("<H", num_fmod))
        if num_fmod > 0:
            off_fmt = f"<{num_fmod}{'h' if self.fmod_offset_bytes == 2 else 'b'}"
            out.extend(bytes(v & 0xFF for v in self.fmod_id))
            out.extend(struct.pack(off_fmt, *self.fmod_ox))
            out.extend(struct.pack(off_fmt, *self.fmod_oy))
            out.extend(bytes(v & 0xFF for v in self.fmod_flags))

        num_frames = len(self.frame_fmod_count)
        out.extend(struct.pack("<H", num_frames))
        if num_frames > 0:
            out.extend(bytes(v & 0xFF for v in self.frame_fmod_count))

        num_aframes = len(self.aframe_id)
        out.extend(struct.pack("<H", num_aframes))
        if num_aframes > 0:
            a_fmt = f"<{num_aframes}{'h' if self.aframe_offset_bytes == 2 else 'b'}"
            out.extend(bytes(v & 0xFF for v in self.aframe_id))
            out.extend(bytes(v & 0xFF for v in self.aframe_dur))
            out.extend(struct.pack(a_fmt, *self.aframe_ox))
            out.extend(struct.pack(a_fmt, *self.aframe_oy))
            out.extend(bytes(v & 0xFF for v in self.aframe_flags))

        num_anims = len(self.anim_aframe_count)
        out.extend(struct.pack("<H", num_anims))
        if num_anims > 0:
            out.extend(bytes(v & 0xFF for v in self.anim_aframe_count))

        if self.num_modules <= 0:
            return bytes(out)

        out.extend(self.pre_flags_bytes[:2].ljust(2, b"\x00"))
        out.extend(struct.pack("<I", self.flags))

        if (self.flags & 0x1000000) != 0:
            out.extend(struct.pack("<H", self.pal_format))
            out.append(self.num_palettes & 0xFF)
            out.append(0 if self.colors_per_palette == 256 else (self.colors_per_palette & 0xFF))

            for pal in self.palettes:
                for argb in pal:
                    a = (argb >> 24) & 0xFF
                    r = (argb >> 16) & 0xFF
                    g = (argb >> 8) & 0xFF
                    b = argb & 0xFF
                    if self.pal_format == 17476:
                        c16 = ((a >> 4) << 12) | ((r >> 4) << 8) | ((g >> 4) << 4) | (b >> 4)
                    elif self.pal_format == 25861:
                        if a < 128:
                            c16 = 63519
                        else:
                            c16 = ((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3)
                            if c16 == 63519:
                                c16 = 63551
                    else:
                        c16 = 0
                    out.extend(struct.pack("<H", c16))

            out.extend(struct.pack("<H", self.data_format))
            for chunk in self.module_chunks:
                out.extend(struct.pack("<H", len(chunk)))
                out.extend(chunk)

        elif (self.flags & 0x20000000) != 0:
            if self.png_embedded_full:
                plte0, plte_crc0, trns0, trns_crc0 = self._build_png_atlas_bytes(0)
                template_png = (
                    self.png_header_41 + plte0 + plte_crc0 + self.png_trns_8 + trns0 + trns_crc0 + self.png_idat_iend
                )
                out.extend(struct.pack("<H", len(template_png)))
                out.extend(template_png)
                out.append(self.num_palettes & 0xFF)
                out.append(0 if self.colors_per_palette == 256 else (self.colors_per_palette & 0xFF))
                for pal_idx in range(self.num_palettes):
                    plte_rgb, plte_crc, padded_trns, trns_crc = self._build_png_atlas_bytes(pal_idx)
                    out.extend(plte_rgb)
                    out.extend(plte_crc)
                    out.extend(padded_trns)
                    out.extend(trns_crc)
            else:
                out.append(self.num_palettes & 0xFF)
                out.append(0 if self.colors_per_palette == 256 else (self.colors_per_palette & 0xFF))
                out.extend(struct.pack("<H", len(self.png_idat_iend)))
                out.extend(self.png_header_41)
                out.extend(self.png_trns_8)
                out.extend(self.png_idat_iend)

                for pal_idx in range(self.num_palettes):
                    plte_rgb, plte_crc, padded_trns, trns_crc = self._build_png_atlas_bytes(pal_idx)
                    trns_len = self.colors_per_palette
                    while trns_len > 0 and padded_trns[trns_len - 1] == 0xFF:
                        trns_len -= 1
                    if pal_idx < len(self.png_trns_lens):
                        trns_len = max(trns_len, self.png_trns_lens[pal_idx])
                    trns_len = min(255, trns_len)
                    out.append(trns_len & 0xFF)
                    out.extend(plte_rgb)
                    out.extend(plte_crc)
                    out.extend(padded_trns[:trns_len])
                    out.extend(trns_crc)

        out.extend(self.trailing_bytes)
        raw_out = bytes(out)
        if self.lzma_compressed:
            return compress_lzma_blob(raw_out, self._lzma_prefix)
        return raw_out

    def _decode_indices(self, chunk: bytes, pixel_count: int) -> list[int]:
        out: list[int] = []
        i = 0
        n = len(chunk)
        fmt = self.data_format

        if fmt == 25840:
            mask = self.rle_mask
            shift = self.rle_shift
            while len(out) < pixel_count and i < n:
                b = chunk[i]
                i += 1
                color_idx = b & mask
                run = (b >> shift) + 1
                out.extend([color_idx] * run)
        elif fmt == 10225:
            while len(out) < pixel_count and i < n:
                b = chunk[i]
                i += 1
                if b > 127:
                    color_idx = chunk[i]
                    i += 1
                    out.extend([color_idx] * (b - 128))
                else:
                    out.append(b)
        elif fmt == 22258:
            while len(out) < pixel_count and i < n:
                b = chunk[i]
                i += 1
                if b > 127:
                    cnt = b - 128
                    out.extend(chunk[i : i + cnt])
                    i += cnt
                else:
                    val = chunk[i]
                    i += 1
                    out.extend([val] * b)
        elif fmt == 5632:
            while len(out) < pixel_count and i < n:
                b = chunk[i]
                i += 1
                out.append((b >> 4) & 0x0F)
                out.append(b & 0x0F)
        elif fmt == 1024:
            while len(out) < pixel_count and i < n:
                b = chunk[i]
                i += 1
                out.append((b >> 6) & 0x03)
                out.append((b >> 4) & 0x03)
                out.append((b >> 2) & 0x03)
                out.append(b & 0x03)
        elif fmt == 512:
            while len(out) < pixel_count and i < n:
                b = chunk[i]
                i += 1
                for bit in range(7, -1, -1):
                    out.append((b >> bit) & 0x01)
        elif fmt == 22018:
            out.extend(chunk[:pixel_count])

        if len(out) < pixel_count:
            out.extend([0] * (pixel_count - len(out)))
        return out[:pixel_count]

    def get_module_image(self, mod_idx: int, palette_idx: int = 0) -> QImage:
        if mod_idx < 0 or mod_idx >= self.num_modules:
            return QImage()

        pal_idx = max(0, min(palette_idx, max(0, self.num_palettes - 1)))
        key = (mod_idx, pal_idx)
        if key in self._module_cache:
            return self._module_cache[key]

        w = self.mod_w[mod_idx]
        h = self.mod_h[mod_idx]
        if w <= 0 or h <= 0:
            img = QImage()
            self._module_cache[key] = img
            return img

        if self.alpha_map is not None and self.alpha_view_mode == "alpha_only":
            img = self.get_module_alpha_image(mod_idx)
            self._module_cache[key] = img
            return img

        if (self.flags & 0x20000000) != 0 and self.png_atlases:
            atlas = self.png_atlases[pal_idx]
            mx = self.mod_x[mod_idx] if mod_idx < len(self.mod_x) else 0
            my = self.mod_y[mod_idx] if mod_idx < len(self.mod_y) else 0
            img = atlas.copy(mx, my, w, h)
            self._module_cache[key] = img
            return img

        if mod_idx >= len(self.module_chunks) or not self.palettes:
            img = QImage()
            self._module_cache[key] = img
            return img

        pal = self.palettes[pal_idx]
        indices = self._decode_indices(self.module_chunks[mod_idx], w * h)
        argb_buf = bytearray(w * h * 4)

        alpha_vals = None
        if self.alpha_map is not None and self.alpha_view_mode == "rgba":
            alpha_vals = self._read_module_alpha_values(mod_idx)

        if alpha_vals is not None:
            for p_i, c_idx in enumerate(indices):
                rgb = (pal[c_idx] if c_idx < len(pal) else 0) & 0x00FFFFFF
                a8 = 0 if rgb == 0xFF00FF else alpha_vals[p_i]
                struct.pack_into("<I", argb_buf, p_i * 4, (a8 << 24) | rgb)
        else:
            for p_i, c_idx in enumerate(indices):
                argb = pal[c_idx] if c_idx < len(pal) else 0
                struct.pack_into("<I", argb_buf, p_i * 4, argb)

        raw_buf = bytes(argb_buf)
        img = QImage(raw_buf, w, h, w * 4, QImage.Format_ARGB32).copy()
        self._module_cache[key] = img
        return img

    def render_fmod_by_index(self, fmod_idx: int, palette_idx: int = 0) -> QImage:
        if fmod_idx < 0 or fmod_idx >= len(self.fmod_id):
            return QImage()

        pal_idx = max(0, min(palette_idx, max(0, self.num_palettes - 1)))
        fm_flags = self.fmod_flags[fmod_idx]
        target = self.fmod_id[fmod_idx] | ((fm_flags & 0xC0) << 2)

        if (fm_flags & 0x10) != 0:
            return self.render_frame(target, pal_idx, flags=fm_flags & 0x0F, preserve_origin=False)

        img = self.get_module_image(target, pal_idx)
        if not img.isNull() and (fm_flags & 0x07) != 0:
            img = img.transformed(_qt_transform_for_flags(fm_flags))
        return img

    def _collect_draw_ops(
        self,
        frame_idx: int,
        ox: int,
        oy: int,
        flags: int,
        ops: list[tuple[int, int, int, int]],
        depth: int = 0,
    ) -> None:
        if depth > 8 or frame_idx < 0 or frame_idx >= len(self.frame_fmod_count):
            return

        start = self.frame_fmod_start[frame_idx]
        count = self.frame_fmod_count[frame_idx]

        for i in range(count):
            idx = start + i
            fm_flags = self.fmod_flags[idx]
            target = self.fmod_id[idx] | ((fm_flags & 0xC0) << 2)
            dx = self.fmod_ox[idx]
            dy = self.fmod_oy[idx]
            next_flags = flags ^ (fm_flags & 0x0F)

            if (fm_flags & 0x10) != 0:
                nx = ox - dx if (flags & 1) != 0 else ox + dx
                ny = oy - dy if (flags & 2) != 0 else oy + dy
                self._collect_draw_ops(target, nx, ny, next_flags, ops, depth + 1)
            else:
                mw = self.mod_w[target] if 0 <= target < self.num_modules else 0
                mh = self.mod_h[target] if 0 <= target < self.num_modules else 0
                if (flags & 4) != 0:
                    ny = oy - (dx + mw) if (flags & 1) != 0 else oy + dx
                    nx = ox - (dy + mh) if (flags & 2) != 0 else ox + dy
                else:
                    nx = ox - (dx + mw) if (flags & 1) != 0 else ox + dx
                    ny = oy - (dy + mh) if (flags & 2) != 0 else oy + dy
                ops.append((target, nx, ny, next_flags))

    def _ops_to_render_parts(
        self,
        ops: list[tuple[int, int, int, int]],
        palette_idx: int,
    ) -> list[tuple[QImage, int, int]]:
        pal_idx = max(0, min(palette_idx, max(0, self.num_palettes - 1)))
        parts: list[tuple[QImage, int, int]] = []
        for mod_id, x, y, m_flags in ops:
            mod_img = self.get_module_image(mod_id, pal_idx)
            if mod_img.isNull():
                continue
            if (m_flags & 0x07) != 0:
                mod_img = mod_img.transformed(_qt_transform_for_flags(m_flags))
            parts.append((mod_img, x, y))
        return parts

    def collect_frame_render_parts(
        self,
        frame_idx: int,
        ox: int = 0,
        oy: int = 0,
        palette_idx: int = 0,
        flags: int = 0,
    ) -> list[tuple[QImage, int, int]]:
        ops: list[tuple[int, int, int, int]] = []
        self._collect_draw_ops(frame_idx, ox, oy, flags, ops)
        return self._ops_to_render_parts(ops, palette_idx)

    def collect_anim_render_parts(
        self,
        anim_idx: int,
        aframe_idx: int = 0,
        ox: int = 0,
        oy: int = 0,
        palette_idx: int = 0,
        flags: int = 0,
    ) -> list[tuple[QImage, int, int]]:
        if not self.anim_aframe_count:
            return self.collect_frame_render_parts(0, ox, oy, palette_idx, flags)

        if anim_idx < 0 or anim_idx >= len(self.anim_aframe_count):
            anim_idx = 0
        count = self.anim_aframe_count[anim_idx]
        if count <= 0:
            return []

        af = max(0, min(aframe_idx, count - 1))
        n6 = self.anim_aframe_start[anim_idx] + af
        if n6 >= len(self.aframe_id):
            return []

        af_flags = self.aframe_flags[n6]
        frame_id = self.aframe_id[n6] | ((af_flags & 0xC0) << 2)
        dx = self.aframe_ox[n6]
        dy = self.aframe_oy[n6]
        nx = ox - dx if (flags & 1) != 0 else ox + dx
        ny = oy - dy if (flags & 2) != 0 else oy + dy
        next_flags = flags ^ (af_flags & 0x0F)

        return self.collect_frame_render_parts(frame_id, nx, ny, palette_idx, next_flags)

    def render_anim_frame(self, anim_idx: int, aframe_idx: int = 0, palette_idx: int = 0) -> QImage:
        parts = self.collect_anim_render_parts(anim_idx, aframe_idx, 0, 0, palette_idx)
        if not parts:
            return QImage()
        min_x = min(x for _, x, _ in parts)
        min_y = min(y for _, _, y in parts)
        max_x = max(x + img.width() for img, x, _ in parts)
        max_y = max(y + img.height() for img, _, y in parts)
        if max_x <= min_x or max_y <= min_y:
            return QImage()
        canvas = QImage(max_x - min_x, max_y - min_y, QImage.Format_ARGB32)
        canvas.fill(0x00000000)
        p = QPainter(canvas)
        for img, x, y in parts:
            p.drawImage(x - min_x, y - min_y, img)
        p.end()
        return canvas

    def _fmod_offset_limits(self) -> tuple[int, int]:
        return (-32768, 32767) if self.fmod_offset_bytes == 2 else (-128, 127)

    def _aframe_offset_limits(self) -> tuple[int, int]:
        return (-32768, 32767) if self.aframe_offset_bytes == 2 else (-128, 127)

    def _rebuild_frame_starts(self) -> None:
        self.frame_fmod_start = []
        acc = 0
        for cnt in self.frame_fmod_count:
            self.frame_fmod_start.append(acc)
            acc += cnt

    def _rebuild_anim_starts(self) -> None:
        self.anim_aframe_start = []
        acc = 0
        for cnt in self.anim_aframe_count:
            self.anim_aframe_start.append(acc)
            acc += cnt

    def get_frame_entries(self, frame_idx: int) -> list[dict[str, int | bool]]:
        if not (0 <= frame_idx < len(self.frame_fmod_count)):
            return []
        start = self.frame_fmod_start[frame_idx]
        count = self.frame_fmod_count[frame_idx]
        entries: list[dict[str, int | bool]] = []
        for i in range(count):
            idx = start + i
            fm_flags = self.fmod_flags[idx]
            target = self.fmod_id[idx] | ((fm_flags & 0xC0) << 2)
            entries.append({
                "target": target,
                "is_subframe": bool(fm_flags & 0x10),
                "ox": self.fmod_ox[idx],
                "oy": self.fmod_oy[idx],
                "transform": fm_flags & 0x07,
                "raw_flags": fm_flags,
            })
        return entries

    def update_frame_entry(
        self,
        frame_idx: int,
        local_idx: int,
        target: int,
        ox: int,
        oy: int,
        transform: int,
        is_subframe: bool,
    ) -> None:
        if not (0 <= frame_idx < len(self.frame_fmod_count)):
            raise IndexError(f"Frame index out of range: {frame_idx}")
        count = self.frame_fmod_count[frame_idx]
        if not (0 <= local_idx < count):
            raise IndexError(f"Frame-module index out of range: {local_idx}")

        lo, hi = self._fmod_offset_limits()
        idx = self.frame_fmod_start[frame_idx] + local_idx
        target = max(0, min(1023, int(target)))
        ox = max(lo, min(hi, int(ox)))
        oy = max(lo, min(hi, int(oy)))
        transform = int(transform) & 0x07

        preserved = self.fmod_flags[idx] & 0x28
        high_bits = (target >> 2) & 0xC0
        sub_bit = 0x10 if is_subframe else 0x00

        self.fmod_id[idx] = target & 0xFF
        self.fmod_ox[idx] = ox
        self.fmod_oy[idx] = oy
        self.fmod_flags[idx] = preserved | high_bits | sub_bit | transform
        self.clear_caches()

    def add_frame_entry(
        self,
        frame_idx: int,
        target: int = 0,
        ox: int = 0,
        oy: int = 0,
        transform: int = 0,
        is_subframe: bool = False,
    ) -> int:
        if not (0 <= frame_idx < len(self.frame_fmod_count)):
            raise IndexError(f"Frame index out of range: {frame_idx}")
        count = self.frame_fmod_count[frame_idx]
        if count >= 255:
            raise ValueError("A single frame cannot exceed 255 frame-modules.")

        lo, hi = self._fmod_offset_limits()
        insert_pos = self.frame_fmod_start[frame_idx] + count
        target = max(0, min(1023, int(target)))
        flags = ((target >> 2) & 0xC0) | (0x10 if is_subframe else 0x00) | (int(transform) & 0x07)

        self.fmod_id.insert(insert_pos, target & 0xFF)
        self.fmod_ox.insert(insert_pos, max(lo, min(hi, int(ox))))
        self.fmod_oy.insert(insert_pos, max(lo, min(hi, int(oy))))
        self.fmod_flags.insert(insert_pos, flags)
        self.frame_fmod_count[frame_idx] = count + 1
        self._rebuild_frame_starts()
        self.clear_caches()
        return count

    def remove_frame_entry(self, frame_idx: int, local_idx: int) -> None:
        if not (0 <= frame_idx < len(self.frame_fmod_count)):
            raise IndexError(f"Frame index out of range: {frame_idx}")
        count = self.frame_fmod_count[frame_idx]
        if not (0 <= local_idx < count):
            raise IndexError(f"Frame-module index out of range: {local_idx}")

        pos = self.frame_fmod_start[frame_idx] + local_idx
        del self.fmod_id[pos]
        del self.fmod_ox[pos]
        del self.fmod_oy[pos]
        del self.fmod_flags[pos]
        self.frame_fmod_count[frame_idx] = count - 1
        self._rebuild_frame_starts()
        self.clear_caches()

    def move_frame_entry(self, frame_idx: int, local_idx: int, delta: int) -> int:
        if not (0 <= frame_idx < len(self.frame_fmod_count)):
            return local_idx
        count = self.frame_fmod_count[frame_idx]
        new_local = local_idx + delta
        if not (0 <= local_idx < count and 0 <= new_local < count):
            return local_idx

        base = self.frame_fmod_start[frame_idx]
        a, b = base + local_idx, base + new_local
        for arr in (self.fmod_id, self.fmod_ox, self.fmod_oy, self.fmod_flags):
            arr[a], arr[b] = arr[b], arr[a]
        self.clear_caches()
        return new_local

    def get_anim_entries(self, anim_idx: int) -> list[dict[str, int]]:
        if not (0 <= anim_idx < len(self.anim_aframe_count)):
            return []
        start = self.anim_aframe_start[anim_idx]
        count = self.anim_aframe_count[anim_idx]
        entries: list[dict[str, int]] = []
        for i in range(count):
            idx = start + i
            af_flags = self.aframe_flags[idx]
            frame_id = self.aframe_id[idx] | ((af_flags & 0xC0) << 2)
            entries.append({
                "frame_id": frame_id,
                "dur": self.aframe_dur[idx],
                "ox": self.aframe_ox[idx],
                "oy": self.aframe_oy[idx],
                "transform": af_flags & 0x07,
                "raw_flags": af_flags,
            })
        return entries

    def update_anim_entry(
        self,
        anim_idx: int,
        local_idx: int,
        frame_id: int,
        dur: int,
        ox: int,
        oy: int,
        transform: int,
    ) -> None:
        if not (0 <= anim_idx < len(self.anim_aframe_count)):
            raise IndexError(f"Animation index out of range: {anim_idx}")
        count = self.anim_aframe_count[anim_idx]
        if not (0 <= local_idx < count):
            raise IndexError(f"Anim-frame index out of range: {local_idx}")

        lo, hi = self._aframe_offset_limits()
        idx = self.anim_aframe_start[anim_idx] + local_idx
        frame_id = max(0, min(1023, int(frame_id)))
        dur = max(0, min(255, int(dur)))
        ox = max(lo, min(hi, int(ox)))
        oy = max(lo, min(hi, int(oy)))
        transform = int(transform) & 0x07

        preserved = self.aframe_flags[idx] & 0x38
        high_bits = (frame_id >> 2) & 0xC0

        self.aframe_id[idx] = frame_id & 0xFF
        self.aframe_dur[idx] = dur
        self.aframe_ox[idx] = ox
        self.aframe_oy[idx] = oy
        self.aframe_flags[idx] = preserved | high_bits | transform
        self.clear_caches()

    def add_anim_entry(
        self,
        anim_idx: int,
        frame_id: int = 0,
        dur: int = 2,
        ox: int = 0,
        oy: int = 0,
        transform: int = 0,
    ) -> int:
        if not (0 <= anim_idx < len(self.anim_aframe_count)):
            raise IndexError(f"Animation index out of range: {anim_idx}")
        count = self.anim_aframe_count[anim_idx]
        if count >= 255:
            raise ValueError("A single animation cannot exceed 255 anim-frames.")

        lo, hi = self._aframe_offset_limits()
        insert_pos = self.anim_aframe_start[anim_idx] + count
        frame_id = max(0, min(1023, int(frame_id)))
        flags = ((frame_id >> 2) & 0xC0) | (int(transform) & 0x07)

        self.aframe_id.insert(insert_pos, frame_id & 0xFF)
        self.aframe_dur.insert(insert_pos, max(0, min(255, int(dur))))
        self.aframe_ox.insert(insert_pos, max(lo, min(hi, int(ox))))
        self.aframe_oy.insert(insert_pos, max(lo, min(hi, int(oy))))
        self.aframe_flags.insert(insert_pos, flags)
        self.anim_aframe_count[anim_idx] = count + 1
        self._rebuild_anim_starts()
        self.clear_caches()
        return count

    def remove_anim_entry(self, anim_idx: int, local_idx: int) -> None:
        if not (0 <= anim_idx < len(self.anim_aframe_count)):
            raise IndexError(f"Animation index out of range: {anim_idx}")
        count = self.anim_aframe_count[anim_idx]
        if not (0 <= local_idx < count):
            raise IndexError(f"Anim-frame index out of range: {local_idx}")

        pos = self.anim_aframe_start[anim_idx] + local_idx
        del self.aframe_id[pos]
        del self.aframe_dur[pos]
        del self.aframe_ox[pos]
        del self.aframe_oy[pos]
        del self.aframe_flags[pos]
        self.anim_aframe_count[anim_idx] = count - 1
        self._rebuild_anim_starts()
        self.clear_caches()

    def move_anim_entry(self, anim_idx: int, local_idx: int, delta: int) -> int:
        if not (0 <= anim_idx < len(self.anim_aframe_count)):
            return local_idx
        count = self.anim_aframe_count[anim_idx]
        new_local = local_idx + delta
        if not (0 <= local_idx < count and 0 <= new_local < count):
            return local_idx

        base = self.anim_aframe_start[anim_idx]
        a, b = base + local_idx, base + new_local
        for arr in (self.aframe_id, self.aframe_dur, self.aframe_ox, self.aframe_oy, self.aframe_flags):
            arr[a], arr[b] = arr[b], arr[a]
        self.clear_caches()
        return new_local

    def _compose_parts_with_origin(
        self,
        parts: list[tuple[QImage, int, int]],
    ) -> tuple[QImage, int, int]:
        if not parts:
            return QImage(), 0, 0
        min_x = min(0, *(x for _, x, _ in parts))
        min_y = min(0, *(y for _, _, y in parts))
        max_x = max(1, *(x + img.width() for img, x, _ in parts))
        max_y = max(1, *(y + img.height() for img, _, y in parts))
        canvas = QImage(max_x - min_x, max_y - min_y, QImage.Format_ARGB32)
        canvas.fill(0x00000000)
        p = QPainter(canvas)
        for img, x, y in parts:
            p.drawImage(x - min_x, y - min_y, img)
        p.end()
        return canvas, -min_x, -min_y

    def render_frame_with_origin(
        self,
        frame_idx: int,
        palette_idx: int = 0,
        flags: int = 0,
    ) -> tuple[QImage, int, int]:
        parts = self.collect_frame_render_parts(frame_idx, 0, 0, palette_idx, flags)
        return self._compose_parts_with_origin(parts)

    def render_anim_frame_with_origin(
        self,
        anim_idx: int,
        aframe_idx: int = 0,
        palette_idx: int = 0,
    ) -> tuple[QImage, int, int]:
        parts = self.collect_anim_render_parts(anim_idx, aframe_idx, 0, 0, palette_idx)
        return self._compose_parts_with_origin(parts)

    def render_frame(
        self,
        frame_idx: int,
        palette_idx: int = 0,
        flags: int = 0,
        preserve_origin: bool = True,
    ) -> QImage:
        pal_idx = max(0, min(palette_idx, max(0, self.num_palettes - 1)))
        key = (frame_idx, pal_idx, flags & 0x07, preserve_origin)
        if key in self._frame_cache:
            return self._frame_cache[key]

        prepared = self.collect_frame_render_parts(frame_idx, 0, 0, pal_idx, flags)
        if not prepared:
            empty = QImage()
            self._frame_cache[key] = empty
            return empty

        min_x = 0 if preserve_origin else 10**6
        min_y = 0 if preserve_origin else 10**6
        max_x = 1 if preserve_origin else -(10**6)
        max_y = 1 if preserve_origin else -(10**6)

        for mod_img, x, y in prepared:
            min_x = min(min_x, x)
            min_y = min(min_y, y)
            max_x = max(max_x, x + mod_img.width())
            max_y = max(max_y, y + mod_img.height())

        if max_x <= min_x or max_y <= min_y:
            empty = QImage()
            self._frame_cache[key] = empty
            return empty

        canvas = QImage(max_x - min_x, max_y - min_y, QImage.Format_ARGB32)
        canvas.fill(0x00000000)
        painter = QPainter(canvas)
        for mod_img, x, y in prepared:
            painter.drawImage(x - min_x, y - min_y, mod_img)
        painter.end()

        self._frame_cache[key] = canvas
        return canvas


class BrickTilesetResolver:
    """Resolves all brick visuals from /l against /si entries across 10px and 20px builds."""

    def __init__(
        self,
        si_entries: list[bytes],
        brick_attributes: list[dict[str, int]],
        brick_properties: list[dict[str, Any]],
        tileset_map: dict[str, Any] | None,
        tile_px: int | None = None,
        si1_entries: list[bytes] | None = None,
        class_profile: Any | None = None,
    ) -> None:
        self._si_entries = si_entries
        self._si1_entries = si1_entries
        self._si_sprites: dict[tuple[str, int], BSprite | None] = {}
        self._class_profile = class_profile

        ts_src = getattr(class_profile, "brick_tileset_source", None) if class_profile is not None else None
        self.si_tileset_entry: int = (
            int(ts_src[1]) if (ts_src is not None and ts_src[0] == "si") else SI_BRICK_TILESET_ENTRY
        )

        base_sprite = self.get_si_sprite(self.si_tileset_entry)
        if base_sprite is None:
            raise ValueError(f"Missing brick tileset sprite at /si[{self.si_tileset_entry}].")
        self.sprite: BSprite = base_sprite
        prof_tp = getattr(class_profile, "tile_px", None) if class_profile is not None else None
        self.tile_px: int = (
            tile_px
            if tile_px is not None
            else (prof_tp if prof_tp is not None else detect_tile_px_from_si(si_entries, tileset_entry=self.si_tileset_entry))
        )

        self.attrs_by_id: dict[int, dict[str, int]] = {
            int(item["tile_id"]): item for item in brick_attributes
        }
        self.tileset_grid: list[list[int]] = tileset_map["grid"] if tileset_map else []
        self.brick_defs: dict[tuple[int, int], list[int]] = {}
        self.brick_rules: dict[tuple[int, int], tuple[int, int]] = {}
        self.world_configs: list[list[int]] = []

        tag2_rows = [
            [int(v) for v in rec.get("values", [])]
            for rec in brick_properties
            if int(rec.get("tag", -1)) == 2 and len(rec.get("values", [])) >= 7
        ]
        max_tag2_len = max((len(r) for r in tag2_rows), default=0)
        if tag2_rows:
            col5_is_behavior = any(r[5] < 0 or r[5] > 6 for r in tag2_rows)
            col56_are_dims = all(0 <= r[5] <= 6 and 0 <= r[6] <= 6 for r in tag2_rows)
            col4_is_behavior = any(r[4] < 0 or r[4] > 6 for r in tag2_rows)
            self.compact_brick_defs = (not col5_is_behavior) and col56_are_dims and (col4_is_behavior or max_tag2_len <= 12)
        else:
            self.compact_brick_defs = False

        self._rule_w_idx: int = 5 if self.compact_brick_defs else 6
        self._rule_h_idx: int = 6 if self.compact_brick_defs else 7
        self._overlay_offset_idx: int = 7 if self.compact_brick_defs else 8
        self._overlay_anim_idx: int = 8 if self.compact_brick_defs else 9

        if class_profile is not None:
            if getattr(class_profile, "rule_w_col", None) is not None and getattr(class_profile, "rule_h_col", None) is not None:
                self._rule_w_idx = int(class_profile.rule_w_col)
                self._rule_h_idx = int(class_profile.rule_h_col)
                self.compact_brick_defs = self._rule_w_idx == 5
                if getattr(class_profile, "overlay_col", None) is not None:
                    self._overlay_offset_idx = int(class_profile.overlay_col)
                    self._overlay_anim_idx = self._overlay_offset_idx + 1

        for rec in brick_properties:
            tag = int(rec.get("tag", -1))
            vals = [int(v) for v in rec.get("values", [])]
            if tag == 2 and len(vals) > self._rule_h_idx:
                mat, var = vals[1], vals[2]
                self.brick_defs[(mat, var)] = vals
                self.brick_rules[(mat, var)] = (vals[self._rule_w_idx], vals[self._rule_h_idx])
            elif tag == 6 and len(vals) >= 5:
                self.world_configs.append(vals)

        self._si1_base_offset: int = self._detect_si1_base_offset()
        self.si_overlay_base, self.si_switch_entry = self._detect_si_overlay_layout()

        if class_profile is not None:
            ov_src = getattr(class_profile, "overlay_source_base", None)
            if ov_src is not None:
                ov_arch, ov_base = ov_src
                if ov_arch == "si1" and bool(self._si1_entries):
                    self.si_overlay_base = 20
                    self.si_switch_entry = 29
                    self._si1_base_offset = 20 - int(ov_base)
                elif ov_arch == "si" and not self._si1_entries:
                    self.si_overlay_base = int(ov_base)
                    sw_src = getattr(class_profile, "switch_source", None)
                    self.si_switch_entry = int(sw_src[1]) if (sw_src and sw_src[0] == "si") else (int(ov_base) + 9)

        self._patch_lookup: dict[int, tuple[int, int]] = {}
        self._build_patch_lookup()
        self._render_cache: dict[tuple[int, int, int, int], BrickSpriteRender] = {}

    def _detect_si1_base_offset(self) -> int:
        """Auto-detect logical-to-/si1 index offset across split builds:
        - sghe900: /si1[0]+alpha[1] (doors), overlays start at /si1[2] -> offset 18
        - n80:     /si1[0] (doors, no alpha), overlays start at /si1[1] -> offset 19
        - razrv8:  no doors in /si1, overlays start at /si1[0] -> offset 20
        """
        si1 = self._si1_entries
        if not si1:
            return 19

        if len(si1) > 1 and si1[1] and not is_valid_bsprite(si1[1]):
            return 18
        if len(si1) >= 26 and (
            (len(si1) > 13 and si1[13] and not is_valid_bsprite(si1[13]))
            or (len(si1) > 26 and si1[26] and not is_valid_bsprite(si1[26]))
        ):
            return 18

        if len(si1) > 1 and bool(si1[0]) and is_valid_bsprite(si1[0]) and bool(si1[1]) and is_valid_bsprite(si1[1]):
            return 20
        return 19

    def _detect_si_overlay_layout(self) -> tuple[int, int]:
        """Auto-detect /si overlay base & switch index across single-/si builds:
        - (20, 29): standard (s40v3a, s8000, vivaz, n82)
        - (21, 30): 7px single-/si builds (k750i, u8360; shifted +1)
        - (17, 26): 5px Lite builds without alpha maps (sghe250i; shifted -3)
        - (18, 27): 13px builds (n6260s; shifted -2)
        """
        if self._si1_entries is not None:
            return (20, SI_SWITCH_ENTRY)

        if self.tile_px == 13:
            candidates = ((18, 27), (20, 29), (21, 30), (17, 26))
        elif self.tile_px == 7:
            candidates = ((21, 30), (20, 29), (18, 27), (17, 26))
        elif self.tile_px == 5:
            candidates = ((20, 29), (19, 28), (17, 26), (18, 27), (21, 30))
        elif self.tile_px == 4:
            candidates = ((19, 28), (20, 29), (17, 26), (18, 27), (21, 30))
        else:
            candidates = ((20, 29), (21, 30), (18, 27), (17, 26))

        ov_idx = self._overlay_offset_idx
        ov_offsets = sorted({
            vals[ov_idx] for vals in self.brick_defs.values() if len(vals) > ov_idx and vals[ov_idx] >= 0
        })
        if not ov_offsets:
            return candidates[0]

        def _is_bsprite_slot(idx: int) -> bool:
            return 0 <= idx < len(self._si_entries) and bool(self._si_entries[idx]) and is_valid_bsprite(self._si_entries[idx])

        def _score(base: int, sw: int) -> int:
            hits = sum(1 for ov in ov_offsets if _is_bsprite_slot(base + ov)) + (1 if _is_bsprite_slot(sw) else 0)
            empty_base = 1 if (0 not in ov_offsets and 0 <= base < len(self._si_entries) and not _is_bsprite_slot(base)) else 0
            return hits * 2 + empty_base

        best = candidates[0]
        best_score = _score(*best)
        for cand in candidates[1:]:
            sc = _score(*cand)
            if sc > best_score:
                best = cand
                best_score = sc
        return best

    def resolve_overlay_source(self, overlay_offset: int) -> tuple[str, int]:
        return self.resolve_si_source(self.si_overlay_base + overlay_offset)

    def resolve_switch_source(self) -> tuple[str, int]:
        return self.resolve_si_source(self.si_switch_entry)

    def get_overlay_sprite(self, overlay_offset: int) -> BSprite | None:
        return self.get_si_sprite(self.si_overlay_base + overlay_offset)

    def get_switch_sprite(self) -> BSprite | None:
        return self.get_si_sprite(self.si_switch_entry)

    def resolve_si_source(self, entry_idx: int) -> tuple[str, int]:
        """Resolve logical /si index across single /si or split /si + /si1 archives (N80 / RAZR V8)."""
        if 0 <= entry_idx < len(self._si_entries):
            return ("si", entry_idx)
        if self._si1_entries is not None and entry_idx >= self._si1_base_offset:
            si1_idx = entry_idx - self._si1_base_offset
            if 0 <= si1_idx < len(self._si1_entries):
                return ("si1", si1_idx)
        return ("si", entry_idx)

    def _is_si_entry_loaded(self, logical_idx: int) -> bool:
        """Return False if class_profile confirmed this JAR never loads the resolved /si or /si1 entry."""
        prof = self._class_profile
        if prof is None:
            return True
        loaded = getattr(prof, "loaded_entries", None)
        if not loaded:
            slots = getattr(prof, "sprite_slots", None)
            loaded = set(slots.values()) if slots else set()
        if not loaded or ("si", self.si_tileset_entry) not in loaded:
            return True
        return self.resolve_si_source(logical_idx) in loaded

    def get_si_sprite(self, entry_idx: int) -> BSprite | None:
        arch_name, local_idx = self.resolve_si_source(entry_idx)
        key = (arch_name, local_idx)
        if key in self._si_sprites:
            return self._si_sprites[key]
        entries = self._si1_entries if arch_name == "si1" else self._si_entries
        if entries is not None and 0 <= local_idx < len(entries) and entries[local_idx]:
            raw = entries[local_idx]
            try:
                sp = BSprite(raw, strict=(entry_idx != self.si_tileset_entry))
            except Exception as exc:
                if entry_idx == self.si_tileset_entry:
                    raise ValueError(
                        f"Failed to parse /{arch_name}[{local_idx}] as BSprite "
                        f"(size={len(raw)} bytes, head={raw[:16].hex(' ')}): {exc}"
                    ) from exc
                # Non-BSprite entry (e.g. an alpha map hit by a shifted overlay index in this build)
                self._si_sprites[key] = None
                return None
            alpha_idx = detect_alpha_map_index(arch_name, entries, local_idx, sp)
            if alpha_idx is not None:
                sp.set_alpha_map(entries[alpha_idx])
            self._si_sprites[key] = sp
            return sp
        return None

    def _build_patch_lookup(self) -> None:
        if not self.tileset_grid:
            return
        num_cols = len(self.tileset_grid[0])
        num_rows = len(self.tileset_grid)
        for col in range(num_cols):
            for row in range(num_rows):
                ts_val = self.tileset_grid[row][col]
                if ts_val <= 0:
                    continue
                attr = self.attrs_by_id.get(ts_val)
                if not attr:
                    continue
                raw_byte = int(attr["raw_byte"]) & 0xFF
                self._patch_lookup[raw_byte] = (col, row)

    def get_brick_def(self, tile_id: int) -> list[int] | None:
        attr = self.attrs_by_id.get(tile_id)
        if not attr:
            return None
        return self.brick_defs.get((int(attr["material_type"]), int(attr["shape_variant"])))

    def get_brick_rule(self, tile_id: int) -> tuple[int, int] | None:
        attr = self.attrs_by_id.get(tile_id)
        if not attr:
            return None
        return self.brick_rules.get((int(attr["material_type"]), int(attr["shape_variant"])))

    def get_brick_col_indices(self) -> tuple[int, int, int, int]:
        """Return (behavior_col, rule_w_col, rule_h_col, overlay_offset_col) for tag-2 records."""
        beh_col = 4 if self.compact_brick_defs else 5
        return (beh_col, self._rule_w_idx, self._rule_h_idx, self._overlay_offset_idx)

    def is_valid_brick_anchor(self, tile_id: int) -> bool:
        attr = self.attrs_by_id.get(tile_id)
        if not attr:
            return False
        if int(attr["shape_variant"]) in (14, 15):
            return False
        return self.get_brick_rule(tile_id) is not None

    def get_canonical_palette_bricks(self) -> list[int]:
        seen_raw: dict[int, int] = {}
        if self.tileset_grid:
            num_cols = len(self.tileset_grid[0])
            num_rows = len(self.tileset_grid)
            for row in range(num_rows):
                for col in range(num_cols):
                    tid = self.tileset_grid[row][col]
                    if tid <= 0 or not self.is_valid_brick_anchor(tid):
                        continue
                    raw_byte = int(self.attrs_by_id[tid]["raw_byte"]) & 0xFF
                    seen_raw[raw_byte] = tid

        for tid in sorted(self.attrs_by_id.keys()):
            if not self.is_valid_brick_anchor(tid):
                continue
            raw_byte = int(self.attrs_by_id[tid]["raw_byte"]) & 0xFF
            if raw_byte not in seen_raw:
                seen_raw[raw_byte] = tid

        return sorted(seen_raw.values())

    def get_stamp_constraints(self, tile_id: int) -> tuple[int, int, int, int, int, int]:
        attr = self.attrs_by_id.get(tile_id)
        rule = self.get_brick_rule(tile_id)
        if not attr or rule is None:
            return (1, 1, 1, 1, 1, 1)

        mat = int(attr["material_type"])
        var = int(attr["shape_variant"])
        rule_w, rule_h = rule

        if 7 <= var <= 10 and mat < 5:
            return (2, 2, 2, 1, 1, 1)
        if rule_w == 0 and rule_h == 0:
            return (2, 23, 2, 2, 20, 2)
        if rule_w == 0:
            h = max(1, rule_h)
            return (2, 23, 2, h, h, h)
        if rule_h == 0:
            w = max(1, rule_w)
            return (w, w, w, 2, 20, 2)

        w, h = max(1, rule_w), max(1, rule_h)
        return (w, w, w, h, h, h)

    def get_size_mode_label(self, tile_id: int) -> str:
        min_w, max_w, _, min_h, max_h, _ = self.get_stamp_constraints(tile_id)
        w_lbl = "W" if max_w > min_w else str(min_w)
        h_lbl = "H" if max_h > min_h else str(min_h)
        return f"{w_lbl}x{h_lbl}"

    def _find_tile_by_attr(self, mat: int, var: int) -> int:
        target = ((var & 0x0F) << 4) | (mat & 0x0F)
        for tid in sorted(self.attrs_by_id.keys()):
            if (int(self.attrs_by_id[tid]["raw_byte"]) & 0xFF) == target:
                return tid
        return 0

    def _tileset_tile(self, col_idx: int, row_idx: int) -> int:
        if not self.tileset_grid:
            return 0
        if 0 <= row_idx < len(self.tileset_grid) and 0 <= col_idx < len(self.tileset_grid[0]):
            return int(self.tileset_grid[row_idx][col_idx])
        return 0

    def build_brick_stamp(self, tile_id: int, span_w: int, span_h: int) -> list[list[int]]:
        min_w, max_w, _, min_h, max_h, _ = self.get_stamp_constraints(tile_id)
        w = max(min_w, min(max_w, span_w))
        h = max(min_h, min(max_h, span_h))

        stamp = [[0 for _ in range(w)] for _ in range(h)]
        stamp[0][0] = tile_id
        if w == 1 and h == 1:
            return stamp

        attr = self.attrs_by_id.get(tile_id)
        rule = self.get_brick_rule(tile_id)
        if not attr or rule is None:
            return stamp

        mat = int(attr["material_type"])
        var = int(attr["shape_variant"])
        rule_w, rule_h = rule
        raw_byte = int(attr["raw_byte"]) & 0xFF
        anchor = self._patch_lookup.get(raw_byte)
        n7, n8 = anchor if anchor is not None else (-1, -1)

        def safe_complement(col_idx: int, row_idx: int) -> int:
            if n7 < 0:
                return 0
            cand = self._tileset_tile(col_idx, row_idx)
            if cand > 0 and not self.is_valid_brick_anchor(cand):
                return cand
            return 0

        if 7 <= var <= 10 and mat < 5:
            stamp[0][1] = safe_complement(n7 + 1, n8)
            return stamp

        for cy in range(h):
            dy = 0 if cy == 0 else (2 if cy == h - 1 else 1)
            for cx in range(w):
                if cx == 0 and cy == 0:
                    continue
                dx = 0 if cx == 0 else (2 if cx == w - 1 else 1)
                stamp[cy][cx] = safe_complement(n7 + dx, n8 + dy)

        if rule_w == 0 and w >= 2:
            end_x_attr = self.attrs_by_id.get(stamp[0][w - 1])
            if not end_x_attr or int(end_x_attr["shape_variant"]) != 14:
                fallback_14 = self._find_tile_by_attr(mat, 14)
                if fallback_14 > 0:
                    stamp[0][w - 1] = fallback_14

        if rule_h == 0 and h >= 2:
            end_y_attr = self.attrs_by_id.get(stamp[h - 1][0])
            if not end_y_attr or int(end_y_attr["shape_variant"]) != 15:
                fallback_15 = self._find_tile_by_attr(mat, 15)
                if fallback_15 > 0:
                    stamp[h - 1][0] = fallback_15

        return stamp

    def extract_bricks_from_grid(self, grid: list[list[int]]) -> list[tuple[int, int, int, int, int]]:
        if not grid or not grid[0]:
            return []

        height = len(grid)
        width = len(grid[0])
        covered: set[tuple[int, int]] = set()
        bricks: list[tuple[int, int, int, int, int]] = []

        for row in range(height):
            for col in range(width):
                if (col, row) in covered:
                    continue
                tile_id = grid[row][col]
                if tile_id <= 0:
                    continue

                attr = self.attrs_by_id.get(tile_id)
                if attr is None or int(attr["shape_variant"]) in (14, 15):
                    continue

                rule = self.get_brick_rule(tile_id)
                if rule is None:
                    continue

                rule_w, rule_h = rule
                if rule_w == 0 and rule_h == 0:
                    end_c = col
                    while end_c < width:
                        t_val = grid[row][end_c]
                        t_attr = self.attrs_by_id.get(t_val)
                        if t_val > 0 and t_attr and int(t_attr["shape_variant"]) == 14:
                            break
                        end_c += 1
                    end_r = row
                    while end_r < height:
                        t_val = grid[end_r][col]
                        t_attr = self.attrs_by_id.get(t_val)
                        if t_val > 0 and t_attr and int(t_attr["shape_variant"]) == 15:
                            break
                        end_r += 1
                    span_w = (end_c - col + 1) if end_c < width else 1
                    span_h = (end_r - row + 1) if end_r < height else 1

                elif rule_w == 0:
                    end_c = col
                    while end_c < width:
                        t_val = grid[row][end_c]
                        t_attr = self.attrs_by_id.get(t_val)
                        if t_val > 0 and t_attr and int(t_attr["shape_variant"]) == 14:
                            break
                        end_c += 1
                    span_w = (end_c - col + 1) if end_c < width else 1
                    span_h = max(1, min(height - row, rule_h))

                elif rule_h == 0:
                    end_r = row
                    while end_r < height:
                        t_val = grid[end_r][col]
                        t_attr = self.attrs_by_id.get(t_val)
                        if t_val > 0 and t_attr and int(t_attr["shape_variant"]) == 15:
                            break
                        end_r += 1
                    span_w = max(1, min(width - col, rule_w))
                    span_h = (end_r - row + 1) if end_r < height else 1

                else:
                    span_w = max(1, min(width - col, rule_w))
                    span_h = max(1, min(height - row, rule_h))

                for dy in range(span_h):
                    for dx in range(span_w):
                        covered.add((col + dx, row + dy))

                bricks.append((col, row, tile_id, span_w, span_h))

        return bricks

    def get_world_palette(self, world_index: int) -> int:
        if 0 <= world_index < len(self.world_configs) and len(self.world_configs[world_index]) > 5:
            pal = int(self.world_configs[world_index][5])
            if 0 <= pal < self.sprite.num_palettes:
                return pal
        return world_index % max(1, self.sprite.num_palettes)

    def get_brick_render(
        self,
        tile_id: int,
        span_w: int = 1,
        span_h: int = 1,
        palette_idx: int = 0,
    ) -> BrickSpriteRender:
        pal_idx = max(0, min(palette_idx, max(0, self.sprite.num_palettes - 1)))
        key = (tile_id, span_w, span_h, pal_idx)
        if key in self._render_cache:
            return self._render_cache[key]

        tp = self.tile_px
        empty_res = BrickSpriteRender(QPixmap(), 0, 0, span_w * tp, span_h * tp)
        attr = self.attrs_by_id.get(tile_id)
        if not attr:
            self._render_cache[key] = empty_res
            return empty_res

        bdef = self.get_brick_def(tile_id)
        brick_t = bdef[3] if bdef and len(bdef) > 3 else -1
        beh_idx = 4 if self.compact_brick_defs else 5
        behavior = bdef[beh_idx] if bdef and len(bdef) > beh_idx else -1
        overlay_offset = bdef[self._overlay_offset_idx] if bdef and len(bdef) > self._overlay_offset_idx else -1
        overlay_anim = bdef[self._overlay_anim_idx] if bdef and len(bdef) > self._overlay_anim_idx else 0

        parts: list[tuple[QImage, int, int]] = []

        if brick_t == 13 and self._is_si_entry_loaded(SI_BUMPER_ENTRY):
            bumper_sp = self.get_si_sprite(SI_BUMPER_ENTRY)
            if bumper_sp is not None:
                parts.extend(
                    bumper_sp.collect_frame_render_parts(0, ((span_w * tp) // 2) - tp, ((span_h * tp) // 2) - tp, 0)
                )

        elif brick_t == 12 and self._is_si_entry_loaded(SI_FALLING_BLOCK_ENTRY):
            fall_sp = self.get_si_sprite(SI_FALLING_BLOCK_ENTRY)
            if fall_sp is not None:
                parts.extend(fall_sp.collect_anim_render_parts(1, 0, 0, 0, 0))

        if not parts:
            raw_byte = int(attr["raw_byte"]) & 0xFF
            anchor = self._patch_lookup.get(raw_byte)
            mat = int(attr["material_type"])
            var = int(attr["shape_variant"])

            if anchor is not None and self.tileset_grid:
                n7, n8 = anchor
                num_cols = len(self.tileset_grid[0])
                num_rows = len(self.tileset_grid)

                def add_base_tile(col_idx: int, row_idx: int, dx_px: int, dy_px: int) -> None:
                    if 0 <= col_idx < num_cols and 0 <= row_idx < num_rows:
                        val = self.tileset_grid[row_idx][col_idx]
                        if val > 0:
                            parts.extend(
                                self.sprite.collect_frame_render_parts(val - 1, dx_px, dy_px, palette_idx=pal_idx)
                            )

                if 7 <= var <= 10 and mat < 5:
                    add_base_tile(n7, n8, 0, 0)
                    add_base_tile(n7 + 1, n8, tp, 0)
                else:
                    for cx in range(span_w):
                        dx = 0 if cx == 0 else (2 if cx == span_w - 1 else 1)
                        for cy in range(span_h):
                            dy = 0 if cy == 0 else (2 if cy == span_h - 1 else 1)
                            add_base_tile(n7 + dx, n8 + dy, cx * tp, cy * tp)

            if behavior == 19 and self._is_si_entry_loaded(self.si_switch_entry):
                sw_sp = self.get_switch_sprite()
                if sw_sp is not None:
                    for k in range(span_w):
                        f_id = 0 if k == 0 else (2 if k == span_w - 1 else 1)
                        parts.extend(sw_sp.collect_frame_render_parts(f_id, k * tp, 0, 0))

            if overlay_offset >= 0 and self._is_si_entry_loaded(self.si_overlay_base + overlay_offset):
                ov_sp = self.get_overlay_sprite(overlay_offset)
                if ov_sp is not None:
                    is_centered = behavior in (12, 13, 14, 20) or tp == 4
                    if behavior == 20:
                        anim_id = 0 if span_w == 2 else (1 if len(ov_sp.anim_aframe_count) > 1 else 0)
                    elif behavior in (12, 13, 14):
                        anim_id = 0
                    else:
                        anim_id = overlay_anim
                    if anim_id >= 0:
                        ox = ((span_w * tp + (1 if tp == 4 else 0)) // 2) if is_centered else 0
                        oy = ((span_h * tp) // 2) if is_centered else 0
                        ov_parts = ov_sp.collect_anim_render_parts(anim_id, 0, ox, oy, 0)
                        if 0 <= anim_id < len(ov_sp.anim_aframe_count) and ov_sp.anim_aframe_count[anim_id] > 1:
                            def _opaque_px(parts_list: list[tuple[QImage, int, int]]) -> int:
                                total = 0
                                for im, _, _ in parts_list:
                                    total += sum(
                                        1 for y in range(im.height()) for x in range(im.width())
                                        if (im.pixel(x, y) >> 24) & 0xFF >= 16
                                    )
                                return total
                            best_cnt = _opaque_px(ov_parts)
                            for af_i in range(1, ov_sp.anim_aframe_count[anim_id]):
                                cand = ov_sp.collect_anim_render_parts(anim_id, af_i, ox, oy, 0)
                                cnt = _opaque_px(cand)
                                if cnt > best_cnt:
                                    ov_parts, best_cnt = cand, cnt
                        parts.extend(ov_parts)

        if not parts:
            self._render_cache[key] = empty_res
            return empty_res

        min_x = min(0, *(x for _, x, _ in parts))
        min_y = min(0, *(y for _, _, y in parts))
        max_x = max(span_w * tp, *(x + img.width() for img, x, _ in parts))
        max_y = max(span_h * tp, *(y + img.height() for img, _, y in parts))

        native_w = max(1, max_x - min_x)
        native_h = max(1, max_y - min_y)
        canvas = QImage(native_w, native_h, QImage.Format_ARGB32)
        canvas.fill(0x00000000)

        p = QPainter(canvas)
        for img, x, y in parts:
            p.drawImage(x - min_x, y - min_y, img)
        p.end()

        res = BrickSpriteRender(
            pixmap=QPixmap.fromImage(canvas),
            offset_x=min_x,
            offset_y=min_y,
            native_w=native_w,
            native_h=native_h,
        )
        self._render_cache[key] = res
        return res

    def get_brick_pixmap(self, tile_id: int, span_w: int = 1, span_h: int = 1, palette_idx: int = 0) -> QPixmap:
        return self.get_brick_render(tile_id, span_w, span_h, palette_idx).pixmap

    def get_world_bg_name(self, world_index: int) -> str:
        if 0 <= world_index < len(self.world_configs):
            bg_id = self.world_configs[world_index][1] + 1
            return f"bg0{bg_id}"
        return f"bg0{(world_index % 8) + 1}"


def build_contact_sheet_image(sprite: BSprite, palette_index: int = 0) -> QImage:
    total_frames = len(sprite.frame_fmod_count)
    cols = 16
    cell_w, cell_h = 44, 48
    rows = max(1, math.ceil(max(1, total_frames) / cols))
    sheet = QImage(cols * cell_w, rows * cell_h, QImage.Format_ARGB32)
    sheet.fill(QColor("#1B1F27"))
    p = QPainter(sheet)
    p.setFont(QFont("Consolas", 7))

    for f_idx in range(total_frames):
        col = f_idx % cols
        row = f_idx // cols
        rx, ry = col * cell_w, row * cell_h
        p.setPen(QPen(QColor("#333B48"), 1))
        p.drawRect(rx, ry, cell_w, cell_h)
        p.setPen(QColor("#AEB8C4"))
        p.drawText(rx + 2, ry + 10, f"#{f_idx}")

        img = sprite.render_frame(f_idx, palette_index, preserve_origin=True)
        if not img.isNull():
            p.drawImage(rx + 4, ry + 14, img)

    p.end()
    return sheet


def export_sprite_frames(
    archive_path: str,
    entry_index: int,
    palette_index: int,
    output_dir: str,
    make_sheet: bool = False,
    alpha_index: int | None = None,
) -> None:
    entries = read_archive_entries(archive_path)
    if entry_index < 0 or entry_index >= len(entries) or not entries[entry_index]:
        raise ValueError(f"Entry {entry_index} is missing or empty in '{archive_path}'.")

    sprite = BSprite(entries[entry_index])
    if alpha_index is None:
        alpha_index = detect_alpha_map_index(os.path.basename(archive_path), entries, entry_index, sprite)
    if alpha_index is not None and 0 <= alpha_index < len(entries):
        sprite.set_alpha_map(entries[alpha_index])

    os.makedirs(output_dir, exist_ok=True)
    total_frames = len(sprite.frame_fmod_count)
    alpha_note = f", alpha_entry={alpha_index}" if alpha_index is not None else ""

    if make_sheet:
        sheet = build_contact_sheet_image(sprite, palette_index)
        sheet_path = os.path.join(output_dir, f"sheet_entry{entry_index:02d}_pal{palette_index}.png")
        sheet.save(sheet_path, "PNG")
        print(
            f"Done: exported contact sheet ({total_frames} frames, palettes={sprite.num_palettes}{alpha_note}) "
            f"to '{sheet_path}'."
        )
        return

    exported = 0
    for f_idx in range(total_frames):
        img = sprite.render_frame(f_idx, palette_index, preserve_origin=True)
        if img.isNull():
            continue
        out_path = os.path.join(output_dir, f"frame_{f_idx:03d}.png")
        img.save(out_path, "PNG")
        exported += 1

    print(
        f"Done: exported {exported}/{total_frames} frames (palettes={sprite.num_palettes}{alpha_note}) "
        f"from '{archive_path}[{entry_index}]' to '{output_dir}'."
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="sprite_loader.py",
        description="Block Breaker Deluxe 2 - Gameloft BSprite Decoder & Frame Exporter",
    )
    parser.add_argument("--export", required=True, metavar="ARCHIVE", help="Container archive (e.g. si, sm, sb, d1).")
    parser.add_argument("--index", type=int, default=0, help="Entry index inside archive (default: 0).")
    parser.add_argument("--palette", type=int, default=0, help="Palette index to render with (default: 0).")
    parser.add_argument("--alpha-index", type=int, default=None, help="Override paired alpha map entry index.")
    parser.add_argument("--sheet", action="store_true", help="Export a single labeled PNG contact sheet.")
    parser.add_argument("-o", "--output", required=True, metavar="DIR", help="Output folder for rendered PNGs.")
    args = parser.parse_args()

    try:
        if QGuiApplication.instance() is None:
            _app = QGuiApplication(sys.argv)
        export_sprite_frames(
            args.export,
            args.index,
            args.palette,
            args.output,
            make_sheet=args.sheet,
            alpha_index=args.alpha_index,
        )
    except Exception as exc:
        print(f"Error: {exc}")
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
