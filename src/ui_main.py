from __future__ import annotations

import copy
import json
import math
import os
from typing import Any

try:
    from PySide6.QtCore import QSize, Qt, Signal
    from PySide6.QtGui import QAction, QColor, QFont, QIcon, QImage, QPainter, QPen, QPixmap
    from PySide6.QtWidgets import (
        QAbstractItemView,
        QCheckBox,
        QComboBox,
        QFileDialog,
        QFormLayout,
        QGroupBox,
        QHBoxLayout,
        QHeaderView,
        QLabel,
        QLineEdit,
        QListWidget,
        QListWidgetItem,
        QMainWindow,
        QMessageBox,
        QPushButton,
        QScrollArea,
        QSpinBox,
        QSplitter,
        QTableWidget,
        QTableWidgetItem,
        QTabWidget,
        QVBoxLayout,
        QWidget,
    )
except ImportError:
    from PySide2.QtCore import QSize, Qt, Signal
    from PySide2.QtGui import QAction, QColor, QFont, QIcon, QImage, QPainter, QPen, QPixmap
    from PySide2.QtWidgets import (
        QAbstractItemView,
        QCheckBox,
        QComboBox,
        QFileDialog,
        QFormLayout,
        QGroupBox,
        QHBoxLayout,
        QHeaderView,
        QLabel,
        QLineEdit,
        QListWidget,
        QListWidgetItem,
        QMainWindow,
        QMessageBox,
        QPushButton,
        QScrollArea,
        QSpinBox,
        QSplitter,
        QTableWidget,
        QTableWidgetItem,
        QTabWidget,
        QVBoxLayout,
        QWidget,
    )

from parser import detect_extension, read_archive_bytes, write_archive_bytes
from src.jar_io import JarSession
from src.level_codec import (
    POWERUP_NAMES,
    LevelArchiveModel,
    decode_grid,
    decode_levels_bytes,
    encode_levels_bytes,
)
from src.sprite_loader import BrickTilesetResolver
from src.string_codec import decode_string_archive_bytes, encode_string_archive_bytes


KNOWN_ARCHIVES = ("snd", "l", "s", "sm", "sb", "si", "d1")
BRICK_TILESET_SI_ENTRY = 8  # j.java: j.e(69, 8, 0) loads /si entry 8 as the brick tileset

MATERIAL_COLORS: dict[int, QColor] = {
    0: QColor("#4A90E2"),
    1: QColor("#50E3C2"),
    2: QColor("#F5A623"),
    3: QColor("#9B9B9B"),
    4: QColor("#7ED321"),
    5: QColor("#B8E986"),
    6: QColor("#BD10E0"),
    7: QColor("#9013FE"),
    8: QColor("#D0021B"),
    9: QColor("#FF6F61"),
    10: QColor("#F8E71C"),
    11: QColor("#8B572A"),
    12: QColor("#417505"),
    13: QColor("#FF9F1C"),
    14: QColor("#2EC4B6"),
    15: QColor("#E71D36"),
}


def _event_xy(event) -> tuple[int, int]:
    if hasattr(event, "position"):
        pt = event.position()
        return int(pt.x()), int(pt.y())
    return int(event.x()), int(event.y())


def fallback_color_for_tile(tile_id: int, attrs_map: dict[int, dict[str, int]]) -> QColor:
    if tile_id <= 0:
        return QColor("#1E222A")
    info = attrs_map.get(tile_id)
    if not info:
        hue = (tile_id * 37) % 360
        return QColor.fromHsv(hue, 180, 210)
    mat = info.get("material_type", 0)
    var = info.get("shape_variant", 0)
    base = QColor(MATERIAL_COLORS.get(mat, QColor("#6C7A89")))
    hue = (base.hue() + var * 11) % 360 if base.hue() >= 0 else 0
    val = max(115, min(245, base.value() - (var % 4) * 14))
    return QColor.fromHsv(hue, base.saturation(), val)


class LevelCanvasWidget(QWidget):
    """Interactive grid canvas with smart multi-cell brick stamping, ghost preview, and moving groups."""

    cell_selected = Signal(int, int)
    brick_picked = Signal(int, int, int)
    grid_modified = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.scale_factor: int = 3
        self.cell_size: int = 30
        self.grid: list[list[int]] = []
        self.events: list[dict[str, Any]] = []
        self.moving_overlays: list[tuple[float, float, int, int, int]] = []
        self.attrs_map: dict[int, dict[str, int]] = {}
        self.tileset_resolver: BrickTilesetResolver | None = None
        self.active_palette: int = 0
        self.bg_pixmap: QPixmap = QPixmap()
        self.show_background: bool = True
        self.show_moving_groups: bool = True
        self.show_tile_ids: bool = False
        self.active_tile_id: int = 0
        self.stamp_w: int = 1
        self.stamp_h: int = 1
        self.selected_cell: tuple[int, int] | None = None
        self.hover_cell: tuple[int, int] | None = None
        self._painting = False
        self._erase_mode = False
        self._last_stamp_rect: tuple[int, int, int, int] | None = None
        self.setMouseTracking(True)

    def set_scale(self, factor: int) -> None:
        self.scale_factor = max(1, min(8, factor))
        self.cell_size = 10 * self.scale_factor
        self._update_canvas_size()
        self.update()

    def set_brush(self, tile_id: int, stamp_w: int, stamp_h: int) -> None:
        self.active_tile_id = tile_id
        self.stamp_w = max(1, stamp_w)
        self.stamp_h = max(1, stamp_h)
        self.update()

    def _update_canvas_size(self) -> None:
        height = len(self.grid)
        width = len(self.grid[0]) if height > 0 else 0
        self.setMinimumSize(max(230, width * self.cell_size + 2), max(200, height * self.cell_size + 2))
        self.resize(self.minimumSize())

    def set_level_view(
        self,
        grid: list[list[int]],
        events: list[dict[str, Any]],
        attrs_map: dict[int, dict[str, int]],
        resolver: BrickTilesetResolver | None = None,
        bg_pixmap: QPixmap | None = None,
        palette_idx: int = 0,
        moving_overlays: list[tuple[float, float, int, int, int]] | None = None,
    ) -> None:
        self.grid = grid
        self.events = events
        self.attrs_map = attrs_map
        self.tileset_resolver = resolver
        self.bg_pixmap = bg_pixmap if bg_pixmap is not None else QPixmap()
        self.active_palette = palette_idx
        self.moving_overlays = moving_overlays if moving_overlays is not None else []
        self._last_stamp_rect = None
        self._update_canvas_size()
        self.update()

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

    def _find_brick_covering(self, col: int, row: int) -> tuple[int, int, int, int, int] | None:
        if self.tileset_resolver is None or not self.grid:
            return None
        for b_col, b_row, b_tid, b_w, b_h in self.tileset_resolver.extract_bricks_from_grid(self.grid):
            if b_col <= col < b_col + b_w and b_row <= row < b_row + b_h:
                return (b_col, b_row, b_tid, b_w, b_h)
        return None

    def _clear_overlapping_bricks(self, x0: int, y0: int, w: int, h: int) -> bool:
        """Clear every resolved brick intersecting [x0..x0+w-1, y0..y0+h-1] and any stray tiles inside it."""
        changed = False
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
                            self.grid[ry][cx] = 0
                            changed = True

        for ry in range(max(0, y0), min(height, y0 + h)):
            for cx in range(max(0, x0), min(width, x0 + w)):
                if self.grid[ry][cx] != 0:
                    self.grid[ry][cx] = 0
                    changed = True

        return changed

    def _apply_erase(self, col: int, row: int) -> None:
        if self._clear_overlapping_bricks(col, row, 1, 1):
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

        changed = self._clear_overlapping_bricks(ox, oy, sw, sh)
        for dy in range(sh):
            for dx in range(sw):
                val = stamp_mat[dy][dx]
                if self.grid[oy + dy][ox + dx] != val:
                    self.grid[oy + dy][ox + dx] = val
                    changed = True

        self._last_stamp_rect = (ox, oy, sw, sh)
        if changed:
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

        if event.button() == Qt.LeftButton:
            self._painting = True
            self._erase_mode = False
            self._last_stamp_rect = None
            self._apply_stamp(col, row)
        elif event.button() == Qt.RightButton:
            self._painting = True
            self._erase_mode = True
            self._last_stamp_rect = None
            self._apply_erase(col, row)
        elif event.button() == Qt.MiddleButton:
            hit = self._find_brick_covering(col, row)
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
        self._last_stamp_rect = None

    def leaveEvent(self, event) -> None:
        self.hover_cell = None
        self.update()

    def _draw_brick_at(
        self,
        painter: QPainter,
        rx: int,
        ry: int,
        rw: int,
        rh: int,
        tile_id: int,
        span_w: int,
        span_h: int,
    ) -> None:
        pm = QPixmap()
        if self.tileset_resolver is not None:
            pm = self.tileset_resolver.get_brick_pixmap(tile_id, span_w, span_h, self.active_palette)

        if not pm.isNull():
            painter.drawPixmap(rx, ry, rw, rh, pm)
        else:
            fill_color = fallback_color_for_tile(tile_id, self.attrs_map)
            painter.fillRect(rx, ry, rw, rh, fill_color)
            painter.setPen(QPen(QColor("#22262E"), 1))
            painter.drawRect(rx, ry, rw, rh)

        if self.show_tile_ids or pm.isNull():
            painter.setPen(QColor("#FFFFFF"))
            painter.drawText(rx + 2, ry, rw - 4, rh, Qt.AlignCenter, str(tile_id))

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#14171D"))

        if not self.grid or not self.grid[0]:
            painter.setPen(QColor("#8892A0"))
            painter.drawText(self.rect(), Qt.AlignCenter, "Open a .jar file to load levels.")
            return

        height = len(self.grid)
        width = len(self.grid[0])
        cs = self.cell_size

        # World background (/bg01..bg08)
        if self.show_background and not self.bg_pixmap.isNull():
            target_w = width * cs
            target_h = height * cs
            crop_w = min(self.bg_pixmap.width() - 1, width * 10)
            crop_h = min(self.bg_pixmap.height() - 1, height * 10)
            if crop_w > 0 and crop_h > 0:
                painter.drawPixmap(0, 0, target_w, target_h, self.bg_pixmap, 1, 1, crop_w, crop_h)

        # Grid lines
        painter.setPen(QPen(QColor(255, 255, 255, 32), 1))
        for r in range(height + 1):
            painter.drawLine(0, r * cs, width * cs, r * cs)
        for c in range(width + 1):
            painter.drawLine(c * cs, 0, c * cs, height * cs)

        font = QFont("Consolas", max(6, 7 + self.scale_factor // 2), QFont.Bold)
        painter.setFont(font)

        # Static layer bricks resolved via j.java's j.a() span rules
        if self.tileset_resolver is not None:
            resolved_bricks = self.tileset_resolver.extract_bricks_from_grid(self.grid)
            for col, row, tile_id, span_w, span_h in resolved_bricks:
                self._draw_brick_at(
                    painter,
                    col * cs,
                    row * cs,
                    span_w * cs,
                    span_h * cs,
                    tile_id,
                    span_w,
                    span_h,
                )
        else:
            for row in range(height):
                for col in range(width):
                    tile_id = self.grid[row][col]
                    if tile_id > 0:
                        self._draw_brick_at(painter, col * cs, row * cs, cs, cs, tile_id, 1, 1)

        # Moving group bricks (opcode 22 -> /l entries 68 + params[3])
        if self.show_moving_groups and self.moving_overlays:
            for gx, gy, tile_id, span_w, span_h in self.moving_overlays:
                rx = int(round(gx * cs))
                ry = int(round(gy * cs))
                rw = span_w * cs
                rh = span_h * cs
                self._draw_brick_at(painter, rx, ry, rw, rh, tile_id, span_w, span_h)
                painter.setPen(QPen(QColor(255, 220, 120, 140), 1, Qt.DashLine))
                painter.drawRect(rx, ry, rw, rh)

        # Power-up & Star event markers
        for ev in self.events:
            if ev.get("type") not in ("powerup", "star"):
                continue
            ec = int(ev.get("x", -1))
            er = int(ev.get("y", -1))
            if 0 <= ec < width and 0 <= er < height:
                badge_color = QColor("#FFD700") if ev["type"] == "star" else QColor("#00E5FF")
                painter.setPen(QPen(badge_color, 2))
                painter.drawRect(ec * cs + 2, er * cs + 2, cs - 4, cs - 4)

        # Live ghost stamp preview under hover cursor
        if self.hover_cell is not None and not self._painting:
            hc, hr = self.hover_cell
            if self.active_tile_id > 0:
                ox, oy = self._clamped_stamp_origin(hc, hr)
                rx, ry = ox * cs, oy * cs
                rw, rh = self.stamp_w * cs, self.stamp_h * cs
                painter.save()
                painter.setOpacity(0.55)
                self._draw_brick_at(painter, rx, ry, rw, rh, self.active_tile_id, self.stamp_w, self.stamp_h)
                painter.restore()
                painter.setPen(QPen(QColor("#00FF99"), 2))
                painter.drawRect(rx, ry, rw, rh)
            else:
                painter.setPen(QPen(QColor("#FF5252"), 2, Qt.DashLine))
                painter.drawRect(hc * cs, hr * cs, cs, cs)

        # Selected cell cursor
        if self.selected_cell is not None:
            sc, sr = self.selected_cell
            painter.setPen(QPen(QColor("#FFFFFF"), 2))
            painter.drawRect(sc * cs, sr * cs, cs, cs)


class MainWindow(QMainWindow):
    """Block Breaker Deluxe 2 All-in-One Modding Suite."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Block Breaker Deluxe 2 - Modding Studio (bbd2tools)")
        self.resize(1300, 800)

        self.jar_session: JarSession | None = None
        self.level_model: LevelArchiveModel | None = None
        self.tileset_resolver: BrickTilesetResolver | None = None
        self.world_bg_cache: dict[str, QPixmap] = {}
        self.strings_list: list[str] = []
        self.strings_has_index: bool = False
        self.archive_buffers: dict[str, list[bytes]] = {}
        self.dirty: bool = False

        self._build_menu()
        self._build_ui()

    def _build_menu(self) -> None:
        menu_bar = self.menuBar()
        file_menu = menu_bar.addMenu("&File")

        open_act = QAction("&Open JAR...", self)
        open_act.setShortcut("Ctrl+O")
        open_act.triggered.connect(self.action_open_jar)
        file_menu.addAction(open_act)

        save_act = QAction("&Save JAR As...", self)
        save_act.setShortcut("Ctrl+S")
        save_act.triggered.connect(self.action_save_jar)
        file_menu.addAction(save_act)

        file_menu.addSeparator()

        exit_act = QAction("E&xit", self)
        exit_act.triggered.connect(self.close)
        file_menu.addAction(exit_act)

    def _build_ui(self) -> None:
        self.tabs = QTabWidget()
        self.setCentralWidget(self.tabs)

        self.tabs.addTab(self._build_level_tab(), "Level Editor (/l)")
        self.tabs.addTab(self._build_string_tab(), "String Editor (/s)")
        self.tabs.addTab(self._build_archive_tab(), "Archive Manager (snd / resources)")

        self.statusBar().showMessage("Ready. Use File -> Open JAR... to load a game JAR.")

    # -------------------------------------------------------------------------
    # Tab 1: Level Editor (/l)
    # -------------------------------------------------------------------------
    def _build_level_tab(self) -> QWidget:
        root = QWidget()
        layout = QVBoxLayout(root)

        bar = QHBoxLayout()
        bar.addWidget(QLabel("Level:"))
        self.level_combo = QComboBox()
        self.level_combo.setMinimumWidth(205)
        self.level_combo.currentIndexChanged.connect(self._on_level_selected)
        bar.addWidget(self.level_combo)

        bar.addWidget(QLabel("Layer:"))
        self.layer_combo = QComboBox()
        self.layer_combo.setMinimumWidth(135)
        self.layer_combo.currentIndexChanged.connect(self._on_layer_selected)
        bar.addWidget(self.layer_combo)

        bar.addWidget(QLabel("Scale:"))
        self.scale_combo = QComboBox()
        for factor in (1, 2, 3, 4, 5, 6):
            self.scale_combo.addItem(f"{factor}x ({factor * 10}px)", factor)
        self.scale_combo.setCurrentIndex(2)  # Default 3x
        self.scale_combo.currentIndexChanged.connect(self._on_scale_changed)
        bar.addWidget(self.scale_combo)

        bar.addWidget(QLabel("Palette:"))
        self.palette_combo = QComboBox()
        self.palette_combo.addItem("Auto (World)", -1)
        self.palette_combo.currentIndexChanged.connect(self._on_palette_mode_changed)
        bar.addWidget(self.palette_combo)

        self.chk_show_bg = QCheckBox("BG")
        self.chk_show_bg.setChecked(True)
        self.chk_show_bg.toggled.connect(self._on_view_options_changed)
        bar.addWidget(self.chk_show_bg)

        self.chk_show_moving = QCheckBox("Moving Groups")
        self.chk_show_moving.setChecked(True)
        self.chk_show_moving.toggled.connect(self._on_view_options_changed)
        bar.addWidget(self.chk_show_moving)

        self.chk_show_ids = QCheckBox("IDs")
        self.chk_show_ids.setChecked(False)
        self.chk_show_ids.toggled.connect(self._on_view_options_changed)
        bar.addWidget(self.chk_show_ids)

        bar.addStretch(1)

        self.btn_import_lvl = QPushButton("Import JSON...")
        self.btn_import_lvl.clicked.connect(self.action_import_level_json)
        bar.addWidget(self.btn_import_lvl)

        self.btn_export_lvl = QPushButton("Export JSON...")
        self.btn_export_lvl.clicked.connect(self.action_export_level_json)
        bar.addWidget(self.btn_export_lvl)

        layout.addLayout(bar)

        splitter = QSplitter(Qt.Horizontal)

        # Left: Brick Palette + Stamp Size controls
        palette_box = QGroupBox("Brick Palette (L-Click Stamp / R-Click Erase / Mid-Click Pick)")
        palette_layout = QVBoxLayout(palette_box)

        stamp_row = QHBoxLayout()
        stamp_row.addWidget(QLabel("Stamp W:"))
        self.spin_stamp_w = QSpinBox()
        self.spin_stamp_w.setRange(1, 23)
        self.spin_stamp_w.setValue(1)
        self.spin_stamp_w.setEnabled(False)
        self.spin_stamp_w.valueChanged.connect(self._on_stamp_size_changed)
        stamp_row.addWidget(self.spin_stamp_w)

        stamp_row.addWidget(QLabel("H:"))
        self.spin_stamp_h = QSpinBox()
        self.spin_stamp_h.setRange(1, 20)
        self.spin_stamp_h.setValue(1)
        self.spin_stamp_h.setEnabled(False)
        self.spin_stamp_h.valueChanged.connect(self._on_stamp_size_changed)
        stamp_row.addWidget(self.spin_stamp_h)
        palette_layout.addLayout(stamp_row)

        self.palette_list = QListWidget()
        self.palette_list.setIconSize(QSize(40, 24))
        self.palette_list.currentItemChanged.connect(self._on_palette_selected)
        palette_layout.addWidget(self.palette_list)
        splitter.addWidget(palette_box)

        # Center: Level Canvas
        scroll = QScrollArea()
        scroll.setWidgetResizable(False)
        scroll.setAlignment(Qt.AlignCenter)
        self.level_canvas = LevelCanvasWidget()
        self.level_canvas.cell_selected.connect(self._on_cell_selected)
        self.level_canvas.brick_picked.connect(self._on_brick_picked)
        self.level_canvas.grid_modified.connect(self._mark_dirty)
        scroll.setWidget(self.level_canvas)
        splitter.addWidget(scroll)

        # Right: Cell & Event Inspector
        inspector_box = QGroupBox("Cell & Event Inspector")
        insp_layout = QVBoxLayout(inspector_box)

        self.lbl_cell_info = QLabel("Selected Cell: None")
        insp_layout.addWidget(self.lbl_cell_info)

        self.lbl_brick_info = QLabel("Covered Brick: None")
        insp_layout.addWidget(self.lbl_brick_info)

        form = QFormLayout()
        self.spin_tile_id = QSpinBox()
        self.spin_tile_id.setRange(0, 255)
        self.spin_tile_id.valueChanged.connect(self._on_inspector_tile_changed)
        form.addRow("Raw Cell ID (0=Empty):", self.spin_tile_id)

        self.combo_event_type = QComboBox()
        self.combo_event_type.addItems(["none", "powerup", "star"])
        form.addRow("Cell Item Type:", self.combo_event_type)

        self.combo_item_id = QComboBox()
        for item_id, label in sorted(POWERUP_NAMES.items()):
            self.combo_item_id.addItem(f"{item_id} - {label}", item_id)
        for souvenir_id in range(52, 84):
            self.combo_item_id.addItem(f"{souvenir_id} - Souvenir #{souvenir_id - 51}", souvenir_id)
        form.addRow("Power-Up / Star ID:", self.combo_item_id)

        insp_layout.addLayout(form)

        btn_apply_ev = QPushButton("Apply Cell Item")
        btn_apply_ev.clicked.connect(self._apply_cell_event)
        insp_layout.addWidget(btn_apply_ev)

        insp_layout.addWidget(QLabel("All Level Events:"))
        self.events_list = QListWidget()
        insp_layout.addWidget(self.events_list)

        splitter.addWidget(inspector_box)
        splitter.setSizes([285, 710, 285])
        layout.addWidget(splitter)

        return root

    # -------------------------------------------------------------------------
    # Tab 2: String Editor (/s)
    # -------------------------------------------------------------------------
    def _build_string_tab(self) -> QWidget:
        root = QWidget()
        layout = QVBoxLayout(root)

        bar = QHBoxLayout()
        bar.addWidget(QLabel("Filter:"))
        self.string_filter = QLineEdit()
        self.string_filter.setPlaceholderText("Search text or index...")
        self.string_filter.textChanged.connect(self._filter_strings_table)
        bar.addWidget(self.string_filter)

        btn_import_str = QPushButton("Import strings.json...")
        btn_import_str.clicked.connect(self.action_import_strings_json)
        bar.addWidget(btn_import_str)

        btn_export_str = QPushButton("Export strings.json...")
        btn_export_str.clicked.connect(self.action_export_strings_json)
        bar.addWidget(btn_export_str)

        layout.addLayout(bar)

        self.strings_table = QTableWidget(0, 2)
        self.strings_table.setHorizontalHeaderLabels(["Index", "Text (UTF-8 + <HEX:XX> tags)"])
        self.strings_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.strings_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.strings_table.itemChanged.connect(self._on_string_cell_edited)
        layout.addWidget(self.strings_table)

        return root

    # -------------------------------------------------------------------------
    # Tab 3: Archive Manager (snd, sm, sb, si, d1, etc.)
    # -------------------------------------------------------------------------
    def _build_archive_tab(self) -> QWidget:
        root = QWidget()
        layout = QVBoxLayout(root)

        bar = QHBoxLayout()
        bar.addWidget(QLabel("Container Archive in JAR:"))
        self.archive_combo = QComboBox()
        self.archive_combo.setMinimumWidth(180)
        self.archive_combo.currentTextChanged.connect(self._populate_archive_table)
        bar.addWidget(self.archive_combo)

        btn_replace = QPushButton("Replace Selected Entry...")
        btn_replace.clicked.connect(self.action_replace_archive_entry)
        bar.addWidget(btn_replace)

        btn_export_entry = QPushButton("Export Selected Entry...")
        btn_export_entry.clicked.connect(self.action_export_archive_entry)
        bar.addWidget(btn_export_entry)

        bar.addStretch(1)
        layout.addLayout(bar)

        self.archive_table = QTableWidget(0, 4)
        self.archive_table.setHorizontalHeaderLabels(["Index", "Detected Type", "Size (Bytes)", "Status"])
        self.archive_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.archive_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.archive_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        layout.addWidget(self.archive_table)

        return root

    # -------------------------------------------------------------------------
    # JAR Open / Save Actions
    # -------------------------------------------------------------------------
    def _mark_dirty(self) -> None:
        self.dirty = True

    def _rebuild_tileset_resolver(self) -> None:
        self.tileset_resolver = None
        if self.jar_session is None or self.level_model is None:
            return
        si_name = self.jar_session.resolve_name("si")
        if si_name is None:
            return
        si_entries = self.archive_buffers.get(si_name)
        if not si_entries:
            si_entries = read_archive_bytes(self.jar_session.read_file(si_name))
        if len(si_entries) > BRICK_TILESET_SI_ENTRY and si_entries[BRICK_TILESET_SI_ENTRY]:
            self.tileset_resolver = BrickTilesetResolver(
                si_entry_bytes=si_entries[BRICK_TILESET_SI_ENTRY],
                brick_attributes=self.level_model.brick_attributes,
                brick_properties=self.level_model.brick_properties,
                tileset_map=self.level_model.tileset_map,
            )

    def _get_world_bg_pixmap(self, world_idx: int) -> QPixmap:
        if self.jar_session is None:
            return QPixmap()
        if self.tileset_resolver is not None:
            bg_name = self.tileset_resolver.get_world_bg_name(world_idx)
        else:
            bg_name = f"bg0{(world_idx % 8) + 1}"

        if bg_name in self.world_bg_cache:
            return self.world_bg_cache[bg_name]

        if self.jar_session.resolve_name(bg_name) is not None:
            raw_png = self.jar_session.read_file(bg_name)
            img = QImage.fromData(raw_png, "PNG")
            pm = QPixmap.fromImage(img)
        else:
            pm = QPixmap()

        self.world_bg_cache[bg_name] = pm
        return pm

    def _resolved_palette_for_world(self, world_idx: int) -> int:
        selected = self.palette_combo.currentData()
        if selected is not None and int(selected) >= 0:
            return int(selected)
        if self.tileset_resolver is not None:
            return self.tileset_resolver.get_world_palette(world_idx)
        return 0

    def _build_moving_group_overlays(self, lvl: dict[str, Any]) -> list[tuple[float, float, int, int, int]]:
        """Resolve opcode 22 moving_group sub-grids (/l entries 68 + params[3]) per j.f()/j.g() & e.java."""
        if self.level_model is None or self.tileset_resolver is None:
            return []

        attrs_map = self._attrs_map()
        overlays: list[tuple[float, float, int, int, int]] = []

        for ev in lvl.get("events", []):
            if ev.get("type") != "moving_group":
                continue
            params = ev.get("params", [])
            if len(params) < 9:
                continue

            layout_mode = int(params[0])
            anchor_col = float(ev.get("x", 0)) / 10.0
            anchor_row = float(ev.get("y", 0)) / 10.0
            sub_idx = 68 + int(params[3])
            max_bricks = int(params[4])
            spacing_px = int(params[6])
            if spacing_px >= 256:
                spacing_px -= 65536
            spacing_cells = spacing_px / 10.0

            if sub_idx < 0 or sub_idx >= len(self.level_model.raw_entries):
                continue
            sub_raw = self.level_model.raw_entries[sub_idx]
            if len(sub_raw) < 4:
                continue

            sw, sh = sub_raw[0], sub_raw[1]
            if len(sub_raw) < 4 + sw * sh:
                continue

            sub_grid = decode_grid(sub_raw[4 : 4 + sw * sh], sw, sh)
            extracted = self.tileset_resolver.extract_bricks_from_grid(sub_grid)
            if max_bricks > 0:
                extracted = extracted[:max_bricks]
            if not extracted:
                continue

            total_slots = max_bricks if max_bricks > 0 else len(extracted)
            acc_cells = 0

            for idx, (_, _, tid, span_w, span_h) in enumerate(extracted):
                attr = attrs_map.get(tid)
                is_spacer = bool(attr and int(attr["material_type"]) == 14)

                if layout_mode == 0:
                    if not is_spacer:
                        gx = anchor_col - (span_w / 2.0)
                        base_y = (anchor_row + acc_cells) if spacing_px >= 0 else (anchor_row - acc_cells)
                        gy = base_y + (idx * spacing_cells)
                        overlays.append((gx, gy, tid, span_w, span_h))
                    acc_cells += span_h

                elif layout_mode == 1:
                    if not is_spacer:
                        gx = anchor_col + acc_cells
                        gy = anchor_row + (idx * spacing_cells) - (span_h / 2.0)
                        overlays.append((gx, gy, tid, span_w, span_h))
                    acc_cells += span_w

                elif layout_mode in (2, 4):
                    if not is_spacer:
                        angle = (2.0 * math.pi * idx) / max(1, total_slots)
                        gx = anchor_col + math.cos(angle) * spacing_cells - (span_w / 2.0)
                        gy = anchor_row - math.sin(angle) * spacing_cells - (span_h / 2.0)
                        overlays.append((gx, gy, tid, span_w, span_h))

        return overlays

    def action_open_jar(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Open Block Breaker Deluxe 2 JAR", "", "JAR Archives (*.jar);;All Files (*)"
        )
        if not path:
            return

        try:
            session = JarSession(path)
            self.jar_session = session
            self.archive_buffers.clear()
            self.world_bg_cache.clear()

            self.archive_combo.blockSignals(True)
            self.archive_combo.clear()
            for name in KNOWN_ARCHIVES:
                actual = session.resolve_name(name)
                if actual is not None:
                    self.archive_buffers[actual] = read_archive_bytes(session.read_file(actual))
                    self.archive_combo.addItem(actual)
            self.archive_combo.blockSignals(False)
            if self.archive_combo.count() > 0:
                self._populate_archive_table(self.archive_combo.currentText())

            if session.resolve_name("l") is not None:
                self.level_model = decode_levels_bytes(session.read_file("l"))
                self._rebuild_tileset_resolver()

                self.palette_combo.blockSignals(True)
                self.palette_combo.clear()
                self.palette_combo.addItem("Auto (World)", -1)
                if self.tileset_resolver is not None:
                    for p_idx in range(self.tileset_resolver.sprite.num_palettes):
                        self.palette_combo.addItem(f"Palette {p_idx}", p_idx)
                self.palette_combo.blockSignals(False)

                self._refresh_level_editor()
            else:
                self.level_model = None
                self.tileset_resolver = None

            if session.resolve_name("s") is not None:
                self.strings_list, self.strings_has_index = decode_string_archive_bytes(session.read_file("s"))
                self._refresh_strings_table()
            else:
                self.strings_list = []

            self.dirty = False
            self.setWindowTitle(f"bbd2tools - {os.path.basename(path)}")
            tex_status = "with BSprite brick textures (/si[8])" if self.tileset_resolver else "color-block mode"
            self.statusBar().showMessage(f"Loaded '{path}' ({tex_status}).")
        except Exception as exc:
            QMessageBox.critical(self, "Open JAR Error", str(exc))

    def action_save_jar(self) -> None:
        if self.jar_session is None:
            QMessageBox.information(self, "No JAR Loaded", "Please open a .jar file first.")
            return

        out_path, _ = QFileDialog.getSaveFileName(
            self, "Save Modified JAR", self.jar_session.jar_path, "JAR Archives (*.jar)"
        )
        if not out_path:
            return

        try:
            for archive_name, payloads in self.archive_buffers.items():
                self.jar_session.write_file(archive_name, write_archive_bytes(payloads))

            if self.level_model is not None and self.jar_session.resolve_name("l") is not None:
                self.jar_session.write_file("l", encode_levels_bytes(self.level_model))

            if self.strings_list and self.jar_session.resolve_name("s") is not None:
                self.jar_session.write_file(
                    "s",
                    encode_string_archive_bytes(self.strings_list, include_index_table=self.strings_has_index),
                )

            stripped = self.jar_session.save_jar(out_path, strip_signatures=True)
            self.dirty = False
            msg = f"Saved JAR to '{out_path}'."
            if stripped:
                msg += f" Stripped old signatures: {', '.join(stripped)}."
            self.statusBar().showMessage(msg)
            QMessageBox.information(self, "JAR Saved", msg)
        except Exception as exc:
            QMessageBox.critical(self, "Save JAR Error", str(exc))

    # -------------------------------------------------------------------------
    # Level Editor Logic & JSON Import / Export
    # -------------------------------------------------------------------------
    def _attrs_map(self) -> dict[int, dict[str, int]]:
        if not self.level_model:
            return {}
        return {int(a["tile_id"]): a for a in self.level_model.brick_attributes}

    def _sync_stamp_controls_for_tile(
        self,
        tile_id: int,
        preferred_w: int | None = None,
        preferred_h: int | None = None,
    ) -> None:
        self.spin_stamp_w.blockSignals(True)
        self.spin_stamp_h.blockSignals(True)

        if tile_id <= 0 or self.tileset_resolver is None:
            self.spin_stamp_w.setRange(1, 1)
            self.spin_stamp_h.setRange(1, 1)
            self.spin_stamp_w.setValue(1)
            self.spin_stamp_h.setValue(1)
            self.spin_stamp_w.setEnabled(False)
            self.spin_stamp_h.setEnabled(False)
            self.level_canvas.set_brush(tile_id, 1, 1)
        else:
            min_w, max_w, def_w, min_h, max_h, def_h = self.tileset_resolver.get_stamp_constraints(tile_id)
            target_w = def_w if preferred_w is None else max(min_w, min(max_w, preferred_w))
            target_h = def_h if preferred_h is None else max(min_h, min(max_h, preferred_h))

            self.spin_stamp_w.setRange(min_w, max_w)
            self.spin_stamp_h.setRange(min_h, max_h)
            self.spin_stamp_w.setValue(target_w)
            self.spin_stamp_h.setValue(target_h)
            self.spin_stamp_w.setEnabled(max_w > min_w)
            self.spin_stamp_h.setEnabled(max_h > min_h)
            self.level_canvas.set_brush(tile_id, target_w, target_h)

        self.spin_stamp_w.blockSignals(False)
        self.spin_stamp_h.blockSignals(False)

    def _rebuild_palette_items(self, palette_idx: int) -> None:
        if not self.level_model:
            return
        attrs_map = self._attrs_map()
        current_tile = self.level_canvas.active_tile_id

        self.palette_list.blockSignals(True)
        self.palette_list.clear()

        empty_item = QListWidgetItem("[000] Empty Cell (Eraser)")
        empty_item.setData(Qt.UserRole, 0)
        self.palette_list.addItem(empty_item)

        if self.tileset_resolver is not None:
            brick_ids = self.tileset_resolver.get_canonical_palette_bricks()
        else:
            brick_ids = [
                tid
                for tid in sorted(attrs_map.keys())
                if int(attrs_map[tid]["shape_variant"]) not in (0, 14, 15)
            ]

        selected_item = empty_item
        for tile_id in brick_ids:
            info = attrs_map[tile_id]
            mat = info["material_type"]
            var = info["shape_variant"]
            pm = QPixmap()
            size_tag = "1x1"

            if self.tileset_resolver is not None:
                _, _, def_w, _, _, def_h = self.tileset_resolver.get_stamp_constraints(tile_id)
                size_tag = self.tileset_resolver.get_size_mode_label(tile_id)
                pm = self.tileset_resolver.get_brick_pixmap(tile_id, def_w, def_h, palette_idx)

            item = QListWidgetItem(f"[{tile_id:03d}] Mat:{mat} Var:{var} ({size_tag})")
            item.setData(Qt.UserRole, tile_id)
            if not pm.isNull():
                item.setIcon(QIcon(pm.scaled(40, 24, Qt.KeepAspectRatio, Qt.FastTransformation)))
            else:
                swatch = QPixmap(24, 24)
                swatch.fill(fallback_color_for_tile(tile_id, attrs_map))
                item.setIcon(QIcon(swatch))
            self.palette_list.addItem(item)

            if tile_id == current_tile:
                selected_item = item

        self.palette_list.setCurrentItem(selected_item)
        self.palette_list.blockSignals(False)
        self._sync_stamp_controls_for_tile(
            int(selected_item.data(Qt.UserRole)),
            preferred_w=self.level_canvas.stamp_w if int(selected_item.data(Qt.UserRole)) == current_tile else None,
            preferred_h=self.level_canvas.stamp_h if int(selected_item.data(Qt.UserRole)) == current_tile else None,
        )

    def _refresh_level_editor(self) -> None:
        if not self.level_model:
            return

        self.level_combo.blockSignals(True)
        self.level_combo.clear()
        for lvl in self.level_model.levels:
            idx = lvl["level_index"]
            self.level_combo.addItem(f"Level {idx:02d} (World {lvl['world']} - Stage {lvl['stage']})", idx)
        self.level_combo.blockSignals(False)

        if self.level_combo.count() > 0:
            self._on_level_selected(0)

    def _current_level(self) -> dict[str, Any] | None:
        if not self.level_model or self.level_combo.count() == 0:
            return None
        idx = int(self.level_combo.currentData())
        return self.level_model.levels[idx]

    def _on_scale_changed(self, _: int) -> None:
        factor = int(self.scale_combo.currentData())
        self.level_canvas.set_scale(factor)

    def _on_palette_mode_changed(self, _: int) -> None:
        self._on_layer_selected(self.layer_combo.currentIndex())

    def _on_view_options_changed(self, _: bool) -> None:
        self.level_canvas.show_background = self.chk_show_bg.isChecked()
        self.level_canvas.show_moving_groups = self.chk_show_moving.isChecked()
        self.level_canvas.show_tile_ids = self.chk_show_ids.isChecked()
        self.level_canvas.update()

    def _on_stamp_size_changed(self, _: int) -> None:
        self.level_canvas.set_brush(
            self.level_canvas.active_tile_id,
            self.spin_stamp_w.value(),
            self.spin_stamp_h.value(),
        )

    def _on_level_selected(self, _: int) -> None:
        lvl = self._current_level()
        if lvl is None:
            return

        self.layer_combo.blockSignals(True)
        self.layer_combo.clear()
        self.layer_combo.addItem("Base Grid", ("base", 0))
        for w_idx in range(len(lvl.get("waves", []))):
            self.layer_combo.addItem(f"Wave {w_idx + 1}", ("wave", w_idx))
        for m_idx in range(len(lvl.get("moving_layers", []))):
            self.layer_combo.addItem(f"Moving Layer {m_idx + 1}", ("moving", m_idx))
        self.layer_combo.blockSignals(False)

        self._on_layer_selected(0)
        self._refresh_events_list()

    def _on_layer_selected(self, _: int) -> None:
        lvl = self._current_level()
        if lvl is None or self.layer_combo.count() == 0:
            return

        kind, sub_idx = self.layer_combo.currentData()
        if kind == "base":
            grid = lvl["base_grid"]
        elif kind == "wave":
            grid = lvl["waves"][sub_idx]
        else:
            grid = lvl["moving_layers"][sub_idx]

        world_idx = int(lvl["world"]) - 1
        pal_idx = self._resolved_palette_for_world(world_idx)
        self._rebuild_palette_items(pal_idx)

        bg_pm = self._get_world_bg_pixmap(world_idx)
        overlays = self._build_moving_group_overlays(lvl) if kind == "base" else []

        self.level_canvas.set_level_view(
            grid,
            lvl.get("events", []),
            self._attrs_map(),
            resolver=self.tileset_resolver,
            bg_pixmap=bg_pm,
            palette_idx=pal_idx,
            moving_overlays=overlays,
        )

    def _on_palette_selected(self, current: QListWidgetItem | None, _: QListWidgetItem | None) -> None:
        if current is None:
            return
        tile_id = int(current.data(Qt.UserRole))
        self._sync_stamp_controls_for_tile(tile_id)

    def _on_brick_picked(self, tile_id: int, span_w: int, span_h: int) -> None:
        for i in range(self.palette_list.count()):
            item = self.palette_list.item(i)
            if int(item.data(Qt.UserRole)) == tile_id:
                self.palette_list.blockSignals(True)
                self.palette_list.setCurrentItem(item)
                self.palette_list.blockSignals(False)
                break
        self._sync_stamp_controls_for_tile(tile_id, preferred_w=span_w, preferred_h=span_h)

    def _on_cell_selected(self, col: int, row: int) -> None:
        lvl = self._current_level()
        if lvl is None:
            return
        tile_val = self.level_canvas.grid[row][col]
        self.lbl_cell_info.setText(f"Selected Cell: (X={col}, Y={row})")

        hit = self.level_canvas._find_brick_covering(col, row)
        if hit is not None:
            b_col, b_row, b_tid, b_w, b_h = hit
            self.lbl_brick_info.setText(f"Covered Brick: #{b_tid} ({b_w}x{b_h}) at ({b_col}, {b_row})")
        else:
            self.lbl_brick_info.setText("Covered Brick: None")

        self.spin_tile_id.blockSignals(True)
        self.spin_tile_id.setValue(tile_val)
        self.spin_tile_id.blockSignals(False)

        matched_ev = None
        for ev in lvl.get("events", []):
            if ev.get("type") in ("powerup", "star") and int(ev.get("x", -1)) == col and int(ev.get("y", -1)) == row:
                matched_ev = ev
                break

        if matched_ev is None:
            self.combo_event_type.setCurrentText("none")
        else:
            self.combo_event_type.setCurrentText(matched_ev["type"])
            idx = self.combo_item_id.findData(int(matched_ev["item_id"]))
            if idx >= 0:
                self.combo_item_id.setCurrentIndex(idx)

    def _on_inspector_tile_changed(self, value: int) -> None:
        if self.level_canvas.selected_cell is None:
            return
        col, row = self.level_canvas.selected_cell
        self.level_canvas.grid[row][col] = value
        self.level_canvas.update()
        self._mark_dirty()

    def _apply_cell_event(self) -> None:
        lvl = self._current_level()
        if lvl is None or self.level_canvas.selected_cell is None:
            return

        col, row = self.level_canvas.selected_cell
        ev_type = self.combo_event_type.currentText()
        item_id = int(self.combo_item_id.currentData())

        events: list[dict[str, Any]] = [
            ev
            for ev in lvl.get("events", [])
            if not (ev.get("type") in ("powerup", "star") and int(ev.get("x", -1)) == col and int(ev.get("y", -1)) == row)
        ]

        if ev_type in ("powerup", "star"):
            events.append({
                "type": ev_type,
                "opcode": 21 if ev_type == "star" else 20,
                "x": col,
                "y": row,
                "raw_x": col * 10,
                "raw_y": row * 10,
                "item_id": item_id,
                "unk1": 7,
                "unk2": 0,
            })

        lvl["events"] = events
        self._refresh_events_list()
        self.level_canvas.update()
        self._mark_dirty()

    def _refresh_events_list(self) -> None:
        self.events_list.clear()
        lvl = self._current_level()
        if lvl is None:
            return
        for ev in lvl.get("events", []):
            ev_type = ev.get("type", "unknown")
            if ev_type in ("powerup", "star"):
                item_id = int(ev.get("item_id", 0))
                desc = POWERUP_NAMES.get(item_id, f"Item {item_id}")
                self.events_list.addItem(f"({ev['x']}, {ev['y']}) [{ev_type.upper()}] {desc}")
            else:
                self.events_list.addItem(f"[{ev_type}]")

    def action_export_level_json(self) -> None:
        lvl = self._current_level()
        if lvl is None:
            QMessageBox.information(self, "No Level Loaded", "Open a JAR file first.")
            return

        default_name = f"level_{lvl['level_index']:02d}_w{lvl['world']}_s{lvl['stage']}.json"
        out_path, _ = QFileDialog.getSaveFileName(self, "Export Level JSON", default_name, "JSON Files (*.json)")
        if not out_path:
            return

        try:
            with open(out_path, "w", encoding="utf-8") as f:
                json.dump(lvl, f, indent=2)
            self.statusBar().showMessage(f"Exported level to '{out_path}'.")
        except Exception as exc:
            QMessageBox.critical(self, "Export Level Error", str(exc))

    def action_import_level_json(self) -> None:
        lvl = self._current_level()
        if self.level_model is None or lvl is None:
            QMessageBox.information(self, "No Level Loaded", "Open a JAR file first.")
            return

        in_path, _ = QFileDialog.getOpenFileName(self, "Import Level JSON", "", "JSON Files (*.json);;All Files (*)")
        if not in_path:
            return

        try:
            with open(in_path, "r", encoding="utf-8") as f:
                imported = json.load(f)

            if not isinstance(imported, dict) or "base_grid" not in imported:
                raise ValueError("Invalid level JSON: missing 'base_grid'.")

            width = int(imported.get("width", len(imported["base_grid"][0])))
            height = int(imported.get("height", len(imported["base_grid"])))
            if len(imported["base_grid"]) != height or any(len(r) != width for r in imported["base_grid"]):
                raise ValueError("Imported 'base_grid' dimensions do not match 'width' and 'height'.")

            target_idx = int(lvl["level_index"])
            updated = copy.deepcopy(imported)
            updated["level_index"] = target_idx
            updated["world"] = (target_idx // 8) + 1
            updated["stage"] = (target_idx % 8) + 1
            updated["width"] = width
            updated["height"] = height

            self.level_model.levels[target_idx] = updated
            self._on_level_selected(self.level_combo.currentIndex())
            self._mark_dirty()
            self.statusBar().showMessage(f"Imported '{os.path.basename(in_path)}' into Level {target_idx:02d}.")
        except Exception as exc:
            QMessageBox.critical(self, "Import Level Error", str(exc))

    # -------------------------------------------------------------------------
    # String Editor Logic & JSON Import / Export
    # -------------------------------------------------------------------------
    def _refresh_strings_table(self) -> None:
        self.strings_table.blockSignals(True)
        self.strings_table.setRowCount(len(self.strings_list))
        for idx, text in enumerate(self.strings_list):
            idx_item = QTableWidgetItem(str(idx))
            idx_item.setFlags(idx_item.flags() & ~Qt.ItemIsEditable)
            txt_item = QTableWidgetItem(text)
            self.strings_table.setItem(idx, 0, idx_item)
            self.strings_table.setItem(idx, 1, txt_item)
        self.strings_table.blockSignals(False)
        self._filter_strings_table(self.string_filter.text())

    def _filter_strings_table(self, query: str) -> None:
        needle = query.strip().lower()
        for row in range(self.strings_table.rowCount()):
            if not needle:
                self.strings_table.setRowHidden(row, False)
                continue
            idx_txt = self.strings_table.item(row, 0).text().lower()
            val_txt = self.strings_table.item(row, 1).text().lower()
            self.strings_table.setRowHidden(row, (needle not in idx_txt) and (needle not in val_txt))

    def _on_string_cell_edited(self, item: QTableWidgetItem) -> None:
        if item.column() != 1:
            return
        row = item.row()
        if 0 <= row < len(self.strings_list):
            self.strings_list[row] = item.text()
            self._mark_dirty()

    def action_export_strings_json(self) -> None:
        if not self.strings_list:
            QMessageBox.information(self, "No Strings Loaded", "Open a JAR file first.")
            return
        out_path, _ = QFileDialog.getSaveFileName(self, "Export Strings JSON", "strings.json", "JSON Files (*.json)")
        if not out_path:
            return
        try:
            with open(out_path, "w", encoding="utf-8") as f:
                json.dump(self.strings_list, f, ensure_ascii=False, indent=2)
            self.statusBar().showMessage(f"Exported {len(self.strings_list)} strings to '{out_path}'.")
        except Exception as exc:
            QMessageBox.critical(self, "Export Strings Error", str(exc))

    def action_import_strings_json(self) -> None:
        if not self.strings_list:
            QMessageBox.information(self, "No Strings Loaded", "Open a JAR file first.")
            return
        in_path, _ = QFileDialog.getOpenFileName(self, "Import Strings JSON", "", "JSON Files (*.json);;All Files (*)")
        if not in_path:
            return
        try:
            with open(in_path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if not isinstance(loaded, list) or not all(isinstance(s, str) for s in loaded):
                raise ValueError("Invalid strings JSON: expected an array of strings.")
            self.strings_list = loaded
            self._refresh_strings_table()
            self._mark_dirty()
            self.statusBar().showMessage(f"Imported {len(loaded)} strings from '{os.path.basename(in_path)}'.")
        except Exception as exc:
            QMessageBox.critical(self, "Import Strings Error", str(exc))

    # -------------------------------------------------------------------------
    # Archive Manager Logic (snd, sm, sb, si, d1)
    # -------------------------------------------------------------------------
    def _populate_archive_table(self, archive_name: str) -> None:
        payloads = self.archive_buffers.get(archive_name, [])
        self.archive_table.setRowCount(len(payloads))
        for idx, blob in enumerate(payloads):
            size = len(blob)
            ext = ".empty" if size == 0 else detect_extension(blob)
            status = "Empty placeholder (keep)" if size == 0 else "Active"
            self.archive_table.setItem(idx, 0, QTableWidgetItem(f"{idx:02d}"))
            self.archive_table.setItem(idx, 1, QTableWidgetItem(ext))
            self.archive_table.setItem(idx, 2, QTableWidgetItem(str(size)))
            self.archive_table.setItem(idx, 3, QTableWidgetItem(status))

    def action_replace_archive_entry(self) -> None:
        archive_name = self.archive_combo.currentText()
        row = self.archive_table.currentRow()
        if not archive_name or row < 0:
            QMessageBox.information(self, "Select Entry", "Select a container archive and an entry row first.")
            return

        in_path, _ = QFileDialog.getOpenFileName(self, f"Replace {archive_name}[{row:02d}]", "", "All Files (*)")
        if not in_path:
            return

        try:
            with open(in_path, "rb") as f:
                new_data = f.read()
            self.archive_buffers[archive_name][row] = new_data

            if archive_name.lstrip("/") == "l":
                self.level_model = decode_levels_bytes(write_archive_bytes(self.archive_buffers[archive_name]))
                self._rebuild_tileset_resolver()
                self._refresh_level_editor()
            elif (
                archive_name.lstrip("/") == "si"
                and row == BRICK_TILESET_SI_ENTRY
                and self.level_model is not None
            ):
                self._rebuild_tileset_resolver()
                self._refresh_level_editor()
            elif archive_name.lstrip("/") == "s":
                self.strings_list, self.strings_has_index = decode_string_archive_bytes(
                    write_archive_bytes(self.archive_buffers[archive_name])
                )
                self._refresh_strings_table()

            self._populate_archive_table(archive_name)
            self._mark_dirty()
            self.statusBar().showMessage(f"Replaced '{archive_name}' entry {row:02d} ({len(new_data)} bytes).")
        except Exception as exc:
            QMessageBox.critical(self, "Replace Entry Error", str(exc))

    def action_export_archive_entry(self) -> None:
        archive_name = self.archive_combo.currentText()
        row = self.archive_table.currentRow()
        if not archive_name or row < 0:
            return

        blob = self.archive_buffers[archive_name][row]
        ext = ".empty" if len(blob) == 0 else detect_extension(blob)
        default_name = f"{archive_name.lstrip('/')}_entry_{row:02d}{ext}"
        out_path, _ = QFileDialog.getSaveFileName(self, "Export Entry", default_name, "All Files (*)")
        if not out_path:
            return

        with open(out_path, "wb") as f:
            f.write(blob)
        self.statusBar().showMessage(f"Exported '{default_name}' ({len(blob)} bytes).")
