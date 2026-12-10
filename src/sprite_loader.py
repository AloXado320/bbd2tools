from __future__ import annotations

import argparse
import math
import os
import struct
import sys
import traceback
from typing import Any

try:
    from PySide6.QtCore import Qt
    from PySide6.QtGui import (
        QColor,
        QFont,
        QGuiApplication,
        QImage,
        QPainter,
        QPen,
        QPixmap,
        QTransform,
    )
except ImportError:
    from PySide2.QtCore import Qt
    from PySide2.QtGui import (
        QColor,
        QFont,
        QGuiApplication,
        QImage,
        QPainter,
        QPen,
        QPixmap,
        QTransform,
    )

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from parser import read_archive_entries


def _qt_transform_for_flags(flags: int) -> QTransform:
    """Replicate Gameloft transform table d.a = {0, 2, 1, 3, 5, 7, 4, 6}."""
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


class BSprite:
    """Python decoder and renderer for Gameloft BSprite binary resources (d.java)."""

    def __init__(self, raw: bytes) -> None:
        self.version: int = 0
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

        self.flags: int = 0
        self.num_palettes: int = 0
        self.colors_per_palette: int = 0
        self.palettes: list[list[int]] = []
        self.data_format: int = 0
        self.rle_mask: int = 0
        self.rle_shift: int = 0
        self.module_chunks: list[bytes] = []
        self.png_atlases: list[QImage] = []

        self._module_cache: dict[tuple[int, int], QImage] = {}
        self._frame_cache: dict[tuple[int, int, int, bool], QImage] = {}

        self._parse(raw)

    def _parse(self, buf: bytes) -> None:
        pos = 0
        self.version = buf[pos]
        pos += 1
        self.num_modules, pos = _read_u16(buf, pos)

        if self.num_modules > 0:
            if self.version == 1:
                self.mod_x = list(buf[pos : pos + self.num_modules])
                pos += self.num_modules
                self.mod_y = list(buf[pos : pos + self.num_modules])
                pos += self.num_modules

            self.mod_w = list(struct.unpack_from(f"<{self.num_modules}H", buf, pos))
            pos += self.num_modules * 2
            self.mod_h = list(struct.unpack_from(f"<{self.num_modules}H", buf, pos))
            pos += self.num_modules * 2

        num_fmodules, pos = _read_u16(buf, pos)
        if num_fmodules > 0:
            self.fmod_id = list(buf[pos : pos + num_fmodules])
            pos += num_fmodules
            self.fmod_ox = list(struct.unpack_from(f"<{num_fmodules}b", buf, pos))
            pos += num_fmodules
            self.fmod_oy = list(struct.unpack_from(f"<{num_fmodules}b", buf, pos))
            pos += num_fmodules
            self.fmod_flags = list(buf[pos : pos + num_fmodules])
            pos += num_fmodules

        num_frames, pos = _read_u16(buf, pos)
        if num_frames > 0:
            self.frame_fmod_count = list(buf[pos : pos + num_frames])
            pos += num_frames
            acc = 0
            for cnt in self.frame_fmod_count:
                self.frame_fmod_start.append(acc)
                acc += cnt

        num_aframes, pos = _read_u16(buf, pos)
        if num_aframes > 0:
            self.aframe_id = list(buf[pos : pos + num_aframes])
            pos += num_aframes
            self.aframe_dur = list(buf[pos : pos + num_aframes])
            pos += num_aframes
            self.aframe_ox = list(struct.unpack_from(f"<{num_aframes}b", buf, pos))
            pos += num_aframes
            self.aframe_oy = list(struct.unpack_from(f"<{num_aframes}b", buf, pos))
            pos += num_aframes
            self.aframe_flags = list(buf[pos : pos + num_aframes])
            pos += num_aframes

        num_anims, pos = _read_u16(buf, pos)
        if num_anims > 0:
            self.anim_aframe_count = list(buf[pos : pos + num_anims])
            pos += num_anims
            acc = 0
            for cnt in self.anim_aframe_count:
                self.anim_aframe_start.append(acc)
                acc += cnt

        if self.num_modules <= 0 or pos + 6 > len(buf):
            return

        pos += 2
        self.flags, pos = _read_u32(buf, pos)

        if (self.flags & 0x1000000) != 0:
            pal_format, pos = _read_u16(buf, pos)
            self.num_palettes = buf[pos]
            pos += 1
            self.colors_per_palette = buf[pos]
            pos += 1
            if self.colors_per_palette == 0:
                self.colors_per_palette = 256

            for _ in range(self.num_palettes):
                pal: list[int] = []
                for _ in range(self.colors_per_palette):
                    c16, pos = _read_u16(buf, pos)
                    if pal_format == 17476:  # ARGB4444
                        a = ((c16 >> 12) & 0xF) * 17
                        r = ((c16 >> 8) & 0xF) * 17
                        g = ((c16 >> 4) & 0xF) * 17
                        b = (c16 & 0xF) * 17
                        pal.append((a << 24) | (r << 16) | (g << 8) | b)
                    elif pal_format == 25861:  # RGB565 with 0xF81F transparent key
                        if c16 == 63519:
                            pal.append(0x00000000)
                        else:
                            r = ((c16 >> 11) & 0x1F) << 3
                            g = ((c16 >> 5) & 0x3F) << 2
                            b = (c16 & 0x1F) << 3
                            pal.append(0xFF000000 | (r << 16) | (g << 8) | b)
                    else:
                        pal.append(0xFF000000)
                self.palettes.append(pal)

            self.data_format, pos = _read_u16(buf, pos)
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
                chunk_len, pos = _read_u16(buf, pos)
                self.module_chunks.append(buf[pos : pos + chunk_len])
                pos += chunk_len

        elif (self.flags & 0x20000000) != 0:
            self.num_palettes = buf[pos]
            pos += 1
            self.colors_per_palette = buf[pos]
            pos += 1
            if self.colors_per_palette == 0:
                self.colors_per_palette = 256
            idat_iend_len, pos = _read_u16(buf, pos)

            header_41 = buf[pos : pos + 41]
            pos += 41
            trns_8 = buf[pos : pos + 8]
            pos += 8
            idat_iend = buf[pos : pos + idat_iend_len]
            pos += idat_iend_len

            plte_data_len = self.colors_per_palette * 3 + 4
            for _ in range(self.num_palettes):
                trns_len = buf[pos]
                pos += 1
                pal_block_len = plte_data_len + trns_len + 4
                pal_block = buf[pos : pos + pal_block_len]
                pos += pal_block_len

                plte_part = pal_block[:plte_data_len]
                trns_raw = pal_block[plte_data_len : plte_data_len + trns_len]
                trns_crc = pal_block[plte_data_len + trns_len : pal_block_len]
                padded_trns = trns_raw + (b"\xff" * max(0, self.colors_per_palette - trns_len))

                png_bytes = header_41 + plte_part + trns_8 + padded_trns + trns_crc + idat_iend
                atlas = QImage.fromData(png_bytes, "PNG")
                self.png_atlases.append(atlas.convertToFormat(QImage.Format_ARGB32))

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
        for p_i, c_idx in enumerate(indices):
            argb = pal[c_idx] if c_idx < len(pal) else 0
            struct.pack_into("<I", argb_buf, p_i * 4, argb)

        img = QImage(bytes(argb_buf), w, h, w * 4, QImage.Format_ARGB32).copy()
        self._module_cache[key] = img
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

    def render_frame(
        self,
        frame_idx: int,
        palette_idx: int = 0,
        flags: int = 0,
        preserve_origin: bool = True,
    ) -> QImage:
        """Render a frame into an ARGB32 QImage, preserving (0,0) tile alignment by default."""
        pal_idx = max(0, min(palette_idx, max(0, self.num_palettes - 1)))
        key = (frame_idx, pal_idx, flags & 0x07, preserve_origin)
        if key in self._frame_cache:
            return self._frame_cache[key]

        ops: list[tuple[int, int, int, int]] = []
        self._collect_draw_ops(frame_idx, 0, 0, flags, ops)
        if not ops:
            empty = QImage()
            self._frame_cache[key] = empty
            return empty

        min_x = 0 if preserve_origin else 10**6
        min_y = 0 if preserve_origin else 10**6
        max_x = 1 if preserve_origin else -(10**6)
        max_y = 1 if preserve_origin else -(10**6)
        prepared: list[tuple[QImage, int, int]] = []

        for mod_id, x, y, m_flags in ops:
            mod_img = self.get_module_image(mod_id, pal_idx)
            if mod_img.isNull():
                continue
            if (m_flags & 0x07) != 0:
                mod_img = mod_img.transformed(_qt_transform_for_flags(m_flags))
            w, h = mod_img.width(), mod_img.height()
            min_x = min(min_x, x)
            min_y = min(min_y, y)
            max_x = max(max_x, x + w)
            max_y = max(max_y, y + h)
            prepared.append((mod_img, x, y))

        if not prepared or max_x <= min_x or max_y <= min_y:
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
    """Resolves tile IDs from /l against /si entry 8 (a[69]) and /bg0X backgrounds."""

    def __init__(
        self,
        si_entry_bytes: bytes,
        brick_attributes: list[dict[str, int]],
        brick_properties: list[dict[str, Any]],
        tileset_map: dict[str, Any] | None,
    ) -> None:
        self.sprite = BSprite(si_entry_bytes)
        self.attrs_by_id: dict[int, dict[str, int]] = {
            int(item["tile_id"]): item for item in brick_attributes
        }
        self.tileset_grid: list[list[int]] = tileset_map["grid"] if tileset_map else []
        # (material_type, shape_variant) -> (rule_w, rule_h), where 0 means scan to var 14 / 15
        self.brick_rules: dict[tuple[int, int], tuple[int, int]] = {}
        self.world_configs: list[list[int]] = []

        for rec in brick_properties:
            tag = int(rec.get("tag", -1))
            vals = rec.get("values", [])
            if tag == 2 and len(vals) >= 8:
                mat = int(vals[1])
                var = int(vals[2])
                rule_w = int(vals[6])
                rule_h = int(vals[7])
                self.brick_rules[(mat, var)] = (rule_w, rule_h)
            elif tag == 6 and len(vals) >= 5:
                self.world_configs.append([int(v) for v in vals])

        self._patch_lookup: dict[int, tuple[int, int]] = {}
        self._build_patch_lookup()
        self._pixmap_cache: dict[tuple[int, int, int, int], QPixmap] = {}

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

    def get_brick_rule(self, tile_id: int) -> tuple[int, int] | None:
        """Return (rule_w, rule_h) from tag 2 of brick_properties, or None if complement/invalid."""
        attr = self.attrs_by_id.get(tile_id)
        if not attr:
            return None
        mat = int(attr["material_type"])
        var = int(attr["shape_variant"])
        return self.brick_rules.get((mat, var))

    def is_valid_brick_anchor(self, tile_id: int) -> bool:
        """Return True only for real game-defined brick anchors (excludes Var:0/14/15 complements)."""
        attr = self.attrs_by_id.get(tile_id)
        if not attr:
            return False
        var = int(attr["shape_variant"])
        if var in (14, 15):
            return False
        return self.get_brick_rule(tile_id) is not None

    def get_canonical_palette_bricks(self) -> list[int]:
        """Return sorted canonical tile IDs for all real bricks defined in /l[1] (no complements or dupes)."""
        seen_raw: dict[int, int] = {}

        # Prefer tile IDs directly anchored in tileset_map (/l[67])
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

        # Include any valid anchor from /l[0] not already mapped via tileset_map
        for tid in sorted(self.attrs_by_id.keys()):
            if not self.is_valid_brick_anchor(tid):
                continue
            raw_byte = int(self.attrs_by_id[tid]["raw_byte"]) & 0xFF
            if raw_byte not in seen_raw:
                seen_raw[raw_byte] = tid

        return sorted(seen_raw.values())

    def get_stamp_constraints(self, tile_id: int) -> tuple[int, int, int, int, int, int]:
        """Return (min_w, max_w, default_w, min_h, max_h, default_h) for stamping this brick."""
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

        w = max(1, rule_w)
        h = max(1, rule_h)
        return (w, w, w, h, h, h)

    def get_size_mode_label(self, tile_id: int) -> str:
        """Short human-readable size descriptor (e.g. 1x1, 2x1, Wx1, 1xH, WxH)."""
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
        """Build the exact span_h x span_w tile ID matrix (anchor + Var:0 fill + Var:14/15 caps)."""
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

        # Slopes (var 7..10, mat < 5): 2 horizontal tiles [c[n7][n8], c[n7+1][n8]]
        if 7 <= var <= 10 and mat < 5:
            stamp[0][1] = safe_complement(n7 + 1, n8)
            return stamp

        # Populate all cells from the 3x3 tileset patch
        for cy in range(h):
            dy = 0 if cy == 0 else (2 if cy == h - 1 else 1)
            for cx in range(w):
                if cx == 0 and cy == 0:
                    continue
                dx = 0 if cx == 0 else (2 if cx == w - 1 else 1)
                stamp[cy][cx] = safe_complement(n7 + dx, n8 + dy)

        # Guarantee valid horizontal terminator (Var:14) at (w - 1, 0) when width is variable
        if rule_w == 0 and w >= 2:
            end_x_tid = stamp[0][w - 1]
            end_x_attr = self.attrs_by_id.get(end_x_tid)
            if not end_x_attr or int(end_x_attr["shape_variant"]) != 14:
                fallback_14 = self._find_tile_by_attr(mat, 14)
                if fallback_14 > 0:
                    stamp[0][w - 1] = fallback_14

        # Guarantee valid vertical terminator (Var:15) at (0, h - 1) when height is variable
        if rule_h == 0 and h >= 2:
            end_y_tid = stamp[h - 1][0]
            end_y_attr = self.attrs_by_id.get(end_y_tid)
            if not end_y_attr or int(end_y_attr["shape_variant"]) != 15:
                fallback_15 = self._find_tile_by_attr(mat, 15)
                if fallback_15 > 0:
                    stamp[h - 1][0] = fallback_15

        return stamp

    def extract_bricks_from_grid(self, grid: list[list[int]]) -> list[tuple[int, int, int, int, int]]:
        """Replicate j.a(short[][], short[][], int) in j.java to resolve multi-cell bricks.

        Returns list of (col, row, tile_id, span_w, span_h).
        """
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
                if attr is None:
                    continue

                var = int(attr["shape_variant"])
                if var in (14, 15):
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
        if 0 <= world_index < len(self.world_configs) and len(self.world_configs[world_index]) > 4:
            pal = int(self.world_configs[world_index][4])
            if 0 <= pal < self.sprite.num_palettes:
                return pal
        return world_index % max(1, self.sprite.num_palettes)

    def get_brick_pixmap(
        self,
        tile_id: int,
        span_w: int = 1,
        span_h: int = 1,
        palette_idx: int = 0,
    ) -> QPixmap:
        pal_idx = max(0, min(palette_idx, max(0, self.sprite.num_palettes - 1)))
        key = (tile_id, span_w, span_h, pal_idx)
        if key in self._pixmap_cache:
            return self._pixmap_cache[key]

        attr = self.attrs_by_id.get(tile_id)
        if not attr or not self.tileset_grid:
            return QPixmap()

        raw_byte = int(attr["raw_byte"]) & 0xFF
        anchor = self._patch_lookup.get(raw_byte)
        if anchor is None:
            return QPixmap()

        n7, n8 = anchor
        mat = int(attr["material_type"])
        var = int(attr["shape_variant"])

        num_cols = len(self.tileset_grid[0])
        num_rows = len(self.tileset_grid)

        def frame_img(col_idx: int, row_idx: int) -> QImage:
            if 0 <= col_idx < num_cols and 0 <= row_idx < num_rows:
                val = self.tileset_grid[row_idx][col_idx]
                if val > 0:
                    return self.sprite.render_frame(val - 1, pal_idx, preserve_origin=True)
            return QImage()

        if 7 <= var <= 10 and mat < 5:
            canvas = QImage(20, 10, QImage.Format_ARGB32)
            canvas.fill(0x00000000)
            p = QPainter(canvas)
            left_img = frame_img(n7, n8)
            right_img = frame_img(n7 + 1, n8)
            if not left_img.isNull():
                p.drawImage(0, 0, left_img)
            if not right_img.isNull():
                p.drawImage(10, 0, right_img)
            p.end()
            pm = QPixmap.fromImage(canvas)
            self._pixmap_cache[key] = pm
            return pm

        canvas = QImage(span_w * 10, span_h * 10, QImage.Format_ARGB32)
        canvas.fill(0x00000000)
        p = QPainter(canvas)
        for cx in range(span_w):
            dx = 0 if cx == 0 else (2 if cx == span_w - 1 else 1)
            for cy in range(span_h):
                dy = 0 if cy == 0 else (2 if cy == span_h - 1 else 1)
                patch = frame_img(n7 + dx, n8 + dy)
                if not patch.isNull():
                    p.drawImage(cx * 10, cy * 10, patch)
        p.end()

        pm = QPixmap.fromImage(canvas)
        self._pixmap_cache[key] = pm
        return pm

    def get_world_bg_name(self, world_index: int) -> str:
        if 0 <= world_index < len(self.world_configs):
            bg_id = self.world_configs[world_index][1] + 1
            return f"bg0{bg_id}"
        return f"bg0{(world_index % 8) + 1}"


def export_sprite_frames(
    archive_path: str,
    entry_index: int,
    palette_index: int,
    output_dir: str,
    make_sheet: bool = False,
) -> None:
    """CLI helper: render frames of a BSprite entry to individual PNGs or a labeled contact sheet."""
    entries = read_archive_entries(archive_path)
    if entry_index < 0 or entry_index >= len(entries) or not entries[entry_index]:
        raise ValueError(f"Entry {entry_index} is missing or empty in '{archive_path}'.")

    sprite = BSprite(entries[entry_index])
    os.makedirs(output_dir, exist_ok=True)
    total_frames = len(sprite.frame_fmod_count)

    if make_sheet:
        cols = 16
        cell_w, cell_h = 44, 48
        rows = max(1, math.ceil(total_frames / cols))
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
        sheet_path = os.path.join(output_dir, f"sheet_entry{entry_index:02d}_pal{palette_index}.png")
        sheet.save(sheet_path, "PNG")
        print(
            f"Done: exported contact sheet ({total_frames} frames, palettes={sprite.num_palettes}) "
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
        f"Done: exported {exported}/{total_frames} frames (palettes={sprite.num_palettes}) "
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
    parser.add_argument("--sheet", action="store_true", help="Export a single labeled PNG contact sheet.")
    parser.add_argument("-o", "--output", required=True, metavar="DIR", help="Output folder for rendered PNGs.")
    args = parser.parse_args()

    try:
        if QGuiApplication.instance() is None:
            _app = QGuiApplication(sys.argv)
        export_sprite_frames(args.export, args.index, args.palette, args.output, make_sheet=args.sheet)
    except Exception as exc:
        print(f"Error: {exc}")
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
