from __future__ import annotations

from Qt import QtCore, QtWidgets

from parser import detect_extension
from src.level_codec import (
    CAMPAIGN_START_INDEX,
    EXTRA_MODE_OFFSETS,
    detect_l_archive_layout,
)
from src.sprite_loader import KNOWN_ALPHA_PAIRS


SND_TRACK_LABELS: dict[int, str] = {
    0: "SFX: Launch / Shoot",
    1: "SFX: Brick Hit",
    2: "SFX: Armored / Metal Hit",
    13: "BGM: Title / Main Menu",
    14: "BGM: World Map",
    15: "BGM: Shop / Upgrades",
    16: "BGM: World Theme #1 (m[w][11]=0)",
    17: "BGM: World Theme #2 (m[w][11]=1)",
    18: "BGM: World Theme #3 (m[w][11]=2)",
    19: "BGM: World Theme #4 (m[w][11]=3)",
    20: "BGM: World Theme #5 (m[w][11]=4)",
    21: "BGM: World Theme #6 (m[w][11]=5)",
    22: "BGM: World Theme #7 (m[w][11]=6)",
    23: "BGM: Boss Theme A",
    24: "BGM: Boss Theme B",
}

D1_ENTRY_LABELS: dict[int, str] = {
    2: "Font BSprite (Primary)",
    3: "Font BSprite (Secondary)",
    13: "Trig Table (Cos/Sin)",
    14: "Trig Table (Atan)",
    15: "Font Glyph Map (d.a[256])",
}

SI_ENTRY_LABELS: dict[int, str] = {
    0: "Balls, Lasers & Particles",
    6: "Rolling Bumper Sphere (t=13)",
    8: "Brick Tileset (Main)",
    9: "Brick Tileset Variant / Effect",
    10: "Brick Tileset Variant / Effect",
    11: "Brick Tileset Variant / Effect",
    12: "Falling / Crushing Block (t=12)",
    29: "Switch Bricks (beh=19)",
}


def describe_archive_entry(
    archive_name: str,
    idx: int,
    blob: bytes,
    ext: str,
    l_layout: dict[str, int] | None = None,
) -> str:
    """Return a concise in-game role or track description for an archive entry."""
    if not blob:
        return "Empty slot"

    logical = archive_name.lstrip("/").lower()

    if logical == "snd":
        if idx in SND_TRACK_LABELS:
            return SND_TRACK_LABELS[idx]
        if ext == ".mid":
            return f"BGM / MIDI Track #{idx:02d}"
        return f"SFX #{idx:02d}"

    if logical == "l":
        if idx == 0:
            return "Brick Attributes (tile -> mat/var)"
        if idx == 1:
            return "Brick, World & Shop Rules (j.bO)"
        c_end = l_layout["campaign_end"] if l_layout else 66
        ts_idx = l_layout["tileset_index"] if l_layout else 67
        sg_start = l_layout["subgrid_start"] if l_layout else 68
        ex_start = l_layout["extra_mode_start"] if l_layout else 87
        spw = l_layout["stages_per_world"] if l_layout else 8

        if CAMPAIGN_START_INDEX <= idx < c_end:
            lvl_idx = idx - CAMPAIGN_START_INDEX
            w, s = (8, 8) if (spw == 7 and lvl_idx == 56) else ((lvl_idx // spw) + 1, (lvl_idx % spw) + 1)
            return f"Campaign L{lvl_idx:02d} (W{w}-S{s})"
        if idx == ts_idx:
            return "Tileset Layout Map (/si[8])"
        if sg_start <= idx < ex_start:
            return f"Moving Sub-Grid #{idx - sg_start:02d}"
        mode_off = idx - ex_start
        if mode_off in EXTRA_MODE_OFFSETS:
            return f"Mode: {EXTRA_MODE_OFFSETS[mode_off]}"
        return f"Extra Level Data #{idx:02d}"

    if logical == "s":
        return f"String Data / Offset Table #{idx:02d}"

    # Check paired alpha maps across sprite archives (d1, si, sm, sb)
    pairs = KNOWN_ALPHA_PAIRS.get(logical, {})
    for sp_idx, alpha_idx in pairs.items():
        if idx == alpha_idx:
            return f"4-bit Alpha Map for {logical}[{sp_idx:02d}]"

    if logical == "d1":
        if idx in D1_ENTRY_LABELS:
            return D1_ENTRY_LABELS[idx]
        suffix = f" (+alpha[{pairs[idx]:02d}])" if idx in pairs else ""
        return f"UI / Core Sprite #{idx:02d}{suffix}"

    if logical == "df":
        suffix = f" (+alpha[{pairs[idx]:02d}])" if idx in pairs else ""
        return f"Font BSprite #{idx:02d}{suffix}"

    if logical == "d2":
        return f"Animated UI Sprite #{idx:02d}"

    if logical == "si":
        base = SI_ENTRY_LABELS.get(idx, f"In-Game Sprite #{idx:02d}")
        if idx in pairs:
            base += f" (+alpha[{pairs[idx]:02d}])"
        return base

    if logical in ("si1", "si2"):
        return f"In-Game Split Sprite ({logical}) #{idx:02d}"

    if logical in ("sm", "sm1", "smap1", "smap2", "sb"):
        kind = "Boss Sprite" if logical == "sb" else ("World Map Sprite" if logical.startswith("smap") else "Menu Sprite")
        suffix = f" (+alpha[{pairs[idx]:02d}])" if idx in pairs else ""
        return f"{kind} #{idx:02d}{suffix}"

    return f"Entry #{idx:02d}"


class ArchiveManagerTab(QtWidgets.QWidget):
    """Independent tab for inspecting, filtering, exporting, and replacing container archive entries."""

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
        self.archive_combo.setMinimumWidth(90)
        self.archive_combo.currentTextChanged.connect(self._populate_table)
        bar.addWidget(self.archive_combo)

        bar.addWidget(QtWidgets.QLabel("Filter:"))
        self.filter_edit = QtWidgets.QLineEdit()
        self.filter_edit.setPlaceholderText("Search track, role, index, or type...")
        self.filter_edit.textChanged.connect(self._filter_table)
        bar.addWidget(self.filter_edit, 1)

        btn_replace = QtWidgets.QPushButton("Replace Entry...")
        btn_replace.clicked.connect(self.action_replace_entry)
        bar.addWidget(btn_replace)

        btn_export = QtWidgets.QPushButton("Export Entry...")
        btn_export.clicked.connect(self.action_export_entry)
        bar.addWidget(btn_export)

        layout.addLayout(bar)

        self.table = QtWidgets.QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Index", "Description / Track", "Type", "Size (Bytes)", "Status"])
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QtWidgets.QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(4, QtWidgets.QHeaderView.ResizeToContents)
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
        l_layout = detect_l_archive_layout(payloads) if archive_name.lstrip("/").lower() == "l" and len(payloads) >= 26 else None
        self.table.setRowCount(len(payloads))
        for idx, blob in enumerate(payloads):
            size = len(blob)
            ext = ".empty" if size == 0 else detect_extension(blob)
            desc = describe_archive_entry(archive_name, idx, blob, ext, l_layout=l_layout)
            status = "Empty (keep)" if size == 0 else "Active"

            self.table.setItem(idx, 0, QtWidgets.QTableWidgetItem(f"{idx:02d}"))
            self.table.setItem(idx, 1, QtWidgets.QTableWidgetItem(desc))
            self.table.setItem(idx, 2, QtWidgets.QTableWidgetItem(ext))
            self.table.setItem(idx, 3, QtWidgets.QTableWidgetItem(str(size)))
            self.table.setItem(idx, 4, QtWidgets.QTableWidgetItem(status))

        self._filter_table(self.filter_edit.text())

    def _filter_table(self, query: str) -> None:
        needle = query.strip().lower()
        for row in range(self.table.rowCount()):
            if not needle:
                self.table.setRowHidden(row, False)
                continue
            matched = False
            for col in (0, 1, 2):
                item = self.table.item(row, col)
                if item is not None and needle in item.text().lower():
                    matched = True
                    break
            self.table.setRowHidden(row, not matched)

    def action_replace_entry(self) -> None:
        archive_name = self.archive_combo.currentText()
        row = self.table.currentRow()
        if not archive_name or row < 0:
            QtWidgets.QMessageBox.information(self, "Select Entry", "Select an archive and entry row first.")
            return

        in_path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, f"Replace {archive_name}[{row:02d}]", "", "All Files (*)"
        )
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
