from __future__ import annotations

import json
import os

from Qt import QtCore, QtWidgets


class StringEditorTab(QtWidgets.QWidget):
    """Independent tab for searching, editing, and importing/exporting /s strings."""

    modified = QtCore.Signal()
    status_message = QtCore.Signal(str)

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.strings_list: list[str] = []
        self.has_index_table: bool = False
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)

        bar = QtWidgets.QHBoxLayout()
        bar.setSpacing(4)
        bar.addWidget(QtWidgets.QLabel("Filter:"))

        self.filter_edit = QtWidgets.QLineEdit()
        self.filter_edit.setPlaceholderText("Search text or index...")
        self.filter_edit.textChanged.connect(self._filter_table)
        bar.addWidget(self.filter_edit)

        btn_import = QtWidgets.QPushButton("Import JSON...")
        btn_import.clicked.connect(self.action_import_json)
        bar.addWidget(btn_import)

        btn_export = QtWidgets.QPushButton("Export JSON...")
        btn_export.clicked.connect(self.action_export_json)
        bar.addWidget(btn_export)

        layout.addLayout(bar)

        self.table = QtWidgets.QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["Index", "Text (UTF-8 + <HEX:XX> tags)"])
        self.table.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QtWidgets.QHeaderView.Stretch)
        self.table.itemChanged.connect(self._on_cell_edited)
        layout.addWidget(self.table)

    def load_strings(self, strings: list[str], has_index_table: bool) -> None:
        self.strings_list = list(strings)
        self.has_index_table = has_index_table
        self._refresh_table()

    def _refresh_table(self) -> None:
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.strings_list))
        for idx, text in enumerate(self.strings_list):
            idx_item = QtWidgets.QTableWidgetItem(str(idx))
            idx_item.setFlags(idx_item.flags() & ~QtCore.Qt.ItemIsEditable)
            txt_item = QtWidgets.QTableWidgetItem(text)
            self.table.setItem(idx, 0, idx_item)
            self.table.setItem(idx, 1, txt_item)
        self.table.blockSignals(False)
        self._filter_table(self.filter_edit.text())

    def _filter_table(self, query: str) -> None:
        needle = query.strip().lower()
        for row in range(self.table.rowCount()):
            if not needle:
                self.table.setRowHidden(row, False)
                continue
            idx_txt = self.table.item(row, 0).text().lower()
            val_txt = self.table.item(row, 1).text().lower()
            self.table.setRowHidden(row, (needle not in idx_txt) and (needle not in val_txt))

    def _on_cell_edited(self, item: QtWidgets.QTableWidgetItem) -> None:
        if item.column() != 1:
            return
        row = item.row()
        if 0 <= row < len(self.strings_list):
            self.strings_list[row] = item.text()
            self.modified.emit()

    def action_export_json(self) -> None:
        if not self.strings_list:
            QtWidgets.QMessageBox.information(self, "No Strings Loaded", "Open a JAR file first.")
            return
        out_path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Export Strings JSON", "strings.json", "JSON Files (*.json)")
        if not out_path:
            return
        try:
            with open(out_path, "w", encoding="utf-8") as f:
                json.dump(self.strings_list, f, ensure_ascii=False, indent=2)
            self.status_message.emit(f"Exported {len(self.strings_list)} strings to '{out_path}'.")
        except Exception as exc:
            QtWidgets.QMessageBox.critical(self, "Export Strings Error", str(exc))

    def action_import_json(self) -> None:
        if not self.strings_list:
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
            self.strings_list = loaded
            self._refresh_table()
            self.modified.emit()
            self.status_message.emit(f"Imported {len(loaded)} strings from '{os.path.basename(in_path)}'.")
        except Exception as exc:
            QtWidgets.QMessageBox.critical(self, "Import Strings Error", str(exc))
