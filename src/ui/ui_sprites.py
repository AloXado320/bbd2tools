from __future__ import annotations

from Qt import QtCore, QtGui, QtWidgets

from src.sprite_loader import (
    BSprite,
    build_contact_sheet_image,
    detect_alpha_map_index,
    is_valid_bsprite,
)


SPRITE_ARCHIVES = ("bg", "si", "si1", "si2", "sm", "sm1", "smap1", "smap2", "sb", "d1", "d2", "df")

TRANSFORM_LABELS: tuple[tuple[int, str], ...] = (
    (0, "0 - None"),
    (1, "1 - Flip H"),
    (2, "2 - Flip V"),
    (3, "3 - Flip HV (180)"),
    (4, "4 - Rot 90"),
    (5, "5 - Flip H + Rot 90"),
    (6, "6 - Flip H + Rot 270"),
    (7, "7 - Rot 270"),
)


class SpritePreviewWidget(QtWidgets.QWidget):
    """Checkerboard preview canvas for displaying a scaled QImage with optional (0, 0) origin crosshair."""

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._image: QtGui.QImage = QtGui.QImage()
        self._origin: tuple[int, int] | None = None
        self._show_origin: bool = True
        self._scale: int = 2
        self.setMinimumSize(220, 200)

    def set_image(self, img: QtGui.QImage, origin: tuple[int, int] | None = None) -> None:
        self._image = img
        self._origin = origin
        self._update_bounds()
        self.update()

    def set_show_origin(self, enabled: bool) -> None:
        self._show_origin = enabled
        self.update()

    def set_scale(self, factor: int) -> None:
        self._scale = max(1, min(8, factor))
        self._update_bounds()
        self.update()

    def _update_bounds(self) -> None:
        if self._image.isNull():
            self.setMinimumSize(220, 200)
            self.resize(220, 200)
            return
        w = max(220, self._image.width() * self._scale + 36)
        h = max(200, self._image.height() * self._scale + 36)
        self.setMinimumSize(w, h)
        self.resize(w, h)

    def paintEvent(self, event) -> None:
        painter = QtGui.QPainter(self)
        tile = 8
        c1 = QtGui.QColor("#232730")
        c2 = QtGui.QColor("#2D323E")
        for y in range(0, self.height(), tile):
            for x in range(0, self.width(), tile):
                painter.fillRect(x, y, tile, tile, c1 if ((x // tile + y // tile) % 2 == 0) else c2)

        if self._image.isNull():
            painter.setPen(QtGui.QColor("#9AA4B2"))
            painter.drawText(self.rect(), QtCore.Qt.AlignCenter, "No image for selected item")
            return

        dw = self._image.width() * self._scale
        dh = self._image.height() * self._scale
        ox = (self.width() - dw) // 2
        oy = (self.height() - dh) // 2

        pm = QtGui.QPixmap.fromImage(self._image)
        painter.drawPixmap(ox, oy, dw, dh, pm)
        painter.setPen(QtGui.QPen(QtGui.QColor("#5C677A"), 1, QtCore.Qt.DashLine))
        painter.drawRect(ox, oy, dw, dh)

        if self._show_origin and self._origin is not None:
            px = ox + self._origin[0] * self._scale
            py = oy + self._origin[1] * self._scale
            painter.setPen(QtGui.QPen(QtGui.QColor(0, 229, 255, 190), 1))
            painter.drawLine(px - 10, py, px + 10, py)
            painter.drawLine(px, py - 10, px, py + 10)
            painter.drawEllipse(px - 2, py - 2, 4, 4)


class PaletteSwatchesWidget(QtWidgets.QWidget):
    """Clickable grid of palette color swatches."""

    color_clicked = QtCore.Signal(int)

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._colors: list[int] = []
        self._swatch_size: int = 22
        self._cols: int = 8
        self.setMouseTracking(True)

    def set_colors(self, colors: list[int]) -> None:
        self._colors = list(colors)
        rows = max(1, (len(self._colors) + self._cols - 1) // self._cols)
        self.setMinimumSize(self._cols * self._swatch_size + 4, rows * self._swatch_size + 4)
        self.resize(self.minimumSize())
        self.update()

    def _index_at(self, x: int, y: int) -> int:
        col = x // self._swatch_size
        row = y // self._swatch_size
        if 0 <= col < self._cols and row >= 0:
            idx = row * self._cols + col
            if 0 <= idx < len(self._colors):
                return idx
        return -1

    def mousePressEvent(self, event) -> None:
        if event.button() != QtCore.Qt.LeftButton:
            return
        pt = event.position() if hasattr(event, "position") else event
        idx = self._index_at(int(pt.x()), int(pt.y()))
        if idx >= 0:
            self.color_clicked.emit(idx)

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
            painter.setPen(QtGui.QColor("#111318"))
            painter.drawRect(rx, ry, sz - 2, sz - 2)


class SpriteEditorTab(QtWidgets.QWidget):
    """BSprite viewer, animation player, palette editor, module/alpha replacer, and frame/anim editor."""

    sprite_modified = QtCore.Signal(str, int, bytes)  # (archive_name, entry_idx, new_raw_bytes)
    status_message = QtCore.Signal(str)

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._archive_buffers: dict[str, list[bytes]] = {}
        self._current_archive: str = ""
        self._current_entry: int = -1
        self._alpha_entry: int | None = None
        self._sprite: BSprite | None = None
        self._anim_step: int = 0
        self._anim_tick: int = 0
        self._pending_emit_reason: str | None = None

        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(50)
        self._timer.timeout.connect(self._on_anim_tick)

        self._debounce_timer = QtCore.QTimer(self)
        self._debounce_timer.setSingleShot(True)
        self._debounce_timer.setInterval(220)
        self._debounce_timer.timeout.connect(self._flush_pending_emit)

        self._build_ui()

    def _build_ui(self) -> None:
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)

        # Row 1: Archive, Entry, View Mode, Palette, Scale
        row1 = QtWidgets.QHBoxLayout()
        row1.setSpacing(4)

        row1.addWidget(QtWidgets.QLabel("Archive:"))
        self.archive_combo = QtWidgets.QComboBox()
        self.archive_combo.setMinimumWidth(65)
        self.archive_combo.currentTextChanged.connect(self._on_archive_changed)
        row1.addWidget(self.archive_combo)

        row1.addWidget(QtWidgets.QLabel("Entry:"))
        self.entry_combo = QtWidgets.QComboBox()
        self.entry_combo.setMinimumWidth(185)
        self.entry_combo.currentIndexChanged.connect(self._on_entry_changed)
        row1.addWidget(self.entry_combo)

        row1.addWidget(QtWidgets.QLabel("View:"))
        self.view_combo = QtWidgets.QComboBox()
        self.view_combo.addItems(["Frames", "Animations", "Modules"])
        self.view_combo.currentIndexChanged.connect(self._on_view_mode_changed)
        row1.addWidget(self.view_combo)

        row1.addWidget(QtWidgets.QLabel("Pal:"))
        self.palette_combo = QtWidgets.QComboBox()
        self.palette_combo.currentIndexChanged.connect(self._on_palette_changed)
        row1.addWidget(self.palette_combo)

        row1.addWidget(QtWidgets.QLabel("Scale:"))
        self.scale_combo = QtWidgets.QComboBox()
        for f in (1, 2, 3, 4, 6):
            self.scale_combo.addItem(f"{f}x", f)
        self.scale_combo.setCurrentIndex(1)
        self.scale_combo.currentIndexChanged.connect(self._on_scale_changed)
        row1.addWidget(self.scale_combo)

        row1.addStretch(1)
        layout.addLayout(row1)

        # Row 2: Playback, Origin/Alpha toggles, Import/Export actions
        row2 = QtWidgets.QHBoxLayout()
        row2.setSpacing(4)

        self.btn_play = QtWidgets.QPushButton("Play")
        self.btn_play.setEnabled(False)
        self.btn_play.clicked.connect(self._toggle_anim_playback)
        row2.addWidget(self.btn_play)

        self.chk_origin = QtWidgets.QCheckBox("Origin")
        self.chk_origin.setChecked(True)
        self.chk_origin.toggled.connect(self.preview_origin_toggled)
        row2.addWidget(self.chk_origin)

        self.chk_apply_alpha = QtWidgets.QCheckBox("Alpha")
        self.chk_apply_alpha.setChecked(True)
        self.chk_apply_alpha.setEnabled(False)
        self.chk_apply_alpha.toggled.connect(self._on_alpha_mode_changed)
        row2.addWidget(self.chk_apply_alpha)

        self.chk_alpha_mask = QtWidgets.QCheckBox("Mask")
        self.chk_alpha_mask.setChecked(False)
        self.chk_alpha_mask.setEnabled(False)
        self.chk_alpha_mask.toggled.connect(self._on_alpha_mode_changed)
        row2.addWidget(self.chk_alpha_mask)

        row2.addStretch(1)

        self.btn_replace_mod = QtWidgets.QPushButton("Mod PNG...")
        self.btn_replace_mod.setToolTip("Replace selected module pixels (and alpha map slice if paired) from a PNG")
        self.btn_replace_mod.setEnabled(False)
        self.btn_replace_mod.clicked.connect(self.action_replace_module_png)
        row2.addWidget(self.btn_replace_mod)

        self.btn_import_alpha = QtWidgets.QPushButton("Imp Alpha...")
        self.btn_import_alpha.setToolTip("Replace only the paired 4-bit alpha mask of the selected module")
        self.btn_import_alpha.setEnabled(False)
        self.btn_import_alpha.clicked.connect(self.action_import_module_alpha)
        row2.addWidget(self.btn_import_alpha)

        self.btn_export_alpha = QtWidgets.QPushButton("Exp Alpha...")
        self.btn_export_alpha.setToolTip("Export the paired 4-bit alpha mask of the selected module as grayscale PNG")
        self.btn_export_alpha.setEnabled(False)
        self.btn_export_alpha.clicked.connect(self.action_export_module_alpha)
        row2.addWidget(self.btn_export_alpha)

        btn_export_png = QtWidgets.QPushButton("Exp PNG...")
        btn_export_png.clicked.connect(self.action_export_current_png)
        row2.addWidget(btn_export_png)

        btn_export_sheet = QtWidgets.QPushButton("Sheet...")
        btn_export_sheet.clicked.connect(self.action_export_sheet)
        row2.addWidget(btn_export_sheet)

        layout.addLayout(row2)

        self.lbl_info = QtWidgets.QLabel("Open a JAR file to browse BSprite resources.")
        layout.addWidget(self.lbl_info)

        # Main 3-pane splitter
        splitter = QtWidgets.QSplitter(QtCore.Qt.Horizontal)

        # Left: Item list
        left_box = QtWidgets.QGroupBox("Items")
        left_layout = QtWidgets.QVBoxLayout(left_box)
        left_layout.setContentsMargins(4, 6, 4, 4)
        self.item_list = QtWidgets.QListWidget()
        self.item_list.currentRowChanged.connect(self._on_item_selected)
        left_layout.addWidget(self.item_list)
        splitter.addWidget(left_box)

        # Center: Preview canvas
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(False)
        scroll.setAlignment(QtCore.Qt.AlignCenter)
        self.preview = SpritePreviewWidget()
        scroll.setWidget(self.preview)
        splitter.addWidget(scroll)

        # Right: Tabbed Inspector (Palette + Frame/Anim Editor)
        self.right_tabs = QtWidgets.QTabWidget()
        self.right_tabs.setMinimumWidth(220)
        self.right_tabs.addTab(self._build_palette_panel(), "Palette")
        self.right_tabs.addTab(self._build_structure_panel(), "Frame / Anim")
        splitter.addWidget(self.right_tabs)

        splitter.setSizes([155, 375, 245])
        layout.addWidget(splitter, 1)

    def _build_palette_panel(self) -> QtWidgets.QWidget:
        panel = QtWidgets.QWidget()
        pal_layout = QtWidgets.QVBoxLayout(panel)
        pal_layout.setContentsMargins(4, 4, 4, 4)
        pal_layout.setSpacing(4)

        self.lbl_pal_hint = QtWidgets.QLabel("Click any swatch to edit ARGB.")
        self.lbl_pal_hint.setWordWrap(True)
        pal_layout.addWidget(self.lbl_pal_hint)

        pal_scroll = QtWidgets.QScrollArea()
        pal_scroll.setWidgetResizable(False)
        self.swatches = PaletteSwatchesWidget()
        self.swatches.color_clicked.connect(self._on_swatch_clicked)
        pal_scroll.setWidget(self.swatches)
        pal_layout.addWidget(pal_scroll, 1)
        return panel

    def _build_structure_panel(self) -> QtWidgets.QWidget:
        self.struct_stack = QtWidgets.QStackedWidget()

        # Page 0: Frame-Modules Editor (View == "Frames")
        fmod_page = QtWidgets.QWidget()
        fl = QtWidgets.QVBoxLayout(fmod_page)
        fl.setContentsMargins(4, 4, 4, 4)
        fl.setSpacing(4)

        self.lbl_fmod_header = QtWidgets.QLabel("Frame Modules (Z-order):")
        fl.addWidget(self.lbl_fmod_header)

        self.fmod_list = QtWidgets.QListWidget()
        self.fmod_list.currentRowChanged.connect(self._on_fmod_row_selected)
        fl.addWidget(self.fmod_list, 1)

        f_btns = QtWidgets.QHBoxLayout()
        f_btns.setSpacing(2)
        self.btn_fmod_add = QtWidgets.QPushButton("+")
        self.btn_fmod_add.setToolTip("Add frame-module")
        self.btn_fmod_add.clicked.connect(self._on_fmod_add)
        self.btn_fmod_del = QtWidgets.QPushButton("-")
        self.btn_fmod_del.setToolTip("Remove selected frame-module")
        self.btn_fmod_del.clicked.connect(self._on_fmod_del)
        self.btn_fmod_up = QtWidgets.QPushButton("Up")
        self.btn_fmod_up.clicked.connect(lambda: self._on_fmod_move(-1))
        self.btn_fmod_dn = QtWidgets.QPushButton("Dn")
        self.btn_fmod_dn.clicked.connect(lambda: self._on_fmod_move(1))
        for btn in (self.btn_fmod_add, self.btn_fmod_del, self.btn_fmod_up, self.btn_fmod_dn):
            f_btns.addWidget(btn)
        fl.addLayout(f_btns)

        fform = QtWidgets.QFormLayout()
        fform.setContentsMargins(0, 2, 0, 0)
        fform.setSpacing(4)

        self.spin_fmod_target = QtWidgets.QSpinBox()
        self.spin_fmod_target.setRange(0, 1023)
        self.spin_fmod_target.valueChanged.connect(self._on_fmod_field_changed)
        fform.addRow("Mod/Frm ID:", self.spin_fmod_target)

        self.chk_fmod_sub = QtWidgets.QCheckBox("Sub-Frame (0x10)")
        self.chk_fmod_sub.toggled.connect(self._on_fmod_field_changed)
        fform.addRow("", self.chk_fmod_sub)

        f_off_row = QtWidgets.QHBoxLayout()
        f_off_row.setSpacing(4)
        self.spin_fmod_ox = QtWidgets.QSpinBox()
        self.spin_fmod_ox.setRange(-128, 127)
        self.spin_fmod_ox.valueChanged.connect(self._on_fmod_field_changed)
        self.spin_fmod_oy = QtWidgets.QSpinBox()
        self.spin_fmod_oy.setRange(-128, 127)
        self.spin_fmod_oy.valueChanged.connect(self._on_fmod_field_changed)
        f_off_row.addWidget(QtWidgets.QLabel("X:"))
        f_off_row.addWidget(self.spin_fmod_ox)
        f_off_row.addWidget(QtWidgets.QLabel("Y:"))
        f_off_row.addWidget(self.spin_fmod_oy)
        fform.addRow("Offset:", f_off_row)

        self.combo_fmod_tr = QtWidgets.QComboBox()
        for code, desc in TRANSFORM_LABELS:
            self.combo_fmod_tr.addItem(desc, code)
        self.combo_fmod_tr.currentIndexChanged.connect(self._on_fmod_field_changed)
        fform.addRow("Transform:", self.combo_fmod_tr)

        fl.addLayout(fform)
        self.struct_stack.addWidget(fmod_page)

        # Page 1: Anim-Frames Editor (View == "Animations")
        af_page = QtWidgets.QWidget()
        al = QtWidgets.QVBoxLayout(af_page)
        al.setContentsMargins(4, 4, 4, 4)
        al.setSpacing(4)

        self.lbl_aframe_header = QtWidgets.QLabel("Anim Frames (1 tick = 50ms):")
        al.addWidget(self.lbl_aframe_header)

        self.aframe_list = QtWidgets.QListWidget()
        self.aframe_list.currentRowChanged.connect(self._on_aframe_row_selected)
        al.addWidget(self.aframe_list, 1)

        a_btns = QtWidgets.QHBoxLayout()
        a_btns.setSpacing(2)
        self.btn_af_add = QtWidgets.QPushButton("+")
        self.btn_af_add.setToolTip("Add animation frame")
        self.btn_af_add.clicked.connect(self._on_aframe_add)
        self.btn_af_del = QtWidgets.QPushButton("-")
        self.btn_af_del.setToolTip("Remove selected animation frame")
        self.btn_af_del.clicked.connect(self._on_aframe_del)
        self.btn_af_up = QtWidgets.QPushButton("Up")
        self.btn_af_up.clicked.connect(lambda: self._on_aframe_move(-1))
        self.btn_af_dn = QtWidgets.QPushButton("Dn")
        self.btn_af_dn.clicked.connect(lambda: self._on_aframe_move(1))
        for btn in (self.btn_af_add, self.btn_af_del, self.btn_af_up, self.btn_af_dn):
            a_btns.addWidget(btn)
        al.addLayout(a_btns)

        aform = QtWidgets.QFormLayout()
        aform.setContentsMargins(0, 2, 0, 0)
        aform.setSpacing(4)

        self.spin_af_frame = QtWidgets.QSpinBox()
        self.spin_af_frame.setRange(0, 1023)
        self.spin_af_frame.valueChanged.connect(self._on_aframe_field_changed)
        aform.addRow("Frame ID:", self.spin_af_frame)

        self.spin_af_dur = QtWidgets.QSpinBox()
        self.spin_af_dur.setRange(0, 255)
        self.spin_af_dur.valueChanged.connect(self._on_aframe_field_changed)
        aform.addRow("Duration:", self.spin_af_dur)

        a_off_row = QtWidgets.QHBoxLayout()
        a_off_row.setSpacing(4)
        self.spin_af_ox = QtWidgets.QSpinBox()
        self.spin_af_ox.setRange(-128, 127)
        self.spin_af_ox.valueChanged.connect(self._on_aframe_field_changed)
        self.spin_af_oy = QtWidgets.QSpinBox()
        self.spin_af_oy.setRange(-128, 127)
        self.spin_af_oy.valueChanged.connect(self._on_aframe_field_changed)
        a_off_row.addWidget(QtWidgets.QLabel("X:"))
        a_off_row.addWidget(self.spin_af_ox)
        a_off_row.addWidget(QtWidgets.QLabel("Y:"))
        a_off_row.addWidget(self.spin_af_oy)
        aform.addRow("Offset:", a_off_row)

        self.combo_af_tr = QtWidgets.QComboBox()
        for code, desc in TRANSFORM_LABELS:
            self.combo_af_tr.addItem(desc, code)
        self.combo_af_tr.currentIndexChanged.connect(self._on_aframe_field_changed)
        aform.addRow("Transform:", self.combo_af_tr)

        al.addLayout(aform)
        self.struct_stack.addWidget(af_page)

        # Page 2: Module Metadata Info (View == "Modules")
        mod_page = QtWidgets.QWidget()
        ml = QtWidgets.QVBoxLayout(mod_page)
        ml.setContentsMargins(6, 6, 6, 6)
        self.lbl_mod_details = QtWidgets.QLabel("Select a module to view details.")
        self.lbl_mod_details.setWordWrap(True)
        self.lbl_mod_details.setAlignment(QtCore.Qt.AlignTop | QtCore.Qt.AlignLeft)
        ml.addWidget(self.lbl_mod_details, 1)
        self.struct_stack.addWidget(mod_page)

        return self.struct_stack

    def preview_origin_toggled(self, checked: bool) -> None:
        self.preview.set_show_origin(checked)

    def hideEvent(self, event) -> None:
        self._flush_pending_emit()
        super().hideEvent(event)

    def load_archives(self, buffers: dict[str, list[bytes]]) -> None:
        self._flush_pending_emit()
        self._stop_anim()
        self._archive_buffers = buffers
        self._sprite = None
        self._alpha_entry = None

        self.archive_combo.blockSignals(True)
        self.archive_combo.clear()
        for name in buffers.keys():
            if name.lstrip("/").lower() in SPRITE_ARCHIVES:
                self.archive_combo.addItem(name)
        self.archive_combo.blockSignals(False)

        if self.archive_combo.count() > 0:
            self._on_archive_changed(self.archive_combo.currentText())
        else:
            self.entry_combo.clear()
            self.item_list.clear()
            self.preview.set_image(QtGui.QImage())
            self.swatches.set_colors([])
            self._refresh_structure_inspector()
            self._update_action_states()

    def select_entry(
        self,
        archive_name: str,
        entry_idx: int,
        view_mode: str = "Frames",
        item_idx: int = 0,
    ) -> bool:
        """Jump directly to a specific archive, BSprite entry, view mode, and frame/animation."""
        target_logical = archive_name.lstrip("/").lower()
        arch_combo_idx = -1
        for i in range(self.archive_combo.count()):
            if self.archive_combo.itemText(i).lstrip("/").lower() == target_logical:
                arch_combo_idx = i
                break
        if arch_combo_idx < 0:
            return False

        if self.archive_combo.currentIndex() != arch_combo_idx:
            self.archive_combo.setCurrentIndex(arch_combo_idx)

        entry_combo_idx = -1
        for i in range(self.entry_combo.count()):
            data = self.entry_combo.itemData(i)
            if data and int(data[0]) == entry_idx:
                entry_combo_idx = i
                break
        if entry_combo_idx < 0:
            return False

        if self.entry_combo.currentIndex() != entry_combo_idx:
            self.entry_combo.setCurrentIndex(entry_combo_idx)

        desired_mode = view_mode
        if desired_mode == "Animations" and self._sprite is not None and not self._sprite.anim_aframe_count:
            desired_mode = "Frames"
            item_idx = 0

        mode_idx = self.view_combo.findText(desired_mode)
        if mode_idx >= 0 and self.view_combo.currentIndex() != mode_idx:
            self.view_combo.setCurrentIndex(mode_idx)

        if 0 <= item_idx < self.item_list.count():
            self.item_list.setCurrentRow(item_idx)
        return True

    def _on_archive_changed(self, archive_name: str) -> None:
        self._flush_pending_emit()
        self._stop_anim()
        self._current_archive = archive_name
        entries = self._archive_buffers.get(archive_name, [])

        self.entry_combo.blockSignals(True)
        self.entry_combo.clear()
        for idx, blob in enumerate(entries):
            if not blob or not is_valid_bsprite(blob):
                continue
            sp = BSprite(blob)
            alpha_idx = detect_alpha_map_index(archive_name, entries, idx, sp)
            alpha_tag = f" (+a{alpha_idx:02d})" if alpha_idx is not None else ""
            label = f"[{idx:02d}] {len(sp.frame_fmod_count)}f/{sp.num_modules}m/{sp.num_palettes}p{alpha_tag}"
            self.entry_combo.addItem(label, (idx, alpha_idx))
        self.entry_combo.blockSignals(False)

        if self.entry_combo.count() > 0:
            self._on_entry_changed(0)
        else:
            self._sprite = None
            self._alpha_entry = None
            self.item_list.clear()
            self.preview.set_image(QtGui.QImage())
            self.swatches.set_colors([])
            self.lbl_info.setText(f"No BSprite entries detected in '{archive_name}'.")
            self._refresh_structure_inspector()
            self._update_action_states()

    def _update_info_label(self) -> None:
        if self._sprite is None:
            return
        if self._alpha_entry is not None:
            prefix = f"{self._current_archive}[{self._current_entry:02d}] + alpha[{self._alpha_entry:02d}]"
        else:
            prefix = f"{self._current_archive}[{self._current_entry:02d}]"
        self.lbl_info.setText(f"{prefix} - {self._sprite.format_summary()}")

    def _update_action_states(self) -> None:
        mode = self.view_combo.currentText()
        has_sprite = self._sprite is not None
        has_alpha = has_sprite and (self._alpha_entry is not None) and (self._sprite.alpha_map is not None)
        is_indexed = bool(has_sprite and (self._sprite.flags & 0x1000000) != 0)
        in_modules = mode == "Modules"

        self.btn_play.setEnabled(mode == "Animations" and has_sprite and len(self._sprite.anim_aframe_count) > 0)
        self.chk_apply_alpha.setEnabled(has_alpha)
        self.chk_alpha_mask.setEnabled(has_alpha)
        self.btn_replace_mod.setEnabled(in_modules and is_indexed)
        self.btn_import_alpha.setEnabled(in_modules and has_alpha)
        self.btn_export_alpha.setEnabled(in_modules and has_alpha)

    def _apply_alpha_mode_to_sprite(self) -> None:
        if self._sprite is None or self._sprite.alpha_map is None:
            return
        if self.chk_alpha_mask.isChecked():
            self._sprite.set_alpha_view_mode("alpha_only")
        elif self.chk_apply_alpha.isChecked():
            self._sprite.set_alpha_view_mode("rgba")
        else:
            self._sprite.set_alpha_view_mode("rgb_only")

    def _on_entry_changed(self, _: int) -> None:
        self._flush_pending_emit()
        self._stop_anim()
        if self.entry_combo.count() == 0:
            return

        entry_idx, alpha_idx = self.entry_combo.currentData()
        entries = self._archive_buffers[self._current_archive]
        self._current_entry = int(entry_idx)
        self._alpha_entry = int(alpha_idx) if alpha_idx is not None else None

        alpha_bytes = entries[self._alpha_entry] if self._alpha_entry is not None else None
        self._sprite = BSprite(entries[self._current_entry], alpha_map=alpha_bytes)

        lo, hi = self._sprite._fmod_offset_limits()
        self.spin_fmod_ox.setRange(lo, hi)
        self.spin_fmod_oy.setRange(lo, hi)
        alo, ahi = self._sprite._aframe_offset_limits()
        self.spin_af_ox.setRange(alo, ahi)
        self.spin_af_oy.setRange(alo, ahi)

        self.chk_apply_alpha.blockSignals(True)
        self.chk_alpha_mask.blockSignals(True)
        self.chk_apply_alpha.setChecked(self._alpha_entry is not None)
        self.chk_alpha_mask.setChecked(False)
        self.chk_apply_alpha.blockSignals(False)
        self.chk_alpha_mask.blockSignals(False)
        self._apply_alpha_mode_to_sprite()

        self.palette_combo.blockSignals(True)
        self.palette_combo.clear()
        for p_idx in range(self._sprite.num_palettes):
            self.palette_combo.addItem(f"{p_idx}", p_idx)
        self.palette_combo.blockSignals(False)

        self._update_info_label()
        self._refresh_item_list()
        self._refresh_palette_swatches()

    def _current_palette_idx(self) -> int:
        if self.palette_combo.count() == 0:
            return 0
        return int(self.palette_combo.currentData())

    def _on_view_mode_changed(self, _: int) -> None:
        self._stop_anim()
        self._refresh_item_list()

    def _on_alpha_mode_changed(self, _: bool) -> None:
        self._apply_alpha_mode_to_sprite()
        self._render_current_selection()

    def _on_palette_changed(self, _: int) -> None:
        self._refresh_palette_swatches()
        self._render_current_selection()

    def _on_scale_changed(self, _: int) -> None:
        self.preview.set_scale(int(self.scale_combo.currentData()))

    def _refresh_palette_swatches(self) -> None:
        if self._sprite is None or not self._sprite.palettes:
            self.swatches.set_colors([])
            return
        self.swatches.set_colors(self._sprite.palettes[self._current_palette_idx()])

    def _refresh_item_list(self) -> None:
        self.item_list.blockSignals(True)
        self.item_list.clear()

        mode = self.view_combo.currentText()
        if self._sprite is not None:
            if mode == "Frames":
                for i, cnt in enumerate(self._sprite.frame_fmod_count):
                    self.item_list.addItem(f"Frame #{i:03d} ({cnt})")
            elif mode == "Animations":
                for i, cnt in enumerate(self._sprite.anim_aframe_count):
                    self.item_list.addItem(f"Anim #{i:02d} ({cnt}f)")
            else:
                for i in range(self._sprite.num_modules):
                    w, h = self._sprite.mod_w[i], self._sprite.mod_h[i]
                    self.item_list.addItem(f"Mod #{i:03d} ({w}x{h})")

        self.item_list.blockSignals(False)
        self._update_action_states()

        if self.item_list.count() > 0:
            self.item_list.setCurrentRow(0)
            self._on_item_selected(0)
        else:
            self.preview.set_image(QtGui.QImage())
            self._refresh_structure_inspector()

    def _on_item_selected(self, _: int) -> None:
        self._anim_step = 0
        self._anim_tick = 0
        self._refresh_structure_inspector()
        self._render_current_selection()

    def _current_rendered_image_and_origin(self) -> tuple[QtGui.QImage, tuple[int, int] | None]:
        row = self.item_list.currentRow()
        if self._sprite is None or row < 0:
            return QtGui.QImage(), None

        pal_idx = self._current_palette_idx()
        mode = self.view_combo.currentText()
        if mode == "Frames":
            img, ox, oy = self._sprite.render_frame_with_origin(row, pal_idx)
            return img, (ox, oy)
        if mode == "Animations":
            img, ox, oy = self._sprite.render_anim_frame_with_origin(row, self._anim_step, pal_idx)
            return img, (ox, oy)
        return self._sprite.get_module_image(row, pal_idx), None

    def _render_current_selection(self) -> None:
        img, origin = self._current_rendered_image_and_origin()
        self.preview.set_image(img, origin)

    # -------------------------------------------------------------------------
    # Frame / Animation Structure Editor
    # -------------------------------------------------------------------------
    def _set_fmod_form_enabled(self, enabled: bool) -> None:
        for w in (
            self.spin_fmod_target,
            self.chk_fmod_sub,
            self.spin_fmod_ox,
            self.spin_fmod_oy,
            self.combo_fmod_tr,
            self.btn_fmod_del,
            self.btn_fmod_up,
            self.btn_fmod_dn,
        ):
            w.setEnabled(enabled)

    def _set_aframe_form_enabled(self, enabled: bool) -> None:
        for w in (
            self.spin_af_frame,
            self.spin_af_dur,
            self.spin_af_ox,
            self.spin_af_oy,
            self.combo_af_tr,
            self.btn_af_del,
            self.btn_af_up,
            self.btn_af_dn,
        ):
            w.setEnabled(enabled)

    def _format_fmod_label(self, local_idx: int, entry: dict[str, int | bool]) -> str:
        kind = "Frm" if entry["is_subframe"] else "Mod"
        tr = int(entry["transform"])
        tr_tag = f" T:{tr}" if tr else ""
        return f"[{local_idx}] {kind} #{entry['target']} ({entry['ox']},{entry['oy']}){tr_tag}"

    def _format_aframe_label(self, local_idx: int, entry: dict[str, int]) -> str:
        tr = entry["transform"]
        tr_tag = f" T:{tr}" if tr else ""
        return f"[{local_idx}] F#{entry['frame_id']:03d} d={entry['dur']} ({entry['ox']},{entry['oy']}){tr_tag}"

    def _refresh_structure_inspector(self, select_subrow: int = 0) -> None:
        mode = self.view_combo.currentText()
        row = self.item_list.currentRow()

        if mode == "Frames":
            self.struct_stack.setCurrentIndex(0)
            self.fmod_list.blockSignals(True)
            self.fmod_list.clear()

            has_frame = self._sprite is not None and 0 <= row < len(self._sprite.frame_fmod_count)
            self.btn_fmod_add.setEnabled(has_frame)
            if has_frame:
                entries = self._sprite.get_frame_entries(row)
                self.lbl_fmod_header.setText(f"Frame #{row:03d} Modules ({len(entries)}):")
                for i, ent in enumerate(entries):
                    self.fmod_list.addItem(self._format_fmod_label(i, ent))
                if entries:
                    target_r = max(0, min(select_subrow, len(entries) - 1))
                    self.fmod_list.setCurrentRow(target_r)
            else:
                self.lbl_fmod_header.setText("Frame Modules:")

            self.fmod_list.blockSignals(False)
            self._on_fmod_row_selected(self.fmod_list.currentRow())

        elif mode == "Animations":
            self.struct_stack.setCurrentIndex(1)
            self.aframe_list.blockSignals(True)
            self.aframe_list.clear()

            has_anim = self._sprite is not None and 0 <= row < len(self._sprite.anim_aframe_count)
            self.btn_af_add.setEnabled(has_anim)
            if has_anim:
                entries = self._sprite.get_anim_entries(row)
                self.lbl_aframe_header.setText(f"Anim #{row:02d} Frames ({len(entries)}):")
                for i, ent in enumerate(entries):
                    self.aframe_list.addItem(self._format_aframe_label(i, ent))
                if entries:
                    target_r = max(0, min(select_subrow, len(entries) - 1))
                    self.aframe_list.setCurrentRow(target_r)
            else:
                self.lbl_aframe_header.setText("Anim Frames:")

            self.aframe_list.blockSignals(False)
            self._load_aframe_form_for_row(self.aframe_list.currentRow())

        else:
            self.struct_stack.setCurrentIndex(2)
            if self._sprite is None or not (0 <= row < self._sprite.num_modules):
                self.lbl_mod_details.setText("Select a module to view details.")
                return
            w, h = self._sprite.mod_w[row], self._sprite.mod_h[row]
            lines = [
                f"Module #{row:03d}",
                f"Size: {w} x {h} px ({w * h} pixels)",
            ]
            if self._sprite.version == 1 and row < len(self._sprite.mod_x):
                lines.append(f"Atlas Pos: ({self._sprite.mod_x[row]}, {self._sprite.mod_y[row]})")
            if row < len(self._sprite.module_chunks):
                lines.append(f"Encoded Chunk: {len(self._sprite.module_chunks[row])} bytes")
            if self._sprite.alpha_map is not None:
                s_off, e_off = self._sprite.get_module_alpha_slice(row)
                lines.append(f"Alpha Slice: [{s_off}..{e_off}) ({e_off - s_off} bytes)")
            lines.append("\nUse 'Mod PNG...' or 'Imp Alpha...' in the toolbar to replace module pixels.")
            self.lbl_mod_details.setText("\n".join(lines))

    def _on_fmod_row_selected(self, local_idx: int) -> None:
        frame_idx = self.item_list.currentRow()
        if self._sprite is None or not (0 <= frame_idx < len(self._sprite.frame_fmod_count)):
            self._set_fmod_form_enabled(False)
            return

        entries = self._sprite.get_frame_entries(frame_idx)
        if not (0 <= local_idx < len(entries)):
            self._set_fmod_form_enabled(False)
            return

        ent = entries[local_idx]
        self._set_fmod_form_enabled(True)
        for w in (self.spin_fmod_target, self.chk_fmod_sub, self.spin_fmod_ox, self.spin_fmod_oy, self.combo_fmod_tr):
            w.blockSignals(True)
        self.spin_fmod_target.setValue(int(ent["target"]))
        self.chk_fmod_sub.setChecked(bool(ent["is_subframe"]))
        self.spin_fmod_ox.setValue(int(ent["ox"]))
        self.spin_fmod_oy.setValue(int(ent["oy"]))
        tr_idx = self.combo_fmod_tr.findData(int(ent["transform"]))
        self.combo_fmod_tr.setCurrentIndex(max(0, tr_idx))
        for w in (self.spin_fmod_target, self.chk_fmod_sub, self.spin_fmod_ox, self.spin_fmod_oy, self.combo_fmod_tr):
            w.blockSignals(False)

    def _on_fmod_field_changed(self, *_: object) -> None:
        frame_idx = self.item_list.currentRow()
        local_idx = self.fmod_list.currentRow()
        if self._sprite is None or frame_idx < 0 or local_idx < 0:
            return

        self._sprite.update_frame_entry(
            frame_idx=frame_idx,
            local_idx=local_idx,
            target=self.spin_fmod_target.value(),
            ox=self.spin_fmod_ox.value(),
            oy=self.spin_fmod_oy.value(),
            transform=int(self.combo_fmod_tr.currentData()),
            is_subframe=self.chk_fmod_sub.isChecked(),
        )
        entries = self._sprite.get_frame_entries(frame_idx)
        item = self.fmod_list.item(local_idx)
        if item is not None and local_idx < len(entries):
            item.setText(self._format_fmod_label(local_idx, entries[local_idx]))

        self._render_current_selection()
        self._commit_changes(
            f"Updated {self._current_archive}[{self._current_entry:02d}] frame #{frame_idx} fmod[{local_idx}]",
            save_sprite=True,
            debounce=True,
        )

    def _on_fmod_add(self) -> None:
        frame_idx = self.item_list.currentRow()
        if self._sprite is None or frame_idx < 0:
            return
        try:
            new_local = self._sprite.add_frame_entry(frame_idx, target=0, ox=0, oy=0, transform=0, is_subframe=False)
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Add Frame-Module", str(exc))
            return

        cnt = self._sprite.frame_fmod_count[frame_idx]
        self.item_list.item(frame_idx).setText(f"Frame #{frame_idx:03d} ({cnt})")
        self._refresh_structure_inspector(select_subrow=new_local)
        self._render_current_selection()
        self._commit_changes(f"Added fmod to {self._current_archive}[{self._current_entry:02d}] frame #{frame_idx}")

    def _on_fmod_del(self) -> None:
        frame_idx = self.item_list.currentRow()
        local_idx = self.fmod_list.currentRow()
        if self._sprite is None or frame_idx < 0 or local_idx < 0:
            return

        self._sprite.remove_frame_entry(frame_idx, local_idx)
        cnt = self._sprite.frame_fmod_count[frame_idx]
        self.item_list.item(frame_idx).setText(f"Frame #{frame_idx:03d} ({cnt})")
        self._refresh_structure_inspector(select_subrow=max(0, local_idx - 1))
        self._render_current_selection()
        self._commit_changes(f"Removed fmod from {self._current_archive}[{self._current_entry:02d}] frame #{frame_idx}")

    def _on_fmod_move(self, delta: int) -> None:
        frame_idx = self.item_list.currentRow()
        local_idx = self.fmod_list.currentRow()
        if self._sprite is None or frame_idx < 0 or local_idx < 0:
            return
        new_local = self._sprite.move_frame_entry(frame_idx, local_idx, delta)
        if new_local == local_idx:
            return
        self._refresh_structure_inspector(select_subrow=new_local)
        self._render_current_selection()
        self._commit_changes(f"Reordered fmod in {self._current_archive}[{self._current_entry:02d}] frame #{frame_idx}")

    def _load_aframe_form_for_row(self, local_idx: int) -> None:
        anim_idx = self.item_list.currentRow()
        if self._sprite is None or not (0 <= anim_idx < len(self._sprite.anim_aframe_count)):
            self._set_aframe_form_enabled(False)
            return

        entries = self._sprite.get_anim_entries(anim_idx)
        if not (0 <= local_idx < len(entries)):
            self._set_aframe_form_enabled(False)
            return

        ent = entries[local_idx]
        self._set_aframe_form_enabled(True)
        for w in (self.spin_af_frame, self.spin_af_dur, self.spin_af_ox, self.spin_af_oy, self.combo_af_tr):
            w.blockSignals(True)
        self.spin_af_frame.setValue(ent["frame_id"])
        self.spin_af_dur.setValue(ent["dur"])
        self.spin_af_ox.setValue(ent["ox"])
        self.spin_af_oy.setValue(ent["oy"])
        tr_idx = self.combo_af_tr.findData(ent["transform"])
        self.combo_af_tr.setCurrentIndex(max(0, tr_idx))
        for w in (self.spin_af_frame, self.spin_af_dur, self.spin_af_ox, self.spin_af_oy, self.combo_af_tr):
            w.blockSignals(False)

    def _on_aframe_row_selected(self, local_idx: int) -> None:
        self._stop_anim()
        if local_idx >= 0:
            self._anim_step = local_idx
            self._anim_tick = 0
        self._load_aframe_form_for_row(local_idx)
        self._render_current_selection()

    def _on_aframe_field_changed(self, *_: object) -> None:
        anim_idx = self.item_list.currentRow()
        local_idx = self.aframe_list.currentRow()
        if self._sprite is None or anim_idx < 0 or local_idx < 0:
            return

        self._sprite.update_anim_entry(
            anim_idx=anim_idx,
            local_idx=local_idx,
            frame_id=self.spin_af_frame.value(),
            dur=self.spin_af_dur.value(),
            ox=self.spin_af_ox.value(),
            oy=self.spin_af_oy.value(),
            transform=int(self.combo_af_tr.currentData()),
        )
        entries = self._sprite.get_anim_entries(anim_idx)
        item = self.aframe_list.item(local_idx)
        if item is not None and local_idx < len(entries):
            item.setText(self._format_aframe_label(local_idx, entries[local_idx]))

        self._anim_step = local_idx
        self._render_current_selection()
        self._commit_changes(
            f"Updated {self._current_archive}[{self._current_entry:02d}] anim #{anim_idx} step[{local_idx}]",
            save_sprite=True,
            debounce=True,
        )

    def _on_aframe_add(self) -> None:
        anim_idx = self.item_list.currentRow()
        if self._sprite is None or anim_idx < 0:
            return
        self._stop_anim()
        try:
            new_local = self._sprite.add_anim_entry(anim_idx, frame_id=0, dur=2, ox=0, oy=0, transform=0)
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Add Anim-Frame", str(exc))
            return

        cnt = self._sprite.anim_aframe_count[anim_idx]
        self.item_list.item(anim_idx).setText(f"Anim #{anim_idx:02d} ({cnt}f)")
        self._anim_step = new_local
        self._refresh_structure_inspector(select_subrow=new_local)
        self._render_current_selection()
        self._commit_changes(f"Added step to {self._current_archive}[{self._current_entry:02d}] anim #{anim_idx}")

    def _on_aframe_del(self) -> None:
        anim_idx = self.item_list.currentRow()
        local_idx = self.aframe_list.currentRow()
        if self._sprite is None or anim_idx < 0 or local_idx < 0:
            return
        self._stop_anim()
        self._sprite.remove_anim_entry(anim_idx, local_idx)
        cnt = self._sprite.anim_aframe_count[anim_idx]
        self.item_list.item(anim_idx).setText(f"Anim #{anim_idx:02d} ({cnt}f)")
        self._anim_step = max(0, min(local_idx, cnt - 1)) if cnt > 0 else 0
        self._refresh_structure_inspector(select_subrow=self._anim_step)
        self._render_current_selection()
        self._commit_changes(f"Removed step from {self._current_archive}[{self._current_entry:02d}] anim #{anim_idx}")

    def _on_aframe_move(self, delta: int) -> None:
        anim_idx = self.item_list.currentRow()
        local_idx = self.aframe_list.currentRow()
        if self._sprite is None or anim_idx < 0 or local_idx < 0:
            return
        self._stop_anim()
        new_local = self._sprite.move_anim_entry(anim_idx, local_idx, delta)
        if new_local == local_idx:
            return
        self._anim_step = new_local
        self._refresh_structure_inspector(select_subrow=new_local)
        self._render_current_selection()
        self._commit_changes(f"Reordered steps in {self._current_archive}[{self._current_entry:02d}] anim #{anim_idx}")

    # -------------------------------------------------------------------------
    # Animation Playback
    # -------------------------------------------------------------------------
    def _stop_anim(self) -> None:
        self._timer.stop()
        self.btn_play.setText("Play")

    def _toggle_anim_playback(self) -> None:
        if self._timer.isActive():
            self._stop_anim()
        else:
            self._timer.start()
            self.btn_play.setText("Stop")

    def _on_anim_tick(self) -> None:
        row = self.item_list.currentRow()
        if self._sprite is None or row < 0 or row >= len(self._sprite.anim_aframe_count):
            self._stop_anim()
            return
        count = self._sprite.anim_aframe_count[row]
        if count <= 1:
            return
        start = self._sprite.anim_aframe_start[row]
        if self._anim_step >= count:
            self._anim_step = 0
        dur = max(1, self._sprite.aframe_dur[start + self._anim_step])
        self._anim_tick += 1
        if self._anim_tick >= dur:
            self._anim_tick = 0
            self._anim_step = (self._anim_step + 1) % count
            self.aframe_list.blockSignals(True)
            self.aframe_list.setCurrentRow(self._anim_step)
            self.aframe_list.blockSignals(False)
            self._load_aframe_form_for_row(self._anim_step)
            self._render_current_selection()

    # -------------------------------------------------------------------------
    # Persistence & Palette / Module / Export Actions
    # -------------------------------------------------------------------------
    def _flush_pending_emit(self) -> None:
        self._debounce_timer.stop()
        if self._pending_emit_reason is None or not self._current_archive or self._current_entry < 0:
            self._pending_emit_reason = None
            return
        reason = self._pending_emit_reason
        self._pending_emit_reason = None
        entries = self._archive_buffers.get(self._current_archive)
        if entries and self._current_entry < len(entries):
            payload = entries[self._current_entry]
            self.sprite_modified.emit(self._current_archive, self._current_entry, payload)
            self.status_message.emit(f"{reason} (sprite={len(payload)}B).")

    def _commit_changes(
        self,
        reason: str,
        save_sprite: bool = True,
        save_alpha: bool = False,
        debounce: bool = False,
    ) -> None:
        if self._sprite is None or not self._current_archive or self._current_entry < 0:
            return

        entries = self._archive_buffers[self._current_archive]
        emit_idx = self._current_entry
        emit_bytes = entries[self._current_entry]
        notes: list[str] = []

        if save_sprite:
            new_sprite_bytes = self._sprite.to_bytes()
            entries[self._current_entry] = new_sprite_bytes
            emit_idx = self._current_entry
            emit_bytes = new_sprite_bytes
            notes.append(f"sprite={len(new_sprite_bytes)}B")

        if save_alpha and self._alpha_entry is not None:
            new_alpha_bytes = self._sprite.get_alpha_map_bytes()
            if new_alpha_bytes is not None:
                entries[self._alpha_entry] = new_alpha_bytes
                if not save_sprite:
                    emit_idx = self._alpha_entry
                    emit_bytes = new_alpha_bytes
                notes.append(f"alpha={len(new_alpha_bytes)}B")

        if debounce and save_sprite and not save_alpha:
            self._pending_emit_reason = reason
            self._debounce_timer.start()
            return

        self._debounce_timer.stop()
        self._pending_emit_reason = None
        self.sprite_modified.emit(self._current_archive, emit_idx, emit_bytes)
        self.status_message.emit(f"{reason} ({', '.join(notes)}).")

    def _on_swatch_clicked(self, color_idx: int) -> None:
        if self._sprite is None:
            return
        pal_idx = self._current_palette_idx()
        argb = self._sprite.palettes[pal_idx][color_idx]
        initial = QtGui.QColor(
            (argb >> 16) & 0xFF,
            (argb >> 8) & 0xFF,
            argb & 0xFF,
            (argb >> 24) & 0xFF,
        )

        chosen = QtWidgets.QColorDialog.getColor(
            initial,
            self,
            f"Edit Palette {pal_idx} Color #{color_idx}",
            QtWidgets.QColorDialog.ShowAlphaChannel,
        )
        if not chosen.isValid():
            return

        new_argb = (
            (chosen.alpha() << 24)
            | (chosen.red() << 16)
            | (chosen.green() << 8)
            | chosen.blue()
        )
        self._sprite.set_palette_color(pal_idx, color_idx, new_argb)
        self._refresh_palette_swatches()
        self._render_current_selection()

        snapped = self._sprite.palettes[pal_idx][color_idx]
        self.lbl_pal_hint.setText(f"Color #{color_idx}: #{snapped:08X}")
        self._commit_changes(
            f"Updated {self._current_archive}[{self._current_entry:02d}] pal {pal_idx} color #{color_idx}",
            save_sprite=True,
            save_alpha=False,
        )

    def action_replace_module_png(self) -> None:
        row = self.item_list.currentRow()
        if self._sprite is None or row < 0 or self.view_combo.currentText() != "Modules":
            return

        in_path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, f"Replace Module #{row:03d} with PNG", "", "PNG Images (*.png);;All Files (*)"
        )
        if not in_path:
            return

        try:
            img = QtGui.QImage(in_path)
            if img.isNull():
                raise ValueError("Could not load image file.")
            self._sprite.replace_module_image(row, img, self._current_palette_idx())
            self._refresh_item_list()
            self.item_list.setCurrentRow(row)
            self._render_current_selection()
            self._update_info_label()
            self._commit_changes(
                f"Replaced {self._current_archive}[{self._current_entry:02d}] module #{row:03d}",
                save_sprite=True,
                save_alpha=(self._alpha_entry is not None),
            )
        except Exception as exc:
            QtWidgets.QMessageBox.critical(self, "Replace Module Error", str(exc))

    def action_import_module_alpha(self) -> None:
        row = self.item_list.currentRow()
        if self._sprite is None or self._alpha_entry is None or row < 0 or self.view_combo.currentText() != "Modules":
            return

        in_path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, f"Import Alpha Mask for Module #{row:03d}", "", "PNG Images (*.png);;All Files (*)"
        )
        if not in_path:
            return

        try:
            img = QtGui.QImage(in_path)
            if img.isNull():
                raise ValueError("Could not load image file.")
            self._sprite.replace_module_alpha(row, img)
            self._render_current_selection()
            self._commit_changes(
                f"Updated alpha mask {self._current_archive}[{self._alpha_entry:02d}] module #{row:03d}",
                save_sprite=False,
                save_alpha=True,
            )
        except Exception as exc:
            QtWidgets.QMessageBox.critical(self, "Import Alpha Error", str(exc))

    def action_export_module_alpha(self) -> None:
        row = self.item_list.currentRow()
        if self._sprite is None or self._alpha_entry is None or row < 0 or self.view_combo.currentText() != "Modules":
            return

        img = self._sprite.get_module_alpha_image(row)
        if img.isNull():
            QtWidgets.QMessageBox.information(self, "Empty Alpha Mask", "Selected module has no alpha mask pixels.")
            return

        default_name = f"{self._current_archive.lstrip('/')}_{self._alpha_entry:02d}_mod_{row:03d}_alpha.png"
        out_path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "Export Module Alpha Mask PNG", default_name, "PNG Images (*.png)"
        )
        if not out_path:
            return

        img.save(out_path, "PNG")
        self.status_message.emit(f"Exported alpha mask to '{out_path}'.")

    def action_export_current_png(self) -> None:
        img, _ = self._current_rendered_image_and_origin()
        if img.isNull():
            QtWidgets.QMessageBox.information(self, "Nothing to Export", "Select a non-empty frame or module first.")
            return
        mode = self.view_combo.currentText().lower()
        row = self.item_list.currentRow()
        suffix = "_mask" if self.chk_alpha_mask.isChecked() else ""
        default_name = f"{self._current_archive.lstrip('/')}_{self._current_entry:02d}_{mode}_{row:03d}{suffix}.png"
        out_path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Export Sprite PNG", default_name, "PNG Images (*.png)")
        if not out_path:
            return
        img.save(out_path, "PNG")
        self.status_message.emit(f"Exported '{out_path}'.")

    def action_export_sheet(self) -> None:
        if self._sprite is None:
            return
        pal_idx = self._current_palette_idx()
        default_name = f"{self._current_archive.lstrip('/')}_entry{self._current_entry:02d}_pal{pal_idx}.png"
        out_path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "Export Contact Sheet PNG", default_name, "PNG Images (*.png)"
        )
        if not out_path:
            return
        sheet = build_contact_sheet_image(self._sprite, pal_idx)
        sheet.save(out_path, "PNG")
        self.status_message.emit(f"Exported contact sheet to '{out_path}'.")
