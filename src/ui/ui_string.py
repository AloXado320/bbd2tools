from __future__ import annotations

import json
import os

from Qt import QtCore, QtWidgets

from src.string_codec import StringArchiveModel, StringBank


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
        base = QtCore.Qt.ItemIsEnabled | QtCore.Qt.ItemIsSelectable
        if index.column() == 1:
            return base | QtCore.Qt.ItemIsEditable
        return base

    def data(self, index: QtCore.QModelIndex, role: int = QtCore.Qt.DisplayRole):
        if not index.isValid():
            return None
        row = index.row()
        if not (0 <= row < len(self._visible_indices)):
            return None

        real_idx = self._visible_indices[row]
        col = index.column()

        if role == QtCore.Qt.DisplayRole:
            return str(real_idx) if col == 0 else self._strings[real_idx]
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

        self._table_model = StringTableModel(self)
        self._table_model.string_edited.connect(self.modified.emit)

        self.table = QtWidgets.QTableView()
        self.table.setModel(self._table_model)
        self.table.setWordWrap(False)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)

        # Fixed row height and fixed Index column prevent O(N^2) layout freezes
        v_hdr = self.table.verticalHeader()
        v_hdr.setVisible(False)
        v_hdr.setSectionResizeMode(QtWidgets.QHeaderView.Fixed)
        v_hdr.setDefaultSectionSize(22)

        h_hdr = self.table.horizontalHeader()
        h_hdr.setSectionResizeMode(0, QtWidgets.QHeaderView.Fixed)
        h_hdr.setSectionResizeMode(1, QtWidgets.QHeaderView.Stretch)
        self.table.setColumnWidth(0, 60)

        layout.addWidget(self.table)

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

    def _filter_table(self, query: str) -> None:
        self._table_model.set_filter(query)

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
