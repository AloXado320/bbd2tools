from __future__ import annotations

import json
import os
import re
from typing import Any

from Qt import QtCore, QtGui, QtWidgets

from src.sprite_loader import BSprite, detect_alpha_map_index, is_valid_bsprite
from src.string_codec import StringArchiveModel, StringBank
from src.ui.ui_images import ImagePreviewWidget


_HEX_TAG_RE = re.compile(r"<HEX:([0-9A-Fa-f]{2})>")
FONT_GLYPH_MAP_CANDIDATES = (15, 14, 13, 12)
PRIMARY_FONT_ENTRIES = (1, 2, 3)


def _render_bbd2_glyph(sprite: BSprite, glyph_idx: int, palette_idx: int, src_mode: str) -> QtGui.QImage:
    if glyph_idx < 0 or glyph_idx >= 255:
        return QtGui.QImage()
    if src_mode == "fmods":
        return sprite.render_fmod_by_index(glyph_idx, palette_idx)
    if src_mode == "modules":
        return sprite.get_module_image(glyph_idx, palette_idx)
    return sprite.render_frame(glyph_idx, palette_idx, preserve_origin=False)


def _render_bbd2_text(
    text: str,
    sprite: BSprite | None,
    glyph_map: bytes,
    base_pal: int = 0,
    max_width: int = 0,
) -> QtGui.QImage:
    """Render a BBD2 string (with \\n and <HEX:XX> tags) into a QImage using a BSprite font."""
    if sprite is None or not glyph_map or not text:
        return QtGui.QImage()

    src_mode = "fmods" if (len(sprite.fmod_id) > 1 and len(sprite.frame_fmod_count) <= 2) else "frames"
    num_pals = max(1, sprite.num_palettes)
    cur_pal = max(0, min(base_pal, num_pals - 1))

    # Convert text + <HEX:XX> tags into raw byte stream for accurate control-code handling
    raw = bytearray()
    pos = 0
    for m in _HEX_TAG_RE.finditer(text):
        if m.start() > pos:
            for ch in text[pos : m.start()]:
                cp = ord(ch)
                if cp >= 1040:
                    cp -= 816
                raw.append(cp & 0xFF)
        raw.append(int(m.group(1), 16))
        pos = m.end()
    if pos < len(text):
        for ch in text[pos:]:
            cp = ord(ch)
            if cp >= 1040:
                cp -= 816
            raw.append(cp & 0xFF)

    glyph_cache: dict[tuple[int, int], QtGui.QImage] = {}

    def get_img(g_idx: int, pal: int) -> QtGui.QImage:
        key = (g_idx, pal)
        img = glyph_cache.get(key)
        if img is None:
            img = _render_bbd2_glyph(sprite, g_idx, pal, src_mode)
            glyph_cache[key] = img
        return img

    lines: list[list[tuple[QtGui.QImage | None, int]]] = [[]]
    cur_line_w = 0
    space_w = 5
    spacing = 1
    line_h = 10

    i = 0
    n = len(raw)
    while i < n:
        b = raw[i]
        i += 1
        if b == 10:  # '\n'
            lines.append([])
            cur_line_w = 0
            continue
        if b == 1 and i < n:  # Palette switch
            p = raw[i]
            i += 1
            cur_pal = base_pal if p == 255 else max(0, min(p, num_pals - 1))
            continue
        if b == 2 and i < n:  # Extended control byte
            i += 1
            continue

        if b < len(glyph_map):
            img = get_img(glyph_map[b], cur_pal)
        else:
            img = QtGui.QImage()

        adv = (img.width() + spacing) if not img.isNull() else space_w
        if not img.isNull():
            line_h = max(line_h, img.height())

        if max_width > 0 and cur_line_w > 0 and cur_line_w + adv > max_width:
            lines.append([])
            cur_line_w = 0
        lines[-1].append((None if img.isNull() else img, adv))
        cur_line_w += adv

    pad = 8
    content_w = max((sum(adv for _, adv in ln) for ln in lines), default=1)
    box_w = max(max_width, content_w) if max_width > 0 else content_w
    total_w = max(1, box_w + pad * 2)
    total_h = max(1, len(lines) * (line_h + 2) + pad * 2)

    canvas = QtGui.QImage(total_w, total_h, QtGui.QImage.Format_ARGB32)
    canvas.fill(0x00000000)
    painter = QtGui.QPainter(canvas)
    if max_width > 0:
        painter.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 65), 1, QtCore.Qt.DashLine))
        painter.drawRect(pad - 2, pad - 2, max_width + 3, len(lines) * (line_h + 2) + 3)

    y = pad
    for ln in lines:
        x = pad
        for img, adv in ln:
            if img is not None:
                painter.drawImage(x, y, img)
            x += adv
        y += line_h + 2
    painter.end()
    return canvas


class StringTableModel(QtCore.QAbstractTableModel):
    """Virtualized table model for fast bank switching and filtering on large /s pools."""

    string_edited = QtCore.Signal()

    def __init__(self, parent: QtCore.QObject | None = None) -> None:
        super().__init__(parent)
        self._strings: list[str] = []
        self._visible_indices: list[int] = []
        self._filter_needle: str = ""

    def set_strings(self, strings: list[str], filter_text: str = "") -> None:
        self.beginResetModel()
        self._strings = strings
        self._filter_needle = filter_text.strip().lower()
        self._rebuild_visible_indices()
        self.endResetModel()

    def set_filter(self, filter_text: str) -> None:
        needle = filter_text.strip().lower()
        if needle == self._filter_needle:
            return
        self.beginResetModel()
        self._filter_needle = needle
        self._rebuild_visible_indices()
        self.endResetModel()

    def _rebuild_visible_indices(self) -> None:
        if not self._filter_needle:
            self._visible_indices = list(range(len(self._strings)))
            return
        needle = self._filter_needle
        self._visible_indices = [
            idx
            for idx, text in enumerate(self._strings)
            if needle in str(idx) or needle in text.lower()
        ]

    def real_index(self, view_row: int) -> int:
        if 0 <= view_row < len(self._visible_indices):
            return self._visible_indices[view_row]
        return -1

    def notify_string_updated(self, view_row: int) -> None:
        if 0 <= view_row < len(self._visible_indices):
            idx = self.index(view_row, 1)
            self.dataChanged.emit(idx, idx, [QtCore.Qt.DisplayRole])

    def rowCount(self, parent: QtCore.QModelIndex | None = None) -> int:
        if parent is not None and parent.isValid():
            return 0
        return len(self._visible_indices)

    def columnCount(self, parent: QtCore.QModelIndex | None = None) -> int:
        if parent is not None and parent.isValid():
            return 0
        return 2

    def headerData(
        self,
        section: int,
        orientation: QtCore.Qt.Orientation,
        role: int = QtCore.Qt.DisplayRole,
    ):
        if role != QtCore.Qt.DisplayRole:
            return None
        if orientation == QtCore.Qt.Horizontal:
            return "Index" if section == 0 else "Text (UTF-8 + <HEX:XX> tags)"
        return None

    def flags(self, index: QtCore.QModelIndex):
        if not index.isValid():
            return QtCore.Qt.NoItemFlags
        return QtCore.Qt.ItemIsEnabled | QtCore.Qt.ItemIsSelectable

    def data(self, index: QtCore.QModelIndex, role: int = QtCore.Qt.DisplayRole):
        if not index.isValid():
            return None
        row = index.row()
        if not (0 <= row < len(self._visible_indices)):
            return None

        real_idx = self._visible_indices[row]
        col = index.column()

        if role == QtCore.Qt.DisplayRole:
            if col == 0:
                return f"{real_idx:03d}"
            return self._strings[real_idx].replace("\n", " / ")
        if role == QtCore.Qt.EditRole and col == 1:
            return self._strings[real_idx]
        if role == QtCore.Qt.TextAlignmentRole and col == 0:
            return QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter
        return None

    def setData(self, index: QtCore.QModelIndex, value, role: int = QtCore.Qt.EditRole) -> bool:
        if role != QtCore.Qt.EditRole or not index.isValid() or index.column() != 1:
            return False
        row = index.row()
        if not (0 <= row < len(self._visible_indices)):
            return False

        real_idx = self._visible_indices[row]
        new_text = str(value)
        if self._strings[real_idx] == new_text:
            return False

        self._strings[real_idx] = new_text
        self.dataChanged.emit(index, index)
        self.string_edited.emit()
        return True


class StringEditorTab(QtWidgets.QWidget):
    """Independent tab for searching, editing, and importing/exporting single or multi-language /s strings."""

    modified = QtCore.Signal()
    status_message = QtCore.Signal(str)

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.string_model: StringArchiveModel | None = None
        self._archive_buffers: dict[str, list[bytes]] = {}
        self._glyph_map: bytes = b""
        self._font_sprite: BSprite | None = None
        self._cur_view_row: int = -1
        self._cur_real_idx: int = -1
        self._updating_editor: bool = False
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)

        bar = QtWidgets.QHBoxLayout()
        bar.setSpacing(4)

        bar.addWidget(QtWidgets.QLabel("Bank:"))
        self.bank_combo = QtWidgets.QComboBox()
        self.bank_combo.setMinimumWidth(190)
        self.bank_combo.currentIndexChanged.connect(self._on_bank_changed)
        bar.addWidget(self.bank_combo)

        bar.addWidget(QtWidgets.QLabel("Filter:"))
        self.filter_edit = QtWidgets.QLineEdit()
        self.filter_edit.setPlaceholderText("Search text or index...")
        self.filter_edit.textChanged.connect(self._filter_table)
        bar.addWidget(self.filter_edit, 1)

        btn_import = QtWidgets.QPushButton("Import JSON...")
        btn_import.clicked.connect(self.action_import_json)
        bar.addWidget(btn_import)

        btn_export = QtWidgets.QPushButton("Export JSON...")
        btn_export.clicked.connect(self.action_export_json)
        bar.addWidget(btn_export)

        layout.addLayout(bar)

        splitter = QtWidgets.QSplitter(QtCore.Qt.Horizontal)

        self._table_model = StringTableModel(self)
        self._table_model.string_edited.connect(self.modified.emit)

        self.table = QtWidgets.QTableView()
        self.table.setModel(self._table_model)
        self.table.setWordWrap(False)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)

        # Fixed row height and fixed Index column prevent O(N^2) layout freezes
        v_hdr = self.table.verticalHeader()
        v_hdr.setVisible(False)
        v_hdr.setSectionResizeMode(QtWidgets.QHeaderView.Fixed)
        v_hdr.setDefaultSectionSize(22)

        h_hdr = self.table.horizontalHeader()
        h_hdr.setSectionResizeMode(0, QtWidgets.QHeaderView.Fixed)
        h_hdr.setSectionResizeMode(1, QtWidgets.QHeaderView.Stretch)
        self.table.setColumnWidth(0, 52)
        self.table.selectionModel().currentRowChanged.connect(self._on_row_changed)
        splitter.addWidget(self.table)

        # Right pane: multiline text editor + live bitmap font preview
        right = QtWidgets.QWidget()
        r_lay = QtWidgets.QVBoxLayout(right)
        r_lay.setContentsMargins(2, 0, 0, 0)
        r_lay.setSpacing(4)

        self.lbl_entry = QtWidgets.QLabel("Entry: None")
        r_lay.addWidget(self.lbl_entry)

        self.text_edit = QtWidgets.QPlainTextEdit()
        self.text_edit.setMaximumHeight(140)
        self.text_edit.setPlaceholderText("Select a string row to edit (UTF-8 + <HEX:XX> tags)...")
        self.text_edit.textChanged.connect(self._on_text_edited)
        r_lay.addWidget(self.text_edit)

        pbar = QtWidgets.QHBoxLayout()
        pbar.setSpacing(4)

        pbar.addWidget(QtWidgets.QLabel("Font:"))
        self.font_combo = QtWidgets.QComboBox()
        self.font_combo.setMinimumWidth(120)
        self.font_combo.currentIndexChanged.connect(self._on_font_changed)
        pbar.addWidget(self.font_combo)

        pbar.addWidget(QtWidgets.QLabel("Pal:"))
        self.pal_spin = QtWidgets.QSpinBox()
        self.pal_spin.setRange(0, 0)
        self.pal_spin.valueChanged.connect(self._refresh_preview)
        pbar.addWidget(self.pal_spin)

        pbar.addWidget(QtWidgets.QLabel("Scale:"))
        self.scale_combo = QtWidgets.QComboBox()
        for f in (1, 2, 3, 4):
            self.scale_combo.addItem(f"{f}x", f)
        self.scale_combo.setCurrentIndex(1)
        self.scale_combo.currentIndexChanged.connect(self._on_scale_changed)
        pbar.addWidget(self.scale_combo)

        pbar.addWidget(QtWidgets.QLabel("Wrap:"))
        self.wrap_spin = QtWidgets.QSpinBox()
        self.wrap_spin.setRange(0, 480)
        self.wrap_spin.setValue(216)
        self.wrap_spin.setSuffix(" px")
        self.wrap_spin.setSpecialValueText("Off")
        self.wrap_spin.valueChanged.connect(self._refresh_preview)
        pbar.addWidget(self.wrap_spin)

        r_lay.addLayout(pbar)

        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(False)
        scroll.setAlignment(QtCore.Qt.AlignCenter)
        self.preview = ImagePreviewWidget()
        self.preview.set_scale(2)
        scroll.setWidget(self.preview)
        r_lay.addWidget(scroll, 1)

        splitter.addWidget(right)
        splitter.setSizes([340, 480])
        layout.addWidget(splitter, 1)

    def load_font_archives(self, buffers: dict[str, list[bytes]], class_profile: Any | None = None) -> None:
        self._archive_buffers = buffers
        self._glyph_map = b""
        self._font_sprite = None

        d1_name = ""
        df_name = ""
        for name in buffers.keys():
            low = name.lstrip("/").lower()
            if low == "d1":
                d1_name = name
            elif low == "df":
                df_name = name

        self.font_combo.blockSignals(True)
        self.font_combo.clear()

        if df_name:
            for idx, blob in enumerate(buffers[df_name]):
                if blob and is_valid_bsprite(blob):
                    self.font_combo.addItem(f"/dF[{idx:02d}] Font", (df_name, idx))

        if d1_name:
            entries = buffers[d1_name]
            prof_glyph = getattr(class_profile, "glyph_map_entry", None) if class_profile is not None else None
            candidates = ([int(prof_glyph)] if prof_glyph is not None else []) + [
                c for c in FONT_GLYPH_MAP_CANDIDATES if c != prof_glyph
            ]
            for cand_idx in candidates:
                if len(entries) > cand_idx and entries[cand_idx] and not is_valid_bsprite(entries[cand_idx]):
                    self._glyph_map = entries[cand_idx]
                    break

            prof_fonts = list(getattr(class_profile, "font_entries", ()) or ()) if class_profile is not None else []
            priority = list(dict.fromkeys([int(i) for i in prof_fonts] + list(PRIMARY_FONT_ENTRIES)))
            for idx in priority:
                if idx < len(entries) and entries[idx] and is_valid_bsprite(entries[idx]):
                    role = "Primary" if idx == 2 else ("Secondary" if idx == 3 else f"#{idx:02d}")
                    self.font_combo.addItem(f"d1[{idx}] {role}", (d1_name, idx))

        self.font_combo.blockSignals(False)
        self._on_font_changed(0)

    def load_model(self, model: StringArchiveModel | None) -> None:
        self.string_model = model
        self.bank_combo.blockSignals(True)
        self.bank_combo.clear()

        if model is not None:
            for bank in model.banks:
                slot = (
                    f"/s[{bank.pool_entry_index:02d}+{bank.index_entry_index:02d}]"
                    if bank.index_entry_index is not None
                    else f"/s[{bank.pool_entry_index:02d}]"
                )
                prev = f" ({bank.preview})" if bank.preview else ""
                label = f"B{bank.bank_index} {slot} [{len(bank.strings)}]{prev}"
                self.bank_combo.addItem(label, bank.bank_index)

        self.bank_combo.blockSignals(False)
        self._refresh_table()

    def _current_bank(self) -> StringBank | None:
        if self.string_model is None or not self.string_model.banks or self.bank_combo.count() == 0:
            return None
        idx = int(self.bank_combo.currentData())
        if 0 <= idx < len(self.string_model.banks):
            return self.string_model.banks[idx]
        return None

    def _on_bank_changed(self, _: int) -> None:
        self._refresh_table()

    def _refresh_table(self) -> None:
        bank = self._current_bank()
        strings = bank.strings if bank is not None else []
        self._table_model.set_strings(strings, self.filter_edit.text())
        self.table.scrollToTop()
        if self._table_model.rowCount() > 0:
            self.table.selectRow(0)
            self._show_row(0)
        else:
            self._show_row(-1)

    def _filter_table(self, query: str) -> None:
        self._table_model.set_filter(query)
        if self._table_model.rowCount() > 0:
            self.table.selectRow(0)
            self._show_row(0)
        else:
            self._show_row(-1)

    def _on_row_changed(self, current: QtCore.QModelIndex, _prev: QtCore.QModelIndex) -> None:
        self._show_row(current.row() if current.isValid() else -1)

    def _show_row(self, view_row: int) -> None:
        self._updating_editor = True
        bank = self._current_bank()
        real_idx = self._table_model.real_index(view_row)
        self._cur_view_row = view_row
        self._cur_real_idx = real_idx

        if bank is None or not (0 <= real_idx < len(bank.strings)):
            self.lbl_entry.setText("Entry: None")
            self.text_edit.setPlainText("")
            self.preview.set_image(QtGui.QImage())
            self._updating_editor = False
            return

        txt = bank.strings[real_idx]
        self.lbl_entry.setText(f"Entry #{real_idx:03d} ({len(txt.encode('utf-8'))} bytes)")
        self.text_edit.setPlainText(txt)
        self._updating_editor = False
        self._refresh_preview()

    def _on_text_edited(self) -> None:
        if self._updating_editor:
            return
        bank = self._current_bank()
        real_idx = self._cur_real_idx
        if bank is None or not (0 <= real_idx < len(bank.strings)):
            return
        new_txt = self.text_edit.toPlainText()
        if bank.strings[real_idx] != new_txt:
            bank.strings[real_idx] = new_txt
            self.lbl_entry.setText(f"Entry #{real_idx:03d} ({len(new_txt.encode('utf-8'))} bytes)")
            self._table_model.notify_string_updated(self._cur_view_row)
            self.modified.emit()
        self._refresh_preview()

    def _on_font_changed(self, _: int = 0) -> None:
        if self.font_combo.count() == 0:
            self._font_sprite = None
            self.pal_spin.setRange(0, 0)
            self._refresh_preview()
            return
        arch_name, entry_idx = self.font_combo.currentData()
        entries = self._archive_buffers.get(arch_name, [])
        try:
            sp = BSprite(entries[entry_idx])
            alpha_idx = detect_alpha_map_index(arch_name, entries, entry_idx, sp)
            if alpha_idx is not None:
                sp.set_alpha_map(entries[alpha_idx])
            self._font_sprite = sp
            self.pal_spin.blockSignals(True)
            self.pal_spin.setRange(0, max(0, sp.num_palettes - 1))
            self.pal_spin.blockSignals(False)
        except Exception:
            self._font_sprite = None
        self._refresh_preview()

    def _on_scale_changed(self, _: int) -> None:
        self.preview.set_scale(int(self.scale_combo.currentData()))

    def _refresh_preview(self, *_) -> None:
        bank = self._current_bank()
        if bank is None or not (0 <= self._cur_real_idx < len(bank.strings)):
            self.preview.set_image(QtGui.QImage())
            return
        img = _render_bbd2_text(
            bank.strings[self._cur_real_idx],
            self._font_sprite,
            self._glyph_map,
            base_pal=self.pal_spin.value(),
            max_width=self.wrap_spin.value(),
        )
        self.preview.set_image(img)

    def action_export_json(self) -> None:
        bank = self._current_bank()
        if bank is None:
            QtWidgets.QMessageBox.information(self, "No Strings Loaded", "Open a JAR file first.")
            return
        default_name = f"strings_bank{bank.bank_index}_s{bank.pool_entry_index:02d}.json"
        out_path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Export Strings JSON", default_name, "JSON Files (*.json)")
        if not out_path:
            return
        try:
            with open(out_path, "w", encoding="utf-8") as f:
                json.dump(bank.strings, f, ensure_ascii=False, indent=2)
            self.status_message.emit(f"Exported {len(bank.strings)} strings (Bank {bank.bank_index}) to '{out_path}'.")
        except Exception as exc:
            QtWidgets.QMessageBox.critical(self, "Export Strings Error", str(exc))

    def action_import_json(self) -> None:
        bank = self._current_bank()
        if bank is None:
            QtWidgets.QMessageBox.information(self, "No Strings Loaded", "Open a JAR file first.")
            return
        in_path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Import Strings JSON", "", "JSON Files (*.json);;All Files (*)"
        )
        if not in_path:
            return
        try:
            with open(in_path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if not isinstance(loaded, list) or not all(isinstance(s, str) for s in loaded):
                raise ValueError("Invalid strings JSON: expected an array of strings.")
            bank.strings = loaded
            self._refresh_table()
            self.modified.emit()
            self.status_message.emit(
                f"Imported {len(loaded)} strings into Bank {bank.bank_index} from '{os.path.basename(in_path)}'."
            )
        except Exception as exc:
            QtWidgets.QMessageBox.critical(self, "Import Strings Error", str(exc))
