from __future__ import annotations

import copy
import json
import math
import os
from typing import Any

from Qt import QtCore, QtGui, QtWidgets

from parser import read_archive_bytes
from src.jar_io import JarSession
from src.level_codec import LevelArchiveModel, decode_grid
from src.sprite_loader import BSprite, BrickTilesetResolver
from src.ui.event_editor import EventEditorDialog, default_event_for_type
from src.ui.level_canvas import LevelCanvasWidget, SnapshotHistory, fallback_color_for_tile
from src.ui.level_inspector import LevelInspectorPanel
from src.ui.level_palette import LevelPalettePanel


QAction = getattr(QtGui, "QAction", None) or QtWidgets.QAction


class LevelEditorTab(QtWidgets.QWidget):
    """Main Level Editor tab with layer management, Undo/Redo, palette, canvas, and event inspector."""

    modified = QtCore.Signal()
    history_changed = QtCore.Signal()
    status_message = QtCore.Signal(str)

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._jar_session: JarSession | None = None
        self._level_model: LevelArchiveModel | None = None
        self._resolver: BrickTilesetResolver | None = None
        self._world_bg_cache: dict[str, QtGui.QPixmap] = {}
        self._histories: dict[int, SnapshotHistory] = {}

        self._build_ui()

    def _build_ui(self) -> None:
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)

        # Compact Row 1: Level, Layer, Layers Menu, Scale, JSON I/O
        row1 = QtWidgets.QHBoxLayout()
        row1.setSpacing(4)
        row1.addWidget(QtWidgets.QLabel("Level:"))
        self.level_combo = QtWidgets.QComboBox()
        self.level_combo.setMinimumWidth(145)
        self.level_combo.currentIndexChanged.connect(self._on_level_selected)
        row1.addWidget(self.level_combo)

        row1.addWidget(QtWidgets.QLabel("Layer:"))
        self.layer_combo = QtWidgets.QComboBox()
        self.layer_combo.setMinimumWidth(100)
        self.layer_combo.currentIndexChanged.connect(self._on_layer_selected)
        row1.addWidget(self.layer_combo)

        self.btn_layers = QtWidgets.QPushButton("Layers")
        self.btn_layers.setMenu(self._build_layers_menu())
        row1.addWidget(self.btn_layers)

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

        # Compact Row 2: Palette, display toggles, Undo/Redo buttons
        row2 = QtWidgets.QHBoxLayout()
        row2.setSpacing(6)
        row2.addWidget(QtWidgets.QLabel("Pal:"))
        self.palette_combo = QtWidgets.QComboBox()
        self.palette_combo.addItem("Auto (World)", -1)
        self.palette_combo.currentIndexChanged.connect(self._on_palette_mode_changed)
        row2.addWidget(self.palette_combo)

        self.chk_bg = QtWidgets.QCheckBox("BG")
        self.chk_bg.setChecked(True)
        self.chk_bg.toggled.connect(self._on_view_options_changed)
        row2.addWidget(self.chk_bg)

        self.chk_moving = QtWidgets.QCheckBox("Moving")
        self.chk_moving.setChecked(True)
        self.chk_moving.setToolTip("Show moving_group overlays (opcode 22)")
        self.chk_moving.toggled.connect(self._on_view_options_changed)
        row2.addWidget(self.chk_moving)

        self.chk_guides = QtWidgets.QCheckBox("Guides")
        self.chk_guides.setChecked(True)
        self.chk_guides.toggled.connect(self._on_view_options_changed)
        row2.addWidget(self.chk_guides)

        self.chk_ids = QtWidgets.QCheckBox("IDs")
        self.chk_ids.setChecked(False)
        self.chk_ids.toggled.connect(self._on_view_options_changed)
        row2.addWidget(self.chk_ids)

        row2.addStretch(1)

        self.btn_undo = QtWidgets.QPushButton("Undo")
        self.btn_undo.setToolTip("Undo (Ctrl+Z)")
        self.btn_undo.setEnabled(False)
        self.btn_undo.clicked.connect(self.undo)
        row2.addWidget(self.btn_undo)

        self.btn_redo = QtWidgets.QPushButton("Redo")
        self.btn_redo.setToolTip("Redo (Ctrl+Y)")
        self.btn_redo.setEnabled(False)
        self.btn_redo.clicked.connect(self.redo)
        row2.addWidget(self.btn_redo)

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
        self.canvas.about_to_modify.connect(self._record_undo_state)
        self.canvas.grid_modified.connect(self._on_canvas_grid_modified)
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

    def _build_layers_menu(self) -> QtWidgets.QMenu:
        menu = QtWidgets.QMenu(self)

        act_add_wave = QAction("Add Wave Layer", self)
        act_add_wave.triggered.connect(lambda: self._add_layer("wave", with_waypoint=False))
        menu.addAction(act_add_wave)

        act_add_mov = QAction("Add Moving Layer", self)
        act_add_mov.triggered.connect(lambda: self._add_layer("moving", with_waypoint=False))
        menu.addAction(act_add_mov)

        act_add_mov_wp = QAction("Add Moving Layer + Waypoint Path", self)
        act_add_mov_wp.triggered.connect(lambda: self._add_layer("moving", with_waypoint=True))
        menu.addAction(act_add_mov_wp)

        menu.addSeparator()

        act_dup_wave = QAction("Duplicate Current as Wave", self)
        act_dup_wave.triggered.connect(lambda: self._duplicate_current_layer("wave"))
        menu.addAction(act_dup_wave)

        act_dup_mov = QAction("Duplicate Current as Moving", self)
        act_dup_mov.triggered.connect(lambda: self._duplicate_current_layer("moving"))
        menu.addAction(act_dup_mov)

        menu.addSeparator()

        self.act_layer_up = QAction("Move Layer Up", self)
        self.act_layer_up.triggered.connect(lambda: self._move_current_layer(-1))
        menu.addAction(self.act_layer_up)

        self.act_layer_down = QAction("Move Layer Down", self)
        self.act_layer_down.triggered.connect(lambda: self._move_current_layer(1))
        menu.addAction(self.act_layer_down)

        menu.addSeparator()

        act_clear = QAction("Clear Current Layer", self)
        act_clear.triggered.connect(self._clear_current_layer)
        menu.addAction(act_clear)

        self.act_layer_delete = QAction("Delete Current Layer", self)
        self.act_layer_delete.triggered.connect(self._delete_current_layer)
        menu.addAction(self.act_layer_delete)

        return menu

    def load_data(
        self,
        jar_session: JarSession | None,
        level_model: LevelArchiveModel | None,
        resolver: BrickTilesetResolver | None,
    ) -> None:
        same_model = (level_model is self._level_model) and (level_model is not None)
        prev_level_id = None
        if same_model:
            cur = self._current_level()
            prev_level_id = int(cur["level_index"]) if cur is not None else None
        prev_layer = self.layer_combo.currentData() if (same_model and self.layer_combo.count() > 0) else ("base", 0)

        self._jar_session = jar_session
        self._level_model = level_model
        self._resolver = resolver
        self._world_bg_cache.clear()
        if not same_model:
            self._histories.clear()

        self.palette_combo.blockSignals(True)
        self.palette_combo.clear()
        self.palette_combo.addItem("Auto (World)", -1)
        if resolver is not None:
            for p_idx in range(resolver.sprite.num_palettes):
                self.palette_combo.addItem(f"Palette {p_idx}", p_idx)
        self.palette_combo.blockSignals(False)

        self.level_combo.blockSignals(True)
        self.level_combo.clear()
        target_idx = 0
        if level_model is not None:
            for pos, lvl in enumerate(level_model.levels):
                idx = int(lvl["level_index"])
                self.level_combo.addItem(f"L{idx:02d} (W{lvl['world']}-S{lvl['stage']})", pos)
                if prev_level_id is not None and idx == prev_level_id:
                    target_idx = pos
        self.level_combo.blockSignals(False)

        if self.level_combo.count() > 0:
            self.level_combo.blockSignals(True)
            self.level_combo.setCurrentIndex(target_idx)
            self.level_combo.blockSignals(False)
            self._on_level_selected(target_idx, preferred_layer=prev_layer if same_model else ("base", 0))
        else:
            self.canvas.set_level_view([], [], {})
            self._sync_history_buttons()

    def _attrs_map(self) -> dict[int, dict[str, int]]:
        if not self._level_model:
            return {}
        return {int(a["tile_id"]): a for a in self._level_model.brick_attributes}

    def _current_level(self) -> dict[str, Any] | None:
        if not self._level_model or self.level_combo.count() == 0:
            return None
        pos = int(self.level_combo.currentData())
        if 0 <= pos < len(self._level_model.levels):
            return self._level_model.levels[pos]
        return None

    def _current_history(self) -> SnapshotHistory | None:
        lvl = self._current_level()
        if lvl is None:
            return None
        idx = int(lvl["level_index"])
        hist = self._histories.get(idx)
        if hist is None:
            hist = SnapshotHistory(max_steps=50)
            self._histories[idx] = hist
        return hist

    def _capture_snapshot(self) -> dict[str, Any]:
        lvl = self._current_level()
        if lvl is None:
            return {}
        layer_data = self.layer_combo.currentData() if self.layer_combo.count() > 0 else ("base", 0)
        return {
            "base_grid": copy.deepcopy(lvl["base_grid"]),
            "waves": copy.deepcopy(lvl.get("waves", [])),
            "moving_layers": copy.deepcopy(lvl.get("moving_layers", [])),
            "events": copy.deepcopy(lvl.get("events", [])),
            "layer": layer_data,
        }

    def _apply_snapshot(self, snap: dict[str, Any]) -> None:
        lvl = self._current_level()
        if lvl is None or not snap:
            return
        lvl["base_grid"] = snap["base_grid"]
        lvl["waves"] = snap["waves"]
        lvl["moving_layers"] = snap["moving_layers"]
        lvl["events"] = snap["events"]

        self._rebuild_layer_combo(select_layer=snap.get("layer", ("base", 0)))
        self.inspector_panel.update_events_list(lvl.get("events", []))
        if self.canvas.selected_cell is not None:
            self._on_cell_selected(*self.canvas.selected_cell)
        self.modified.emit()
        self._sync_history_buttons()

    def _record_undo_state(self) -> None:
        hist = self._current_history()
        if hist is None:
            return
        hist.push(self._capture_snapshot())
        self._sync_history_buttons()

    def _sync_history_buttons(self) -> None:
        can_u = self.can_undo()
        can_r = self.can_redo()
        self.btn_undo.setEnabled(can_u)
        self.btn_redo.setEnabled(can_r)
        self.history_changed.emit()

    def can_undo(self) -> bool:
        hist = self._current_history()
        return hist.can_undo() if hist is not None else False

    def can_redo(self) -> bool:
        hist = self._current_history()
        return hist.can_redo() if hist is not None else False

    def undo(self) -> None:
        hist = self._current_history()
        if hist is None or not hist.can_undo():
            return
        prev = hist.undo(self._capture_snapshot())
        if prev is not None:
            self._apply_snapshot(prev)
            self.status_message.emit("Undo level edit.")

    def redo(self) -> None:
        hist = self._current_history()
        if hist is None or not hist.can_redo():
            return
        nxt = hist.redo(self._capture_snapshot())
        if nxt is not None:
            self._apply_snapshot(nxt)
            self.status_message.emit("Redo level edit.")

    # -------------------------------------------------------------------------
    # Layer Management (Waves & Moving Layers)
    # -------------------------------------------------------------------------
    def _update_layer_menu_states(self) -> None:
        lvl = self._current_level()
        has_lvl = lvl is not None and self.layer_combo.count() > 0
        self.btn_layers.setEnabled(has_lvl)
        if not has_lvl:
            return

        kind, sub_idx = self.layer_combo.currentData()
        self.act_layer_delete.setEnabled(kind != "base")
        if kind == "wave":
            total = len(lvl.get("waves", []))
            self.act_layer_up.setEnabled(sub_idx > 0)
            self.act_layer_down.setEnabled(sub_idx < total - 1)
        elif kind == "moving":
            total = len(lvl.get("moving_layers", []))
            self.act_layer_up.setEnabled(sub_idx > 0)
            self.act_layer_down.setEnabled(sub_idx < total - 1)
        else:
            self.act_layer_up.setEnabled(False)
            self.act_layer_down.setEnabled(False)

    def _rebuild_layer_combo(self, select_layer: tuple[str, int] = ("base", 0)) -> None:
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

        target_combo_idx = 0
        for i in range(self.layer_combo.count()):
            if self.layer_combo.itemData(i) == select_layer:
                target_combo_idx = i
                break
        self.layer_combo.setCurrentIndex(target_combo_idx)
        self.layer_combo.blockSignals(False)

        self._on_layer_selected(target_combo_idx)

    def _add_layer(self, kind: str, with_waypoint: bool = False) -> None:
        lvl = self._current_level()
        if lvl is None:
            return
        key = "waves" if kind == "wave" else "moving_layers"
        layers = lvl.setdefault(key, [])
        if len(layers) >= 255:
            QtWidgets.QMessageBox.warning(self, "Layer Limit", "Maximum of 255 layers reached.")
            return

        self._record_undo_state()
        w, h = int(lvl["width"]), int(lvl["height"])
        layers.append([[0 for _ in range(w)] for _ in range(h)])
        new_sub_idx = len(layers) - 1

        if kind == "moving" and with_waypoint:
            events = lvl.setdefault("events", [])
            insert_at = next((i for i, e in enumerate(events) if e.get("type") == "raw_tail"), len(events))
            events.insert(insert_at, default_event_for_type("waypoint_path"))
            self.inspector_panel.update_events_list(events, select_row=insert_at)

        self._rebuild_layer_combo(select_layer=(kind, new_sub_idx))
        self.modified.emit()
        lbl = f"Wave {new_sub_idx + 1}" if kind == "wave" else f"Moving {new_sub_idx + 1}"
        extra = " + default waypoint_path" if (kind == "moving" and with_waypoint) else ""
        self.status_message.emit(f"Added {lbl}{extra} to Level {lvl['level_index']:02d}.")

    def _duplicate_current_layer(self, target_kind: str) -> None:
        lvl = self._current_level()
        if lvl is None or self.layer_combo.count() == 0:
            return
        key = "waves" if target_kind == "wave" else "moving_layers"
        layers = lvl.setdefault(key, [])
        if len(layers) >= 255:
            QtWidgets.QMessageBox.warning(self, "Layer Limit", "Maximum of 255 layers reached.")
            return

        self._record_undo_state()
        layers.append(copy.deepcopy(self.canvas.grid))
        new_sub_idx = len(layers) - 1
        self._rebuild_layer_combo(select_layer=(target_kind, new_sub_idx))
        self.modified.emit()
        lbl = f"Wave {new_sub_idx + 1}" if target_kind == "wave" else f"Moving {new_sub_idx + 1}"
        self.status_message.emit(f"Duplicated current layer as {lbl}.")

    def _move_current_layer(self, delta: int) -> None:
        lvl = self._current_level()
        if lvl is None or self.layer_combo.count() == 0:
            return
        kind, sub_idx = self.layer_combo.currentData()
        if kind not in ("wave", "moving"):
            return
        key = "waves" if kind == "wave" else "moving_layers"
        layers = lvl.get(key, [])
        new_idx = sub_idx + delta
        if not (0 <= new_idx < len(layers)):
            return

        self._record_undo_state()
        layers[sub_idx], layers[new_idx] = layers[new_idx], layers[sub_idx]
        self._rebuild_layer_combo(select_layer=(kind, new_idx))
        self.modified.emit()
        self.status_message.emit(f"Moved layer to position {new_idx + 1}.")

    def _clear_current_layer(self) -> None:
        lvl = self._current_level()
        if lvl is None or not self.canvas.grid:
            return
        if not any(cell != 0 for row in self.canvas.grid for cell in row):
            return

        self._record_undo_state()
        for r in range(len(self.canvas.grid)):
            for c in range(len(self.canvas.grid[r])):
                self.canvas.grid[r][c] = 0
        self.canvas.update()
        if self.canvas.selected_cell is not None:
            self._on_cell_selected(*self.canvas.selected_cell)
        self.modified.emit()
        self.status_message.emit(f"Cleared '{self.layer_combo.currentText()}'.")

    def _delete_current_layer(self) -> None:
        lvl = self._current_level()
        if lvl is None or self.layer_combo.count() == 0:
            return
        kind, sub_idx = self.layer_combo.currentData()
        if kind == "base":
            QtWidgets.QMessageBox.information(self, "Base Grid", "Base Grid cannot be deleted. Use Clear instead.")
            return

        key = "waves" if kind == "wave" else "moving_layers"
        layers = lvl.get(key, [])
        if not (0 <= sub_idx < len(layers)):
            return

        self._record_undo_state()
        removed_name = self.layer_combo.currentText()
        layers.pop(sub_idx)
        if layers:
            next_layer = (kind, min(sub_idx, len(layers) - 1))
        else:
            next_layer = ("base", 0)

        self._rebuild_layer_combo(select_layer=next_layer)
        self.modified.emit()
        self.status_message.emit(f"Deleted '{removed_name}'.")

    # -------------------------------------------------------------------------
    # Overlays & Rendering
    # -------------------------------------------------------------------------
    def _max_subgrid_index(self) -> int:
        if self._level_model is None:
            return 18
        if self._level_model.moving_subgrids:
            return max(self._level_model.moving_subgrids.keys())
        return max(0, len(self._level_model.raw_entries) - self._level_model.subgrid_start - 1)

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
        if self._jar_session.resolve_name(bg_name) is not None:
            if bg_name in self._world_bg_cache:
                return self._world_bg_cache[bg_name]
            img = QtGui.QImage.fromData(self._jar_session.read_file(bg_name), "PNG")
            pm = QtGui.QPixmap.fromImage(img)
            self._world_bg_cache[bg_name] = pm
            return pm

        # Fallback for RAZR V8 builds whose world backgrounds live in /si2[7] BSprite (frames 0 + 1)
        cache_key = f"si2_7_w{world_idx}"
        if cache_key in self._world_bg_cache:
            return self._world_bg_cache[cache_key]

        pm = QtGui.QPixmap()
        si2_name = self._jar_session.resolve_name("si2")
        if si2_name is not None:
            try:
                si2_entries = read_archive_bytes(self._jar_session.read_file(si2_name))
                if len(si2_entries) > 7 and si2_entries[7]:
                    sp = BSprite(si2_entries[7])
                    hud_pal = 0
                    if self._resolver is not None and 0 <= world_idx < len(self._resolver.world_configs):
                        hud_pal = int(self._resolver.world_configs[world_idx][4])
                    pal_idx = 3 if hud_pal == 5 else (4 if hud_pal == 7 else hud_pal)
                    f0 = sp.render_frame(0, pal_idx, preserve_origin=True)
                    f1 = sp.render_frame(1, pal_idx, preserve_origin=True)
                    if not f0.isNull():
                        cw = max(f0.width(), f1.width() if not f1.isNull() else 0)
                        ch = max(f0.height(), 150 + (f1.height() if not f1.isNull() else 0))
                        canvas = QtGui.QImage(cw, ch, QtGui.QImage.Format_ARGB32)
                        canvas.fill(0xFF000000)
                        p = QtGui.QPainter(canvas)
                        p.drawImage(0, 0, f0)
                        if not f1.isNull():
                            p.drawImage(0, 150, f1)
                        p.end()
                        pm = QtGui.QPixmap.fromImage(canvas)
            except Exception:
                pm = QtGui.QPixmap()

        # Fallback for SGH-B3000 builds whose board background lives in /bg[0] BSprite
        if pm.isNull():
            bg_arch = self._jar_session.resolve_name("bg")
            if bg_arch is not None:
                try:
                    bg_entries = read_archive_bytes(self._jar_session.read_file(bg_arch))
                    if bg_entries and bg_entries[0]:
                        sp = BSprite(bg_entries[0])
                        if sp.num_modules >= 2 and 0 < sp.mod_w[0] <= 64:
                            half_w = sp.mod_w[0]
                            row_h = sp.mod_h[0]
                            canvas = QtGui.QImage(half_w * 2, 103, QtGui.QImage.Format_ARGB32)
                            canvas.fill(0x00000000)
                            p = QtGui.QPainter(canvas)
                            for idx in range(2):
                                m_img = sp.get_module_image(idx, 0)
                                if not m_img.isNull():
                                    p.drawImage(0, idx * row_h, m_img)
                                    p.drawImage(half_w, idx * row_h, m_img.mirrored(True, False))
                            p.end()
                            pm = QtGui.QPixmap.fromImage(canvas)
                        else:
                            img = sp.render_frame(0, 0, preserve_origin=True)
                            if not img.isNull():
                                pm = QtGui.QPixmap.fromImage(img)
                except Exception:
                    pm = QtGui.QPixmap()
        self._world_bg_cache[cache_key] = pm
        return pm

    def _build_moving_group_overlays(self, lvl: dict[str, Any]) -> list[tuple[float, float, int, int, int]]:
        if self._level_model is None or self._resolver is None:
            return []

        tp = float(self._level_model.tile_px)
        attrs_map = self._attrs_map()
        overlays: list[tuple[float, float, int, int, int]] = []

        for ev in lvl.get("events", []):
            if ev.get("type") != "moving_group":
                continue
            params = ev.get("params", [])
            if len(params) < 9:
                continue

            layout_mode = int(params[0])
            anchor_col = float(ev.get("x", 0)) / tp
            anchor_row = float(ev.get("y", 0)) / tp
            sub_id = int(params[3])
            max_bricks = int(params[4])
            spacing_px = int(params[6])
            if spacing_px >= 256:
                spacing_px -= 65536
            spacing_cells = spacing_px / tp

            sub_data = self._level_model.moving_subgrids.get(sub_id)
            if sub_data is not None:
                sub_grid = sub_data["grid"]
            else:
                sub_idx = self._level_model.subgrid_start + sub_id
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
        lvl = self._current_level()
        if lvl is None:
            return
        kind, _ = self.layer_combo.currentData() if self.layer_combo.count() > 0 else ("base", 0)
        self.canvas.moving_overlays = self._build_moving_group_overlays(lvl) if kind == "base" else []
        self.canvas.update()

    def refresh_backgrounds(self) -> None:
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

    def _on_level_selected(self, _: int, preferred_layer: tuple[str, int] = ("base", 0)) -> None:
        lvl = self._current_level()
        if lvl is None:
            return

        self._rebuild_layer_combo(select_layer=preferred_layer)
        self.inspector_panel.update_events_list(lvl.get("events", []))
        self._sync_history_buttons()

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
        prof = getattr(self._resolver, "_class_profile", None) if self._resolver is not None else None
        bg_crop = getattr(prof, "bg_crop_offset", None) if prof is not None else None

        self.canvas.set_level_view(
            grid,
            lvl.get("events", []),
            self._attrs_map(),
            resolver=self._resolver,
            bg_pixmap=bg_pm,
            palette_idx=pal_idx,
            moving_overlays=overlays,
            bg_crop_offset=bg_crop,
        )
        self._update_layer_menu_states()
        if self.canvas.selected_cell is not None:
            self._on_cell_selected(*self.canvas.selected_cell)

    def _on_canvas_grid_modified(self) -> None:
        if self.canvas.selected_cell is not None:
            self._on_cell_selected(*self.canvas.selected_cell)
        self.modified.emit()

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
        if lvl is None or not self.canvas.grid:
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
        if self.canvas.grid[row][col] == value:
            return
        self._record_undo_state()
        self.canvas.grid[row][col] = value
        self.canvas.update()
        self.modified.emit()

    def _on_apply_cell_event(self, ev_type: str, item_id: int) -> None:
        lvl = self._current_level()
        if lvl is None or self.canvas.selected_cell is None:
            return

        self._record_undo_state()
        col, row = self.canvas.selected_cell
        events: list[dict[str, Any]] = [
            ev
            for ev in lvl.get("events", [])
            if not (ev.get("type") in ("powerup", "star") and int(ev.get("x", -1)) == col and int(ev.get("y", -1)) == row)
        ]

        if ev_type in ("powerup", "star"):
            tp = self._level_model.tile_px if self._level_model is not None else 10
            new_ev = {
                "type": ev_type,
                "opcode": 21 if ev_type == "star" else 20,
                "x": col,
                "y": row,
                "raw_x": col * tp,
                "raw_y": row * tp,
                "item_id": item_id,
                "unk1": 7,
                "unk2": 0,
            }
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

        tp = self._level_model.tile_px if self._level_model is not None else 10
        sg_base = self._level_model.subgrid_start if self._level_model is not None else 68
        dlg = EventEditorDialog(
            is_new=True,
            max_subgrid_idx=self._max_subgrid_index(),
            tile_px=tp,
            subgrid_base=sg_base,
            board_size=(int(lvl["width"]), int(lvl["height"])),
            subgrids=self._level_model.moving_subgrids if self._level_model else None,
            resolver=self._resolver,
            world_idx=max(0, int(lvl["world"]) - 1),
            parent=self,
        )
        res = dlg.exec_() if hasattr(dlg, "exec_") else dlg.exec()
        if res != QtWidgets.QDialog.Accepted:
            return

        self._record_undo_state()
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

        tp = self._level_model.tile_px if self._level_model is not None else 10
        sg_base = self._level_model.subgrid_start if self._level_model is not None else 68
        dlg = EventEditorDialog(
            event_data=events[row],
            is_new=False,
            max_subgrid_idx=self._max_subgrid_index(),
            tile_px=tp,
            subgrid_base=sg_base,
            board_size=(int(lvl["width"]), int(lvl["height"])),
            subgrids=self._level_model.moving_subgrids if self._level_model else None,
            resolver=self._resolver,
            world_idx=max(0, int(lvl["world"]) - 1),
            parent=self,
        )
        res = dlg.exec_() if hasattr(dlg, "exec_") else dlg.exec()
        if res != QtWidgets.QDialog.Accepted:
            return

        self._record_undo_state()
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

        self._record_undo_state()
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

            self._record_undo_state()
            list_pos = int(self.level_combo.currentData())
            target_idx = int(lvl["level_index"])
            updated = copy.deepcopy(imported)
            updated["level_index"] = target_idx
            updated["archive_index"] = int(lvl.get("archive_index", 2 + target_idx))
            updated["world"] = int(lvl["world"])
            updated["stage"] = int(lvl["stage"])
            updated["width"] = width
            updated["height"] = height

            self._level_model.levels[list_pos] = updated
            self._on_level_selected(self.level_combo.currentIndex())
            self.modified.emit()
            self.status_message.emit(f"Imported '{os.path.basename(in_path)}' into Level {target_idx:02d}.")
        except Exception as exc:
            QtWidgets.QMessageBox.critical(self, "Import Level Error", str(exc))
