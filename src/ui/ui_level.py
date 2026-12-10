from __future__ import annotations

import copy
import json
import math
import os
from typing import Any

from Qt import QtCore, QtGui, QtWidgets

from src.jar_io import JarSession
from src.level_codec import LevelArchiveModel, decode_grid
from src.sprite_loader import BrickTilesetResolver
from src.ui.event_editor import EventEditorDialog
from src.ui.level_canvas import LevelCanvasWidget, fallback_color_for_tile
from src.ui.level_inspector import LevelInspectorPanel
from src.ui.level_palette import LevelPalettePanel


class LevelEditorTab(QtWidgets.QWidget):
    """Main Level Editor tab combining toolbar, palette, canvas, and event inspector."""

    modified = QtCore.Signal()
    status_message = QtCore.Signal(str)

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._jar_session: JarSession | None = None
        self._level_model: LevelArchiveModel | None = None
        self._resolver: BrickTilesetResolver | None = None
        self._world_bg_cache: dict[str, QtGui.QPixmap] = {}

        self._build_ui()

    def _build_ui(self) -> None:
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)

        # Compact Row 1: Level, Layer, Scale, JSON I/O
        row1 = QtWidgets.QHBoxLayout()
        row1.setSpacing(4)
        row1.addWidget(QtWidgets.QLabel("Level:"))
        self.level_combo = QtWidgets.QComboBox()
        self.level_combo.setMinimumWidth(165)
        self.level_combo.currentIndexChanged.connect(self._on_level_selected)
        row1.addWidget(self.level_combo)

        row1.addWidget(QtWidgets.QLabel("Layer:"))
        self.layer_combo = QtWidgets.QComboBox()
        self.layer_combo.setMinimumWidth(105)
        self.layer_combo.currentIndexChanged.connect(self._on_layer_selected)
        row1.addWidget(self.layer_combo)

        row1.addWidget(QtWidgets.QLabel("Scale:"))
        self.scale_combo = QtWidgets.QComboBox()
        for factor in (1, 2, 3, 4, 5, 6):
            self.scale_combo.addItem(f"{factor}x", factor)
        self.scale_combo.setCurrentIndex(0)  # Default 1x
        self.scale_combo.currentIndexChanged.connect(self._on_scale_changed)
        row1.addWidget(self.scale_combo)

        row1.addStretch(1)

        btn_import = QtWidgets.QPushButton("Import JSON...")
        btn_import.clicked.connect(self.action_import_level_json)
        row1.addWidget(btn_import)

        btn_export = QtWidgets.QPushButton("Export JSON...")
        btn_export.clicked.connect(self.action_export_level_json)
        row1.addWidget(btn_export)
        layout.addLayout(row1)

        # Compact Row 2: Palette selector and display toggles
        row2 = QtWidgets.QHBoxLayout()
        row2.setSpacing(6)
        row2.addWidget(QtWidgets.QLabel("Palette:"))
        self.palette_combo = QtWidgets.QComboBox()
        self.palette_combo.addItem("Auto (World)", -1)
        self.palette_combo.currentIndexChanged.connect(self._on_palette_mode_changed)
        row2.addWidget(self.palette_combo)

        self.chk_bg = QtWidgets.QCheckBox("BG")
        self.chk_bg.setChecked(True)
        self.chk_bg.toggled.connect(self._on_view_options_changed)
        row2.addWidget(self.chk_bg)

        self.chk_moving = QtWidgets.QCheckBox("Moving Groups")
        self.chk_moving.setChecked(True)
        self.chk_moving.toggled.connect(self._on_view_options_changed)
        row2.addWidget(self.chk_moving)

        self.chk_guides = QtWidgets.QCheckBox("Guides")
        self.chk_guides.setChecked(True)
        self.chk_guides.toggled.connect(self._on_view_options_changed)
        row2.addWidget(self.chk_guides)

        self.chk_ids = QtWidgets.QCheckBox("Tile IDs")
        self.chk_ids.setChecked(False)
        self.chk_ids.toggled.connect(self._on_view_options_changed)
        row2.addWidget(self.chk_ids)

        row2.addStretch(1)
        layout.addLayout(row2)

        # 3-pane splitter tuned for >= 800x600
        splitter = QtWidgets.QSplitter(QtCore.Qt.Horizontal)

        self.palette_panel = LevelPalettePanel()
        self.palette_panel.brush_changed.connect(self._on_brush_changed)
        splitter.addWidget(self.palette_panel)

        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(False)
        scroll.setAlignment(QtCore.Qt.AlignCenter)
        scroll.setMinimumWidth(250)
        self.canvas = LevelCanvasWidget()
        self.canvas.cell_selected.connect(self._on_cell_selected)
        self.canvas.brick_picked.connect(self._on_brick_picked)
        self.canvas.grid_modified.connect(self.modified.emit)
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

    def load_data(
        self,
        jar_session: JarSession | None,
        level_model: LevelArchiveModel | None,
        resolver: BrickTilesetResolver | None,
    ) -> None:
        self._jar_session = jar_session
        self._level_model = level_model
        self._resolver = resolver
        self._world_bg_cache.clear()

        self.palette_combo.blockSignals(True)
        self.palette_combo.clear()
        self.palette_combo.addItem("Auto (World)", -1)
        if resolver is not None:
            for p_idx in range(resolver.sprite.num_palettes):
                self.palette_combo.addItem(f"Palette {p_idx}", p_idx)
        self.palette_combo.blockSignals(False)

        self.level_combo.blockSignals(True)
        self.level_combo.clear()
        if level_model is not None:
            for lvl in level_model.levels:
                idx = lvl["level_index"]
                self.level_combo.addItem(f"L{idx:02d} (W{lvl['world']}-S{lvl['stage']})", idx)
        self.level_combo.blockSignals(False)

        if self.level_combo.count() > 0:
            self._on_level_selected(0)
        else:
            self.canvas.set_level_view([], [], {})

    def _attrs_map(self) -> dict[int, dict[str, int]]:
        if not self._level_model:
            return {}
        return {int(a["tile_id"]): a for a in self._level_model.brick_attributes}

    def _current_level(self) -> dict[str, Any] | None:
        if not self._level_model or self.level_combo.count() == 0:
            return None
        return self._level_model.levels[int(self.level_combo.currentData())]

    def _max_subgrid_index(self) -> int:
        if self._level_model is None:
            return 18
        return max(0, len(self._level_model.raw_entries) - 69)

    def _resolved_palette_for_world(self, world_idx: int) -> int:
        selected = self.palette_combo.currentData()
        if selected is not None and int(selected) >= 0:
            return int(selected)
        if self._resolver is not None:
            return self._resolver.get_world_palette(world_idx)
        return 0

    def _get_world_bg_pixmap(self, world_idx: int) -> QtGui.QPixmap:
        if self._jar_session is None:
            return QtGui.QPixmap()
        bg_name = (
            self._resolver.get_world_bg_name(world_idx)
            if self._resolver is not None
            else f"bg0{(world_idx % 8) + 1}"
        )
        if bg_name in self._world_bg_cache:
            return self._world_bg_cache[bg_name]

        if self._jar_session.resolve_name(bg_name) is not None:
            img = QtGui.QImage.fromData(self._jar_session.read_file(bg_name), "PNG")
            pm = QtGui.QPixmap.fromImage(img)
        else:
            pm = QtGui.QPixmap()
        self._world_bg_cache[bg_name] = pm
        return pm

    def _build_moving_group_overlays(self, lvl: dict[str, Any]) -> list[tuple[float, float, int, int, int]]:
        """Resolve opcode 22 moving_group sub-grids from in-memory moving_subgrids (/l[68 + params[3]])."""
        if self._level_model is None or self._resolver is None:
            return []

        attrs_map = self._attrs_map()
        overlays: list[tuple[float, float, int, int, int]] = []

        for ev in lvl.get("events", []):
            if ev.get("type") != "moving_group":
                continue
            params = ev.get("params", [])
            if len(params) < 9:
                continue

            layout_mode = int(params[0])
            anchor_col = float(ev.get("x", 0)) / 10.0
            anchor_row = float(ev.get("y", 0)) / 10.0
            sub_id = int(params[3])
            max_bricks = int(params[4])
            spacing_px = int(params[6])
            if spacing_px >= 256:
                spacing_px -= 65536
            spacing_cells = spacing_px / 10.0

            sub_data = self._level_model.moving_subgrids.get(sub_id)
            if sub_data is not None:
                sub_grid = sub_data["grid"]
            else:
                sub_idx = 68 + sub_id
                if sub_idx < 0 or sub_idx >= len(self._level_model.raw_entries):
                    continue
                sub_raw = self._level_model.raw_entries[sub_idx]
                if len(sub_raw) < 4:
                    continue
                sw, sh = sub_raw[0], sub_raw[1]
                if len(sub_raw) < 4 + sw * sh:
                    continue
                sub_grid = decode_grid(sub_raw[4 : 4 + sw * sh], sw, sh)

            extracted = self._resolver.extract_bricks_from_grid(sub_grid)
            if max_bricks > 0:
                extracted = extracted[:max_bricks]
            if not extracted:
                continue

            total_slots = max_bricks if max_bricks > 0 else len(extracted)
            acc_cells = 0

            for idx, (_, _, tid, span_w, span_h) in enumerate(extracted):
                attr = attrs_map.get(tid)
                is_spacer = bool(attr and int(attr["material_type"]) == 14)

                if layout_mode == 0:
                    if not is_spacer:
                        gx = anchor_col - (span_w / 2.0)
                        base_y = (anchor_row + acc_cells) if spacing_px >= 0 else (anchor_row - acc_cells)
                        gy = base_y + (idx * spacing_cells)
                        overlays.append((gx, gy, tid, span_w, span_h))
                    acc_cells += span_h
                elif layout_mode == 1:
                    if not is_spacer:
                        gx = anchor_col + acc_cells
                        gy = anchor_row + (idx * spacing_cells) - (span_h / 2.0)
                        overlays.append((gx, gy, tid, span_w, span_h))
                    acc_cells += span_w
                elif layout_mode in (2, 4):
                    if not is_spacer:
                        angle = (2.0 * math.pi * idx) / max(1, total_slots)
                        gx = anchor_col + math.cos(angle) * spacing_cells - (span_w / 2.0)
                        gy = anchor_row - math.sin(angle) * spacing_cells - (span_h / 2.0)
                        overlays.append((gx, gy, tid, span_w, span_h))

        return overlays

    def refresh_moving_overlays(self) -> None:
        """Refresh moving_group overlays on the canvas after a sub-grid is edited."""
        lvl = self._current_level()
        if lvl is None:
            return
        kind, _ = self.layer_combo.currentData() if self.layer_combo.count() > 0 else ("base", 0)
        self.canvas.moving_overlays = self._build_moving_group_overlays(lvl) if kind == "base" else []
        self.canvas.update()

    def refresh_backgrounds(self) -> None:
        """Clear cached world background PNGs and redraw the active level."""
        self._world_bg_cache.clear()
        lvl = self._current_level()
        if lvl is None:
            return
        world_idx = int(lvl["world"]) - 1
        self.canvas.bg_pixmap = self._get_world_bg_pixmap(world_idx)
        self.canvas.update()

    def _refresh_canvas_events(self, select_row: int = -1) -> None:
        lvl = self._current_level()
        if lvl is None:
            return
        events = lvl.get("events", [])
        kind, _ = self.layer_combo.currentData() if self.layer_combo.count() > 0 else ("base", 0)
        self.canvas.events = events
        self.canvas.moving_overlays = self._build_moving_group_overlays(lvl) if kind == "base" else []
        self.inspector_panel.update_events_list(events, select_row=select_row)
        self.canvas.update()

    def _on_level_selected(self, _: int) -> None:
        lvl = self._current_level()
        if lvl is None:
            return

        self.layer_combo.blockSignals(True)
        self.layer_combo.clear()
        self.layer_combo.addItem("Base Grid", ("base", 0))
        for w_idx in range(len(lvl.get("waves", []))):
            self.layer_combo.addItem(f"Wave {w_idx + 1}", ("wave", w_idx))
        for m_idx in range(len(lvl.get("moving_layers", []))):
            self.layer_combo.addItem(f"Moving {m_idx + 1}", ("moving", m_idx))
        self.layer_combo.blockSignals(False)

        self._on_layer_selected(0)
        self.inspector_panel.update_events_list(lvl.get("events", []))

    def _on_layer_selected(self, _: int) -> None:
        lvl = self._current_level()
        if lvl is None or self._level_model is None or self.layer_combo.count() == 0:
            return

        kind, sub_idx = self.layer_combo.currentData()
        if kind == "base":
            grid = lvl["base_grid"]
        elif kind == "wave":
            grid = lvl["waves"][sub_idx]
        else:
            grid = lvl["moving_layers"][sub_idx]

        world_idx = int(lvl["world"]) - 1
        pal_idx = self._resolved_palette_for_world(world_idx)
        self.palette_panel.populate(self._level_model, self._resolver, pal_idx, fallback_color_for_tile)

        bg_pm = self._get_world_bg_pixmap(world_idx)
        overlays = self._build_moving_group_overlays(lvl) if kind == "base" else []

        self.canvas.set_level_view(
            grid,
            lvl.get("events", []),
            self._attrs_map(),
            resolver=self._resolver,
            bg_pixmap=bg_pm,
            palette_idx=pal_idx,
            moving_overlays=overlays,
        )

    def _on_scale_changed(self, _: int) -> None:
        self.canvas.set_scale(int(self.scale_combo.currentData()))

    def _on_palette_mode_changed(self, _: int) -> None:
        self._on_layer_selected(self.layer_combo.currentIndex())

    def _on_view_options_changed(self, _: bool) -> None:
        self.canvas.show_background = self.chk_bg.isChecked()
        self.canvas.show_moving_groups = self.chk_moving.isChecked()
        self.canvas.show_event_guides = self.chk_guides.isChecked()
        self.canvas.show_tile_ids = self.chk_ids.isChecked()
        self.canvas.update()

    def _on_brush_changed(self, tile_id: int, stamp_w: int, stamp_h: int) -> None:
        self.canvas.set_brush(tile_id, stamp_w, stamp_h)

    def _on_brick_picked(self, tile_id: int, span_w: int, span_h: int) -> None:
        self.palette_panel.select_brick(tile_id, preferred_w=span_w, preferred_h=span_h)

    def _on_cell_selected(self, col: int, row: int) -> None:
        lvl = self._current_level()
        if lvl is None:
            return
        raw_val = self.canvas.grid[row][col]
        covered = self.canvas.find_brick_covering(col, row)
        matched_ev = None
        for ev in lvl.get("events", []):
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
        self.modified.emit()

    def _on_apply_cell_event(self, ev_type: str, item_id: int) -> None:
        lvl = self._current_level()
        if lvl is None or self.canvas.selected_cell is None:
            return

        col, row = self.canvas.selected_cell
        events: list[dict[str, Any]] = [
            ev
            for ev in lvl.get("events", [])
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
            # Insert before any raw_tail entry so opcode stream stays valid
            insert_at = next((i for i, e in enumerate(events) if e.get("type") == "raw_tail"), len(events))
            events.insert(insert_at, new_ev)

        lvl["events"] = events
        self._refresh_canvas_events()
        self.modified.emit()

    def _on_add_event(self) -> None:
        lvl = self._current_level()
        if lvl is None:
            QtWidgets.QMessageBox.information(self, "No Level Loaded", "Open a JAR file first.")
            return

        dlg = EventEditorDialog(is_new=True, max_subgrid_idx=self._max_subgrid_index(), parent=self)
        res = dlg.exec_() if hasattr(dlg, "exec_") else dlg.exec()
        if res != QtWidgets.QDialog.Accepted:
            return

        new_ev = dlg.get_event()
        events = lvl.setdefault("events", [])
        if new_ev.get("type") == "raw_tail":
            events.append(new_ev)
            new_idx = len(events) - 1
        else:
            insert_at = next((i for i, e in enumerate(events) if e.get("type") == "raw_tail"), len(events))
            events.insert(insert_at, new_ev)
            new_idx = insert_at

        self._refresh_canvas_events(select_row=new_idx)
        self.modified.emit()
        self.status_message.emit(f"Added '{new_ev['type']}' event to Level {lvl['level_index']:02d}.")

    def _on_edit_event(self, row: int) -> None:
        lvl = self._current_level()
        if lvl is None:
            return
        events = lvl.get("events", [])
        if not (0 <= row < len(events)):
            return

        dlg = EventEditorDialog(
            event_data=events[row],
            is_new=False,
            max_subgrid_idx=self._max_subgrid_index(),
            parent=self,
        )
        res = dlg.exec_() if hasattr(dlg, "exec_") else dlg.exec()
        if res != QtWidgets.QDialog.Accepted:
            return

        events[row] = dlg.get_event()
        self._refresh_canvas_events(select_row=row)
        self.modified.emit()
        self.status_message.emit(f"Updated '{events[row]['type']}' event.")

    def _on_delete_event(self, row: int) -> None:
        lvl = self._current_level()
        if lvl is None:
            return
        events = lvl.get("events", [])
        if not (0 <= row < len(events)):
            return

        removed = events.pop(row)
        next_sel = min(row, len(events) - 1)
        self._refresh_canvas_events(select_row=next_sel)
        self.modified.emit()
        self.status_message.emit(f"Deleted '{removed.get('type', 'event')}' event.")

    def action_export_level_json(self) -> None:
        lvl = self._current_level()
        if lvl is None:
            QtWidgets.QMessageBox.information(self, "No Level Loaded", "Open a JAR file first.")
            return

        default_name = f"level_{lvl['level_index']:02d}_w{lvl['world']}_s{lvl['stage']}.json"
        out_path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Export Level JSON", default_name, "JSON Files (*.json)")
        if not out_path:
            return

        try:
            with open(out_path, "w", encoding="utf-8") as f:
                json.dump(lvl, f, indent=2)
            self.status_message.emit(f"Exported level to '{out_path}'.")
        except Exception as exc:
            QtWidgets.QMessageBox.critical(self, "Export Level Error", str(exc))

    def action_import_level_json(self) -> None:
        lvl = self._current_level()
        if self._level_model is None or lvl is None:
            QtWidgets.QMessageBox.information(self, "No Level Loaded", "Open a JAR file first.")
            return

        in_path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Import Level JSON", "", "JSON Files (*.json);;All Files (*)"
        )
        if not in_path:
            return

        try:
            with open(in_path, "r", encoding="utf-8") as f:
                imported = json.load(f)

            if not isinstance(imported, dict) or "base_grid" not in imported:
                raise ValueError("Invalid level JSON: missing 'base_grid'.")

            width = int(imported.get("width", len(imported["base_grid"][0])))
            height = int(imported.get("height", len(imported["base_grid"])))
            if len(imported["base_grid"]) != height or any(len(r) != width for r in imported["base_grid"]):
                raise ValueError("Imported 'base_grid' dimensions do not match 'width' and 'height'.")

            target_idx = int(lvl["level_index"])
            updated = copy.deepcopy(imported)
            updated["level_index"] = target_idx
            updated["world"] = (target_idx // 8) + 1
            updated["stage"] = (target_idx % 8) + 1
            updated["width"] = width
            updated["height"] = height

            self._level_model.levels[target_idx] = updated
            self._on_level_selected(self.level_combo.currentIndex())
            self.modified.emit()
            self.status_message.emit(f"Imported '{os.path.basename(in_path)}' into Level {target_idx:02d}.")
        except Exception as exc:
            QtWidgets.QMessageBox.critical(self, "Import Level Error", str(exc))
