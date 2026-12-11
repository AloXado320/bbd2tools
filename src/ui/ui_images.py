from __future__ import annotations

import os
import re

from Qt import QtCore, QtGui, QtWidgets

from src.jar_io import JarSession


PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
BG_RE = re.compile(r"^bg0(\d+)$", re.IGNORECASE)
PORTRAIT_RE = re.compile(r"^h(\d+)$", re.IGNORECASE)


def describe_root_png(jar_path: str) -> str:
    """Identify known Block Breaker Deluxe 2 standalone PNG files."""
    name = jar_path.lstrip("/")
    low = name.lower()
    m_bg = BG_RE.match(low)
    if m_bg:
        return f"World {m_bg.group(1)} Background"
    m_h = PORTRAIT_RE.match(low)
    if m_h:
        return f"Story Portrait #{m_h.group(1)}"
    if low == "m":
        return "World Map Background"
    if low == "sp":
        return "Title / Splash Screen"
    if low in ("lg", "logo"):
        return "Gameloft Logo"
    if low == "bgs":
        return "Shop Background"
    if "icon" in low:
        return "MIDlet App Icon"
    return "Standalone PNG"


class ImagePreviewWidget(QtWidgets.QWidget):
    """Checkerboard canvas for previewing standalone JAR PNG images."""

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._image: QtGui.QImage = QtGui.QImage()
        self._scale: int = 1
        self.setMinimumSize(240, 240)

    def set_image(self, img: QtGui.QImage) -> None:
        self._image = img
        self._update_bounds()
        self.update()

    def set_scale(self, factor: int) -> None:
        self._scale = max(1, min(6, factor))
        self._update_bounds()
        self.update()

    def _update_bounds(self) -> None:
        if self._image.isNull():
            self.setMinimumSize(240, 240)
            self.resize(240, 240)
            return
        w = max(240, self._image.width() * self._scale + 24)
        h = max(240, self._image.height() * self._scale + 24)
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
            painter.drawText(self.rect(), QtCore.Qt.AlignCenter, "Select a PNG image to preview")
            return

        dw = self._image.width() * self._scale
        dh = self._image.height() * self._scale
        ox = (self.width() - dw) // 2
        oy = (self.height() - dh) // 2

        pm = QtGui.QPixmap.fromImage(self._image)
        painter.drawPixmap(ox, oy, dw, dh, pm)
        painter.setPen(QtGui.QPen(QtGui.QColor("#5C677A"), 1, QtCore.Qt.DashLine))
        painter.drawRect(ox, oy, dw, dh)


class RootImagesTab(QtWidgets.QWidget):
    """Viewer and replacer for standalone PNG files stored directly in the JAR (/bg0X, /h0..h6, /m, /sp)."""

    image_modified = QtCore.Signal(str)  # Emits jar filename when replaced
    status_message = QtCore.Signal(str)

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._jar_session: JarSession | None = None
        self._png_names: list[str] = []
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)

        bar = QtWidgets.QHBoxLayout()
        bar.setSpacing(4)

        bar.addWidget(QtWidgets.QLabel("Filter:"))
        self.filter_edit = QtWidgets.QLineEdit()
        self.filter_edit.setPlaceholderText("Filter by name or role...")
        self.filter_edit.textChanged.connect(self._filter_table)
        bar.addWidget(self.filter_edit, 1)

        bar.addWidget(QtWidgets.QLabel("Scale:"))
        self.scale_combo = QtWidgets.QComboBox()
        for f in (1, 2, 3, 4):
            self.scale_combo.addItem(f"{f}x", f)
        self.scale_combo.currentIndexChanged.connect(self._on_scale_changed)
        bar.addWidget(self.scale_combo)

        btn_replace = QtWidgets.QPushButton("Replace PNG...")
        btn_replace.clicked.connect(self.action_replace_png)
        bar.addWidget(btn_replace)

        btn_export = QtWidgets.QPushButton("Export PNG...")
        btn_export.clicked.connect(self.action_export_png)
        bar.addWidget(btn_export)

        btn_export_all = QtWidgets.QPushButton("Export All...")
        btn_export_all.clicked.connect(self.action_export_all)
        bar.addWidget(btn_export_all)

        layout.addLayout(bar)

        splitter = QtWidgets.QSplitter(QtCore.Qt.Horizontal)

        self.table = QtWidgets.QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["File", "Role", "Size (px)", "Bytes"])
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QtWidgets.QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeToContents)
        self.table.currentCellChanged.connect(self._on_row_changed)
        splitter.addWidget(self.table)

        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(False)
        scroll.setAlignment(QtCore.Qt.AlignCenter)
        self.preview = ImagePreviewWidget()
        scroll.setWidget(self.preview)
        splitter.addWidget(scroll)

        splitter.setSizes([370, 410])
        layout.addWidget(splitter, 1)

    def load_jar(self, session: JarSession | None) -> None:
        self._jar_session = session
        self._png_names.clear()

        if session is not None:
            for name in session.list_files():
                raw = session.read_file(name)
                if raw.startswith(PNG_SIGNATURE):
                    self._png_names.append(name)

        self._populate_table()

    def _populate_table(self) -> None:
        self.table.blockSignals(True)
        self.table.setRowCount(len(self._png_names))

        for row, name in enumerate(self._png_names):
            raw = self._jar_session.read_file(name) if self._jar_session else b""
            img = QtGui.QImage.fromData(raw, "PNG")
            dims = f"{img.width()}x{img.height()}" if not img.isNull() else "?"
            self.table.setItem(row, 0, QtWidgets.QTableWidgetItem(name))
            self.table.setItem(row, 1, QtWidgets.QTableWidgetItem(describe_root_png(name)))
            self.table.setItem(row, 2, QtWidgets.QTableWidgetItem(dims))
            self.table.setItem(row, 3, QtWidgets.QTableWidgetItem(str(len(raw))))

        self.table.blockSignals(False)
        self._filter_table(self.filter_edit.text())

        if self.table.rowCount() > 0:
            self.table.selectRow(0)
            self._show_row_preview(0)
        else:
            self.preview.set_image(QtGui.QImage())

    def _filter_table(self, query: str) -> None:
        needle = query.strip().lower()
        for row in range(self.table.rowCount()):
            if not needle:
                self.table.setRowHidden(row, False)
                continue
            name_txt = self.table.item(row, 0).text().lower()
            role_txt = self.table.item(row, 1).text().lower()
            self.table.setRowHidden(row, (needle not in name_txt) and (needle not in role_txt))

    def _on_scale_changed(self, _: int) -> None:
        self.preview.set_scale(int(self.scale_combo.currentData()))

    def _on_row_changed(self, current_row: int, _: int, __: int, ___: int) -> None:
        self._show_row_preview(current_row)

    def _show_row_preview(self, row: int) -> None:
        if self._jar_session is None or not (0 <= row < len(self._png_names)):
            self.preview.set_image(QtGui.QImage())
            return
        raw = self._jar_session.read_file(self._png_names[row])
        self.preview.set_image(QtGui.QImage.fromData(raw, "PNG"))

    def action_replace_png(self) -> None:
        row = self.table.currentRow()
        if self._jar_session is None or not (0 <= row < len(self._png_names)):
            QtWidgets.QMessageBox.information(self, "Select Image", "Select a PNG row first.")
            return

        jar_name = self._png_names[row]
        in_path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, f"Replace '{jar_name}' with PNG", "", "PNG Images (*.png);;All Files (*)"
        )
        if not in_path:
            return

        try:
            with open(in_path, "rb") as f:
                new_bytes = f.read()
            if not new_bytes.startswith(PNG_SIGNATURE):
                raise ValueError("Selected file is not a valid PNG image.")

            new_img = QtGui.QImage.fromData(new_bytes, "PNG")
            if new_img.isNull():
                raise ValueError("Could not decode PNG image.")

            old_img = QtGui.QImage.fromData(self._jar_session.read_file(jar_name), "PNG")
            if not old_img.isNull() and (new_img.width() != old_img.width() or new_img.height() != old_img.height()):
                reply = QtWidgets.QMessageBox.question(
                    self,
                    "Dimension Mismatch",
                    f"Original '{jar_name}' is {old_img.width()}x{old_img.height()} px, "
                    f"but the new PNG is {new_img.width()}x{new_img.height()} px.\n\n"
                    "Replace anyway?",
                    QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
                )
                if reply != QtWidgets.QMessageBox.Yes:
                    return

            self._jar_session.write_file(jar_name, new_bytes)
            self.table.item(row, 2).setText(f"{new_img.width()}x{new_img.height()}")
            self.table.item(row, 3).setText(str(len(new_bytes)))
            self.preview.set_image(new_img)

            self.image_modified.emit(jar_name)
            self.status_message.emit(
                f"Replaced '{jar_name}' ({new_img.width()}x{new_img.height()}, {len(new_bytes)} bytes)."
            )
        except Exception as exc:
            QtWidgets.QMessageBox.critical(self, "Replace PNG Error", str(exc))

    def action_export_png(self) -> None:
        row = self.table.currentRow()
        if self._jar_session is None or not (0 <= row < len(self._png_names)):
            return

        jar_name = self._png_names[row]
        base = os.path.basename(jar_name)
        default_name = base if base.lower().endswith(".png") else f"{base}.png"
        out_path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Export PNG", default_name, "PNG Images (*.png)")
        if not out_path:
            return

        raw = self._jar_session.read_file(jar_name)
        with open(out_path, "wb") as f:
            f.write(raw)
        self.status_message.emit(f"Exported '{jar_name}' to '{out_path}'.")

    def action_export_all(self) -> None:
        if self._jar_session is None or not self._png_names:
            QtWidgets.QMessageBox.information(self, "No Images", "Open a JAR file first.")
            return

        out_dir = QtWidgets.QFileDialog.getExistingDirectory(self, "Export All JAR PNGs To Folder")
        if not out_dir:
            return

        for name in self._png_names:
            rel = name.lstrip("/")
            if not rel.lower().endswith(".png"):
                rel += ".png"
            target = os.path.join(out_dir, rel)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "wb") as f:
                f.write(self._jar_session.read_file(name))

        self.status_message.emit(f"Exported {len(self._png_names)} PNGs to '{out_dir}'.")
