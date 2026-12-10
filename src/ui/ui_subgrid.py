from __future__ import annotations

import copy
import json
import os
from typing import Any

from Qt import QtCore, QtWidgets

from src.level_codec import EXTRA_MODE_NAMES, MOVING_SUBGRID_START, LevelArchiveModel
from src.sprite_loader import BrickTilesetResolver
from src.ui.event_editor import EventEditorDialog
from src.ui.level_canvas import LevelCanvasWidget, fallback_color_for_tile
from src.ui.level_inspector import LevelInspectorPanel
from src.ui.level_palette import LevelPalettePanel


class MovingSubgridTab(QtWidgets.QWidget):
    """Editor for opcode 22 moving_group sub-grids (/l[68..86]) and extra game modes (/l[87..90])."""

    subgrid_modified = QtCore.Signal()
    status_message = QtCore.Signal(str)

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._level_model: LevelArchiveModel | None = None
        self._resolver: BrickTilesetResolver | None = None
        self._usage_map: dict[int, list[int]] = {}
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)

        # Row 1: Entry selector (Sub-Grids + Extra Modes), Scale, JSON I/O
        row1 = QtWidgets.QHBoxLayout()
        row1.setSpacing(4)

        row1.addWidget(QtWidgets.QLabel("Grid:"))
        self.subgrid_combo = QtWidgets.QComboBox()
        self.subgrid_combo.setMinimumWidth(240)
        self.subgrid_combo.currentIndexChanged.connect(self._on_entry_selected)
        row1.addWidget(self.subgrid_combo)

        row1.addWidget(QtWidgets.QLabel("Scale:"))
        self.scale_combo = QtWidgets.QComboBox()
        for factor in (1, 2, 3, 4, 5, 6):
            self.scale_combo.addItem(f"{factor}x", factor)
        self.scale_combo.setCurrentIndex(1)  # 2x default
        self.scale_combo.currentIndexChanged.connect(self._on_scale_changed)
        row1.addWidget(self.scale_combo)

        row1.addStretch(1)

        btn_import = QtWidgets.QPushButton("Import JSON...")
        btn_import.clicked.connect(self.action_import_json)
        row1.addWidget(btn_import)

        btn_export = QtWidgets.QPushButton("Export JSON...")
        btn_export.clicked.connect(self.action_export_json)
        row1.addWidget(btn_export)
        layout.addLayout(row1)

        # Row 2: Resize controls (up to 255 rows for Survival/Duel pools), Palette, Tile IDs, usage info
        row2 = QtWidgets.QHBoxLayout()
        row2.setSpacing(4)

        row2.addWidget(QtWidgets.QLabel("W:"))
        self.spin_grid_w = QtWidgets.QSpinBox()
        self.spin_grid_w.setRange(1, 64)
        self.spin_grid_w.setValue(1)
        row2.addWidget(self.spin_grid_w)

        row2.addWidget(QtWidgets.QLabel("H:"))
        self.spin_grid_h = QtWidgets.QSpinBox()
        self.spin_grid_h.setRange(1, 255)
        self.spin_grid_h.setValue(1)
        row2.addWidget(self.spin_grid_h)

        btn_resize = QtWidgets.QPushButton("Resize")
        btn_resize.clicked.connect(self._on_resize_entry)
        row2.addWidget(btn_resize)

        row2.addWidget(QtWidgets.QLabel("Pal:"))
        self.palette_combo = QtWidgets.QComboBox()
        self.palette_combo.currentIndexChanged.connect(self._on_palette_changed)
        row2.addWidget(self.palette_combo)

        self.chk_ids = QtWidgets.QCheckBox("IDs")
        self.chk_ids.setChecked(False)
        self.chk_ids.toggled.connect(self._on_view_options_changed)
        row2.addWidget(self.chk_ids)

        self.lbl_usage = QtWidgets.QLabel("")
        row2.addWidget(self.lbl_usage, 1)
        layout.addLayout(row2)

        # Main 3-pane splitter (compact for >= 800x600)
        splitter = QtWidgets.QSplitter(QtCore.Qt.Horizontal)

        self.palette_panel = LevelPalettePanel()
        self.palette_panel.brush_changed.connect(self._on_brush_changed)
        splitter.addWidget(self.palette_panel)

        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(False)
        scroll.setAlignment(QtCore.Qt.AlignCenter)
        scroll.setMinimumWidth(250)

        self.canvas = LevelCanvasWidget()
        self.canvas.set_scale(2)
        self.canvas.show_background = False
        self.canvas.show_moving_groups = False
        self.canvas.show_event_guides = False
        self.canvas.cell_selected.connect(self._on_cell_selected)
        self.canvas.brick_picked.connect(self._on_brick_picked)
        self.canvas.grid_modified.connect(self._on_grid_modified)
        scroll.setWidget(self.canvas)
        splitter.addWidget(scroll)

        self.inspector_panel = LevelInspectorPanel()
        self.inspector_panel.raw_tile_changed.connect(self._on_inspector_tile_changed)
        self.inspector_panel.event_applied.connect(self._on_apply_cell_event)
        self.inspector_panel.event_selected.connect(self.canvas.set_selected_event)
        self.inspector_panel.event_add_requested.connect(self._on_add_event)
        self.inspector_panel.event_edit_requested.connect(self._on_edit_event)
        self.inspector_panel.event_delete_requested.connect(self._on_delete_event)
        splitter.addWidget(self.inspector_panel)

        splitter.setSizes([205, 370, 205])
        layout.addWidget(splitter, 1)

    def _compute_usage_map(self) -> dict[int, list[int]]:
        usage: dict[int, list[int]] = {}
        if self._level_model is None:
            return usage
        for lvl in self._level_model.levels:
            lvl_idx = int(lvl["level_index"])
            for ev in lvl.get("events", []):
                if ev.get("type") != "moving_group":
                    continue
                params = ev.get("params", [])
                if len(params) > 3:
                    sub_id = int(params[3])
                    usage.setdefault(sub_id, [])
                    if lvl_idx not in usage[sub_id]:
                        usage[sub_id].append(lvl_idx)
        return usage

    def load_data(
        self,
        level_model: LevelArchiveModel | None,
        resolver: BrickTilesetResolver | None,
    ) -> None:
        self._level_model = level_model
        self._resolver = resolver
        self._usage_map = self._compute_usage_map()

        self.palette_combo.blockSignals(True)
        self.palette_combo.clear()
        num_pals = resolver.sprite.num_palettes if resolver is not None else 1
        for p_idx in range(num_pals):
            self.palette_combo.addItem(f"{p_idx}", p_idx)
        self.palette_combo.blockSignals(False)

        self._refresh_combo(keep_selected=False)

    def refresh_usage(self) -> None:
        if self._level_model is None:
            return
        self._usage_map = self._compute_usage_map()
        self._refresh_combo(keep_selected=True)

    def _refresh_combo(self, keep_selected: bool) -> None:
        prev_key = self.subgrid_combo.currentData() if (keep_selected and self.subgrid_combo.count() > 0) else None

        self.subgrid_combo.blockSignals(True)
        self.subgrid_combo.clear()
        select_idx = 0

        if self._level_model is not None:
            # 1. Moving group sub-grids (/l[68..86])
            for sub_id in sorted(self._level_model.moving_subgrids.keys()):
                sub = self._level_model.moving_subgrids[sub_id]
                arch_idx = MOVING_SUBGRID_START + sub_id
                used_by = self._usage_map.get(sub_id, [])
                use_tag = f" ({len(used_by)} lvls)" if used_by else ""
                label = f"Sub {sub_id:02d} (/l[{arch_idx}]) {sub['width']}x{sub['height']}{use_tag}"
                key = ("subgrid", sub_id)
                self.subgrid_combo.addItem(label, key)
                if prev_key == key:
                    select_idx = self.subgrid_combo.count() - 1

            # 2. Extra game mode grids (/l[87..90])
            for entry_idx in sorted(self._level_model.extra_modes.keys()):
                mode = self._level_model.extra_modes[entry_idx]
                short_name = EXTRA_MODE_NAMES.get(entry_idx, f"Mode {entry_idx}")
                label = f"Mode /l[{entry_idx}] {short_name} ({mode['width']}x{mode['height']})"
                key = ("extra", entry_idx)
                self.subgrid_combo.addItem(label, key)
                if prev_key == key:
                    select_idx = self.subgrid_combo.count() - 1

        self.subgrid_combo.blockSignals(False)

        if self.subgrid_combo.count() > 0:
            self.subgrid_combo.setCurrentIndex(select_idx)
            self._on_entry_selected(select_idx)
        else:
            self.lbl_usage.setText("No sub-grids or extra modes found.")
            self.canvas.set_level_view([], [], {})

    def _attrs_map(self) -> dict[int, dict[str, int]]:
        if not self._level_model:
            return {}
        return {int(a["tile_id"]): a for a in self._level_model.brick_attributes}

    def _current_entry(self) -> tuple[str, int, dict[str, Any]] | None:
        if not self._level_model or self.subgrid_combo.count() == 0:
            return None
        kind, key_id = self.subgrid_combo.currentData()
        if kind == "subgrid":
            data = self._level_model.moving_subgrids.get(int(key_id))
        else:
            data = self._level_model.extra_modes.get(int(key_id))
        return (kind, int(key_id), data) if data is not None else None

    def _current_palette_idx(self) -> int:
        if self.palette_combo.count() == 0:
            return 0
        return int(self.palette_combo.currentData())

    def _on_entry_selected(self, _: int) -> None:
        cur = self._current_entry()
        if cur is None or self._level_model is None:
            return

        kind, key_id, data = cur
        if kind == "subgrid":
            used_by = self._usage_map.get(key_id, [])
            if used_by:
                lvls_str = ", ".join(f"L{n:02d}" for n in used_by[:5])
                if len(used_by) > 5:
                    lvls_str += f" (+{len(used_by) - 5})"
                self.lbl_usage.setText(f"Used in: {lvls_str}")
            else:
                self.lbl_usage.setText("Unused in campaign")
        else:
            if key_id == 87:
                self.lbl_usage.setText("3-row random strips + speed_config")
            elif key_id == 88:
                self.lbl_usage.setText("6-row paired strips (top/bottom)")
            elif key_id == 89:
                self.lbl_usage.setText("3-row center duel strips")
            elif key_id == 90:
                self.lbl_usage.setText("1-row pool + rush_config")
            else:
                self.lbl_usage.setText(f"Extra mode /l[{key_id}]")

        self.spin_grid_w.setValue(int(data["width"]))
        self.spin_grid_h.setValue(int(data["height"]))

        pal_idx = self._current_palette_idx()
        self.palette_panel.populate(self._level_model, self._resolver, pal_idx, fallback_color_for_tile)

        self.canvas.set_level_view(
            data["grid"],
            data.get("events", []),
            self._attrs_map(),
            resolver=self._resolver,
            bg_pixmap=None,
            palette_idx=pal_idx,
            moving_overlays=[],
        )
        self.inspector_panel.update_events_list(data.get("events", []))

    def _on_palette_changed(self, _: int) -> None:
        self._on_entry_selected(self.subgrid_combo.currentIndex())

    def _on_scale_changed(self, _: int) -> None:
        self.canvas.set_scale(int(self.scale_combo.currentData()))

    def _on_view_options_changed(self, _: bool) -> None:
        self.canvas.show_tile_ids = self.chk_ids.isChecked()
        self.canvas.update()

    def _on_brush_changed(self, tile_id: int, stamp_w: int, stamp_h: int) -> None:
        self.canvas.set_brush(tile_id, stamp_w, stamp_h)

    def _on_brick_picked(self, tile_id: int, span_w: int, span_h: int) -> None:
        self.palette_panel.select_brick(tile_id, preferred_w=span_w, preferred_h=span_h)

    def _on_grid_modified(self) -> None:
        self.subgrid_modified.emit()

    def _on_resize_entry(self) -> None:
        cur = self._current_entry()
        if cur is None:
            return
        kind, key_id, data = cur
        new_w = self.spin_grid_w.value()
        new_h = self.spin_grid_h.value()
        old_w = int(data["width"])
        old_h = int(data["height"])
        if new_w == old_w and new_h == old_h:
            return

        old_grid = data["grid"]
        new_grid = [[0 for _ in range(new_w)] for _ in range(new_h)]
        for r in range(min(old_h, new_h)):
            for c in range(min(old_w, new_w)):
                new_grid[r][c] = old_grid[r][c]

        data["width"] = new_w
        data["height"] = new_h
        data["grid"] = new_grid

        self._refresh_combo(keep_selected=True)
        self.subgrid_modified.emit()
        tag = f"Sub-Grid {key_id:02d}" if kind == "subgrid" else f"Extra Mode /l[{key_id}]"
        self.status_message.emit(f"Resized {tag} to {new_w}x{new_h}.")

    def _on_cell_selected(self, col: int, row: int) -> None:
        cur = self._current_entry()
        if cur is None:
            return
        _, _, data = cur
        raw_val = self.canvas.grid[row][col]
        covered = self.canvas.find_brick_covering(col, row)
        matched_ev = None
        for ev in data.get("events", []):
            if ev.get("type") in ("powerup", "star") and int(ev.get("x", -1)) == col and int(ev.get("y", -1)) == row:
                matched_ev = ev
                break
        self.inspector_panel.update_cell(col, row, raw_val, covered, matched_ev)

    def _on_inspector_tile_changed(self, value: int) -> None:
        if self.canvas.selected_cell is None:
            return
        col, row = self.canvas.selected_cell
        self.canvas.grid[row][col] = value
        self.canvas.update()
        self.subgrid_modified.emit()

    def _refresh_entry_events(self, select_row: int = -1) -> None:
        cur = self._current_entry()
        if cur is None:
            return
        _, _, data = cur
        events = data.get("events", [])
        self.canvas.events = events
        self.inspector_panel.update_events_list(events, select_row=select_row)
        self.canvas.update()

    def _on_apply_cell_event(self, ev_type: str, item_id: int) -> None:
        cur = self._current_entry()
        if cur is None or self.canvas.selected_cell is None:
            return
        _, _, data = cur
        col, row = self.canvas.selected_cell
        events: list[dict[str, Any]] = [
            ev
            for ev in data.get("events", [])
            if not (ev.get("type") in ("powerup", "star") and int(ev.get("x", -1)) == col and int(ev.get("y", -1)) == row)
        ]

        if ev_type in ("powerup", "star"):
            new_ev = {
                "type": ev_type,
                "opcode": 21 if ev_type == "star" else 20,
                "x": col,
                "y": row,
                "raw_x": col * 10,
                "raw_y": row * 10,
                "item_id": item_id,
                "unk1": 7,
                "unk2": 0,
            }
            insert_at = next((i for i, e in enumerate(events) if e.get("type") == "raw_tail"), len(events))
            events.insert(insert_at, new_ev)

        data["events"] = events
        self._refresh_entry_events()
        self.subgrid_modified.emit()

    def _on_add_event(self) -> None:
        cur = self._current_entry()
        if cur is None:
            QtWidgets.QMessageBox.information(self, "No Grid Loaded", "Open a JAR file first.")
            return
        _, _, data = cur

        dlg = EventEditorDialog(is_new=True, parent=self)
        res = dlg.exec_() if hasattr(dlg, "exec_") else dlg.exec()
        if res != QtWidgets.QDialog.Accepted:
            return

        new_ev = dlg.get_event()
        events = data.setdefault("events", [])
        if new_ev.get("type") == "raw_tail":
            events.append(new_ev)
            new_idx = len(events) - 1
        else:
            insert_at = next((i for i, e in enumerate(events) if e.get("type") == "raw_tail"), len(events))
            events.insert(insert_at, new_ev)
            new_idx = insert_at

        self._refresh_entry_events(select_row=new_idx)
        self.subgrid_modified.emit()

    def _on_edit_event(self, row: int) -> None:
        cur = self._current_entry()
        if cur is None:
            return
        _, _, data = cur
        events = data.get("events", [])
        if not (0 <= row < len(events)):
            return

        dlg = EventEditorDialog(event_data=events[row], is_new=False, parent=self)
        res = dlg.exec_() if hasattr(dlg, "exec_") else dlg.exec()
        if res != QtWidgets.QDialog.Accepted:
            return

        events[row] = dlg.get_event()
        self._refresh_entry_events(select_row=row)
        self.subgrid_modified.emit()

    def _on_delete_event(self, row: int) -> None:
        cur = self._current_entry()
        if cur is None:
            return
        _, _, data = cur
        events = data.get("events", [])
        if not (0 <= row < len(events)):
            return

        events.pop(row)
        self._refresh_entry_events(select_row=min(row, len(events) - 1))
        self.subgrid_modified.emit()

    def action_export_json(self) -> None:
        cur = self._current_entry()
        if cur is None:
            QtWidgets.QMessageBox.information(self, "No Grid Loaded", "Open a JAR file first.")
            return
        kind, key_id, data = cur
        default_name = (
            f"subgrid_{key_id:02d}_l{data['archive_index']}.json"
            if kind == "subgrid"
            else f"mode_l{key_id:02d}.json"
        )
        out_path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Export Grid JSON", default_name, "JSON Files (*.json)")
        if not out_path:
            return
        try:
            with open(out_path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            self.status_message.emit(f"Exported grid to '{out_path}'.")
        except Exception as exc:
            QtWidgets.QMessageBox.critical(self, "Export Error", str(exc))

    def action_import_json(self) -> None:
        cur = self._current_entry()
        if self._level_model is None or cur is None:
            QtWidgets.QMessageBox.information(self, "No Grid Loaded", "Open a JAR file first.")
            return
        kind, key_id, _ = cur
        in_path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Import Grid JSON", "", "JSON Files (*.json);;All Files (*)"
        )
        if not in_path:
            return
        try:
            with open(in_path, "r", encoding="utf-8") as f:
                imported = json.load(f)
            if not isinstance(imported, dict) or "grid" not in imported:
                raise ValueError("Invalid JSON: missing 'grid'.")

            grid = imported["grid"]
            height = int(imported.get("height", len(grid)))
            width = int(imported.get("width", len(grid[0]) if height > 0 else 0))
            if height <= 0 or width <= 0 or len(grid) != height or any(len(r) != width for r in grid):
                raise ValueError("Imported 'grid' dimensions do not match 'width' and 'height'.")

            updated = copy.deepcopy(imported)
            updated["width"] = width
            updated["height"] = height
            updated.setdefault("header_pad", [0, 0])
            updated.setdefault("events", [])

            if kind == "subgrid":
                updated["subgrid_id"] = key_id
                updated["archive_index"] = MOVING_SUBGRID_START + key_id
                self._level_model.moving_subgrids[key_id] = updated
            else:
                updated["archive_index"] = key_id
                updated["mode_name"] = EXTRA_MODE_NAMES.get(key_id, f"Extra Mode #{key_id}")
                self._level_model.extra_modes[key_id] = updated

            self._refresh_combo(keep_selected=True)
            self.subgrid_modified.emit()
            self.status_message.emit(f"Imported '{os.path.basename(in_path)}' into /l[{updated['archive_index']}].")
        except Exception as exc:
            QtWidgets.QMessageBox.critical(self, "Import Error", str(exc))
