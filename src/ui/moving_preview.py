from __future__ import annotations

import math
from typing import Any

from Qt import QtCore, QtGui, QtWidgets

def _get_tile_shape_variant(resolver: Any | None, tid: int) -> int | None:
    """Read the shape_variant nibble for a 1-based tile ID without assuming method names."""
    if resolver is None or tid <= 0:
        return None

    for fn_name in ("get_tile_attr", "get_brick_attr", "decode_tile_attr"):
        fn = getattr(resolver, fn_name, None)
        if callable(fn):
            try:
                attr = fn(tid)
                if isinstance(attr, dict) and "shape_variant" in attr:
                    return int(attr["shape_variant"])
                if isinstance(attr, (tuple, list)) and len(attr) >= 2:
                    return int(attr[1])
                if isinstance(attr, int):
                    return (attr & 0xFF) >> 4
            except Exception:
                pass

    for arr_name in ("tile_attrs", "_tile_attrs", "brick_attrs", "_brick_attrs", "attrs", "_attrs", "attr_table"):
        arr = getattr(resolver, arr_name, None)
        if isinstance(arr, (bytes, bytearray, list, tuple)) and 0 <= tid - 1 < len(arr):
            val = arr[tid - 1]
            if isinstance(val, int):
                return (val & 0xFF) >> 4

    get_def = getattr(resolver, "get_brick_def", None)
    if callable(get_def):
        try:
            bdef = get_def(tid)
            if isinstance(bdef, (list, tuple)) and len(bdef) > 2:
                return int(bdef[2])
        except Exception:
            pass
    return None


def _resolve_brick_pixmap(
    resolver: Any | None,
    tid: int,
    bw: int,
    bh: int,
    world_idx: int,
) -> QtGui.QPixmap | None:
    """Fetch a rendered brick pixmap from BrickTilesetResolver if available."""
    if resolver is None:
        return None

    get_pm = getattr(resolver, "get_brick_pixmap", None)
    if callable(get_pm):
        try:
            pm = get_pm(tid, bw, bh, world_idx)
            if isinstance(pm, QtGui.QPixmap) and not pm.isNull():
                return pm
        except Exception:
            pass

    get_render = getattr(resolver, "get_brick_render", None)
    if callable(get_render):
        try:
            rendered = get_render(tid, bw, bh, world_idx)
            if rendered is not None:
                pm = getattr(rendered, "pixmap", None)
                if isinstance(pm, QtGui.QPixmap) and not pm.isNull():
                    return pm
                img = getattr(rendered, "image", None) or getattr(rendered, "qimage", None)
                if isinstance(img, QtGui.QImage) and not img.isNull():
                    return QtGui.QPixmap.fromImage(img)
        except Exception:
            pass
    return None


def _extract_subgrid_bricks(
    subgrid_data: dict[str, Any] | None,
    resolver: Any | None,
    world_idx: int,
    tile_px: int,
) -> list[dict[str, Any]]:
    """Extract ordered brick spans (and optional pixmaps) from a moving sub-grid."""
    if not subgrid_data:
        return []
    grid = subgrid_data.get("grid")
    if not grid:
        return []

    sh = len(grid)
    sw = len(grid[0]) if sh > 0 else 0
    if sw <= 0 or sh <= 0:
        return []

    visited = [[False] * sw for _ in range(sh)]
    bricks: list[dict[str, Any]] = []

    for y in range(sh):
        for x in range(sw):
            if visited[y][x]:
                continue
            tid = int(grid[y][x])
            if tid <= 0:
                continue

            bw, bh = 1, 1
            if resolver is not None and hasattr(resolver, "get_brick_def"):
                bdef = resolver.get_brick_def(tid)
                if bdef is not None and len(bdef) > 7:
                    def_w, def_h = int(bdef[6]), int(bdef[7])
                    if def_w > 0:
                        bw = def_w
                    else:
                        for cx in range(x + 1, sw):
                            ntid = int(grid[y][cx])
                            if ntid <= 0:
                                continue
                            sv = _get_tile_shape_variant(resolver, ntid)
                            if sv == 14 or sv is None:
                                bw = cx - x + 1
                                break
                            break
                    if def_h > 0:
                        bh = def_h
                    else:
                        for cy in range(y + 1, sh):
                            ntid = int(grid[cy][x])
                            if ntid <= 0:
                                continue
                            sv = _get_tile_shape_variant(resolver, ntid)
                            if sv == 15 or sv is None:
                                bh = cy - y + 1
                                break
                            break
                else:
                    # End-marker tile (14/15) left over without a brick definition
                    continue

            bw = max(1, min(bw, sw - x))
            bh = max(1, min(bh, sh - y))
            for dy in range(bh):
                for dx in range(bw):
                    visited[y + dy][x + dx] = True

            pixmap = _resolve_brick_pixmap(resolver, tid, bw, bh, world_idx)

            bricks.append({
                "tile_id": tid,
                "w_cells": bw,
                "h_cells": bh,
                "w_px": bw * tile_px,
                "h_px": bh * tile_px,
                "pixmap": pixmap,
            })
    return bricks


class _MovingPreviewCanvas(QtWidgets.QWidget):
    """2D viewport drawing the board bounds, path guides, and animated moving bricks."""

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(230, 220)
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Expanding)

        self.board_cols: int = 23
        self.board_rows: int = 20
        self.tile_px: int = 10

        self.anchor_x: int = 115
        self.anchor_y: int = 100
        self.mode: int = 2
        self.speed: int = 45
        self.damping: int = 10
        self.count: int = 6
        self.impulse: int = 40
        self.spacing: int = 40
        self.bound1: int = 0
        self.bound2: int = 0

        self.bricks: list[dict[str, Any]] = []
        self.phase_deg: float = 0.0
        self.linear_pos: float = 0.0
        self.extra_vel: float = 0.0

    def _active_brick_specs(self) -> list[dict[str, Any]]:
        total = max(0, min(self.count, 32))
        if total == 0:
            return []
        specs: list[dict[str, Any]] = []
        for idx in range(total):
            if idx < len(self.bricks):
                item = dict(self.bricks[idx])
                item["ghost"] = False
                specs.append(item)
            else:
                specs.append({
                    "tile_id": 0,
                    "w_cells": 2,
                    "h_cells": 1,
                    "w_px": 2 * self.tile_px,
                    "h_px": self.tile_px,
                    "pixmap": None,
                    "ghost": len(self.bricks) > 0,
                })
        return specs

    def step_simulation(self, dt: float) -> None:
        if abs(self.extra_vel) > 0.05:
            decay_rate = max(0.35, float(max(1, self.damping)) / 8.0)
            self.extra_vel *= max(0.0, 1.0 - decay_rate * dt)
            if abs(self.extra_vel) <= 0.05:
                self.extra_vel = 0.0

        eff_vel = float(self.speed) + self.extra_vel
        if self.mode in (2, 4):
            self.phase_deg = (self.phase_deg + eff_vel * dt) % 360.0
        else:
            self.linear_pos += eff_vel * dt
        self.update()

    def trigger_hit_impulse(self) -> None:
        kick = float(self.impulse) if self.impulse > 0 else 45.0
        sign = -1.0 if self.speed < 0 else 1.0
        self.extra_vel += sign * kick
        self.update()

    def reset_motion(self) -> None:
        self.phase_deg = 0.0
        self.linear_pos = 0.0
        self.extra_vel = 0.0
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing, True)
        painter.fillRect(self.rect(), QtGui.QColor("#16181d"))

        tp = max(1, self.tile_px)
        board_w = max(tp, self.board_cols * tp)
        board_h = max(tp, self.board_rows * tp)

        pad = 12.0
        avail_w = max(20.0, self.width() - pad * 2.0)
        avail_h = max(20.0, self.height() - pad * 2.0)
        scale = min(avail_w / board_w, avail_h / board_h)
        ox = (self.width() - board_w * scale) * 0.5
        oy = (self.height() - board_h * scale) * 0.5

        def to_view(bx: float, by: float) -> QtCore.QPointF:
            return QtCore.QPointF(ox + bx * scale, oy + by * scale)

        board_rect = QtCore.QRectF(ox, oy, board_w * scale, board_h * scale)
        painter.fillRect(board_rect, QtGui.QColor("#20242c"))

        # Subtle tile grid
        painter.setPen(QtGui.QPen(QtGui.QColor("#2b313c"), 1.0))
        for cx in range(1, self.board_cols):
            vx = ox + cx * tp * scale
            painter.drawLine(QtCore.QPointF(vx, oy), QtCore.QPointF(vx, oy + board_h * scale))
        for cy in range(1, self.board_rows):
            vy = oy + cy * tp * scale
            painter.drawLine(QtCore.QPointF(ox, vy), QtCore.QPointF(ox + board_w * scale, vy))

        painter.setPen(QtGui.QPen(QtGui.QColor("#525c6e"), 1.2))
        painter.setBrush(QtCore.Qt.NoBrush)
        painter.drawRect(board_rect)

        pivot = to_view(float(self.anchor_x), float(self.anchor_y))
        guide_pen = QtGui.QPen(QtGui.QColor("#4da3ff"), 1.2, QtCore.Qt.DashLine)

        # Draw path guide for the active mode
        painter.save()
        painter.setClipRect(board_rect.adjusted(-4.0, -4.0, 4.0, 4.0))
        painter.setPen(guide_pen)
        if self.mode in (2, 4):
            r_view = abs(float(self.spacing)) * scale
            if r_view > 1.0:
                painter.drawEllipse(pivot, r_view, r_view)
        elif self.mode == 0:
            painter.drawLine(
                QtCore.QPointF(pivot.x(), oy),
                QtCore.QPointF(pivot.x(), oy + board_h * scale),
            )
        elif self.mode == 1:
            painter.drawLine(
                QtCore.QPointF(ox, pivot.y()),
                QtCore.QPointF(ox + board_w * scale, pivot.y()),
            )
        painter.restore()

        # Compute brick placements matching game logic
        specs = self._active_brick_specs()
        n = len(specs)
        placements: list[tuple[float, float, dict[str, Any], int]] = []

        if n > 0:
            if self.mode in (2, 4):
                radius = float(self.spacing)
                for idx, spec in enumerate(specs):
                    ang = math.radians(self.phase_deg + (360.0 * idx / n))
                    bx = self.anchor_x + math.cos(ang) * radius - spec["w_px"] * 0.5
                    by = self.anchor_y - math.sin(ang) * radius - spec["h_px"] * 0.5
                    placements.append((bx, by, spec, idx))

            elif self.mode == 0:
                total_h = sum(s["h_px"] for s in specs) + max(0, n) * abs(self.spacing)
                wrap_span = max(float(board_h + tp * 2), float(total_h + tp))
                cum_h = 0.0
                for idx, spec in enumerate(specs):
                    base_y = self.anchor_y + (cum_h if self.spacing >= 0 else -cum_h) + idx * self.spacing
                    y_shifted = ((base_y + self.linear_pos + tp) % wrap_span) - tp
                    bx = self.anchor_x - spec["w_px"] * 0.5
                    placements.append((bx, y_shifted, spec, idx))
                    cum_h += spec["h_px"]

            elif self.mode == 1:
                total_w = sum(s["w_px"] for s in specs) + max(0, n) * tp
                wrap_span = max(float(board_w + tp * 2), float(total_w + tp))
                cum_w = 0.0
                for idx, spec in enumerate(specs):
                    base_x = self.anchor_x + cum_w
                    x_shifted = ((base_x + self.linear_pos + tp) % wrap_span) - tp
                    by = self.anchor_y + idx * self.spacing - spec["h_px"] * 0.5
                    placements.append((x_shifted, by, spec, idx))
                    cum_w += spec["w_px"]

            else:
                cum_x = 0.0
                for idx, spec in enumerate(specs):
                    placements.append((self.anchor_x + cum_x, float(self.anchor_y), spec, idx))
                    cum_x += spec["w_px"] + max(0, self.spacing)

        # Draw spokes (orbital modes) and bricks
        painter.save()
        painter.setClipRect(board_rect)
        if self.mode in (2, 4):
            painter.setPen(QtGui.QPen(QtGui.QColor(77, 163, 255, 85), 1.0))
            for bx, by, spec, _ in placements:
                c = to_view(bx + spec["w_px"] * 0.5, by + spec["h_px"] * 0.5)
                painter.drawLine(pivot, c)

        palette_colors = ("#4ea8de", "#f4a261", "#2a9d8f", "#e76f51", "#e9c46a", "#a78bfa")
        font = painter.font()
        font.setPointSize(7)
        painter.setFont(font)

        for bx, by, spec, idx in placements:
            rect = QtCore.QRectF(
                ox + bx * scale,
                oy + by * scale,
                spec["w_px"] * scale,
                spec["h_px"] * scale,
            )
            pm = spec.get("pixmap")
            if pm is not None:
                painter.drawPixmap(rect.toRect(), pm)
            else:
                color = QtGui.QColor(palette_colors[idx % len(palette_colors)])
                if spec.get("ghost"):
                    color.setAlpha(95)
                    painter.setPen(QtGui.QPen(QtGui.QColor("#d0d7de"), 1.0, QtCore.Qt.DashLine))
                else:
                    painter.setPen(QtGui.QPen(QtGui.QColor("#0f1116"), 1.0))
                painter.setBrush(color)
                painter.drawRoundedRect(rect, 2.0, 2.0)
                if rect.width() >= 14.0 and rect.height() >= 10.0:
                    painter.setPen(QtGui.QColor("#111318"))
                    painter.drawText(rect, QtCore.Qt.AlignCenter, str(idx + 1))
        painter.restore()

        # Draw anchor / pivot crosshair on top
        painter.setPen(QtGui.QPen(QtGui.QColor("#ff5c5c"), 1.6))
        painter.drawLine(QtCore.QPointF(pivot.x() - 6.0, pivot.y()), QtCore.QPointF(pivot.x() + 6.0, pivot.y()))
        painter.drawLine(QtCore.QPointF(pivot.x(), pivot.y() - 6.0), QtCore.QPointF(pivot.x(), pivot.y() + 6.0))
        painter.setBrush(QtGui.QColor("#ff5c5c"))
        painter.drawEllipse(pivot, 2.5, 2.5)
        painter.end()


class MovingGroupPreviewWidget(QtWidgets.QWidget):
    """Live animated preview panel for opcode 22 (moving_group) parameters."""

    def __init__(
        self,
        board_size: tuple[int, int] = (23, 20),
        tile_px: int = 10,
        subgrids: dict[int, dict[str, Any]] | None = None,
        resolver: Any | None = None,
        world_idx: int = 0,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._subgrids = subgrids or {}
        self._resolver = resolver
        self._world_idx = world_idx
        self._tile_px = max(1, int(tile_px))
        self._last_subgrid_id: int | None = None
        self._playing: bool = True

        self.canvas = _MovingPreviewCanvas(self)
        self.canvas.board_cols = max(1, int(board_size[0]))
        self.canvas.board_rows = max(1, int(board_size[1]))
        self.canvas.tile_px = self._tile_px

        self.lbl_info = QtWidgets.QLabel("Preview")
        self.lbl_info.setStyleSheet("color: #9aa4b2; font-size: 11px;")

        self.btn_play = QtWidgets.QPushButton("Pause")
        self.btn_play.setFixedWidth(64)
        self.btn_play.clicked.connect(self._toggle_play)

        self.btn_reset = QtWidgets.QPushButton("Reset")
        self.btn_reset.setFixedWidth(56)
        self.btn_reset.clicked.connect(self.canvas.reset_motion)

        self.btn_hit = QtWidgets.QPushButton("Simulate Hit")
        self.btn_hit.setToolTip("Apply impulse and observe damping decay")
        self.btn_hit.clicked.connect(self.canvas.trigger_hit_impulse)

        ctrl_row = QtWidgets.QHBoxLayout()
        ctrl_row.setContentsMargins(0, 0, 0, 0)
        ctrl_row.addWidget(self.btn_play)
        ctrl_row.addWidget(self.btn_reset)
        ctrl_row.addWidget(self.btn_hit)
        ctrl_row.addStretch(1)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(6, 4, 0, 0)
        layout.setSpacing(6)
        layout.addWidget(self.lbl_info)
        layout.addWidget(self.canvas, 1)
        layout.addLayout(ctrl_row)

        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._on_tick)
        self._timer.start()

    def _toggle_play(self) -> None:
        self._playing = not self._playing
        self.btn_play.setText("Pause" if self._playing else "Play")

    def _on_tick(self) -> None:
        if self._playing and self.isVisible():
            self.canvas.step_simulation(0.033)

    def set_params(
        self,
        *,
        x: int,
        y: int,
        mode: int,
        speed: int,
        damping: int,
        subgrid_id: int,
        count: int,
        impulse: int,
        spacing: int,
        bound1: int = 0,
        bound2: int = 0,
    ) -> None:
        c = self.canvas
        c.anchor_x = int(x)
        c.anchor_y = int(y)
        c.mode = int(mode)
        c.speed = int(speed)
        c.damping = int(damping)
        c.count = int(count)
        c.impulse = int(impulse)
        c.spacing = int(spacing)
        c.bound1 = int(bound1)
        c.bound2 = int(bound2)

        if subgrid_id != self._last_subgrid_id:
            self._last_subgrid_id = subgrid_id
            sub_data = self._subgrids.get(subgrid_id)
            c.bricks = _extract_subgrid_bricks(sub_data, self._resolver, self._world_idx, self._tile_px)

        mode_name = {0: "Vertical", 1: "Horizontal", 2: "Orbit", 4: "Orbit (Alt)"}.get(mode, f"Mode {mode}")
        sub_note = f"{len(c.bricks)} in subgrid" if c.bricks else "placeholder bricks"
        metric = f"r={spacing}px" if mode in (2, 4) else f"gap={spacing}px"
        self.lbl_info.setText(f"{mode_name} | ({x}, {y}) | v={speed} | {metric} | {sub_note}")
        c.update()
