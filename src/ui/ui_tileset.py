from __future__ import annotations

from typing import Any

from Qt import QtCore, QtGui, QtWidgets

from src.level_codec import LevelArchiveModel
from src.sprite_loader import (
    SI_BRICK_TILESET_ENTRY,
    SI_BUMPER_ENTRY,
    SI_FALLING_BLOCK_ENTRY,
    SI_SWITCH_ENTRY,
    BSprite,
    BrickTilesetResolver,
)
from src.ui.level_canvas import fallback_color_for_tile
from src.ui.ui_rules import BEHAVIOR_NAMES


BLOCK_FILTER_OPTIONS: tuple[tuple[str, str], ...] = (
    ("all", "All Blocks"),
    ("tileset", "Tileset (/si[8])"),
    ("hybrid", "Hybrid (/si[8] + Sprite)"),
    ("sprite_only", "Sprite-Only (/si[XX])"),
)


def _event_xy(event) -> tuple[int, int]:
    if hasattr(event, "position"):
        pt = event.position()
        return int(pt.x()), int(pt.y())
    return int(event.x()), int(event.y())


class BlockPalettePickerWidget(QtWidgets.QWidget):
    """Clickable palette swatch grid: single-click selects brush color, double-click edits ARGB."""

    color_selected = QtCore.Signal(int)
    color_edit_requested = QtCore.Signal(int)

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._colors: list[int] = []
        self._selected_idx: int = 0
        self._swatch_size: int = 22
        self._cols: int = 8
        self.setMouseTracking(True)

    def set_colors(self, colors: list[int], selected_idx: int | None = None) -> None:
        self._colors = list(colors)
        if selected_idx is not None:
            self._selected_idx = max(0, min(selected_idx, max(0, len(self._colors) - 1)))
        rows = max(1, (len(self._colors) + self._cols - 1) // self._cols)
        self.setMinimumSize(self._cols * self._swatch_size + 4, rows * self._swatch_size + 4)
        self.resize(self.minimumSize())
        self.update()

    def set_selected_index(self, idx: int) -> None:
        if 0 <= idx < len(self._colors) and self._selected_idx != idx:
            self._selected_idx = idx
            self.update()

    def _index_at(self, x: int, y: int) -> int:
        col = (x - 2) // self._swatch_size
        row = (y - 2) // self._swatch_size
        if 0 <= col < self._cols and row >= 0:
            idx = row * self._cols + col
            if 0 <= idx < len(self._colors):
                return idx
        return -1

    def mousePressEvent(self, event) -> None:
        if event.button() != QtCore.Qt.LeftButton:
            return
        mx, my = _event_xy(event)
        idx = self._index_at(mx, my)
        if idx >= 0:
            self._selected_idx = idx
            self.update()
            self.color_selected.emit(idx)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() != QtCore.Qt.LeftButton:
            return
        mx, my = _event_xy(event)
        idx = self._index_at(mx, my)
        if idx >= 0:
            self.color_edit_requested.emit(idx)

    def paintEvent(self, event) -> None:
        painter = QtGui.QPainter(self)
        painter.fillRect(self.rect(), QtGui.QColor("#181B22"))
        sz = self._swatch_size

        for idx, argb in enumerate(self._colors):
            col = idx % self._cols
            row = idx // self._cols
            rx = col * sz + 2
            ry = row * sz + 2

            half = (sz - 2) // 2
            painter.fillRect(rx, ry, sz - 2, sz - 2, QtGui.QColor("#444444"))
            painter.fillRect(rx, ry, half, half, QtGui.QColor("#777777"))
            painter.fillRect(rx + half, ry + half, half, half, QtGui.QColor("#777777"))

            a = (argb >> 24) & 0xFF
            r = (argb >> 16) & 0xFF
            g = (argb >> 8) & 0xFF
            b = argb & 0xFF
            painter.fillRect(rx, ry, sz - 2, sz - 2, QtGui.QColor(r, g, b, a))

            if idx == self._selected_idx:
                painter.setPen(QtGui.QPen(QtGui.QColor("#00FF99"), 2))
            else:
                painter.setPen(QtGui.QColor("#111318"))
            painter.drawRect(rx, ry, sz - 2, sz - 2)


class BlockPixelCanvasWidget(QtWidgets.QWidget):
    """Zoomable pixel canvas editing a block's /si[8] tile patch with optional /si[XX] sprite overlay."""

    pixel_painted = QtCore.Signal(int, int, bool)  # (px_x, px_y, is_erase)
    pixel_picked = QtCore.Signal(int, int)         # (px_x, px_y)

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._image: QtGui.QImage = QtGui.QImage()
        self._overlay_image: QtGui.QImage = QtGui.QImage()
        self._overlay_offset: tuple[int, int] = (0, 0)
        self._patch_cols: int = 1
        self._patch_rows: int = 1
        self._tile_px: int = 10
        self._zoom: int = 8
        self._show_grid: bool = True
        self._show_overlay: bool = True
        self._editable: bool = False
        self._has_content: bool = False
        self._painting: bool = False
        self._erase_mode: bool = False
        self._hover_px: tuple[int, int] | None = None
        self.setMouseTracking(True)
        self.setMinimumSize(220, 200)

    def set_patch_view(
        self,
        image: QtGui.QImage,
        patch_cols: int,
        patch_rows: int,
        editable: bool,
        overlay_image: QtGui.QImage | None = None,
        overlay_offset: tuple[int, int] = (0, 0),
        has_content: bool = True,
        tile_px: int = 10,
    ) -> None:
        self._image = image
        self._overlay_image = overlay_image if overlay_image is not None else QtGui.QImage()
        self._overlay_offset = overlay_offset
        self._patch_cols = max(1, patch_cols)
        self._patch_rows = max(1, patch_rows)
        self._tile_px = max(1, int(tile_px))
        self._editable = editable
        self._has_content = has_content
        self._update_bounds()
        self.update()

    def set_zoom(self, zoom: int) -> None:
        self._zoom = max(2, min(16, zoom))
        self._update_bounds()
        self.update()

    def set_show_grid(self, show: bool) -> None:
        self._show_grid = show
        self.update()

    def set_show_overlay(self, show: bool) -> None:
        self._show_overlay = show
        self._update_bounds()
        self.update()

    def _content_bounds(self) -> tuple[int, int, int, int]:
        patch_w = self._patch_cols * self._tile_px
        patch_h = self._patch_rows * self._tile_px
        min_x, min_y = 0, 0
        max_x, max_y = patch_w, patch_h
        if self._show_overlay and not self._overlay_image.isNull():
            ov_x, ov_y = self._overlay_offset
            min_x = min(min_x, ov_x)
            min_y = min(min_y, ov_y)
            max_x = max(max_x, ov_x + self._overlay_image.width())
            max_y = max(max_y, ov_y + self._overlay_image.height())
        return min_x, min_y, max_x, max_y

    def _update_bounds(self) -> None:
        if not self._has_content:
            self.setMinimumSize(220, 200)
            self.resize(220, 200)
            return
        min_x, min_y, max_x, max_y = self._content_bounds()
        w = max(220, (max_x - min_x) * self._zoom + 32)
        h = max(200, (max_y - min_y) * self._zoom + 32)
        self.setMinimumSize(w, h)
        self.resize(w, h)

    def _image_origin(self) -> tuple[int, int]:
        min_x, min_y, max_x, max_y = self._content_bounds()
        total_w = (max_x - min_x) * self._zoom
        total_h = (max_y - min_y) * self._zoom
        box_left = (self.width() - total_w) // 2
        box_top = (self.height() - total_h) // 2
        return box_left - (min_x * self._zoom), box_top - (min_y * self._zoom)

    def _pixel_at(self, mx: int, my: int) -> tuple[int, int] | None:
        if self._image.isNull():
            return None
        ox, oy = self._image_origin()
        px = (mx - ox) // self._zoom
        py = (my - oy) // self._zoom
        if 0 <= px < self._image.width() and 0 <= py < self._image.height():
            return px, py
        return None

    def mousePressEvent(self, event) -> None:
        if not self._editable:
            return
        mx, my = _event_xy(event)
        pt = self._pixel_at(mx, my)
        if pt is None:
            return
        px, py = pt
        if event.button() == QtCore.Qt.LeftButton:
            self._painting = True
            self._erase_mode = False
            self.pixel_painted.emit(px, py, False)
        elif event.button() == QtCore.Qt.RightButton:
            self._painting = True
            self._erase_mode = True
            self.pixel_painted.emit(px, py, True)
        elif event.button() == QtCore.Qt.MiddleButton:
            self.pixel_picked.emit(px, py)

    def mouseMoveEvent(self, event) -> None:
        mx, my = _event_xy(event)
        pt = self._pixel_at(mx, my)
        if pt != self._hover_px:
            self._hover_px = pt
            self.update()
        if self._painting and self._editable and pt is not None:
            self.pixel_painted.emit(pt[0], pt[1], self._erase_mode)

    def mouseReleaseEvent(self, event) -> None:
        self._painting = False

    def leaveEvent(self, event) -> None:
        self._hover_px = None
        self.update()

    def paintEvent(self, event) -> None:
        painter = QtGui.QPainter(self)
        tile = 8
        c1 = QtGui.QColor("#232730")
        c2 = QtGui.QColor("#2D323E")
        for y in range(0, self.height(), tile):
            for x in range(0, self.width(), tile):
                painter.fillRect(x, y, tile, tile, c1 if ((x // tile + y // tile) % 2 == 0) else c2)

        if not self._has_content:
            painter.setPen(QtGui.QColor("#9AA4B2"))
            painter.drawText(self.rect(), QtCore.Qt.AlignCenter, "Select a block to edit its tileset graphics")
            return

        ox, oy = self._image_origin()
        z = self._zoom
        patch_w = self._patch_cols * self._tile_px
        patch_h = self._patch_rows * self._tile_px
        dw = patch_w * z
        dh = patch_h * z

        if not self._image.isNull():
            painter.drawPixmap(ox, oy, self._image.width() * z, self._image.height() * z, QtGui.QPixmap.fromImage(self._image))

        if self._show_grid and z >= 4:
            painter.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 32), 1))
            for x in range(patch_w + 1):
                painter.drawLine(ox + x * z, oy, ox + x * z, oy + dh)
            for y in range(patch_h + 1):
                painter.drawLine(ox, oy + y * z, ox + dw, oy + y * z)

        # Highlight tile boundaries inside multi-tile patches
        painter.setPen(QtGui.QPen(QtGui.QColor(0, 229, 255, 165), 1, QtCore.Qt.DashLine))
        for tc in range(1, self._patch_cols):
            lx = ox + tc * self._tile_px * z
            painter.drawLine(lx, oy, lx, oy + dh)
        for tr in range(1, self._patch_rows):
            ly = oy + tr * self._tile_px * z
            painter.drawLine(ox, ly, ox + dw, ly)

        painter.setPen(QtGui.QPen(QtGui.QColor("#6E7B91"), 1))
        painter.drawRect(ox, oy, dw, dh)

        # Non-editable external /si[XX] sprite overlay guide
        if self._show_overlay and not self._overlay_image.isNull():
            ov_x, ov_y = self._overlay_offset
            painter.save()
            if self._editable:
                painter.setOpacity(0.85)
            painter.drawPixmap(
                ox + ov_x * z,
                oy + ov_y * z,
                self._overlay_image.width() * z,
                self._overlay_image.height() * z,
                QtGui.QPixmap.fromImage(self._overlay_image),
            )
            painter.restore()

        if self._editable and self._hover_px is not None:
            hx, hy = self._hover_px
            painter.setPen(QtGui.QPen(QtGui.QColor("#00FF99"), 2))
            painter.drawRect(ox + hx * z, oy + hy * z, z, z)


class NewBlockDialog(QtWidgets.QDialog):
    """Dialog to register a new block in /l[0], /l[1] (tag 2), /l[67] (tileset), and /si[8]."""

    SIZE_MODES: tuple[tuple[str, int, int, int, int], ...] = (
        ("1x1 (Fixed single tile)", 1, 1, 1, 1),
        ("Wx1 (Horizontal stretchable, 3 tiles)", 0, 1, 3, 1),
        ("1xH (Vertical stretchable, 3 tiles)", 1, 0, 1, 3),
        ("WxH (2D stretchable, 3x3 tiles)", 0, 0, 3, 3),
    )

    def __init__(
        self,
        existing_pairs: set[tuple[int, int]],
        hp_tiers: list[tuple[int, int]],
        num_colors: int,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Create New Block")
        self.setMinimumWidth(360)
        self._existing_pairs = existing_pairs

        default_mat, default_var = 0, 1
        found = False
        for m in range(16):
            for v in range(1, 14):
                if (m, v) not in existing_pairs:
                    default_mat, default_var = m, v
                    found = True
                    break
            if found:
                break

        layout = QtWidgets.QVBoxLayout(self)
        form = QtWidgets.QFormLayout()

        self.spin_mat = QtWidgets.QSpinBox()
        self.spin_mat.setRange(0, 15)
        self.spin_mat.setValue(default_mat)
        form.addRow("Material (0..15):", self.spin_mat)

        self.spin_var = QtWidgets.QSpinBox()
        self.spin_var.setRange(1, 13)
        self.spin_var.setValue(default_var)
        self.spin_var.setToolTip("Variants 0, 14, and 15 are reserved for fill and end-cap markers.")
        form.addRow("Shape Variant (1..13):", self.spin_var)

        self.combo_size = QtWidgets.QComboBox()
        for label, rw, rh, pw, ph in self.SIZE_MODES:
            self.combo_size.addItem(label, (rw, rh, pw, ph))
        form.addRow("Size Mode:", self.combo_size)

        self.combo_hp = QtWidgets.QComboBox()
        for tier_idx, hp in hp_tiers:
            self.combo_hp.addItem(f"Tier {tier_idx:02d} (HP={hp})", tier_idx)
        form.addRow("HP Tier (tag 13):", self.combo_hp)

        self.combo_beh = QtWidgets.QComboBox()
        self.combo_beh.addItem("0 - Normal Brick", 0)
        for b_id, b_name in sorted(BEHAVIOR_NAMES.items()):
            self.combo_beh.addItem(f"{b_id} - {b_name}", b_id)
        form.addRow("Behavior (col 5):", self.combo_beh)

        self.spin_fill = QtWidgets.QSpinBox()
        self.spin_fill.setRange(0, max(0, num_colors - 1))
        self.spin_fill.setValue(min(1, max(0, num_colors - 1)))
        form.addRow("Initial Fill Color Idx:", self.spin_fill)

        layout.addLayout(form)

        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel
        )
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _on_accept(self) -> None:
        pair = (self.spin_mat.value(), self.spin_var.value())
        if pair in self._existing_pairs:
            QtWidgets.QMessageBox.warning(
                self,
                "Pair Already Exists",
                f"(Material {pair[0]}, Variant {pair[1]}) is already defined in /l[1]. Choose another pair.",
            )
            return
        self.accept()

    def get_config(self) -> dict[str, int]:
        rw, rh, pw, ph = self.combo_size.currentData()
        return {
            "mat": self.spin_mat.value(),
            "var": self.spin_var.value(),
            "rule_w": rw,
            "rule_h": rh,
            "patch_w": pw,
            "patch_h": ph,
            "hp_tier": int(self.combo_hp.currentData()) if self.combo_hp.count() > 0 else 0,
            "behavior": int(self.combo_beh.currentData()),
            "fill_color": self.spin_fill.value(),
        }


class TilesetBlockEditorTab(QtWidgets.QWidget):
    """Visual Tileset & Block Editor with type filtering, /si[XX] overlay preview, and Sprites jump."""

    tileset_modified = QtCore.Signal()
    open_sprite_requested = QtCore.Signal(str, int, str, int)  # (archive, entry_idx, view_mode, item_idx)
    status_message = QtCore.Signal(str)

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._level_model: LevelArchiveModel | None = None
        self._resolver: BrickTilesetResolver | None = None
        self._si_entries: list[bytes] | None = None
        self._si_sprite: BSprite | None = None
        self._selected_tile_id: int = -1
        self._active_color_idx: int = 1
        self._patch_tiles: list[list[int]] = []
        self._current_ext_target: tuple[str, int, str, int] | None = None  # (archive, entry, view_mode, item_idx)
        self._pending_sync: bool = False

        self._sync_timer = QtCore.QTimer(self)
        self._sync_timer.setSingleShot(True)
        self._sync_timer.setInterval(250)
        self._sync_timer.timeout.connect(self._flush_pending_sync)

        self._build_ui()

    def _build_ui(self) -> None:
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)

        # Toolbar
        bar = QtWidgets.QHBoxLayout()
        bar.setSpacing(4)

        self.btn_new_block = QtWidgets.QPushButton("+ New Block...")
        self.btn_new_block.clicked.connect(self.action_new_block)
        bar.addWidget(self.btn_new_block)

        bar.addWidget(QtWidgets.QLabel("Pal:"))
        self.palette_combo = QtWidgets.QComboBox()
        self.palette_combo.currentIndexChanged.connect(self._on_palette_changed)
        bar.addWidget(self.palette_combo)

        bar.addWidget(QtWidgets.QLabel("Zoom:"))
        self.zoom_combo = QtWidgets.QComboBox()
        for z in (2, 4, 6, 8, 10, 12):
            self.zoom_combo.addItem(f"{z}x", z)
        self.zoom_combo.setCurrentIndex(3)  # 8x default
        self.zoom_combo.currentIndexChanged.connect(self._on_zoom_changed)
        bar.addWidget(self.zoom_combo)

        self.chk_grid = QtWidgets.QCheckBox("Grid")
        self.chk_grid.setChecked(True)
        self.chk_grid.toggled.connect(lambda c: self.pixel_canvas.set_show_grid(c))
        bar.addWidget(self.chk_grid)

        self.chk_overlay = QtWidgets.QCheckBox("Overlay")
        self.chk_overlay.setChecked(True)
        self.chk_overlay.setToolTip("Show external /si[XX] sprite overlay on top of the pixel grid")
        self.chk_overlay.toggled.connect(lambda c: self.pixel_canvas.set_show_overlay(c))
        bar.addWidget(self.chk_overlay)

        bar.addStretch(1)

        self.btn_import_png = QtWidgets.QPushButton("Import PNG...")
        self.btn_import_png.clicked.connect(self.action_import_block_png)
        bar.addWidget(self.btn_import_png)

        self.btn_export_png = QtWidgets.QPushButton("Export PNG...")
        self.btn_export_png.clicked.connect(self.action_export_block_png)
        bar.addWidget(self.btn_export_png)
        layout.addLayout(bar)

        self.lbl_patch_info = QtWidgets.QLabel("Open a JAR file to inspect and edit tileset blocks.")
        layout.addWidget(self.lbl_patch_info)

        # 3-pane splitter (compact for 800x600)
        splitter = QtWidgets.QSplitter(QtCore.Qt.Horizontal)

        # Left: Filter combo + Block list
        self.left_box = QtWidgets.QGroupBox("Blocks (/l[1] + /l[67])")
        left_layout = QtWidgets.QVBoxLayout(self.left_box)
        left_layout.setContentsMargins(4, 6, 4, 4)
        left_layout.setSpacing(4)

        self.filter_combo = QtWidgets.QComboBox()
        for key, label in BLOCK_FILTER_OPTIONS:
            self.filter_combo.addItem(label, key)
        self.filter_combo.currentIndexChanged.connect(self._on_filter_changed)
        left_layout.addWidget(self.filter_combo)

        self.block_list = QtWidgets.QListWidget()
        self.block_list.setIconSize(QtCore.QSize(32, 20))
        self.block_list.currentItemChanged.connect(self._on_block_selected)
        left_layout.addWidget(self.block_list, 1)
        splitter.addWidget(self.left_box)

        # Center: Pixel editor canvas
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(False)
        scroll.setAlignment(QtCore.Qt.AlignCenter)
        self.pixel_canvas = BlockPixelCanvasWidget()
        self.pixel_canvas.pixel_painted.connect(self._on_pixel_painted)
        self.pixel_canvas.pixel_picked.connect(self._on_pixel_picked)
        scroll.setWidget(self.pixel_canvas)
        splitter.addWidget(scroll)

        # Right: Brush palette + Rule (tag 2) editor + Direct Sprites jump button
        right_widget = QtWidgets.QWidget()
        right_widget.setMinimumWidth(215)
        rl = QtWidgets.QVBoxLayout(right_widget)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(4)

        pal_box = QtWidgets.QGroupBox("Brush Palette (Dbl-Click Edit)")
        pl = QtWidgets.QVBoxLayout(pal_box)
        pl.setContentsMargins(4, 6, 4, 4)
        pl.setSpacing(3)
        self.lbl_brush = QtWidgets.QLabel("Brush Color: #1")
        pl.addWidget(self.lbl_brush)

        pal_scroll = QtWidgets.QScrollArea()
        pal_scroll.setWidgetResizable(False)
        self.palette_picker = BlockPalettePickerWidget()
        self.palette_picker.color_selected.connect(self._on_brush_color_selected)
        self.palette_picker.color_edit_requested.connect(self._on_edit_palette_color)
        pal_scroll.setWidget(self.palette_picker)
        pl.addWidget(pal_scroll, 1)
        rl.addWidget(pal_box, 1)

        rule_box = QtWidgets.QGroupBox("Block Rules (tag 2)")
        rf = QtWidgets.QFormLayout(rule_box)
        rf.setContentsMargins(6, 6, 6, 6)
        rf.setSpacing(4)

        self.combo_hp_tier = QtWidgets.QComboBox()
        self.combo_hp_tier.currentIndexChanged.connect(self._on_rule_field_changed)
        rf.addRow("HP Tier:", self.combo_hp_tier)

        self.combo_behavior = QtWidgets.QComboBox()
        self.combo_behavior.addItem("0 - Normal", 0)
        for b_id, b_name in sorted(BEHAVIOR_NAMES.items()):
            self.combo_behavior.addItem(f"{b_id} - {b_name}", b_id)
        self.combo_behavior.currentIndexChanged.connect(self._on_rule_field_changed)
        rf.addRow("Behavior:", self.combo_behavior)

        size_row = QtWidgets.QHBoxLayout()
        self.spin_rule_w = QtWidgets.QSpinBox()
        self.spin_rule_w.setRange(0, 23)
        self.spin_rule_w.valueChanged.connect(self._on_rule_field_changed)
        self.spin_rule_h = QtWidgets.QSpinBox()
        self.spin_rule_h.setRange(0, 20)
        self.spin_rule_h.valueChanged.connect(self._on_rule_field_changed)
        size_row.addWidget(QtWidgets.QLabel("W:"))
        size_row.addWidget(self.spin_rule_w)
        size_row.addWidget(QtWidgets.QLabel("H:"))
        size_row.addWidget(self.spin_rule_h)
        rf.addRow("Rule (0=Var):", size_row)

        self.lbl_overlay = QtWidgets.QLabel("Ov /si (+20):")
        self.spin_overlay = QtWidgets.QSpinBox()
        self.spin_overlay.setRange(-1, 64)
        self.spin_overlay.valueChanged.connect(self._on_rule_field_changed)
        rf.addRow(self.lbl_overlay, self.spin_overlay)

        self.btn_edit_sprite = QtWidgets.QPushButton("Edit Sprite in Sprites ->")
        self.btn_edit_sprite.setEnabled(False)
        self.btn_edit_sprite.clicked.connect(self._on_jump_to_sprite)
        rf.addRow(self.btn_edit_sprite)

        rl.addWidget(rule_box)
        splitter.addWidget(right_widget)

        splitter.setSizes([205, 350, 225])
        layout.addWidget(splitter, 1)

    def hideEvent(self, event) -> None:
        self._flush_pending_sync()
        super().hideEvent(event)

    def load_data(
        self,
        level_model: LevelArchiveModel | None,
        resolver: BrickTilesetResolver | None,
        si_entries: list[bytes] | None,
    ) -> None:
        self._sync_timer.stop()
        self._pending_sync = False

        same_model = (level_model is self._level_model) and (level_model is not None)
        prev_tile = self._selected_tile_id
        prev_pal = self._current_palette_idx()

        self._level_model = level_model
        self._resolver = resolver
        self._si_entries = si_entries
        self._si_sprite = None

        ts_entry = self._si_tileset_entry()
        if si_entries is not None and len(si_entries) > ts_entry and si_entries[ts_entry]:
            self._si_sprite = BSprite(si_entries[ts_entry])

        has_data = self._level_model is not None and self._si_sprite is not None
        self.btn_new_block.setEnabled(has_data and (self._si_sprite.flags & 0x1000000) != 0)

        self.palette_combo.blockSignals(True)
        self.palette_combo.clear()
        if self._si_sprite is not None:
            for p_idx in range(self._si_sprite.num_palettes):
                self.palette_combo.addItem(f"{p_idx}", p_idx)
            if 0 <= prev_pal < self.palette_combo.count():
                self.palette_combo.setCurrentIndex(prev_pal)
        self.palette_combo.blockSignals(False)

        if not same_model:
            tp = self._tile_px()
            default_zoom = 4 if tp >= 20 else (6 if tp >= 15 else 8)
            z_idx = self.zoom_combo.findData(default_zoom)
            if z_idx >= 0:
                self.zoom_combo.setCurrentIndex(z_idx)

        if self._resolver is not None:
            ov_base = getattr(self._resolver, "si_overlay_base", 20)
            self.lbl_overlay.setText(f"Ov /si (+{ov_base}):")
        else:
            self.lbl_overlay.setText("Ov /si (+20):")

        ts_idx = getattr(level_model, "tileset_index", 67) if level_model is not None else 67
        self.left_box.setTitle(f"Blocks (/l[1] + /l[{ts_idx}])")

        self._populate_hp_tiers()
        self._refresh_palette_picker()
        self._populate_block_list(select_tile_id=prev_tile)

    def _si_tileset_entry(self) -> int:
        if self._resolver is not None:
            return int(getattr(self._resolver, "si_tileset_entry", SI_BRICK_TILESET_ENTRY))
        return SI_BRICK_TILESET_ENTRY

    def _current_palette_idx(self) -> int:
        return int(self.palette_combo.currentData()) if self.palette_combo.count() > 0 else 0

    def _tile_px(self) -> int:
        return self._resolver.tile_px if self._resolver is not None else 10

    def _brick_cols(self) -> tuple[int, int, int, int, int]:
        """Return (behavior_col, rule_w_col, rule_h_col, overlay_offset_col, overlay_anim_col)."""
        if self._resolver is not None and getattr(self._resolver, "compact_brick_defs", False):
            return (4, 5, 6, 7, 8)
        return (5, 6, 7, 8, 9)

    def _current_filter_mode(self) -> str:
        return str(self.filter_combo.currentData()) if self.filter_combo.count() > 0 else "all"

    def _hp_tiers_list(self) -> list[tuple[int, int]]:
        tiers: list[tuple[int, int]] = []
        if self._level_model is None:
            return tiers
        idx = 0
        for rec in self._level_model.brick_properties:
            if int(rec.get("tag", -1)) == 13:
                vals = rec.get("values", [])
                hp = int(vals[1]) if len(vals) > 1 else 0
                tiers.append((idx, hp))
                idx += 1
        return tiers

    def _populate_hp_tiers(self) -> None:
        self.combo_hp_tier.blockSignals(True)
        self.combo_hp_tier.clear()
        for tier_idx, hp in self._hp_tiers_list():
            self.combo_hp_tier.addItem(f"Tier {tier_idx:02d} (HP={hp})", tier_idx)
        self.combo_hp_tier.blockSignals(False)

    def _refresh_palette_picker(self) -> None:
        if self._si_sprite is None or not self._si_sprite.palettes:
            self.palette_picker.set_colors([])
            return
        pal = self._si_sprite.palettes[self._current_palette_idx()]
        self._active_color_idx = max(0, min(self._active_color_idx, len(pal) - 1))
        self.palette_picker.set_colors(pal, selected_idx=self._active_color_idx)
        self._update_brush_label()

    def _update_brush_label(self) -> None:
        if self._si_sprite is None or not self._si_sprite.palettes:
            self.lbl_brush.setText("Brush: None")
            return
        pal = self._si_sprite.palettes[self._current_palette_idx()]
        argb = pal[self._active_color_idx] if self._active_color_idx < len(pal) else 0
        self.lbl_brush.setText(f"Brush: #{self._active_color_idx} (#{argb:08X})")

    # -------------------------------------------------------------------------
    # Block Classification & External /si[XX] Overlay Resolution
    # -------------------------------------------------------------------------
    def _resolve_external_sprite_target(self, tile_id: int) -> tuple[str, int, str, int] | None:
        """Return (archive_name, local_entry_idx, view_mode, item_idx) if block draws an external sprite."""
        if self._resolver is None:
            return None
        bdef = self._resolver.get_brick_def(tile_id)
        if not bdef:
            return None

        beh_col, _, _, ov_col, anim_col = self._brick_cols()
        brick_t = bdef[3] if len(bdef) > 3 else -1
        behavior = bdef[beh_col] if len(bdef) > beh_col else -1
        overlay_offset = bdef[ov_col] if len(bdef) > ov_col else -1
        overlay_anim = bdef[anim_col] if len(bdef) > anim_col else 0

        if brick_t == 13 and self._resolver._is_si_entry_loaded(SI_BUMPER_ENTRY):
            arch, idx = self._resolver.resolve_si_source(SI_BUMPER_ENTRY)
            return (arch, idx, "Frames", 0)
        if brick_t == 12 and self._resolver._is_si_entry_loaded(SI_FALLING_BLOCK_ENTRY):
            arch, idx = self._resolver.resolve_si_source(SI_FALLING_BLOCK_ENTRY)
            return (arch, idx, "Animations", 1)
        if overlay_offset >= 0 and self._resolver._is_si_entry_loaded(self._resolver.si_overlay_base + overlay_offset):
            anim_id = 0 if behavior in (12, 13, 14, 20) else overlay_anim
            if anim_id >= 0:
                arch, idx = self._resolver.resolve_overlay_source(overlay_offset)
                return (arch, idx, "Animations", anim_id)
        if behavior == 19 and self._resolver._is_si_entry_loaded(self._resolver.si_switch_entry):
            arch, idx = self._resolver.resolve_switch_source()
            return (arch, idx, "Frames", 0)
        return None

    def _patch_has_base_graphics(self, tile_id: int, patch_tiles: list[list[int]]) -> bool:
        """Return True if this block actually renders visible /si[8] pixels."""
        if self._resolver is None or self._si_sprite is None or not patch_tiles:
            return False
        bdef = self._resolver.get_brick_def(tile_id)
        brick_t = bdef[3] if bdef and len(bdef) > 3 else -1
        if brick_t == 13 and self._resolver._is_si_entry_loaded(SI_BUMPER_ENTRY):
            return False
        if brick_t == 12 and self._resolver._is_si_entry_loaded(SI_FALLING_BLOCK_ENTRY):
            return False

        for row in patch_tiles:
            for tid in row:
                if tid > 0 and (tid - 1) < len(self._si_sprite.frame_fmod_count):
                    if self._si_sprite.frame_fmod_count[tid - 1] > 0:
                        return True
        return False

    def _classify_block(self, tile_id: int) -> tuple[str, tuple[str, int, str, int] | None]:
        """Classify block as 'tileset', 'hybrid', or 'sprite_only' along with its external /si target."""
        ext_target = self._resolve_external_sprite_target(tile_id)
        patch_tiles = self._compute_patch_tiles(tile_id)
        has_base = self._patch_has_base_graphics(tile_id, patch_tiles)

        if ext_target is None:
            return "tileset", None
        if has_base:
            return "hybrid", ext_target
        return "sprite_only", ext_target

    def _compose_overlay_qimage(
        self,
        tile_id: int,
        pw: int,
        ph: int,
    ) -> tuple[QtGui.QImage, tuple[int, int]]:
        """Render only the external /si[XX] overlay parts aligned relative to the block's top-left cell."""
        if self._resolver is None:
            return QtGui.QImage(), (0, 0)
        bdef = self._resolver.get_brick_def(tile_id)
        if not bdef:
            return QtGui.QImage(), (0, 0)

        beh_col, _, _, ov_col, anim_col = self._brick_cols()
        tp = self._tile_px()
        brick_t = bdef[3] if len(bdef) > 3 else -1
        behavior = bdef[beh_col] if len(bdef) > beh_col else -1
        overlay_offset = bdef[ov_col] if len(bdef) > ov_col else -1
        overlay_anim = bdef[anim_col] if len(bdef) > anim_col else 0

        parts: list[tuple[QtGui.QImage, int, int]] = []

        if brick_t == 13 and self._resolver._is_si_entry_loaded(SI_BUMPER_ENTRY):
            sp = self._resolver.get_si_sprite(SI_BUMPER_ENTRY)
            if sp is not None:
                parts.extend(sp.collect_frame_render_parts(0, ((pw * tp) // 2) - tp, ((ph * tp) // 2) - tp, 0))
        elif brick_t == 12 and self._resolver._is_si_entry_loaded(SI_FALLING_BLOCK_ENTRY):
            sp = self._resolver.get_si_sprite(SI_FALLING_BLOCK_ENTRY)
            if sp is not None:
                parts.extend(sp.collect_anim_render_parts(1, 0, 0, 0, 0))
        else:
            if behavior == 19 and self._resolver._is_si_entry_loaded(self._resolver.si_switch_entry):
                sw_sp = self._resolver.get_switch_sprite()
                if sw_sp is not None:
                    for k in range(pw):
                        f_id = 0 if k == 0 else (2 if k == pw - 1 else 1)
                        parts.extend(sw_sp.collect_frame_render_parts(f_id, k * tp, 0, 0))
            if overlay_offset >= 0 and self._resolver._is_si_entry_loaded(self._resolver.si_overlay_base + overlay_offset):
                ov_sp = self._resolver.get_overlay_sprite(overlay_offset)
                if ov_sp is not None:
                    is_centered = behavior in (12, 13, 14, 20)
                    anim_id = 0 if is_centered else overlay_anim
                    if anim_id >= 0:
                        ox = ((pw * tp) // 2) if is_centered else 0
                        oy = ((ph * tp) // 2) if is_centered else 0
                        parts.extend(ov_sp.collect_anim_render_parts(anim_id, 0, ox, oy, 0))

        if not parts:
            return QtGui.QImage(), (0, 0)

        min_x = min(x for _, x, _ in parts)
        min_y = min(y for _, _, y in parts)
        max_x = max(x + img.width() for img, x, _ in parts)
        max_y = max(y + img.height() for img, _, y in parts)
        if max_x <= min_x or max_y <= min_y:
            return QtGui.QImage(), (0, 0)

        canvas = QtGui.QImage(max_x - min_x, max_y - min_y, QtGui.QImage.Format_ARGB32)
        canvas.fill(0x00000000)
        p = QtGui.QPainter(canvas)
        for img, x, y in parts:
            p.drawImage(x - min_x, y - min_y, img)
        p.end()
        return canvas, (min_x, min_y)

    def _populate_block_list(self, select_tile_id: int = -1) -> None:
        self.block_list.blockSignals(True)
        self.block_list.clear()

        if self._level_model is None or self._resolver is None:
            self.block_list.blockSignals(False)
            self._selected_tile_id = -1
            self._current_ext_target = None
            self.pixel_canvas.set_patch_view(QtGui.QImage(), 1, 1, False, has_content=False)
            self._set_rule_controls_enabled(False)
            self.btn_edit_sprite.setEnabled(False)
            return

        attrs_map = {int(a["tile_id"]): a for a in self._level_model.brick_attributes}
        pal_idx = self._current_palette_idx()
        filter_mode = self._current_filter_mode()
        brick_ids = self._resolver.get_canonical_palette_bricks()

        selected_item: QtWidgets.QListWidgetItem | None = None
        for tid in brick_ids:
            kind, ext_target = self._classify_block(tid)
            if filter_mode != "all" and kind != filter_mode:
                continue

            info = attrs_map[tid]
            mat, var = info["material_type"], info["shape_variant"]
            _, _, def_w, _, _, def_h = self._resolver.get_stamp_constraints(tid)
            size_lbl = self._resolver.get_size_mode_label(tid)
            pm = self._resolver.get_brick_pixmap(tid, def_w, def_h, pal_idx)

            if kind == "hybrid" and ext_target is not None:
                badge = f" +{ext_target[0]}{ext_target[1]:02d}"
            elif kind == "sprite_only" and ext_target is not None:
                badge = f" [{ext_target[0]}{ext_target[1]:02d}]"
            else:
                badge = ""

            item = QtWidgets.QListWidgetItem(f"[{tid:03d}] M:{mat} V:{var} ({size_lbl}){badge}")
            item.setData(QtCore.Qt.UserRole, tid)
            if not pm.isNull():
                item.setIcon(QtGui.QIcon(pm.scaled(32, 20, QtCore.Qt.KeepAspectRatio, QtCore.Qt.FastTransformation)))
            else:
                sw = QtGui.QPixmap(20, 20)
                sw.fill(fallback_color_for_tile(tid, attrs_map))
                item.setIcon(QtGui.QIcon(sw))
            self.block_list.addItem(item)

            if tid == select_tile_id:
                selected_item = item

        if selected_item is None and self.block_list.count() > 0:
            selected_item = self.block_list.item(0)

        if selected_item is not None:
            self.block_list.setCurrentItem(selected_item)
        self.block_list.blockSignals(False)
        self._on_block_selected(selected_item, None)

    def _find_tag2_record(self, mat: int, var: int) -> dict[str, Any] | None:
        if self._level_model is None:
            return None
        for rec in self._level_model.brick_properties:
            if int(rec.get("tag", -1)) == 2:
                vals = rec.get("values", [])
                if len(vals) >= 7 and int(vals[1]) == mat and int(vals[2]) == var:
                    return rec
        return None

    def _set_rule_controls_enabled(self, enabled: bool) -> None:
        for w in (self.combo_hp_tier, self.combo_behavior, self.spin_rule_w, self.spin_rule_h, self.spin_overlay):
            w.setEnabled(enabled)

    def _compute_patch_tiles(self, tile_id: int) -> list[list[int]]:
        if self._resolver is None or not self._resolver.tileset_grid:
            return []
        attr = self._resolver.attrs_by_id.get(tile_id)
        rule = self._resolver.get_brick_rule(tile_id)
        if not attr or rule is None:
            return []

        raw_byte = int(attr["raw_byte"]) & 0xFF
        anchor = self._resolver._patch_lookup.get(raw_byte)
        if anchor is None:
            return []

        n7, n8 = anchor
        mat, var = int(attr["material_type"]), int(attr["shape_variant"])
        rule_w, rule_h = rule

        if 7 <= var <= 10 and mat < 5:
            pw, ph = 2, 1
        else:
            pw = 3 if rule_w == 0 else max(1, min(3, rule_w))
            ph = 3 if rule_h == 0 else max(1, min(3, rule_h))

        grid = self._resolver.tileset_grid
        num_rows = len(grid)
        num_cols = len(grid[0])

        mat_tiles: list[list[int]] = []
        for dy in range(ph):
            row_ids: list[int] = []
            for dx in range(pw):
                c, r = n7 + dx, n8 + dy
                val = int(grid[r][c]) if (0 <= r < num_rows and 0 <= c < num_cols) else 0
                row_ids.append(val)
            mat_tiles.append(row_ids)
        return mat_tiles

    def _compose_patch_qimage(self) -> QtGui.QImage:
        if self._si_sprite is None or not self._patch_tiles:
            return QtGui.QImage()
        tp = self._tile_px()
        ph = len(self._patch_tiles)
        pw = len(self._patch_tiles[0])
        pal_idx = self._current_palette_idx()

        canvas = QtGui.QImage(pw * tp, ph * tp, QtGui.QImage.Format_ARGB32)
        canvas.fill(0x00000000)
        p = QtGui.QPainter(canvas)
        for ry in range(ph):
            for cx in range(pw):
                tid = self._patch_tiles[ry][cx]
                if tid > 0:
                    img = self._si_sprite.render_frame(tid - 1, pal_idx, preserve_origin=True)
                    if not img.isNull():
                        p.drawImage(cx * tp, ry * tp, img)
        p.end()
        return canvas

    def _on_filter_changed(self, _: int) -> None:
        self._populate_block_list(select_tile_id=self._selected_tile_id)

    def _on_block_selected(
        self,
        current: QtWidgets.QListWidgetItem | None,
        _: QtWidgets.QListWidgetItem | None,
    ) -> None:
        self._flush_pending_sync()
        if current is None or self._resolver is None or self._si_sprite is None:
            self._selected_tile_id = -1
            self._patch_tiles = []
            self._current_ext_target = None
            self.pixel_canvas.set_patch_view(QtGui.QImage(), 1, 1, False, has_content=False)
            self._set_rule_controls_enabled(False)
            self.btn_edit_sprite.setEnabled(False)
            self.btn_edit_sprite.setText("Edit Sprite in Sprites ->")
            self.btn_import_png.setEnabled(False)
            self.btn_export_png.setEnabled(False)
            return

        tid = int(current.data(QtCore.Qt.UserRole))
        self._selected_tile_id = tid
        attr = self._resolver.attrs_by_id.get(tid)
        if attr is None:
            return

        mat, var = int(attr["material_type"]), int(attr["shape_variant"])
        rec = self._find_tag2_record(mat, var)
        self._load_rule_form(rec)

        kind, ext_target = self._classify_block(tid)
        self._current_ext_target = ext_target
        self._patch_tiles = self._compute_patch_tiles(tid)
        is_indexed = (self._si_sprite.flags & 0x1000000) != 0

        if ext_target is not None:
            arch, local_idx, view_mode, item_idx = ext_target
            self.btn_edit_sprite.setEnabled(True)
            self.btn_edit_sprite.setText(f"Edit /{arch}[{local_idx:02d}] in Sprites ->")
            self.btn_edit_sprite.setToolTip(f"Jump to /{arch}[{local_idx:02d}] ({view_mode} #{item_idx}) in Sprites tab")
        else:
            self.btn_edit_sprite.setEnabled(False)
            self.btn_edit_sprite.setText("No External /si Sprite")
            self.btn_edit_sprite.setToolTip("")

        if self._patch_tiles:
            ph, pw = len(self._patch_tiles), len(self._patch_tiles[0])
        else:
            _, _, pw, _, _, ph = self._resolver.get_stamp_constraints(tid)

        tp = self._tile_px()
        ov_img, ov_off = self._compose_overlay_qimage(tid, pw, ph)

        if kind in ("tileset", "hybrid") and self._patch_tiles:
            base_img = self._compose_patch_qimage()
            self.pixel_canvas.set_patch_view(
                base_img,
                pw,
                ph,
                editable=is_indexed,
                overlay_image=ov_img,
                overlay_offset=ov_off,
                has_content=True,
                tile_px=tp,
            )
            self.btn_import_png.setEnabled(is_indexed)
            self.btn_export_png.setEnabled(True)
            flat_ids = [t - 1 for row in self._patch_tiles for t in row if t > 0]
            if kind == "hybrid" and ext_target is not None:
                self.lbl_patch_info.setText(
                    f"Block #{tid:03d} [HYBRID] ({pw}x{ph}) | Base /si[8]: {flat_ids} + Overlay /{ext_target[0]}[{ext_target[1]:02d}]"
                )
            else:
                self.lbl_patch_info.setText(
                    f"Block #{tid:03d} [TILESET] ({pw}x{ph}, {pw * tp}x{ph * tp} px) | /si[8] frames: {flat_ids}"
                )
        else:
            # Sprite-only block: show exact /si[XX] sprite over the tile grid without accidental pixel edits
            empty_base = QtGui.QImage(pw * tp, ph * tp, QtGui.QImage.Format_ARGB32)
            empty_base.fill(0x00000000)
            self.pixel_canvas.set_patch_view(
                empty_base,
                pw,
                ph,
                editable=False,
                overlay_image=ov_img,
                overlay_offset=ov_off,
                has_content=True,
                tile_px=tp,
            )
            self.btn_import_png.setEnabled(False)
            self.btn_export_png.setEnabled(not ov_img.isNull())
            si_label = f"/{ext_target[0]}[{ext_target[1]:02d}]" if ext_target is not None else "Sprites tab"
            self.lbl_patch_info.setText(
                f"Block #{tid:03d} [SPRITE-ONLY] ({pw}x{ph}) | Drawn by {si_label} - use 'Edit {si_label} in Sprites ->'."
            )

    def _on_jump_to_sprite(self) -> None:
        if self._current_ext_target is None:
            return
        arch, local_idx, view_mode, item_idx = self._current_ext_target
        self.open_sprite_requested.emit(arch, local_idx, view_mode, item_idx)

    def _load_rule_form(self, rec: dict[str, Any] | None) -> None:
        if rec is None:
            self._set_rule_controls_enabled(False)
            return
        vals = rec.get("values", [])
        self._set_rule_controls_enabled(True)

        widgets = (self.combo_hp_tier, self.combo_behavior, self.spin_rule_w, self.spin_rule_h, self.spin_overlay)
        for w in widgets:
            w.blockSignals(True)

        hp_val = int(vals[3]) if len(vals) > 3 else 0
        hp_idx = self.combo_hp_tier.findData(hp_val)
        if hp_idx < 0:
            self.combo_hp_tier.addItem(f"Tier {hp_val}", hp_val)
            hp_idx = self.combo_hp_tier.count() - 1
        self.combo_hp_tier.setCurrentIndex(hp_idx)

        beh_col, w_col, h_col, ov_col, _ = self._brick_cols()
        beh_val = int(vals[beh_col]) if len(vals) > beh_col else 0
        beh_idx = self.combo_behavior.findData(beh_val)
        if beh_idx < 0:
            self.combo_behavior.addItem(f"{beh_val} - Custom", beh_val)
            beh_idx = self.combo_behavior.count() - 1
        self.combo_behavior.setCurrentIndex(beh_idx)

        self.spin_rule_w.setValue(int(vals[w_col]) if len(vals) > w_col else 1)
        self.spin_rule_h.setValue(int(vals[h_col]) if len(vals) > h_col else 1)
        self.spin_overlay.setValue(int(vals[ov_col]) if len(vals) > ov_col else -1)

        for w in widgets:
            w.blockSignals(False)

    def _on_palette_changed(self, _: int) -> None:
        self._refresh_palette_picker()
        self._populate_block_list(select_tile_id=self._selected_tile_id)

    def _on_zoom_changed(self, _: int) -> None:
        self.pixel_canvas.set_zoom(int(self.zoom_combo.currentData()))

    def _on_brush_color_selected(self, color_idx: int) -> None:
        self._active_color_idx = color_idx
        self._update_brush_label()

    def _on_edit_palette_color(self, color_idx: int) -> None:
        if self._si_sprite is None:
            return
        pal_idx = self._current_palette_idx()
        argb = self._si_sprite.palettes[pal_idx][color_idx]
        initial = QtGui.QColor(
            (argb >> 16) & 0xFF,
            (argb >> 8) & 0xFF,
            argb & 0xFF,
            (argb >> 24) & 0xFF,
        )
        chosen = QtWidgets.QColorDialog.getColor(
            initial,
            self,
            f"Edit /si[8] Palette {pal_idx} Color #{color_idx}",
            QtWidgets.QColorDialog.ShowAlphaChannel,
        )
        if not chosen.isValid():
            return

        new_argb = (chosen.alpha() << 24) | (chosen.red() << 16) | (chosen.green() << 8) | chosen.blue()
        self._si_sprite.set_palette_color(pal_idx, color_idx, new_argb)
        self._refresh_palette_picker()
        self._commit_si_sprite_now(f"Updated /si[8] pal {pal_idx} color #{color_idx}.")

    def _on_pixel_painted(self, px: int, py: int, is_erase: bool) -> None:
        if self._si_sprite is None or not self._patch_tiles:
            return
        tp = self._tile_px()
        tc, tr = px // tp, py // tp
        lx, ly = px % tp, py % tp
        if not (0 <= tr < len(self._patch_tiles) and 0 <= tc < len(self._patch_tiles[0])):
            return
        tid = self._patch_tiles[tr][tc]
        if tid <= 0:
            return

        pal_idx = self._current_palette_idx()
        mod_id = self._si_sprite.ensure_dedicated_tile_module(tid - 1, palette_idx=pal_idx, tile_w=tp, tile_h=tp)
        color_idx = self._si_sprite.find_transparent_index(pal_idx) if is_erase else self._active_color_idx
        if not self._si_sprite.set_module_pixel_index(mod_id, lx, ly, color_idx):
            return

        ph, pw = len(self._patch_tiles), len(self._patch_tiles[0])
        base_img = self._compose_patch_qimage()
        ov_img, ov_off = self._compose_overlay_qimage(self._selected_tile_id, pw, ph)
        self.pixel_canvas.set_patch_view(
            base_img,
            pw,
            ph,
            editable=True,
            overlay_image=ov_img,
            overlay_offset=ov_off,
            has_content=True,
            tile_px=tp,
        )
        self._schedule_si_sync()

    def _on_pixel_picked(self, px: int, py: int) -> None:
        if self._si_sprite is None or not self._patch_tiles:
            return
        tp = self._tile_px()
        tc, tr = px // tp, py // tp
        lx, ly = px % tp, py % tp
        if not (0 <= tr < len(self._patch_tiles) and 0 <= tc < len(self._patch_tiles[0])):
            return
        tid = self._patch_tiles[tr][tc]
        if tid <= 0:
            return
        entries = self._si_sprite.get_frame_entries(tid - 1)
        if not entries or entries[0]["is_subframe"]:
            return
        mod_id = int(entries[0]["target"])
        c_idx = self._si_sprite.get_module_pixel_index(mod_id, lx, ly)
        self._active_color_idx = c_idx
        self.palette_picker.set_selected_index(c_idx)
        self._update_brush_label()

    def _schedule_si_sync(self) -> None:
        if self._si_entries is not None and self._si_sprite is not None:
            self._si_entries[self._si_tileset_entry()] = self._si_sprite.to_bytes()
            self._pending_sync = True
            self._sync_timer.start()

    def _flush_pending_sync(self) -> None:
        self._sync_timer.stop()
        if not self._pending_sync:
            return
        self._pending_sync = False
        self.tileset_modified.emit()
        self.status_message.emit(f"Saved pixel edits for block #{self._selected_tile_id:03d} to /si[{self._si_tileset_entry()}].")

    def _commit_si_sprite_now(self, message: str) -> None:
        self._sync_timer.stop()
        self._pending_sync = False
        if self._si_entries is not None and self._si_sprite is not None:
            self._si_entries[self._si_tileset_entry()] = self._si_sprite.to_bytes()
        self.tileset_modified.emit()
        self.status_message.emit(message)

    def _on_rule_field_changed(self, *_: object) -> None:
        if self._resolver is None or self._selected_tile_id <= 0:
            return
        attr = self._resolver.attrs_by_id.get(self._selected_tile_id)
        if attr is None:
            return
        rec = self._find_tag2_record(int(attr["material_type"]), int(attr["shape_variant"]))
        if rec is None:
            return

        beh_col, w_col, h_col, ov_col, _ = self._brick_cols()
        vals = rec["values"]
        if len(vals) > 3:
            vals[3] = int(self.combo_hp_tier.currentData())
        if len(vals) > beh_col:
            vals[beh_col] = int(self.combo_behavior.currentData())
        if len(vals) > w_col:
            vals[w_col] = self.spin_rule_w.value()
        if len(vals) > h_col:
            vals[h_col] = self.spin_rule_h.value()
        if len(vals) > ov_col:
            vals[ov_col] = self.spin_overlay.value()

        self.tileset_modified.emit()
        self.status_message.emit(f"Updated /l[1] rules for block #{self._selected_tile_id:03d}.")

    def action_export_block_png(self) -> None:
        if self._selected_tile_id <= 0:
            return
        kind, _ = self._classify_block(self._selected_tile_id)
        if kind in ("tileset", "hybrid") and self._patch_tiles:
            img = self._compose_patch_qimage()
        else:
            img = self.pixel_canvas._overlay_image
        if img.isNull():
            return
        default_name = f"block_{self._selected_tile_id:03d}_pal{self._current_palette_idx()}.png"
        out_path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Export Block PNG", default_name, "PNG Images (*.png)")
        if not out_path:
            return
        img.save(out_path, "PNG")
        self.status_message.emit(f"Exported block #{self._selected_tile_id:03d} to '{out_path}'.")

    def action_import_block_png(self) -> None:
        if self._si_sprite is None or not self._patch_tiles:
            return
        tp = self._tile_px()
        ph, pw = len(self._patch_tiles), len(self._patch_tiles[0])
        exp_w, exp_h = pw * tp, ph * tp

        in_path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, f"Import {exp_w}x{exp_h} Block PNG", "", "PNG Images (*.png);;All Files (*)"
        )
        if not in_path:
            return

        try:
            img = QtGui.QImage(in_path)
            if img.isNull():
                raise ValueError("Could not load PNG file.")
            if img.width() != exp_w or img.height() != exp_h:
                raise ValueError(
                    f"Image dimensions ({img.width()}x{img.height()}) must match this block's patch ({exp_w}x{exp_h})."
                )

            pal_idx = self._current_palette_idx()
            for ry in range(ph):
                for cx in range(pw):
                    tid = self._patch_tiles[ry][cx]
                    if tid <= 0:
                        continue
                    sub_img = img.copy(cx * tp, ry * tp, tp, tp)
                    mod_id = self._si_sprite.ensure_dedicated_tile_module(tid - 1, palette_idx=pal_idx, tile_w=tp, tile_h=tp)
                    self._si_sprite.replace_module_image(mod_id, sub_img, pal_idx)

            self._commit_si_sprite_now(f"Imported PNG into block #{self._selected_tile_id:03d} ({exp_w}x{exp_h}).")
        except Exception as exc:
            QtWidgets.QMessageBox.critical(self, "Import Block PNG Error", str(exc))

    def _collect_used_tile_ids(self) -> set[int]:
        used: set[int] = set()
        if self._level_model is None:
            return used
        if self._level_model.tileset_map:
            for row in self._level_model.tileset_map.get("grid", []):
                used.update(v for v in row if v > 0)
        for lvl in self._level_model.levels:
            for grid in [lvl["base_grid"], *lvl.get("waves", []), *lvl.get("moving_layers", [])]:
                for row in grid:
                    used.update(v for v in row if v > 0)
        for sub in self._level_model.moving_subgrids.values():
            for row in sub.get("grid", []):
                used.update(v for v in row if v > 0)
        for mode in self._level_model.extra_modes.values():
            for row in mode.get("grid", []):
                used.update(v for v in row if v > 0)
        return used

    def _allocate_tile_ids(self, count: int) -> list[int]:
        if self._si_sprite is None:
            raise ValueError("Missing /si[8] brick tileset sprite.")
        used = self._collect_used_tile_ids()
        allocated: list[int] = []

        max_existing = min(254, len(self._si_sprite.frame_fmod_count))
        for tid in range(1, max_existing + 1):
            if tid not in used and self._si_sprite.frame_fmod_count[tid - 1] == 0:
                allocated.append(tid)
                if len(allocated) == count:
                    return allocated

        next_tid = len(self._si_sprite.frame_fmod_count) + 1
        while len(allocated) < count and next_tid <= 254:
            if next_tid not in used:
                allocated.append(next_tid)
            next_tid += 1

        if len(allocated) < count:
            raise ValueError(f"Not enough free tile IDs (need {count}, limit is 254).")
        self._si_sprite.ensure_frame_count(max(allocated))
        return allocated

    def action_new_block(self) -> None:
        if self._level_model is None or self._si_sprite is None or self._level_model.tileset_map is None:
            QtWidgets.QMessageBox.information(self, "No JAR Loaded", "Open a JAR file first.")
            return
        if (self._si_sprite.flags & 0x1000000) == 0:
            QtWidgets.QMessageBox.warning(self, "Unsupported Format", "/si[8] must be an indexed BSprite to add blocks.")
            return

        existing_pairs: set[tuple[int, int]] = set()
        tag2_len = 16
        max_tag2_id = 0
        for rec in self._level_model.brick_properties:
            if int(rec.get("tag", -1)) == 2:
                vals = rec.get("values", [])
                if len(vals) >= 8:
                    existing_pairs.add((int(vals[1]), int(vals[2])))
                    tag2_len = max(tag2_len, len(vals))
                    max_tag2_id = max(max_tag2_id, int(vals[0]))

        dlg = NewBlockDialog(
            existing_pairs=existing_pairs,
            hp_tiers=self._hp_tiers_list(),
            num_colors=self._si_sprite.colors_per_palette,
            parent=self,
        )
        res = dlg.exec_() if hasattr(dlg, "exec_") else dlg.exec()
        if res != QtWidgets.QDialog.Accepted:
            return

        cfg = dlg.get_config()
        pw, ph = cfg["patch_w"], cfg["patch_h"]
        mat, var = cfg["mat"], cfg["var"]

        try:
            tile_ids = self._allocate_tile_ids(pw * ph)
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Cannot Allocate Block", str(exc))
            return

        attrs = self._level_model.brick_attributes
        max_tid = max(tile_ids)
        while len(attrs) < max_tid:
            new_id = len(attrs) + 1
            attrs.append({"tile_id": new_id, "raw_byte": 0, "material_type": 0, "shape_variant": 0})

        ts_map = self._level_model.tileset_map
        ts_grid = ts_map["grid"]
        ts_w = max(int(ts_map["width"]), pw)
        if ts_w > int(ts_map["width"]):
            for row in ts_grid:
                row.extend([0] * (ts_w - len(row)))
            ts_map["width"] = ts_w

        start_row = len(ts_grid)
        for _ in range(ph):
            ts_grid.append([0] * ts_w)
        ts_map["height"] = len(ts_grid)

        fill_c = cfg["fill_color"]
        border_c = 0 if fill_c != 0 else min(1, self._si_sprite.colors_per_palette - 1)
        tp = self._tile_px()

        idx_cursor = 0
        for dy in range(ph):
            for dx in range(pw):
                tid = tile_ids[idx_cursor]
                idx_cursor += 1

                if dx == 0 and dy == 0:
                    cell_var = var
                elif dy == 0 and dx == pw - 1 and cfg["rule_w"] == 0:
                    cell_var = 14
                elif dx == 0 and dy == ph - 1 and cfg["rule_h"] == 0:
                    cell_var = 15
                else:
                    cell_var = 0

                raw_byte = ((cell_var & 0x0F) << 4) | (mat & 0x0F)
                attrs[tid - 1] = {
                    "tile_id": tid,
                    "raw_byte": raw_byte,
                    "material_type": mat,
                    "shape_variant": cell_var,
                }
                ts_grid[start_row + dy][dx] = tid

                mod_id = self._si_sprite.add_blank_module(tp, tp, fill_index=fill_c)
                for p_i in range(tp):
                    if dy == 0:
                        self._si_sprite.set_module_pixel_index(mod_id, p_i, 0, border_c)
                    if dy == ph - 1:
                        self._si_sprite.set_module_pixel_index(mod_id, p_i, tp - 1, border_c)
                    if dx == 0:
                        self._si_sprite.set_module_pixel_index(mod_id, 0, p_i, border_c)
                    if dx == pw - 1:
                        self._si_sprite.set_module_pixel_index(mod_id, tp - 1, p_i, border_c)
                self._si_sprite.add_frame_entry(tid - 1, target=mod_id, ox=0, oy=0, transform=0, is_subframe=False)

        beh_col, w_col, h_col, ov_col, _ = self._brick_cols()
        new_vals = [0] * tag2_len
        new_vals[0] = max_tag2_id + 1
        new_vals[1] = mat
        new_vals[2] = var
        new_vals[3] = cfg["hp_tier"]
        if beh_col < tag2_len:
            new_vals[beh_col] = cfg["behavior"]
        if w_col < tag2_len:
            new_vals[w_col] = cfg["rule_w"]
        if h_col < tag2_len:
            new_vals[h_col] = cfg["rule_h"]
        ov_defaults = (7, 9, 11) if ov_col == 7 else (8, 10, 12)
        for c_idx in ov_defaults:
            if c_idx < tag2_len:
                new_vals[c_idx] = -1

        self._level_model.brick_properties.append({
            "tag": 2,
            "count": tag2_len,
            "values": new_vals,
        })

        anchor_tid = tile_ids[0]
        self._selected_tile_id = anchor_tid
        ts_idx = getattr(self._level_model, "tileset_index", 67)
        self._commit_si_sprite_now(
            f"Created new block #{anchor_tid:03d} (M:{mat} V:{var}, {pw}x{ph} tiles) in /l[0], /l[1], /l[{ts_idx}], /si[8]."
        )
