from __future__ import annotations

import copy
from typing import Any

from Qt import QtCore, QtWidgets

from src.level_codec import POWERUP_NAMES
from src.ui.moving_preview import MovingGroupPreviewWidget


EVENT_TYPES: list[tuple[str, str]] = [
    ("powerup", "Power-Up Drop (opcode 20)"),
    ("star", "Secret Star / Gift (opcode 21)"),
    ("moving_group", "Moving Brick Group (opcode 22)"),
    ("boss_spawn", "Boss Spawn (opcode 30)"),
    ("minigame_config", "Minigame Config (opcode 31)"),
    ("rush_config", "Brick Rush Config (opcode 32)"),
    ("speed_config", "Speed Config (opcode 33)"),
    ("waypoint_path", "Waypoint Path (opcode 8)"),
    ("control_marker", "Control Marker (opcode 1)"),
    ("raw_tail", "Raw Tail Bytes"),
]

MOVING_MODES: list[tuple[int, str]] = [
    (0, "0 - Vertical Conveyor"),
    (1, "1 - Horizontal Conveyor"),
    (2, "2 - Circular Orbit"),
    (4, "4 - Circular Orbit (Alt)"),
]


def _u16_to_s16(val: int) -> int:
    v = int(val) & 0xFFFF
    return v - 65536 if v >= 32768 else v


def _s16_to_u16(val: int) -> int:
    return int(val) & 0xFFFF


def default_event_for_type(ev_type: str, tile_px: int = 10) -> dict[str, Any]:
    tp = max(1, int(tile_px))
    if ev_type == "powerup":
        return {
            "type": "powerup",
            "opcode": 20,
            "x": 0,
            "y": 0,
            "raw_x": 0,
            "raw_y": 0,
            "item_id": 6,
            "unk1": 7,
            "unk2": 0,
        }
    if ev_type == "star":
        return {
            "type": "star",
            "opcode": 21,
            "x": 0,
            "y": 0,
            "raw_x": 0,
            "raw_y": 0,
            "item_id": 51,
            "unk1": 7,
            "unk2": 0,
        }
    if ev_type == "moving_group":
        return {
            "type": "moving_group",
            "opcode": 22,
            "x": 11 * tp,
            "y": 10 * tp,
            "unk1": 0,
            "unk2": 0,
            "params": [2, 45, 10, 0, 6, 40, 4 * tp, 0, 0],
        }
    if ev_type == "boss_spawn":
        return {
            "type": "boss_spawn",
            "opcode": 30,
            "x": 11 * tp,
            "y": 5 * tp,
            "param": 0,
            "unk1": 0,
            "unk_mid": [0, 0, 0],
        }
    if ev_type == "minigame_config":
        return {
            "type": "minigame_config",
            "opcode": 31,
            "x": 0,
            "y": 0,
            "unk1": 0,
            "unk2": 0,
            "params": [0] * 9,
        }
    if ev_type == "rush_config":
        return {
            "type": "rush_config",
            "opcode": 32,
            "header": [0] * 6,
            "params": [0] * 5,
        }
    if ev_type == "speed_config":
        return {
            "type": "speed_config",
            "opcode": 33,
            "header": [0] * 6,
            "params": [0] * 4,
        }
    if ev_type == "waypoint_path":
        return {
            "type": "waypoint_path",
            "opcode": 8,
            "values": [0] * 12,
        }
    if ev_type == "control_marker":
        return {
            "type": "control_marker",
            "opcode": 1,
            "args": [0, 0],
        }
    return {
        "type": "raw_tail",
        "hex": "",
    }


class EventEditorDialog(QtWidgets.QDialog):
    """Modal dialog for creating or editing a single /l event entry."""

    def __init__(
        self,
        event_data: dict[str, Any] | None = None,
        is_new: bool = False,
        max_subgrid_idx: int = 18,
        tile_px: int = 10,
        subgrid_base: int = 68,
        board_size: tuple[int, int] = (23, 20),
        subgrids: dict[int, dict[str, Any]] | None = None,
        resolver: Any | None = None,
        world_idx: int = 0,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Add Event" if is_new else "Edit Event")
        self.setModal(True)

        self._is_new = is_new
        self._max_subgrid_idx = max(0, int(max_subgrid_idx))
        self._tile_px = max(1, int(tile_px))
        self._subgrid_base = int(subgrid_base)
        self._board_size = board_size
        self._subgrids = subgrids
        self._resolver = resolver
        self._world_idx = int(world_idx)
        self._page_index: dict[str, int] = {}
        self._event = (
            copy.deepcopy(event_data)
            if event_data is not None
            else default_event_for_type("moving_group", tile_px=self._tile_px)
        )

        self._build_ui()
        self._load_event(self._event)

    @staticmethod
    def _make_spin(lo: int, hi: int, val: int = 0) -> QtWidgets.QSpinBox:
        sp = QtWidgets.QSpinBox()
        sp.setRange(lo, hi)
        sp.setValue(val)
        return sp

    def _build_ui(self) -> None:
        self.setMinimumWidth(680)
        main_layout = QtWidgets.QVBoxLayout(self)

        # Event type selector
        type_row = QtWidgets.QHBoxLayout()
        type_row.addWidget(QtWidgets.QLabel("Event Type:"))
        self.type_combo = QtWidgets.QComboBox()
        for key, label in EVENT_TYPES:
            self.type_combo.addItem(label, key)
        self.type_combo.setEnabled(self._is_new)
        self.type_combo.currentIndexChanged.connect(self._on_type_changed)
        type_row.addWidget(self.type_combo, 1)
        main_layout.addLayout(type_row)

        self.stack = QtWidgets.QStackedWidget()
        main_layout.addWidget(self.stack, 1)

        # --- Power-Up / Star (opcode 20 / 21) ---
        item_page = QtWidgets.QWidget()
        item_form = QtWidgets.QFormLayout(item_page)
        self.item_x = self._make_spin(-3276, 3276)
        self.item_y = self._make_spin(-3276, 3276)
        self.item_id = self._make_spin(1, 65536, 6)
        self.item_preset = QtWidgets.QComboBox()
        self.item_preset.addItem("(Custom ID)", -1)
        for pid, pname in sorted(POWERUP_NAMES.items()):
            self.item_preset.addItem(f"{pid:02d} - {pname}", pid)
        self.item_unk1 = self._make_spin(0, 255, 7)
        self.item_unk2 = self._make_spin(0, 255, 0)

        self.item_preset.currentIndexChanged.connect(self._on_item_preset_changed)
        self.item_id.valueChanged.connect(self._sync_item_preset_from_spin)

        item_form.addRow("Tile X:", self.item_x)
        item_form.addRow("Tile Y:", self.item_y)
        item_form.addRow("Preset:", self.item_preset)
        item_form.addRow("Item ID:", self.item_id)
        item_form.addRow("Header Byte 1 (unk1):", self.item_unk1)
        item_form.addRow("Padding Byte (unk2):", self.item_unk2)

        item_idx = self.stack.addWidget(item_page)
        self._page_index["powerup"] = item_idx
        self._page_index["star"] = item_idx

        # --- Moving Group (opcode 22) + Live Preview ---
        mg_page = QtWidgets.QWidget()
        mg_root = QtWidgets.QHBoxLayout(mg_page)
        mg_root.setContentsMargins(0, 0, 0, 0)

        mg_form_widget = QtWidgets.QWidget()
        mg_form = QtWidgets.QFormLayout(mg_form_widget)
        self.mg_x = self._make_spin(0, 65535)
        self.mg_y = self._make_spin(0, 65535)
        self.mg_mode = QtWidgets.QComboBox()
        for code, desc in MOVING_MODES:
            self.mg_mode.addItem(desc, code)

        self.mg_speed = self._make_spin(-32768, 32767)
        self.mg_damping = self._make_spin(0, 65535)
        self.mg_subgrid = self._make_spin(0, max(32, self._max_subgrid_idx))
        self.mg_subgrid_lbl = QtWidgets.QLabel(f"/l[{self._subgrid_base}]")
        self.mg_subgrid.valueChanged.connect(
            lambda v: self.mg_subgrid_lbl.setText(f"/l[{self._subgrid_base + v}]")
        )
        sub_row = QtWidgets.QHBoxLayout()
        sub_row.addWidget(self.mg_subgrid)
        sub_row.addWidget(self.mg_subgrid_lbl)

        self.mg_count = self._make_spin(0, 65535)
        self.mg_impulse = self._make_spin(0, 65535)
        self.mg_spacing = self._make_spin(-32768, 32767)
        self.mg_bound1 = self._make_spin(-32768, 32767)
        self.mg_bound2 = self._make_spin(-32768, 32767)
        self.mg_unk1 = self._make_spin(0, 255)
        self.mg_unk2 = self._make_spin(0, 255)

        mg_form.addRow("Anchor X (px):", self.mg_x)
        mg_form.addRow("Anchor Y (px):", self.mg_y)
        mg_form.addRow("Movement Mode:", self.mg_mode)
        mg_form.addRow("Speed (signed):", self.mg_speed)
        mg_form.addRow("Damping:", self.mg_damping)
        mg_form.addRow("Sub-Grid Index:", sub_row)
        mg_form.addRow("Brick Count:", self.mg_count)
        mg_form.addRow("Hit Impulse:", self.mg_impulse)
        mg_form.addRow("Spacing / Radius:", self.mg_spacing)
        mg_form.addRow("Bound / Param 7:", self.mg_bound1)
        mg_form.addRow("Bound / Param 8:", self.mg_bound2)
        mg_form.addRow("unk1:", self.mg_unk1)
        mg_form.addRow("unk2:", self.mg_unk2)

        self.mg_preview = MovingGroupPreviewWidget(
            board_size=self._board_size,
            tile_px=self._tile_px,
            subgrids=self._subgrids,
            resolver=self._resolver,
            world_idx=self._world_idx,
            parent=mg_page,
        )
        mg_root.addWidget(mg_form_widget, 0)
        mg_root.addWidget(self.mg_preview, 1)

        for spin in (
            self.mg_x,
            self.mg_y,
            self.mg_speed,
            self.mg_damping,
            self.mg_subgrid,
            self.mg_count,
            self.mg_impulse,
            self.mg_spacing,
            self.mg_bound1,
            self.mg_bound2,
        ):
            spin.valueChanged.connect(self._update_moving_preview)
        self.mg_mode.currentIndexChanged.connect(self._update_moving_preview)

        self._page_index["moving_group"] = self.stack.addWidget(mg_page)

        # --- Boss Spawn (opcode 30) ---
        bs_page = QtWidgets.QWidget()
        bs_form = QtWidgets.QFormLayout(bs_page)
        self.bs_x = self._make_spin(-32768, 32767)
        self.bs_y = self._make_spin(-32768, 32767)
        self.bs_param = self._make_spin(0, 65535)
        self.bs_unk1 = self._make_spin(0, 255)
        self.bs_mid = [self._make_spin(0, 255) for _ in range(3)]
        mid_row = QtWidgets.QHBoxLayout()
        for sp in self.bs_mid:
            mid_row.addWidget(sp)
        bs_form.addRow("X (px):", self.bs_x)
        bs_form.addRow("Y (px):", self.bs_y)
        bs_form.addRow("Param:", self.bs_param)
        bs_form.addRow("unk1:", self.bs_unk1)
        bs_form.addRow("unk_mid (3B):", mid_row)
        self._page_index["boss_spawn"] = self.stack.addWidget(bs_page)

        # --- Minigame Config (opcode 31) ---
        mc_page = QtWidgets.QWidget()
        mc_form = QtWidgets.QFormLayout(mc_page)
        self.mc_x = self._make_spin(-32768, 32767)
        self.mc_y = self._make_spin(-32768, 32767)
        self.mc_unk1 = self._make_spin(0, 255)
        self.mc_unk2 = self._make_spin(0, 255)
        self.mc_params = [self._make_spin(0, 65535) for _ in range(9)]
        mc_form.addRow("X (px):", self.mc_x)
        mc_form.addRow("Y (px):", self.mc_y)
        mc_form.addRow("unk1:", self.mc_unk1)
        mc_form.addRow("unk2:", self.mc_unk2)
        mc_grid = QtWidgets.QGridLayout()
        for idx, sp in enumerate(self.mc_params):
            mc_grid.addWidget(QtWidgets.QLabel(f"P{idx}:"), idx // 3, (idx % 3) * 2)
            mc_grid.addWidget(sp, idx // 3, (idx % 3) * 2 + 1)
        mc_form.addRow("Params (9x u16):", mc_grid)
        self._page_index["minigame_config"] = self.stack.addWidget(mc_page)

        # --- Brick Rush Config (opcode 32) ---
        rc_page = QtWidgets.QWidget()
        rc_form = QtWidgets.QFormLayout(rc_page)
        self.rc_header = [self._make_spin(0, 255) for _ in range(6)]
        self.rc_params = [self._make_spin(0, 65535) for _ in range(5)]
        rc_hdr_row = QtWidgets.QHBoxLayout()
        for sp in self.rc_header:
            rc_hdr_row.addWidget(sp)
        rc_form.addRow("Header (6B):", rc_hdr_row)
        for idx, sp in enumerate(self.rc_params):
            rc_form.addRow(f"Param {idx}:", sp)
        self._page_index["rush_config"] = self.stack.addWidget(rc_page)

        # --- Speed Config (opcode 33) ---
        sc_page = QtWidgets.QWidget()
        sc_form = QtWidgets.QFormLayout(sc_page)
        self.sc_header = [self._make_spin(0, 255) for _ in range(6)]
        self.sc_params = [self._make_spin(0, 65535) for _ in range(4)]
        sc_hdr_row = QtWidgets.QHBoxLayout()
        for sp in self.sc_header:
            sc_hdr_row.addWidget(sp)
        sc_form.addRow("Header (6B):", sc_hdr_row)
        for idx, sp in enumerate(self.sc_params):
            sc_form.addRow(f"Param {idx}:", sp)
        self._page_index["speed_config"] = self.stack.addWidget(sc_page)

        # --- Waypoint Path (opcode 8) ---
        wp_page = QtWidgets.QWidget()
        wp_layout = QtWidgets.QVBoxLayout(wp_page)
        wp_layout.addWidget(QtWidgets.QLabel("Signed 16-bit values (comma-separated):"))
        self.wp_edit = QtWidgets.QPlainTextEdit()
        self.wp_edit.setMaximumHeight(120)
        wp_layout.addWidget(self.wp_edit)
        wp_layout.addStretch(1)
        self._page_index["waypoint_path"] = self.stack.addWidget(wp_page)

        # --- Control Marker (opcode 1) ---
        cm_page = QtWidgets.QWidget()
        cm_form = QtWidgets.QFormLayout(cm_page)
        self.cm_arg0 = self._make_spin(0, 255)
        self.cm_arg1 = self._make_spin(0, 255)
        cm_form.addRow("Arg 0:", self.cm_arg0)
        cm_form.addRow("Arg 1:", self.cm_arg1)
        self._page_index["control_marker"] = self.stack.addWidget(cm_page)

        # --- Raw Tail Bytes ---
        rt_page = QtWidgets.QWidget()
        rt_layout = QtWidgets.QVBoxLayout(rt_page)
        rt_layout.addWidget(QtWidgets.QLabel("Hex payload (even number of hex characters):"))
        self.rt_hex = QtWidgets.QPlainTextEdit()
        self.rt_hex.setMaximumHeight(140)
        rt_layout.addWidget(self.rt_hex)
        rt_layout.addStretch(1)
        self._page_index["raw_tail"] = self.stack.addWidget(rt_page)

        # OK / Cancel buttons
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel
        )
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        main_layout.addWidget(buttons)

    def _on_item_preset_changed(self, _: int) -> None:
        pid = self.item_preset.currentData()
        if pid is not None and int(pid) > 0:
            self.item_id.blockSignals(True)
            self.item_id.setValue(int(pid))
            self.item_id.blockSignals(False)

    def _sync_item_preset_from_spin(self, val: int) -> None:
        idx = self.item_preset.findData(int(val))
        self.item_preset.blockSignals(True)
        self.item_preset.setCurrentIndex(idx if idx >= 0 else 0)
        self.item_preset.blockSignals(False)

    def _update_moving_preview(self, *_: object) -> None:
        if not hasattr(self, "mg_preview"):
            return
        mode_val = self.mg_mode.currentData()
        self.mg_preview.set_params(
            x=self.mg_x.value(),
            y=self.mg_y.value(),
            mode=int(mode_val) if mode_val is not None else 0,
            speed=self.mg_speed.value(),
            damping=self.mg_damping.value(),
            subgrid_id=self.mg_subgrid.value(),
            count=self.mg_count.value(),
            impulse=self.mg_impulse.value(),
            spacing=self.mg_spacing.value(),
            bound1=self.mg_bound1.value(),
            bound2=self.mg_bound2.value(),
        )

    def _load_event(self, ev: dict[str, Any]) -> None:
        ev_type = str(ev.get("type", "moving_group"))
        if ev_type not in self._page_index:
            ev_type = "raw_tail"

        combo_idx = self.type_combo.findData(ev_type)
        if combo_idx >= 0:
            self.type_combo.blockSignals(True)
            self.type_combo.setCurrentIndex(combo_idx)
            self.type_combo.blockSignals(False)

        self.stack.setCurrentIndex(self._page_index.get(ev_type, 0))

        if ev_type in ("powerup", "star"):
            is_star = ev_type == "star"
            self.item_id.setMinimum(51 if is_star else 1)
            self.item_x.setValue(int(ev.get("x", 0)))
            self.item_y.setValue(int(ev.get("y", 0)))
            self.item_id.setValue(int(ev.get("item_id", 51 if is_star else 6)))
            self.item_unk1.setValue(int(ev.get("unk1", 7)))
            self.item_unk2.setValue(int(ev.get("unk2", 0)))
            self._sync_item_preset_from_spin(self.item_id.value())

        elif ev_type == "moving_group":
            params = list(ev.get("params", [0] * 9))
            while len(params) < 9:
                params.append(0)

            self.mg_x.setValue(int(ev.get("x", 0)))
            self.mg_y.setValue(int(ev.get("y", 0)))
            mode_val = int(params[0])
            m_idx = self.mg_mode.findData(mode_val)
            if m_idx < 0:
                self.mg_mode.addItem(f"{mode_val} - Custom Mode", mode_val)
                m_idx = self.mg_mode.findData(mode_val)
            self.mg_mode.setCurrentIndex(m_idx)

            self.mg_speed.setValue(_u16_to_s16(int(params[1])))
            self.mg_damping.setValue(int(params[2]))
            sub_id = int(params[3])
            if sub_id > self.mg_subgrid.maximum():
                self.mg_subgrid.setMaximum(sub_id)
            self.mg_subgrid.setValue(sub_id)
            self.mg_subgrid_lbl.setText(f"/l[{self._subgrid_base + sub_id}]")
            self.mg_count.setValue(int(params[4]))
            self.mg_impulse.setValue(int(params[5]))
            self.mg_spacing.setValue(_u16_to_s16(int(params[6])))
            self.mg_bound1.setValue(_u16_to_s16(int(params[7])))
            self.mg_bound2.setValue(_u16_to_s16(int(params[8])))
            self.mg_unk1.setValue(int(ev.get("unk1", 0)))
            self.mg_unk2.setValue(int(ev.get("unk2", 0)))
            self._update_moving_preview()

        elif ev_type == "boss_spawn":
            self.bs_x.setValue(int(ev.get("x", 0)))
            self.bs_y.setValue(int(ev.get("y", 0)))
            self.bs_param.setValue(int(ev.get("param", 0)))
            self.bs_unk1.setValue(int(ev.get("unk1", 0)))
            mid = list(ev.get("unk_mid", [0, 0, 0]))
            for idx, sp in enumerate(self.bs_mid):
                sp.setValue(int(mid[idx]) if idx < len(mid) else 0)

        elif ev_type == "minigame_config":
            self.mc_x.setValue(int(ev.get("x", 0)))
            self.mc_y.setValue(int(ev.get("y", 0)))
            self.mc_unk1.setValue(int(ev.get("unk1", 0)))
            self.mc_unk2.setValue(int(ev.get("unk2", 0)))
            params = list(ev.get("params", [0] * 9))
            for idx, sp in enumerate(self.mc_params):
                sp.setValue(int(params[idx]) if idx < len(params) else 0)

        elif ev_type == "rush_config":
            hdr = list(ev.get("header", [0] * 6))
            for idx, sp in enumerate(self.rc_header):
                sp.setValue(int(hdr[idx]) if idx < len(hdr) else 0)
            params = list(ev.get("params", [0] * 5))
            for idx, sp in enumerate(self.rc_params):
                sp.setValue(int(params[idx]) if idx < len(params) else 0)

        elif ev_type == "speed_config":
            hdr = list(ev.get("header", [0] * 6))
            for idx, sp in enumerate(self.sc_header):
                sp.setValue(int(hdr[idx]) if idx < len(hdr) else 0)
            params = list(ev.get("params", [0] * 4))
            for idx, sp in enumerate(self.sc_params):
                sp.setValue(int(params[idx]) if idx < len(params) else 0)

        elif ev_type == "waypoint_path":
            vals = [str(int(v)) for v in ev.get("values", [])]
            self.wp_edit.setPlainText(", ".join(vals))

        elif ev_type == "control_marker":
            args = list(ev.get("args", [0, 0]))
            self.cm_arg0.setValue(int(args[0]) if len(args) > 0 else 0)
            self.cm_arg1.setValue(int(args[1]) if len(args) > 1 else 0)

        elif ev_type == "raw_tail":
            self.rt_hex.setPlainText(str(ev.get("hex", "")))

    def _on_type_changed(self, _: int) -> None:
        ev_type = str(self.type_combo.currentData())
        self._load_event(default_event_for_type(ev_type, tile_px=self._tile_px))

    def _build_event_dict(self) -> dict[str, Any]:
        ev_type = str(self.type_combo.currentData())

        if ev_type in ("powerup", "star"):
            is_star = ev_type == "star"
            x = self.item_x.value()
            y = self.item_y.value()
            item_id = self.item_id.value()
            if is_star and item_id < 51:
                raise ValueError("Star / Gift item_id must be >= 51.")
            if not is_star and item_id < 1:
                raise ValueError("Power-Up item_id must be >= 1.")
            return {
                "type": ev_type,
                "opcode": 21 if is_star else 20,
                "x": x,
                "y": y,
                "raw_x": x * self._tile_px,
                "raw_y": y * self._tile_px,
                "item_id": item_id,
                "unk1": self.item_unk1.value(),
                "unk2": self.item_unk2.value(),
            }

        if ev_type == "moving_group":
            mode_val = self.mg_mode.currentData()
            return {
                "type": "moving_group",
                "opcode": 22,
                "x": self.mg_x.value(),
                "y": self.mg_y.value(),
                "unk1": self.mg_unk1.value(),
                "unk2": self.mg_unk2.value(),
                "params": [
                    int(mode_val) if mode_val is not None else 0,
                    _s16_to_u16(self.mg_speed.value()),
                    self.mg_damping.value(),
                    self.mg_subgrid.value(),
                    self.mg_count.value(),
                    self.mg_impulse.value(),
                    _s16_to_u16(self.mg_spacing.value()),
                    _s16_to_u16(self.mg_bound1.value()),
                    _s16_to_u16(self.mg_bound2.value()),
                ],
            }

        if ev_type == "boss_spawn":
            return {
                "type": "boss_spawn",
                "opcode": 30,
                "x": self.bs_x.value(),
                "y": self.bs_y.value(),
                "param": self.bs_param.value(),
                "unk1": self.bs_unk1.value(),
                "unk_mid": [sp.value() for sp in self.bs_mid],
            }

        if ev_type == "minigame_config":
            return {
                "type": "minigame_config",
                "opcode": 31,
                "x": self.mc_x.value(),
                "y": self.mc_y.value(),
                "unk1": self.mc_unk1.value(),
                "unk2": self.mc_unk2.value(),
                "params": [sp.value() for sp in self.mc_params],
            }

        if ev_type == "rush_config":
            return {
                "type": "rush_config",
                "opcode": 32,
                "header": [sp.value() for sp in self.rc_header],
                "params": [sp.value() for sp in self.rc_params],
            }

        if ev_type == "speed_config":
            return {
                "type": "speed_config",
                "opcode": 33,
                "header": [sp.value() for sp in self.sc_header],
                "params": [sp.value() for sp in self.sc_params],
            }

        if ev_type == "waypoint_path":
            raw_text = self.wp_edit.toPlainText().strip()
            vals: list[int] = []
            if raw_text:
                for token in raw_text.replace("\n", ",").split(","):
                    tok = token.strip()
                    if not tok:
                        continue
                    v = int(tok)
                    if not (-32768 <= v <= 32767):
                        raise ValueError(f"Waypoint value out of int16 range: {v}")
                    vals.append(v)
            return {
                "type": "waypoint_path",
                "opcode": 8,
                "values": vals,
            }

        if ev_type == "control_marker":
            return {
                "type": "control_marker",
                "opcode": 1,
                "args": [self.cm_arg0.value(), self.cm_arg1.value()],
            }

        hex_clean = "".join(self.rt_hex.toPlainText().split())
        bytes.fromhex(hex_clean)  # Validate hex string
        return {
            "type": "raw_tail",
            "hex": hex_clean.lower(),
        }

    def _on_accept(self) -> None:
        try:
            self._event = self._build_event_dict()
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Invalid Event Data", str(exc))
            return
        self.accept()

    def get_event(self) -> dict[str, Any]:
        return copy.deepcopy(self._event)

    result_event = get_event
