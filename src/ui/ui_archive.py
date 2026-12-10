from __future__ import annotations

from Qt import QtCore, QtWidgets

from parser import detect_extension


class ArchiveManagerTab(QtWidgets.QWidget):
    """Independent tab for inspecting, exporting, and replacing container archive entries."""

    modified = QtCore.Signal()
    archive_entry_replaced = QtCore.Signal(str, int)  # (archive_name, entry_index)
    status_message = QtCore.Signal(str)

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.archive_buffers: dict[str, list[bytes]] = {}
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)

        bar = QtWidgets.QHBoxLayout()
        bar.setSpacing(4)
        bar.addWidget(QtWidgets.QLabel("Archive:"))

        self.archive_combo = QtWidgets.QComboBox()
        self.archive_combo.setMinimumWidth(140)
        self.archive_combo.currentTextChanged.connect(self._populate_table)
        bar.addWidget(self.archive_combo)

        btn_replace = QtWidgets.QPushButton("Replace Entry...")
        btn_replace.clicked.connect(self.action_replace_entry)
        bar.addWidget(btn_replace)

        btn_export = QtWidgets.QPushButton("Export Entry...")
        btn_export.clicked.connect(self.action_export_entry)
        bar.addWidget(btn_export)

        bar.addStretch(1)
        layout.addLayout(bar)

        self.table = QtWidgets.QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Index", "Type", "Size (Bytes)", "Status"])
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.Stretch)
        layout.addWidget(self.table)

    def load_archives(self, buffers: dict[str, list[bytes]]) -> None:
        self.archive_buffers = buffers
        self.archive_combo.blockSignals(True)
        self.archive_combo.clear()
        for name in buffers.keys():
            self.archive_combo.addItem(name)
        self.archive_combo.blockSignals(False)

        if self.archive_combo.count() > 0:
            self._populate_table(self.archive_combo.currentText())
        else:
            self.table.setRowCount(0)

    def _populate_table(self, archive_name: str) -> None:
        payloads = self.archive_buffers.get(archive_name, [])
        self.table.setRowCount(len(payloads))
        for idx, blob in enumerate(payloads):
            size = len(blob)
            ext = ".empty" if size == 0 else detect_extension(blob)
            status = "Empty placeholder (keep)" if size == 0 else "Active"
            self.table.setItem(idx, 0, QtWidgets.QTableWidgetItem(f"{idx:02d}"))
            self.table.setItem(idx, 1, QtWidgets.QTableWidgetItem(ext))
            self.table.setItem(idx, 2, QtWidgets.QTableWidgetItem(str(size)))
            self.table.setItem(idx, 3, QtWidgets.QTableWidgetItem(status))

    def action_replace_entry(self) -> None:
        archive_name = self.archive_combo.currentText()
        row = self.table.currentRow()
        if not archive_name or row < 0:
            QtWidgets.QMessageBox.information(self, "Select Entry", "Select an archive and entry row first.")
            return

        in_path, _ = QtWidgets.QFileDialog.getOpenFileName(self, f"Replace {archive_name}[{row:02d}]", "", "All Files (*)")
        if not in_path:
            return

        try:
            with open(in_path, "rb") as f:
                new_data = f.read()
            self.archive_buffers[archive_name][row] = new_data
            self._populate_table(archive_name)
            self.modified.emit()
            self.archive_entry_replaced.emit(archive_name, row)
            self.status_message.emit(f"Replaced '{archive_name}' entry {row:02d} ({len(new_data)} bytes).")
        except Exception as exc:
            QtWidgets.QMessageBox.critical(self, "Replace Entry Error", str(exc))

    def action_export_entry(self) -> None:
        archive_name = self.archive_combo.currentText()
        row = self.table.currentRow()
        if not archive_name or row < 0:
            return

        blob = self.archive_buffers[archive_name][row]
        ext = ".empty" if len(blob) == 0 else detect_extension(blob)
        default_name = f"{archive_name.lstrip('/')}_entry_{row:02d}{ext}"
        out_path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Export Entry", default_name, "All Files (*)")
        if not out_path:
            return

        with open(out_path, "wb") as f:
            f.write(blob)
        self.status_message.emit(f"Exported '{default_name}' ({len(blob)} bytes).")
