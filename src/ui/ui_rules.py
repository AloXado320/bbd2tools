from __future__ import annotations

import json
import os
from typing import Any

from Qt import QtCore, QtGui, QtWidgets

from src.level_codec import POWERUP_NAMES, LevelArchiveModel


# Category definitions: (key, display_label, tag_filter, hint_text)
RULE_CATEGORIES: tuple[tuple[str, str, int | None, str], ...] = (
    (
        "worlds",
        "Worlds (Tag 6)",
        6,
        "BG: /bg0(val+1) | Palettes: Font(3), HUD(4), Bricks /si[8](5) | Music: /snd[16+val]",
    ),
    (
        "bricks",
        "Bricks (Tag 2)",
        2,
        "Behavior(5): 2=Bomb 3=Disp 4/5=1Way 6-9=Slope 12-14=Portal 15-18=Dir 19=Switch 20=Myst 21=Crush | W/H=0 uses Var14/15",
    ),
    (
        "hp_tiers",
        "HP Tiers (Tag 13)",
        13,
        "Damage ref: Normal Ball=15, Mega=20, Small=10, Laser=10/20, Bomb=40 | Elem(3): 0=Vulnerable",
    ),
    (
        "powerups",
        "Power-Ups (Tag 3)",
        3,
        "Aura(0): Capsule glow category | Tutorial(1): 1=Show first-pickup tip popup",
    ),
    (
        "shop",
        "Shop & Stars (Tag 14)",
        14,
        "Max Lv(2): 0=Consumable, 1=Single-buy, 3=3-tier | Cost 1..3 (cols 3..5): Price x1,000 | Stars 1..3 (cols 6..8): Unlock thresholds",
    ),
    (
        "other",
        "Other / Raw Tags",
        None,
        "All remaining tags (e.g. tags 5, 7, 9, 12). Tag 9 includes two uint16 prefix fields (P0, P1).",
    ),
)

KNOWN_STRUCTURED_TAGS = {2, 3, 6, 13, 14}

CATEGORY_COLUMN_LABELS: dict[str, dict[int, str]] = {
    "worlds": {
        0: "Portrait/Story",
        1: "BG (bg0+1)",
        3: "Font Pal",
        4: "HUD Pal",
        5: "Brick Pal",
        8: "Debris 1",
        9: "Debris 2",
        10: "World ID",
        11: "Music (+16)",
    },
    "bricks": {
        0: "ID",
        1: "Mat",
        2: "Var",
        3: "HP Tier",
        5: "Behavior",
        6: "Rule W",
        7: "Rule H",
        8: "Ov /si (+20)",
        9: "Idle Anim",
        12: "Hit Anim 1",
        13: "Hit Anim 2",
        14: "Aux b[1]",
        15: "Aux b[2]",
    },
    "hp_tiers": {
        0: "Tier ID",
        1: "HP",
        3: "Elem Flag",
    },
    "powerups": {
        0: "Aura Cat",
        1: "Tutorial",
    },
    "shop": {
        0: "Item ID",
        1: "Ref",
        2: "Max Lv",
        3: "Cost 1 (x1K)",
        4: "Cost 2 (x1K)",
        5: "Cost 3 (x1K)",
        6: "Stars 1",
        7: "Stars 2",
        8: "Stars 3",
    },
}

BEHAVIOR_NAMES: dict[int, str] = {
    2: "Explosive",
    3: "Dispenser",
    4: "One-Way Down",
    5: "One-Way Up",
    6: "Slope TL",
    7: "Slope TR",
    8: "Slope BR",
    9: "Slope BL",
    11: "Hollow Frame",
    12: "Portal A",
    13: "Portal B",
    14: "Portal C",
    15: "Break Top",
    16: "Break Bottom",
    17: "Break Left",
    18: "Break Right",
    19: "Switch Group",
    20: "Mystery",
    21: "Crusher",
}


class RulesEditorTab(QtWidgets.QWidget):
    """Tabular editor for /l[1] (brick_properties): worlds, brick rules, HP tiers, power-ups, and shop."""

    rules_modified = QtCore.Signal()
    status_message = QtCore.Signal(str)

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._level_model: LevelArchiveModel | None = None
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)

        # Row 1: Category selector, search filter, JSON I/O
        bar = QtWidgets.QHBoxLayout()
        bar.setSpacing(4)

        bar.addWidget(QtWidgets.QLabel("Section:"))
        self.category_combo = QtWidgets.QComboBox()
        self.category_combo.setMinimumWidth(165)
        for key, label, _, _ in RULE_CATEGORIES:
            self.category_combo.addItem(label, key)
        self.category_combo.currentIndexChanged.connect(self._on_category_changed)
        bar.addWidget(self.category_combo)

        bar.addWidget(QtWidgets.QLabel("Filter:"))
        self.filter_edit = QtWidgets.QLineEdit()
        self.filter_edit.setPlaceholderText("Filter rows...")
        self.filter_edit.textChanged.connect(self._apply_filter)
        bar.addWidget(self.filter_edit, 1)

        btn_import = QtWidgets.QPushButton("Import JSON...")
        btn_import.clicked.connect(self.action_import_json)
        bar.addWidget(btn_import)

        btn_export = QtWidgets.QPushButton("Export JSON...")
        btn_export.clicked.connect(self.action_export_json)
        bar.addWidget(btn_export)

        layout.addLayout(bar)

        # Compact context hint line
        self.lbl_hint = QtWidgets.QLabel("")
        self.lbl_hint.setWordWrap(True)
        layout.addWidget(self.lbl_hint)

        # Main table
        self.table = QtWidgets.QTableWidget(0, 0)
        self.table.setAlternatingRowColors(True)
        self.table.itemChanged.connect(self._on_item_changed)
        layout.addWidget(self.table, 1)

        self._update_hint()

    def load_model(self, level_model: LevelArchiveModel | None) -> None:
        self._level_model = level_model
        self._populate_table()

    def _current_category_meta(self) -> tuple[str, str, int | None, str]:
        idx = max(0, self.category_combo.currentIndex())
        return RULE_CATEGORIES[idx]

    def _update_hint(self) -> None:
        _, _, _, hint = self._current_category_meta()
        self.lbl_hint.setText(hint)

    def _on_category_changed(self, _: int) -> None:
        self._update_hint()
        self._populate_table()

    def _make_readonly_item(self, text: str, align_right: bool = False) -> QtWidgets.QTableWidgetItem:
        item = QtWidgets.QTableWidgetItem(text)
        item.setFlags(item.flags() & ~QtCore.Qt.ItemIsEditable)
        if align_right:
            item.setTextAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        return item

    def _make_disabled_item(self) -> QtWidgets.QTableWidgetItem:
        item = QtWidgets.QTableWidgetItem("")
        item.setFlags(item.flags() & ~QtCore.Qt.ItemIsEditable & ~QtCore.Qt.ItemIsEnabled)
        item.setBackground(QtGui.QColor("#20242C"))
        return item

    def _row_info_label(self, key: str, row_idx: int, rec: dict[str, Any]) -> str:
        vals = rec.get("values", [])
        if key == "worlds":
            bg_id = (int(vals[1]) + 1) if len(vals) > 1 else 0
            snd_id = (16 + int(vals[11])) if len(vals) > 11 else 0
            return f"World {row_idx + 1} (bg0{bg_id}, snd[{snd_id}])"
        if key == "bricks":
            mat = int(vals[1]) if len(vals) > 1 else 0
            var = int(vals[2]) if len(vals) > 2 else 0
            beh = int(vals[5]) if len(vals) > 5 else 0
            beh_txt = BEHAVIOR_NAMES.get(beh, "")
            suffix = f" {beh_txt}" if beh_txt else ""
            return f"f={row_idx:02d} M:{mat} V:{var}{suffix}"
        if key == "hp_tiers":
            hp = int(vals[1]) if len(vals) > 1 else 0
            return f"Tier {row_idx:02d} (HP={hp})"
        if key == "powerups":
            item_id = row_idx + 1
            return f"#{item_id:02d} {POWERUP_NAMES.get(item_id, f'Item {item_id}')}"
        if key == "shop":
            return f"Entry #{row_idx:02d}"
        return f"Tag {rec.get('tag', '?')} (cnt={rec.get('count', 0)})"

    def _populate_table(self) -> None:
        self.table.blockSignals(True)
        self.table.clear()

        if self._level_model is None or not self._level_model.brick_properties:
            self.table.setRowCount(0)
            self.table.setColumnCount(0)
            self.table.blockSignals(False)
            return

        key, _, tag_filter, _ = self._current_category_meta()
        records = self._level_model.brick_properties

        matched: list[tuple[int, dict[str, Any]]] = []
        for rec_idx, rec in enumerate(records):
            tag = int(rec.get("tag", -1))
            if tag_filter is not None:
                if tag == tag_filter:
                    matched.append((rec_idx, rec))
            else:
                if tag not in KNOWN_STRUCTURED_TAGS:
                    matched.append((rec_idx, rec))

        if not matched:
            self.table.setRowCount(0)
            self.table.setColumnCount(1)
            self.table.setHorizontalHeaderLabels(["No records for this section"])
            self.table.blockSignals(False)
            return

        has_prefix = any("prefix" in rec for _, rec in matched)
        max_vals = max((len(rec.get("values", [])) for _, rec in matched), default=0)
        col_labels = CATEGORY_COLUMN_LABELS.get(key, {})

        headers: list[str] = ["Rec#", "Info"]
        if has_prefix:
            headers.extend(["P0 (u16)", "P1 (u16)"])
        for v_i in range(max_vals):
            headers.append(col_labels.get(v_i, f"v[{v_i}]"))

        self.table.setRowCount(len(matched))
        self.table.setColumnCount(len(headers))
        self.table.setHorizontalHeaderLabels(headers)

        val_start_col = 4 if has_prefix else 2

        for row_i, (rec_idx, rec) in enumerate(matched):
            self.table.setItem(row_i, 0, self._make_readonly_item(str(rec_idx), align_right=True))
            self.table.setItem(row_i, 1, self._make_readonly_item(self._row_info_label(key, row_i, rec)))

            if has_prefix:
                prefix = rec.get("prefix")
                for p_i in range(2):
                    if prefix is not None and p_i < len(prefix):
                        p_item = QtWidgets.QTableWidgetItem(str(int(prefix[p_i])))
                        p_item.setTextAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
                        p_item.setData(QtCore.Qt.UserRole, (rec_idx, "prefix", p_i, row_i))
                        self.table.setItem(row_i, 2 + p_i, p_item)
                    else:
                        self.table.setItem(row_i, 2 + p_i, self._make_disabled_item())

            vals = rec.get("values", [])
            for v_i in range(max_vals):
                col_i = val_start_col + v_i
                if v_i < len(vals):
                    v_item = QtWidgets.QTableWidgetItem(str(int(vals[v_i])))
                    v_item.setTextAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
                    v_item.setData(QtCore.Qt.UserRole, (rec_idx, "value", v_i, row_i))
                    self.table.setItem(row_i, col_i, v_item)
                else:
                    self.table.setItem(row_i, col_i, self._make_disabled_item())

        self.table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeToContents)
        self.table.blockSignals(False)
        self._apply_filter(self.filter_edit.text())

    def _apply_filter(self, query: str) -> None:
        needle = query.strip().lower()
        for row in range(self.table.rowCount()):
            if not needle:
                self.table.setRowHidden(row, False)
                continue
            matched = False
            for col in range(min(3, self.table.columnCount())):
                it = self.table.item(row, col)
                if it is not None and needle in it.text().lower():
                    matched = True
                    break
            self.table.setRowHidden(row, not matched)

    def _on_item_changed(self, item: QtWidgets.QTableWidgetItem) -> None:
        if self._level_model is None:
            return
        meta = item.data(QtCore.Qt.UserRole)
        if not meta:
            return

        rec_idx, kind, sub_idx, row_i = meta
        rec = self._level_model.brick_properties[rec_idx]
        old_val = int(rec["prefix"][sub_idx]) if kind == "prefix" else int(rec["values"][sub_idx])

        try:
            new_val = int(item.text().strip())
        except ValueError:
            self._revert_item(item, old_val, "Value must be an integer.")
            return

        if kind == "prefix":
            if not (0 <= new_val <= 65535):
                self._revert_item(item, old_val, "Prefix value must be between 0 and 65535 (uint16).")
                return
            if new_val == old_val:
                return
            rec["prefix"][sub_idx] = new_val
        else:
            if not (-32768 <= new_val <= 32767):
                self._revert_item(item, old_val, "Property value must be between -32768 and 32767 (int16).")
                return
            if new_val == old_val:
                return
            rec["values"][sub_idx] = new_val

        # Update derived info label in column 1
        key, _, _, _ = self._current_category_meta()
        self.table.blockSignals(True)
        info_item = self.table.item(row_i, 1)
        if info_item is not None:
            info_item.setText(self._row_info_label(key, row_i, rec))
        self.table.blockSignals(False)

        self.rules_modified.emit()
        self.status_message.emit(f"Updated /l[1] record #{rec_idx} (tag {rec['tag']}): {old_val} -> {new_val}.")

    def _revert_item(self, item: QtWidgets.QTableWidgetItem, old_val: int, reason: str) -> None:
        self.table.blockSignals(True)
        item.setText(str(old_val))
        self.table.blockSignals(False)
        self.status_message.emit(f"Invalid input: {reason}")

    def action_export_json(self) -> None:
        if self._level_model is None or not self._level_model.brick_properties:
            QtWidgets.QMessageBox.information(self, "No Rules Loaded", "Open a JAR file first.")
            return
        out_path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "Export Brick & World Properties JSON", "brick_properties.json", "JSON Files (*.json)"
        )
        if not out_path:
            return
        try:
            with open(out_path, "w", encoding="utf-8") as f:
                json.dump(self._level_model.brick_properties, f, indent=2)
            self.status_message.emit(f"Exported {len(self._level_model.brick_properties)} records to '{out_path}'.")
        except Exception as exc:
            QtWidgets.QMessageBox.critical(self, "Export Rules Error", str(exc))

    def action_import_json(self) -> None:
        if self._level_model is None:
            QtWidgets.QMessageBox.information(self, "No Rules Loaded", "Open a JAR file first.")
            return
        in_path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Import Brick & World Properties JSON", "", "JSON Files (*.json);;All Files (*)"
        )
        if not in_path:
            return
        try:
            with open(in_path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if not isinstance(loaded, list) or not all(
                isinstance(r, dict) and "tag" in r and "count" in r and "values" in r for r in loaded
            ):
                raise ValueError("Invalid JSON: expected a list of {'tag', 'count', 'values'} records.")

            self._level_model.brick_properties = loaded
            self._populate_table()
            self.rules_modified.emit()
            self.status_message.emit(f"Imported {len(loaded)} rule records from '{os.path.basename(in_path)}'.")
        except Exception as exc:
            QtWidgets.QMessageBox.critical(self, "Import Rules Error", str(exc))
