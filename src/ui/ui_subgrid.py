from __future__ import annotations

import copy
import json
import os
from typing import Any

from Qt import QtCore, QtWidgets

from src.level_codec import MOVING_SUBGRID_START, LevelArchiveModel
from src.sprite_loader import BrickTilesetResolver
from src.ui.event_editor import EventEditorDialog
from src.ui.level_canvas import LevelCanvasWidget, fallback_color_for_tile
from src.ui.level_inspector import LevelInspectorPanel
from src.ui.level_palette import LevelPalettePanel


class MovingSubgridTab(QtWidgets.QWidget):
    """Dedicated editor for opcode 22 moving_group sub-grids (/l entries 68..86)."""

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

        # Row 1: Sub-grid selector, Scale, JSON I/O
        row1 = QtWidgets.QHBoxLayout()
        row1.setSpacing(4)

        row1.addWidget(QtWidgets.QLabel("Sub-Grid:"))
        self.subgrid_combo = QtWidgets.QComboBox()
        self.subgrid_combo.setMinimumWidth(215)
        self.subgrid_combo.currentIndexChanged.connect(self._on_subgrid_selected)
        row1.addWidget(self.subgrid_combo)

        row1.addWidget(QtWidgets.QLabel("Scale:"))
        self.scale_combo = QtWidgets.QComboBox()
        for factor in (1, 2, 3, 4, 5, 6):
            self.scale_combo.addItem(f"{factor}x", factor)
        self.scale_combo.setCurrentIndex(1)  # 2x default for small sub-grids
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

        # Row 2: Resize controls, Palette, Tile IDs, usage info
        row2 = QtWidgets.QHBoxLayout()
        row2.setSpacing(4)

        row2.addWidget(QtWidgets.QLabel("Grid W:"))
        self.spin_grid_w = QtWidgets.QSpinBox()
        self.spin_grid_w.setRange(1, 23)
        self.spin_grid_w.setValue(1)
        row2.addWidget(self.spin_grid_w)

        row2.addWidget(QtWidgets.QLabel("H:"))
        self.spin_grid_h = QtWidgets.QSpinBox()
        self.spin_grid_h.setRange(1, 20)
        self.spin_grid_h.setValue(1)
        row2.addWidget(self.spin_grid_h)

        btn_resize = QtWidgets.QPushButton("Resize")
        btn_resize.clicked.connect(self._on_resize_subgrid)
        row2.addWidget(btn_resize)

        row2.addWidget(QtWidgets.QLabel("Pal:"))
        self.palette_combo = QtWidgets.QComboBox()
        self.palette_combo.currentIndexChanged.connect(self._on_palette_changed)
        row2.addWidget(self.palette_combo)

        self.chk_ids = QtWidgets.QCheckBox("Tile IDs")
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

        self._refresh_subgrid_combo(keep_selected=False)

    def refresh_usage(self) -> None:
        """Refresh level usage badges if moving_group events changed in the Level Editor."""
        if self._level_model is None:
            return
        self._usage_map = self._compute_usage_map()
        self._refresh_subgrid_combo(keep_selected=True)

    def _refresh_subgrid_combo(self, keep_selected: bool) -> None:
        prev_id = self.subgrid_combo.currentData() if (keep_selected and self.subgrid_combo.count() > 0) else None

        self.subgrid_combo.blockSignals(True)
        self.subgrid_combo.clear()
        select_idx = 0

        if self._level_model is not None:
            for i, sub_id in enumerate(sorted(self._level_model.moving_subgrids.keys())):
                sub = self._level_model.moving_subgrids[sub_id]
                arch_idx = MOVING_SUBGRID_START + sub_id
                used_by = self._usage_map.get(sub_id, [])
                use_tag = f" ({len(used_by)} lvls)" if used_by else ""
                label = f"Sub {sub_id:02d} (/l[{arch_idx}]) {sub['width']}x{sub['height']}{use_tag}"
                self.subgrid_combo.addItem(label, sub_id)
                if prev_id is not None and sub_id == int(prev_id):
                    select_idx = i

        self.subgrid_combo.blockSignals(False)

        if self.subgrid_combo.count() > 0:
            self.subgrid_combo.setCurrentIndex(select_idx)
            self._on_subgrid_selected(select_idx)
        else:
            self.lbl_usage.setText("No moving sub-grids found.")
            self.canvas.set_level_view([], [], {})

    def _attrs_map(self) -> dict[int, dict[str, int]]:
        if not self._level_model:
            return {}
        return {int(a["tile_id"]): a for a in self._level_model.brick_attributes}

    def _current_subgrid(self) -> dict[str, Any] | None:
        if not self._level_model or self.subgrid_combo.count() == 0:
            return None
        sub_id = int(self.subgrid_combo.currentData())
        return self._level_model.moving_subgrids.get(sub_id)

    def _current_palette_idx(self) -> int:
        if self.palette_combo.count() == 0:
            return 0
        return int(self.palette_combo.currentData())

    def _on_subgrid_selected(self, _: int) -> None:
        sub = self._current_subgrid()
        if sub is None or self._level_model is None:
            return

        sub_id = int(sub["subgrid_id"])
        used_by = self._usage_map.get(sub_id, [])
        if used_by:
            lvls_str = ", ".join(f"L{n:02d}" for n in used_by[:6])
            if len(used_by) > 6:
                lvls_str += f" (+{len(used_by) - 6})"
            self.lbl_usage.setText(f"Used in: {lvls_str}")
        else:
            self.lbl_usage.setText("Unused in campaign levels")

        self.spin_grid_w.setValue(int(sub["width"]))
        self.spin_grid_h.setValue(int(sub["height"]))

        pal_idx = self._current_palette_idx()
        self.palette_panel.populate(self._level_model, self._resolver, pal_idx, fallback_color_for_tile)

        self.canvas.set_level_view(
            sub["grid"],
            sub.get("events", []),
            self._attrs_map(),
            resolver=self._resolver,
            bg_pixmap=None,
            palette_idx=pal_idx,
            moving_overlays=[],
        )
        self.inspector_panel.update_events_list(sub.get("events", []))

    def _on_palette_changed(self, _: int) -> None:
        self._on_subgrid_selected(self.subgrid_combo.currentIndex())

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

    def _on_resize_subgrid(self) -> None:
        sub = self._current_subgrid()
        if sub is None:
            return
        new_w = self.spin_grid_w.value()
        new_h = self.spin_grid_h.value()
        old_w = int(sub["width"])
        old_h = int(sub["height"])
        if new_w == old_w and new_h == old_h:
            return

        old_grid = sub["grid"]
        new_grid = [[0 for _ in range(new_w)] for _ in range(new_h)]
        for r in range(min(old_h, new_h)):
            for c in range(min(old_w, new_w)):
                new_grid[r][c] = old_grid[r][c]

        sub["width"] = new_w
        sub["height"] = new_h
        sub["grid"] = new_grid

        self._refresh_subgrid_combo(keep_selected=True)
        self.subgrid_modified.emit()
        self.status_message.emit(f"Resized Sub-Grid {sub['subgrid_id']:02d} to {new_w}x{new_h}.")

    def _on_cell_selected(self, col: int, row: int) -> None:
        sub = self._current_subgrid()
        if sub is None:
            return
        raw_val = self.canvas.grid[row][col]
        covered = self.canvas.find_brick_covering(col, row)
        matched_ev = None
        for ev in sub.get("events", []):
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

    def _refresh_subgrid_events(self, select_row: int = -1) -> None:
        sub = self._current_subgrid()
        if sub is None:
            return
        events = sub.get("events", [])
        self.canvas.events = events
        self.inspector_panel.update_events_list(events, select_row=select_row)
        self.canvas.update()

    def _on_apply_cell_event(self, ev_type: str, item_id: int) -> None:
        sub = self._current_subgrid()
        if sub is None or self.canvas.selected_cell is None:
            return

        col, row = self.canvas.selected_cell
        events: list[dict[str, Any]] = [
            ev
            for ev in sub.get("events", [])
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

        sub["events"] = events
        self._refresh_subgrid_events()
        self.subgrid_modified.emit()

    def _on_add_event(self) -> None:
        sub = self._current_subgrid()
        if sub is None:
            QtWidgets.QMessageBox.information(self, "No Sub-Grid Loaded", "Open a JAR file first.")
            return

        dlg = EventEditorDialog(is_new=True, parent=self)
        res = dlg.exec_() if hasattr(dlg, "exec_") else dlg.exec()
        if res != QtWidgets.QDialog.Accepted:
            return

        new_ev = dlg.get_event()
        events = sub.setdefault("events", [])
        if new_ev.get("type") == "raw_tail":
            events.append(new_ev)
            new_idx = len(events) - 1
        else:
            insert_at = next((i for i, e in enumerate(events) if e.get("type") == "raw_tail"), len(events))
            events.insert(insert_at, new_ev)
            new_idx = insert_at

        self._refresh_subgrid_events(select_row=new_idx)
        self.subgrid_modified.emit()

    def _on_edit_event(self, row: int) -> None:
        sub = self._current_subgrid()
        if sub is None:
            return
        events = sub.get("events", [])
        if not (0 <= row < len(events)):
            return

        dlg = EventEditorDialog(event_data=events[row], is_new=False, parent=self)
        res = dlg.exec_() if hasattr(dlg, "exec_") else dlg.exec()
        if res != QtWidgets.QDialog.Accepted:
            return

        events[row] = dlg.get_event()
        self._refresh_subgrid_events(select_row=row)
        self.subgrid_modified.emit()

    def _on_delete_event(self, row: int) -> None:
        sub = self._current_subgrid()
        if sub is None:
            return
        events = sub.get("events", [])
        if not (0 <= row < len(events)):
            return

        events.pop(row)
        self._refresh_subgrid_events(select_row=min(row, len(events) - 1))
        self.subgrid_modified.emit()

    def action_export_json(self) -> None:
        sub = self._current_subgrid()
        if sub is None:
            QtWidgets.QMessageBox.information(self, "No Sub-Grid Loaded", "Open a JAR file first.")
            return
        default_name = f"subgrid_{sub['subgrid_id']:02d}_l{sub['archive_index']}.json"
        out_path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Export Sub-Grid JSON", default_name, "JSON Files (*.json)")
        if not out_path:
            return
        try:
            with open(out_path, "w", encoding="utf-8") as f:
                json.dump(sub, f, indent=2)
            self.status_message.emit(f"Exported sub-grid to '{out_path}'.")
        except Exception as exc:
            QtWidgets.QMessageBox.critical(self, "Export Sub-Grid Error", str(exc))

    def action_import_json(self) -> None:
        sub = self._current_subgrid()
        if self._level_model is None or sub is None:
            QtWidgets.QMessageBox.information(self, "No Sub-Grid Loaded", "Open a JAR file first.")
            return
        in_path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Import Sub-Grid JSON", "", "JSON Files (*.json);;All Files (*)"
        )
        if not in_path:
            return
        try:
            with open(in_path, "r", encoding="utf-8") as f:
                imported = json.load(f)
            if not isinstance(imported, dict) or "grid" not in imported:
                raise ValueError("Invalid sub-grid JSON: missing 'grid'.")

            grid = imported["grid"]
            height = int(imported.get("height", len(grid)))
            width = int(imported.get("width", len(grid[0]) if height > 0 else 0))
            if height <= 0 or width <= 0 or len(grid) != height or any(len(r) != width for r in grid):
                raise ValueError("Imported 'grid' dimensions do not match 'width' and 'height'.")

            sub_id = int(sub["subgrid_id"])
            updated = copy.deepcopy(imported)
            updated["subgrid_id"] = sub_id
            updated["archive_index"] = MOVING_SUBGRID_START + sub_id
            updated["width"] = width
            updated["height"] = height
            updated.setdefault("header_pad", [0, 0])
            updated.setdefault("events", [])

            self._level_model.moving_subgrids[sub_id] = updated
            self._refresh_subgrid_combo(keep_selected=True)
            self.subgrid_modified.emit()
            self.status_message.emit(f"Imported '{os.path.basename(in_path)}' into Sub-Grid {sub_id:02d}.")
        except Exception as exc:
            QtWidgets.QMessageBox.critical(self, "Import Sub-Grid Error", str(exc))
