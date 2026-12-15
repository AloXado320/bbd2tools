from __future__ import annotations

import copy
from typing import Any

from Qt import QtCore, QtGui, QtWidgets

from src.sprite_loader import BrickTilesetResolver


MATERIAL_COLORS: dict[int, QtGui.QColor] = {
    0: QtGui.QColor("#4A90E2"),
    1: QtGui.QColor("#50E3C2"),
    2: QtGui.QColor("#F5A623"),
    3: QtGui.QColor("#9B9B9B"),
    4: QtGui.QColor("#7ED321"),
    5: QtGui.QColor("#B8E986"),
    6: QtGui.QColor("#BD10E0"),
    7: QtGui.QColor("#9013FE"),
    8: QtGui.QColor("#D0021B"),
    9: QtGui.QColor("#FF6F61"),
    10: QtGui.QColor("#F8E71C"),
    11: QtGui.QColor("#8B572A"),
    12: QtGui.QColor("#417505"),
    13: QtGui.QColor("#FF9F1C"),
    14: QtGui.QColor("#2EC4B6"),
    15: QtGui.QColor("#E71D36"),
}


class SnapshotHistory:
    """Lightweight deep-copy Undo/Redo stack for level and sub-grid editing."""

    def __init__(self, max_steps: int = 50) -> None:
        self._max_steps = max(1, max_steps)
        self._undo: list[dict[str, Any]] = []
        self._redo: list[dict[str, Any]] = []

    def clear(self) -> None:
        self._undo.clear()
        self._redo.clear()

    def push(self, state: dict[str, Any]) -> None:
        self._undo.append(copy.deepcopy(state))
        if len(self._undo) > self._max_steps:
            del self._undo[0]
        self._redo.clear()

    def can_undo(self) -> bool:
        return bool(self._undo)

    def can_redo(self) -> bool:
        return bool(self._redo)

    def undo(self, current_state: dict[str, Any]) -> dict[str, Any] | None:
        if not self._undo:
            return None
        self._redo.append(copy.deepcopy(current_state))
        return copy.deepcopy(self._undo.pop())

    def redo(self, current_state: dict[str, Any]) -> dict[str, Any] | None:
        if not self._redo:
            return None
        self._undo.append(copy.deepcopy(current_state))
        return copy.deepcopy(self._redo.pop())


def fallback_color_for_tile(tile_id: int, attrs_map: dict[int, dict[str, int]]) -> QtGui.QColor:
    if tile_id <= 0:
        return QtGui.QColor("#1E222A")
    info = attrs_map.get(tile_id)
    if not info:
        hue = (tile_id * 37) % 360
        return QtGui.QColor.fromHsv(hue, 180, 210)
    mat = info.get("material_type", 0)
    var = info.get("shape_variant", 0)
    base = QtGui.QColor(MATERIAL_COLORS.get(mat, QtGui.QColor("#6C7A89")))
    hue = (base.hue() + var * 11) % 360 if base.hue() >= 0 else 0
    val = max(115, min(245, base.value() - (var % 4) * 14))
    return QtGui.QColor.fromHsv(hue, base.saturation(), val)


def _event_xy(event) -> tuple[int, int]:
    if hasattr(event, "position"):
        pt = event.position()
        return int(pt.x()), int(pt.y())
    return int(event.x()), int(event.y())


class LevelCanvasWidget(QtWidgets.QWidget):
    """Interactive level grid canvas (1x default scale, multi-cell stamping, event guides, undo hooks)."""

    cell_selected = QtCore.Signal(int, int)
    brick_picked = QtCore.Signal(int, int, int)
    about_to_modify = QtCore.Signal()
    grid_modified = QtCore.Signal()

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.grid: list[list[int]] = []
        self.events: list[dict[str, Any]] = []
        self.moving_overlays: list[tuple[float, float, int, int, int]] = []
        self.attrs_map: dict[int, dict[str, int]] = {}
        self.tileset_resolver: BrickTilesetResolver | None = None
        self.active_palette: int = 0
        self.bg_pixmap: QtGui.QPixmap = QtGui.QPixmap()
        self.bg_crop_override: tuple[int, int] | None = None
        self.show_background: bool = True
        self.show_moving_groups: bool = True
        self.show_event_guides: bool = True
        self.show_tile_ids: bool = False
        self.selected_event_idx: int = -1
        self.active_tile_id: int = 0
        self.stamp_w: int = 1
        self.stamp_h: int = 1
        self.tile_px: int = 10
        self.scale_factor: int = 1
        self.cell_size: int = self.tile_px * self.scale_factor
        self.selected_cell: tuple[int, int] | None = None
        self.hover_cell: tuple[int, int] | None = None
        self._painting: bool = False
        self._erase_mode: bool = False
        self._stroke_recorded: bool = False
        self._last_stamp_rect: tuple[int, int, int, int] | None = None
        self.setMouseTracking(True)

    def set_scale(self, factor: int) -> None:
        self.scale_factor = max(1, min(8, factor))
        self.cell_size = self.tile_px * self.scale_factor
        self._update_canvas_size()
        self.update()

    def set_brush(self, tile_id: int, stamp_w: int, stamp_h: int) -> None:
        self.active_tile_id = tile_id
        self.stamp_w = max(1, stamp_w)
        self.stamp_h = max(1, stamp_h)
        self.update()

    def set_selected_event(self, event_idx: int) -> None:
        self.selected_event_idx = event_idx
        self.update()

    def _update_canvas_size(self) -> None:
        height = len(self.grid)
        width = len(self.grid[0]) if height > 0 else 0
        if width > 0 and height > 0:
            self.setMinimumSize(width * self.cell_size + 2, height * self.cell_size + 2)
        else:
            self.setMinimumSize(230, 200)
        self.resize(self.minimumSize())

    def set_level_view(
        self,
        grid: list[list[int]],
        events: list[dict[str, Any]],
        attrs_map: dict[int, dict[str, int]],
        resolver: BrickTilesetResolver | None = None,
        bg_pixmap: QtGui.QPixmap | None = None,
        palette_idx: int = 0,
        moving_overlays: list[tuple[float, float, int, int, int]] | None = None,
        bg_crop_offset: tuple[int, int] | None = None,
    ) -> None:
        self.grid = grid
        self.events = events
        self.attrs_map = attrs_map
        self.tileset_resolver = resolver
        self.tile_px = resolver.tile_px if resolver is not None else 10
        self.cell_size = self.tile_px * self.scale_factor
        self.bg_pixmap = bg_pixmap if bg_pixmap is not None else QtGui.QPixmap()
        self.bg_crop_override = bg_crop_offset
        self.active_palette = palette_idx
        self.moving_overlays = moving_overlays if moving_overlays is not None else []
        self._last_stamp_rect = None
        if self.selected_cell is not None:
            sc, sr = self.selected_cell
            if not (self.grid and 0 <= sr < len(self.grid) and 0 <= sc < len(self.grid[0])):
                self.selected_cell = None
        self._update_canvas_size()
        self.update()

    def find_brick_covering(self, col: int, row: int) -> tuple[int, int, int, int, int] | None:
        if self.tileset_resolver is None or not self.grid:
            return None
        for b_col, b_row, b_tid, b_w, b_h in self.tileset_resolver.extract_bricks_from_grid(self.grid):
            if b_col <= col < b_col + b_w and b_row <= row < b_row + b_h:
                return (b_col, b_row, b_tid, b_w, b_h)
        return None

    def _cell_at_pos(self, x: int, y: int) -> tuple[int, int] | None:
        if not self.grid or not self.grid[0]:
            return None
        col = x // self.cell_size
        row = y // self.cell_size
        if 0 <= row < len(self.grid) and 0 <= col < len(self.grid[0]):
            return col, row
        return None

    def _clamped_stamp_origin(self, col: int, row: int) -> tuple[int, int]:
        height = len(self.grid)
        width = len(self.grid[0])
        c = max(0, min(col, max(0, width - self.stamp_w)))
        r = max(0, min(row, max(0, height - self.stamp_h)))
        return c, r

    def _notify_before_mutate(self) -> None:
        if not self._stroke_recorded:
            self._stroke_recorded = True
            self.about_to_modify.emit()

    def _collect_overlap_clear_cells(self, x0: int, y0: int, w: int, h: int) -> set[tuple[int, int]]:
        cells: set[tuple[int, int]] = set()
        height = len(self.grid)
        width = len(self.grid[0])

        if self.tileset_resolver is not None:
            for b_col, b_row, _, b_w, b_h in self.tileset_resolver.extract_bricks_from_grid(self.grid):
                overlaps = not (b_col + b_w <= x0 or x0 + w <= b_col or b_row + b_h <= y0 or y0 + h <= b_row)
                if not overlaps:
                    continue
                for ry in range(b_row, min(height, b_row + b_h)):
                    for cx in range(b_col, min(width, b_col + b_w)):
                        if self.grid[ry][cx] != 0:
                            cells.add((cx, ry))

        for ry in range(max(0, y0), min(height, y0 + h)):
            for cx in range(max(0, x0), min(width, x0 + w)):
                if self.grid[ry][cx] != 0:
                    cells.add((cx, ry))

        return cells

    def _apply_erase(self, col: int, row: int) -> None:
        to_clear = self._collect_overlap_clear_cells(col, row, 1, 1)
        if not to_clear:
            return
        self._notify_before_mutate()
        for cx, ry in to_clear:
            self.grid[ry][cx] = 0
        self.grid_modified.emit()
        self.update()

    def _apply_stamp(self, col: int, row: int) -> None:
        if self.active_tile_id <= 0:
            self._apply_erase(col, row)
            self._last_stamp_rect = (col, row, 1, 1)
            return

        height = len(self.grid)
        width = len(self.grid[0])
        ox, oy = self._clamped_stamp_origin(col, row)

        if self.tileset_resolver is not None:
            stamp_mat = self.tileset_resolver.build_brick_stamp(self.active_tile_id, self.stamp_w, self.stamp_h)
        else:
            stamp_mat = [[self.active_tile_id]]

        sh = len(stamp_mat)
        sw = len(stamp_mat[0]) if sh > 0 else 1
        if ox + sw > width or oy + sh > height:
            return

        desired: dict[tuple[int, int], int] = {
            (cx, ry): 0 for (cx, ry) in self._collect_overlap_clear_cells(ox, oy, sw, sh)
        }
        for dy in range(sh):
            for dx in range(sw):
                desired[(ox + dx, oy + dy)] = stamp_mat[dy][dx]

        changes = [(cx, ry, val) for (cx, ry), val in desired.items() if self.grid[ry][cx] != val]
        self._last_stamp_rect = (ox, oy, sw, sh)
        if not changes:
            return

        self._notify_before_mutate()
        for cx, ry, val in changes:
            self.grid[ry][cx] = val
        self.grid_modified.emit()
        self.update()

    def mousePressEvent(self, event) -> None:
        mx, my = _event_xy(event)
        cell = self._cell_at_pos(mx, my)
        if cell is None:
            return
        col, row = cell
        self.selected_cell = (col, row)
        self.hover_cell = (col, row)
        self.cell_selected.emit(col, row)

        if event.button() == QtCore.Qt.LeftButton:
            self._painting = True
            self._erase_mode = False
            self._stroke_recorded = False
            self._last_stamp_rect = None
            self._apply_stamp(col, row)
        elif event.button() == QtCore.Qt.RightButton:
            self._painting = True
            self._erase_mode = True
            self._stroke_recorded = False
            self._last_stamp_rect = None
            self._apply_erase(col, row)
        elif event.button() == QtCore.Qt.MiddleButton:
            hit = self.find_brick_covering(col, row)
            if hit is not None:
                _, _, b_tid, b_w, b_h = hit
                self.brick_picked.emit(b_tid, b_w, b_h)
            else:
                self.brick_picked.emit(0, 1, 1)

    def mouseMoveEvent(self, event) -> None:
        mx, my = _event_xy(event)
        cell = self._cell_at_pos(mx, my)
        if cell != self.hover_cell:
            self.hover_cell = cell
            self.update()

        if not self._painting or cell is None:
            return

        col, row = cell
        self.selected_cell = (col, row)
        self.cell_selected.emit(col, row)

        if self._erase_mode or self.active_tile_id <= 0:
            self._apply_erase(col, row)
            return

        if self._last_stamp_rect is not None and (self.stamp_w > 1 or self.stamp_h > 1):
            lx, ly, lw, lh = self._last_stamp_rect
            if lx <= col < lx + lw and ly <= row < ly + lh:
                return

        self._apply_stamp(col, row)

    def mouseReleaseEvent(self, event) -> None:
        self._painting = False
        self._stroke_recorded = False
        self._last_stamp_rect = None

    def leaveEvent(self, event) -> None:
        self.hover_cell = None
        self.update()

    def _draw_brick_at(
        self,
        painter: QtGui.QPainter,
        rx: int,
        ry: int,
        tile_id: int,
        span_w: int,
        span_h: int,
    ) -> None:
        rw = span_w * self.cell_size
        rh = span_h * self.cell_size
        render = None

        if self.tileset_resolver is not None:
            render = self.tileset_resolver.get_brick_render(tile_id, span_w, span_h, self.active_palette)

        if render is not None and not render.pixmap.isNull():
            draw_x = rx + (render.offset_x * self.scale_factor)
            draw_y = ry + (render.offset_y * self.scale_factor)
            draw_w = render.native_w * self.scale_factor
            draw_h = render.native_h * self.scale_factor
            painter.drawPixmap(draw_x, draw_y, draw_w, draw_h, render.pixmap)
        else:
            fill_color = fallback_color_for_tile(tile_id, self.attrs_map)
            painter.fillRect(rx, ry, rw, rh, fill_color)
            painter.setPen(QtGui.QPen(QtGui.QColor("#22262E"), 1))
            painter.drawRect(rx, ry, rw, rh)

        if self.show_tile_ids or render is None or render.pixmap.isNull():
            painter.setPen(QtGui.QColor("#FFFFFF"))
            painter.drawText(rx + 1, ry, rw - 2, rh, QtCore.Qt.AlignCenter, str(tile_id))

    def _draw_event_guides(self, painter: QtGui.QPainter) -> None:
        sf = self.scale_factor
        r = max(3, 3 * sf)

        for idx, ev in enumerate(self.events):
            ev_type = ev.get("type")
            is_sel = idx == self.selected_event_idx

            if ev_type == "waypoint_path":
                vals = ev.get("values", [])
                if len(vals) >= 11:
                    pts = [(int(vals[3 + i * 2]) * sf, int(vals[4 + i * 2]) * sf) for i in range(4)]
                    color = QtGui.QColor("#FFFFFF") if is_sel else QtGui.QColor("#66FF66")
                    painter.setPen(QtGui.QPen(color, 2 if is_sel else 1, QtCore.Qt.DashLine))
                    for i in range(3):
                        painter.drawLine(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1])
                    if len(vals) > 11 and vals[11] == 1:
                        painter.drawLine(pts[3][0], pts[3][1], pts[0][0], pts[0][1])
                    painter.setPen(QtGui.QPen(color, 1))
                    for i, (px, py) in enumerate(pts):
                        painter.drawEllipse(px - r, py - r, r * 2, r * 2)
                        painter.drawText(px + r + 2, py + 4, f"P{i}")

            elif ev_type in ("boss_spawn", "minigame_config"):
                px = int(ev.get("x", 0)) * sf
                py = int(ev.get("y", 0)) * sf
                color = QtGui.QColor("#FFFFFF") if is_sel else QtGui.QColor("#FF5252")
                painter.setPen(QtGui.QPen(color, 2 if is_sel else 1))
                painter.drawLine(px - r * 2, py, px + r * 2, py)
                painter.drawLine(px, py - r * 2, px, py + r * 2)
                painter.drawEllipse(px - r, py - r, r * 2, r * 2)
                tag = "BOSS" if ev_type == "boss_spawn" else "MG"
                painter.drawText(px + r + 2, py - 2, tag)

            elif ev_type == "moving_group":
                px = int(ev.get("x", 0)) * sf
                py = int(ev.get("y", 0)) * sf
                color = QtGui.QColor("#FFFFFF") if is_sel else QtGui.QColor("#FFB74D")
                painter.setPen(QtGui.QPen(color, 2 if is_sel else 1))
                painter.drawLine(px - r, py - r, px + r, py + r)
                painter.drawLine(px - r, py + r, px + r, py - r)

    def paintEvent(self, event) -> None:
        painter = QtGui.QPainter(self)
        painter.fillRect(self.rect(), QtGui.QColor("#14171D"))

        if not self.grid or not self.grid[0]:
            painter.setPen(QtGui.QColor("#8892A0"))
            painter.drawText(self.rect(), QtCore.Qt.AlignCenter, "Open a .jar file to load levels.")
            return

        height = len(self.grid)
        width = len(self.grid[0])
        cs = self.cell_size

        if self.show_background and not self.bg_pixmap.isNull():
            target_w = width * cs
            target_h = height * cs
            bg_w = self.bg_pixmap.width()
            bg_h = self.bg_pixmap.height()
            crop_w = min(bg_w, width * self.tile_px)
            crop_h = min(bg_h, height * self.tile_px)
            if self.bg_crop_override is not None:
                crop_x = min(max(0, self.bg_crop_override[0]), max(0, bg_w - crop_w))
                crop_y = min(max(0, self.bg_crop_override[1]), max(0, bg_h - crop_h))
            else:
                crop_x = max(0, (bg_w - crop_w) // 2)
                if self.tile_px == 4 and bg_h >= 120:
                    crop_y = 15
                elif self.tile_px == 4 and bg_h >= crop_h + 3:
                    crop_y = 3
                elif self.tile_px == 5 and bg_h >= 155:
                    crop_y = 21
                elif self.tile_px == 5 and bg_h >= crop_h + 11:
                    crop_y = 11
                else:
                    crop_y = 1 if bg_h > crop_h else 0
            if crop_w > 0 and crop_h > 0:
                painter.drawPixmap(0, 0, target_w, target_h, self.bg_pixmap, crop_x, crop_y, crop_w, crop_h)

        painter.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 32), 1))
        for r in range(height + 1):
            painter.drawLine(0, r * cs, width * cs, r * cs)
        for c in range(width + 1):
            painter.drawLine(c * cs, 0, c * cs, height * cs)

        font = QtGui.QFont("Consolas", max(5, 5 + self.scale_factor))
        font.setBold(True)
        painter.setFont(font)

        if self.tileset_resolver is not None:
            for col, row, tile_id, span_w, span_h in self.tileset_resolver.extract_bricks_from_grid(self.grid):
                self._draw_brick_at(painter, col * cs, row * cs, tile_id, span_w, span_h)
        else:
            for row in range(height):
                for col in range(width):
                    tile_id = self.grid[row][col]
                    if tile_id > 0:
                        self._draw_brick_at(painter, col * cs, row * cs, tile_id, 1, 1)

        if self.show_moving_groups and self.moving_overlays:
            for gx, gy, tile_id, span_w, span_h in self.moving_overlays:
                rx = int(round(gx * cs))
                ry = int(round(gy * cs))
                self._draw_brick_at(painter, rx, ry, tile_id, span_w, span_h)
                painter.setPen(QtGui.QPen(QtGui.QColor(255, 220, 120, 140), 1, QtCore.Qt.DashLine))
                painter.drawRect(rx, ry, span_w * cs, span_h * cs)

        pen_w = 1 if self.scale_factor == 1 else 2
        for idx, ev in enumerate(self.events):
            if ev.get("type") not in ("powerup", "star"):
                continue
            ec = int(ev.get("x", -1))
            er = int(ev.get("y", -1))
            if 0 <= ec < width and 0 <= er < height:
                if idx == self.selected_event_idx:
                    badge_color = QtGui.QColor("#FFFFFF")
                else:
                    badge_color = QtGui.QColor("#FFD700") if ev["type"] == "star" else QtGui.QColor("#00E5FF")
                painter.setPen(QtGui.QPen(badge_color, pen_w))
                painter.drawRect(ec * cs + 1, er * cs + 1, cs - 2, cs - 2)

        if self.show_event_guides:
            self._draw_event_guides(painter)

        if self.hover_cell is not None and not self._painting:
            hc, hr = self.hover_cell
            if self.active_tile_id > 0:
                ox, oy = self._clamped_stamp_origin(hc, hr)
                rx, ry = ox * cs, oy * cs
                painter.save()
                painter.setOpacity(0.55)
                self._draw_brick_at(painter, rx, ry, self.active_tile_id, self.stamp_w, self.stamp_h)
                painter.restore()
                painter.setPen(QtGui.QPen(QtGui.QColor("#00FF99"), pen_w))
                painter.drawRect(rx, ry, self.stamp_w * cs, self.stamp_h * cs)
            else:
                painter.setPen(QtGui.QPen(QtGui.QColor("#FF5252"), pen_w, QtCore.Qt.DashLine))
                painter.drawRect(hc * cs, hr * cs, cs, cs)

        if self.selected_cell is not None:
            sc, sr = self.selected_cell
            painter.setPen(QtGui.QPen(QtGui.QColor("#FFFFFF"), pen_w))
            painter.drawRect(sc * cs, sr * cs, cs, cs)
