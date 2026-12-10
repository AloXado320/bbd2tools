from __future__ import annotations

from Qt import QtCore, QtGui, QtWidgets

from src.sprite_loader import BSprite, build_contact_sheet_image, is_valid_bsprite


SPRITE_ARCHIVES = ("si", "sm", "sb", "d1")


class SpritePreviewWidget(QtWidgets.QWidget):
    """Checkerboard preview canvas for displaying a scaled QImage."""

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._image: QtGui.QImage = QtGui.QImage()
        self._scale: int = 2
        self.setMinimumSize(220, 200)

    def set_image(self, img: QtGui.QImage) -> None:
        self._image = img
        self._update_bounds()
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
        w = max(220, self._image.width() * self._scale + 32)
        h = max(200, self._image.height() * self._scale + 32)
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

            # Tiny checker behind swatch so transparency is clearly visible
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
    """BSprite viewer, animation player, palette editor, and module PNG replacer."""

    sprite_modified = QtCore.Signal(str, int, bytes)  # (archive_name, entry_idx, new_raw_bytes)
    status_message = QtCore.Signal(str)

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._archive_buffers: dict[str, list[bytes]] = {}
        self._current_archive: str = ""
        self._current_entry: int = -1
        self._sprite: BSprite | None = None
        self._anim_step: int = 0
        self._anim_tick: int = 0

        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(50)  # Matches e.java's 50ms animation tick
        self._timer.timeout.connect(self._on_anim_tick)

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
        self.entry_combo.setMinimumWidth(145)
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
        self.scale_combo.setCurrentIndex(1)  # 2x default for crisp small sprites
        self.scale_combo.currentIndexChanged.connect(self._on_scale_changed)
        row1.addWidget(self.scale_combo)

        row1.addStretch(1)
        layout.addLayout(row1)

        # Row 2: Info + Export/Import actions
        row2 = QtWidgets.QHBoxLayout()
        row2.setSpacing(4)

        self.lbl_info = QtWidgets.QLabel("Open a JAR file to browse BSprite resources.")
        row2.addWidget(self.lbl_info, 1)

        self.btn_play = QtWidgets.QPushButton("Play")
        self.btn_play.setEnabled(False)
        self.btn_play.clicked.connect(self._toggle_anim_playback)
        row2.addWidget(self.btn_play)

        self.btn_replace_mod = QtWidgets.QPushButton("Replace Mod PNG...")
        self.btn_replace_mod.setEnabled(False)
        self.btn_replace_mod.clicked.connect(self.action_replace_module_png)
        row2.addWidget(self.btn_replace_mod)

        btn_export_png = QtWidgets.QPushButton("Export PNG...")
        btn_export_png.clicked.connect(self.action_export_current_png)
        row2.addWidget(btn_export_png)

        btn_export_sheet = QtWidgets.QPushButton("Export Sheet...")
        btn_export_sheet.clicked.connect(self.action_export_sheet)
        row2.addWidget(btn_export_sheet)

        layout.addLayout(row2)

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

        # Center: Preview area
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(False)
        scroll.setAlignment(QtCore.Qt.AlignCenter)
        self.preview = SpritePreviewWidget()
        scroll.setWidget(self.preview)
        splitter.addWidget(scroll)

        # Right: Palette Editor
        pal_box = QtWidgets.QGroupBox("Palette Editor (Click Color)")
        pal_layout = QtWidgets.QVBoxLayout(pal_box)
        pal_layout.setContentsMargins(4, 6, 4, 4)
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

        splitter.addWidget(pal_box)
        splitter.setSizes([165, 395, 215])
        layout.addWidget(splitter, 1)

    def load_archives(self, buffers: dict[str, list[bytes]]) -> None:
        self._stop_anim()
        self._archive_buffers = buffers
        self._sprite = None

        self.archive_combo.blockSignals(True)
        self.archive_combo.clear()
        for name in buffers.keys():
            if name.lstrip("/") in SPRITE_ARCHIVES:
                self.archive_combo.addItem(name)
        self.archive_combo.blockSignals(False)

        if self.archive_combo.count() > 0:
            self._on_archive_changed(self.archive_combo.currentText())
        else:
            self.entry_combo.clear()
            self.item_list.clear()
            self.preview.set_image(QtGui.QImage())
            self.swatches.set_colors([])

    def _on_archive_changed(self, archive_name: str) -> None:
        self._stop_anim()
        self._current_archive = archive_name
        entries = self._archive_buffers.get(archive_name, [])

        self.entry_combo.blockSignals(True)
        self.entry_combo.clear()
        for idx, blob in enumerate(entries):
            if not blob or not is_valid_bsprite(blob):
                continue
            sp = BSprite(blob)
            label = f"[{idx:02d}] {len(sp.frame_fmod_count)}f / {sp.num_modules}m / {sp.num_palettes}p"
            self.entry_combo.addItem(label, idx)
        self.entry_combo.blockSignals(False)

        if self.entry_combo.count() > 0:
            self._on_entry_changed(0)
        else:
            self._sprite = None
            self.item_list.clear()
            self.preview.set_image(QtGui.QImage())
            self.swatches.set_colors([])
            self.lbl_info.setText(f"No BSprite entries detected in '{archive_name}'.")

    def _on_entry_changed(self, _: int) -> None:
        self._stop_anim()
        if self.entry_combo.count() == 0:
            return

        entry_idx = int(self.entry_combo.currentData())
        blob = self._archive_buffers[self._current_archive][entry_idx]
        self._current_entry = entry_idx
        self._sprite = BSprite(blob)

        self.palette_combo.blockSignals(True)
        self.palette_combo.clear()
        for p_idx in range(self._sprite.num_palettes):
            self.palette_combo.addItem(f"{p_idx}", p_idx)
        self.palette_combo.blockSignals(False)

        self.lbl_info.setText(
            f"{self._current_archive}[{entry_idx:02d}] - {self._sprite.format_summary()}"
        )
        self._refresh_item_list()
        self._refresh_palette_swatches()

    def _current_palette_idx(self) -> int:
        if self.palette_combo.count() == 0:
            return 0
        return int(self.palette_combo.currentData())

    def _on_view_mode_changed(self, _: int) -> None:
        self._stop_anim()
        self._refresh_item_list()

    def _on_palette_changed(self, _: int) -> None:
        self._refresh_palette_swatches()
        self._render_current_selection()

    def _on_scale_changed(self, _: int) -> None:
        self.preview.set_scale(int(self.scale_combo.currentData()))

    def _refresh_palette_swatches(self) -> None:
        if self._sprite is None or not self._sprite.palettes:
            self.swatches.set_colors([])
            return
        pal_idx = self._current_palette_idx()
        self.swatches.set_colors(self._sprite.palettes[pal_idx])

    def _refresh_item_list(self) -> None:
        self.item_list.blockSignals(True)
        self.item_list.clear()

        mode = self.view_combo.currentText()
        is_indexed = bool(self._sprite and (self._sprite.flags & 0x1000000) != 0)
        self.btn_play.setEnabled(mode == "Animations" and self._sprite is not None and len(self._sprite.anim_aframe_count) > 0)
        self.btn_replace_mod.setEnabled(mode == "Modules" and is_indexed)

        if self._sprite is not None:
            if mode == "Frames":
                for i in range(len(self._sprite.frame_fmod_count)):
                    self.item_list.addItem(f"Frame #{i:03d}")
            elif mode == "Animations":
                for i, cnt in enumerate(self._sprite.anim_aframe_count):
                    self.item_list.addItem(f"Anim #{i:02d} ({cnt}f)")
            else:
                for i in range(self._sprite.num_modules):
                    w = self._sprite.mod_w[i]
                    h = self._sprite.mod_h[i]
                    self.item_list.addItem(f"Mod #{i:03d} ({w}x{h})")

        self.item_list.blockSignals(False)
        if self.item_list.count() > 0:
            self.item_list.setCurrentRow(0)
        else:
            self.preview.set_image(QtGui.QImage())

    def _on_item_selected(self, _: int) -> None:
        self._anim_step = 0
        self._anim_tick = 0
        self._render_current_selection()

    def _current_rendered_image(self) -> QtGui.QImage:
        row = self.item_list.currentRow()
        if self._sprite is None or row < 0:
            return QtGui.QImage()

        pal_idx = self._current_palette_idx()
        mode = self.view_combo.currentText()
        if mode == "Frames":
            return self._sprite.render_frame(row, pal_idx, preserve_origin=False)
        if mode == "Animations":
            return self._sprite.render_anim_frame(row, self._anim_step, pal_idx)
        return self._sprite.get_module_image(row, pal_idx)

    def _render_current_selection(self) -> None:
        self.preview.set_image(self._current_rendered_image())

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
        dur = max(1, self._sprite.aframe_dur[start + self._anim_step])
        self._anim_tick += 1
        if self._anim_tick >= dur:
            self._anim_tick = 0
            self._anim_step = (self._anim_step + 1) % count
            self._render_current_selection()

    def _commit_sprite_bytes(self, reason: str) -> None:
        if self._sprite is None or not self._current_archive or self._current_entry < 0:
            return
        new_bytes = self._sprite.to_bytes()
        self._archive_buffers[self._current_archive][self._current_entry] = new_bytes
        self.sprite_modified.emit(self._current_archive, self._current_entry, new_bytes)
        self.status_message.emit(f"{reason} ({len(new_bytes)} bytes).")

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

        # Show alpha channel so ARGB4444, PNG tRNS, and RGB565 transparency can be edited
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
        self._commit_sprite_bytes(f"Updated {self._current_archive}[{self._current_entry:02d}] pal {pal_idx} color #{color_idx}")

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
            self.lbl_info.setText(
                f"{self._current_archive}[{self._current_entry:02d}] - {self._sprite.format_summary()}"
            )
            self._commit_sprite_bytes(f"Replaced {self._current_archive}[{self._current_entry:02d}] module #{row:03d}")
        except Exception as exc:
            QtWidgets.QMessageBox.critical(self, "Replace Module Error", str(exc))

    def action_export_current_png(self) -> None:
        img = self._current_rendered_image()
        if img.isNull():
            QtWidgets.QMessageBox.information(self, "Nothing to Export", "Select a non-empty frame or module first.")
            return
        mode = self.view_combo.currentText().lower()
        row = self.item_list.currentRow()
        default_name = f"{self._current_archive.lstrip('/')}_{self._current_entry:02d}_{mode}_{row:03d}.png"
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
