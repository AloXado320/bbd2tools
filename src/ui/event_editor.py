from __future__ import annotations

import copy
from typing import Any

from Qt import QtWidgets

from src.level_codec import POWERUP_NAMES


EVENT_TYPES = (
    "powerup",
    "star",
    "moving_group",
    "waypoint_path",
    "control_marker",
    "boss_spawn",
    "minigame_config",
    "rush_config",
    "speed_config",
    "raw_tail",
)

MOVING_MODES: tuple[tuple[int, str], ...] = (
    (0, "0 - Vertical Column / Pendulum"),
    (1, "1 - Horizontal Interactive Wave"),
    (2, "2 - Circular Wheel"),
    (4, "4 - Synced Circular Wheels"),
)


def _u16_to_s16(val: int) -> int:
    val &= 0xFFFF
    return val - 65536 if val >= 32768 else val


def _s16_to_u16(val: int) -> int:
    return val & 0xFFFF


def default_event_for_type(ev_type: str) -> dict[str, Any]:
    """Build a valid default event dictionary for creating new level events."""
    if ev_type == "powerup":
        return {"type": "powerup", "opcode": 20, "x": 11, "y": 5, "raw_x": 110, "raw_y": 50, "item_id": 6, "unk1": 7, "unk2": 0}
    if ev_type == "star":
        return {"type": "star", "opcode": 21, "x": 11, "y": 5, "raw_x": 110, "raw_y": 50, "item_id": 51, "unk1": 7, "unk2": 0}
    if ev_type == "moving_group":
        return {
            "type": "moving_group",
            "opcode": 22,
            "x": 115,
            "y": 100,
            "unk1": 0,
            "unk2": 0,
            "params": [1, 0, 10, 0, 6, 40, 0, 0, 0],
        }
    if ev_type == "waypoint_path":
        return {
            "type": "waypoint_path",
            "opcode": 8,
            "values": [0, 0, 30, 0, 0, 40, 0, 40, 0, 0, 0, 1],
        }
    if ev_type == "control_marker":
        return {"type": "control_marker", "opcode": 1, "args": [0, 0]}
    if ev_type == "boss_spawn":
        return {"type": "boss_spawn", "opcode": 30, "x": 115, "y": 60, "param": 3, "unk1": 0, "unk_mid": [0, 0, 0]}
    if ev_type == "minigame_config":
        return {
            "type": "minigame_config",
            "opcode": 31,
            "x": 80,
            "y": 40,
            "unk1": 0,
            "unk2": 0,
            "params": [1500, 1000, 10, 0, 30, 30, 40, 4000, 2000],
        }
    if ev_type == "rush_config":
        return {"type": "rush_config", "opcode": 32, "header": [0] * 6, "params": [5, 800, 100, 3000, 10]}
    if ev_type == "speed_config":
        return {"type": "speed_config", "opcode": 33, "header": [0] * 6, "params": [1408, 64, 1024, 0]}
    return {"type": "raw_tail", "hex": ""}


class EventEditorDialog(QtWidgets.QDialog):
    """Modal editor dialog supporting all /l level and extra-mode event opcodes."""

    def __init__(
        self,
        event_data: dict[str, Any] | None = None,
        is_new: bool = False,
        max_subgrid_idx: int = 18,
        tile_px: int = 10,
        subgrid_base: int = 68,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Add Level Event" if is_new else "Edit Level Event")
        self.setMinimumWidth(420)

        self._is_new = is_new
        self._max_subgrid_idx = max(0, max_subgrid_idx)
        self._tile_px = max(1, int(tile_px))
        self._subgrid_base = int(subgrid_base)
        self._event = copy.deepcopy(event_data) if event_data is not None else default_event_for_type("moving_group")

        self._load_event(self._event)
        self._build_ui()

    def _make_spin(self, low: int, high: int, val: int = 0) -> QtWidgets.QSpinBox:
        sb = QtWidgets.QSpinBox()
        sb.setRange(low, high)
        sb.setValue(val)
        return sb

    def _build_ui(self) -> None:
        root = QtWidgets.QVBoxLayout(self)
        root.setSpacing(8)

        top_row = QtWidgets.QHBoxLayout()
        top_row.addWidget(QtWidgets.QLabel("Event Type:"))
        self.type_combo = QtWidgets.QComboBox()
        for ev_type in EVENT_TYPES:
            self.type_combo.addItem(ev_type)
        self.type_combo.setEnabled(self._is_new)
        self.type_combo.currentTextChanged.connect(self._on_type_changed)
        top_row.addWidget(self.type_combo, 1)
        root.addLayout(top_row)

        self.stack = QtWidgets.QStackedWidget()
        self._page_index: dict[str, int] = {}

        self._add_page("powerup", self._build_item_page())
        self._page_index["star"] = self._page_index["powerup"]
        self._add_page("moving_group", self._build_moving_group_page())
        self._add_page("waypoint_path", self._build_waypoint_page())
        self._add_page("control_marker", self._build_control_marker_page())
        self._add_page("boss_spawn", self._build_boss_spawn_page())
        self._add_page("minigame_config", self._build_minigame_page())
        self._add_page("rush_config", self._build_rush_config_page())
        self._add_page("speed_config", self._build_speed_config_page())
        self._add_page("raw_tail", self._build_raw_tail_page())

        root.addWidget(self.stack, 1)

        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel
        )
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def _add_page(self, key: str, widget: QtWidgets.QWidget) -> None:
        self._page_index[key] = self.stack.addWidget(widget)

    def _build_item_page(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        form = QtWidgets.QFormLayout(page)

        self.item_x = self._make_spin(-3276, 3276)
        self.item_y = self._make_spin(-3276, 3276)
        self.item_id_combo = QtWidgets.QComboBox()
        for item_id, label in sorted(POWERUP_NAMES.items()):
            self.item_id_combo.addItem(f"{item_id} - {label}", item_id)
        for souvenir_id in range(52, 84):
            self.item_id_combo.addItem(f"{souvenir_id} - Souvenir #{souvenir_id - 51}", souvenir_id)
        self.item_unk1 = self._make_spin(0, 255, 7)
        self.item_unk2 = self._make_spin(0, 255, 0)

        form.addRow("Grid X (cell):", self.item_x)
        form.addRow("Grid Y (cell):", self.item_y)
        form.addRow("Item ID:", self.item_id_combo)
        form.addRow("Flags (unk1):", self.item_unk1)
        form.addRow("Aux (unk2):", self.item_unk2)
        return page

    def _build_moving_group_page(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        form = QtWidgets.QFormLayout(page)

        self.mg_x = self._make_spin(0, 65535)
        self.mg_y = self._make_spin(0, 65535)

        self.mg_mode = QtWidgets.QComboBox()
        for code, desc in MOVING_MODES:
            self.mg_mode.addItem(desc, code)

        self.mg_subgrid = self._make_spin(0, max(32, self._max_subgrid_idx))
        self.mg_subgrid_lbl = QtWidgets.QLabel(f"/l[{self._subgrid_base}]")
        self.mg_subgrid.valueChanged.connect(lambda v: self.mg_subgrid_lbl.setText(f"/l[{self._subgrid_base + v}]"))
        sub_row = QtWidgets.QHBoxLayout()
        sub_row.addWidget(self.mg_subgrid)
        sub_row.addWidget(self.mg_subgrid_lbl)

        self.mg_count = self._make_spin(0, 255)
        self.mg_speed = self._make_spin(-32768, 32767)
        self.mg_damping = self._make_spin(0, 100)
        self.mg_impulse = self._make_spin(0, 65535)
        self.mg_spacing = self._make_spin(-32768, 32767)
        self.mg_min_rad = self._make_spin(-32768, 32767)
        self.mg_max_rad = self._make_spin(-32768, 32767)
        self.mg_unk1 = self._make_spin(0, 255)
        self.mg_unk2 = self._make_spin(0, 255)

        form.addRow("Anchor X (px, 10=1 cell):", self.mg_x)
        form.addRow("Anchor Y (px, 10=1 cell):", self.mg_y)
        form.addRow("Formation Mode (p[0]):", self.mg_mode)
        form.addRow("Sub-Grid ID (p[3]):", sub_row)
        form.addRow("Brick Count (p[4]):", self.mg_count)
        form.addRow("Init Speed (p[1]):", self.mg_speed)
        form.addRow("Damping % (p[2]):", self.mg_damping)
        form.addRow("Impulse / Limit (p[5]):", self.mg_impulse)
        form.addRow("Spacing / Radius px (p[6]):", self.mg_spacing)
        form.addRow("Min Radius px (p[7]):", self.mg_min_rad)
        form.addRow("Max Radius px (p[8]):", self.mg_max_rad)

        unk_row = QtWidgets.QHBoxLayout()
        unk_row.addWidget(QtWidgets.QLabel("unk1:"))
        unk_row.addWidget(self.mg_unk1)
        unk_row.addWidget(QtWidgets.QLabel("unk2:"))
        unk_row.addWidget(self.mg_unk2)
        form.addRow("Header Bytes:", unk_row)
        return page

    def _build_waypoint_page(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        form = QtWidgets.QFormLayout(page)

        self.wp_v0 = self._make_spin(-32768, 32767)
        self.wp_v1 = self._make_spin(-32768, 32767)
        self.wp_speed = self._make_spin(-32768, 32767)
        self.wp_loop = QtWidgets.QComboBox()
        self.wp_loop.addItem("0 - Ping-Pong (0-1-2-3-2-1)", 0)
        self.wp_loop.addItem("1 - Loop (0-1-2-3-0)", 1)

        self.wp_points: list[tuple[QtWidgets.QSpinBox, QtWidgets.QSpinBox]] = []
        hdr_row = QtWidgets.QHBoxLayout()
        hdr_row.addWidget(QtWidgets.QLabel("v[0]:"))
        hdr_row.addWidget(self.wp_v0)
        hdr_row.addWidget(QtWidgets.QLabel("v[1]:"))
        hdr_row.addWidget(self.wp_v1)
        form.addRow("Path Header:", hdr_row)
        form.addRow("Speed px/s (v[2]):", self.wp_speed)

        for idx in range(4):
            sx = self._make_spin(-32768, 32767)
            sy = self._make_spin(-32768, 32767)
            self.wp_points.append((sx, sy))
            row = QtWidgets.QHBoxLayout()
            row.addWidget(QtWidgets.QLabel("X:"))
            row.addWidget(sx)
            row.addWidget(QtWidgets.QLabel("Y:"))
            row.addWidget(sy)
            form.addRow(f"Waypoint {idx} (px):", row)

        form.addRow("Loop Mode (v[11]):", self.wp_loop)

        self.wp_raw_override = QtWidgets.QLineEdit()
        self.wp_raw_override.setPlaceholderText("Optional: non-standard length comma-separated int16 values")
        form.addRow("Extra / Raw Override:", self.wp_raw_override)
        return page

    def _build_control_marker_page(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        form = QtWidgets.QFormLayout(page)
        self.cm_arg0 = self._make_spin(0, 255)
        self.cm_arg1 = self._make_spin(0, 255)
        form.addRow("Byte 1 (arg0):", self.cm_arg0)
        form.addRow("Byte 2 (arg1):", self.cm_arg1)
        return page

    def _build_boss_spawn_page(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        form = QtWidgets.QFormLayout(page)

        self.bs_x = self._make_spin(-32768, 32767)
        self.bs_y = self._make_spin(-32768, 32767)
        self.bs_param = self._make_spin(0, 65535)
        self.bs_unk1 = self._make_spin(0, 255)
        self.bs_mid = [self._make_spin(0, 255) for _ in range(3)]

        form.addRow("Spawn X (px):", self.bs_x)
        form.addRow("Spawn Y (px):", self.bs_y)
        form.addRow("Param (e.g. Boss 1 size):", self.bs_param)
        form.addRow("Header unk1:", self.bs_unk1)

        mid_row = QtWidgets.QHBoxLayout()
        for sb in self.bs_mid:
            mid_row.addWidget(sb)
        form.addRow("Mid Bytes [0..2]:", mid_row)
        return page

    def _build_minigame_page(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        form = QtWidgets.QFormLayout(page)

        self.mc_x = self._make_spin(-32768, 32767)
        self.mc_y = self._make_spin(-32768, 32767)
        form.addRow("Boss X (px, H[0]):", self.mc_x)
        form.addRow("Boss Y (px, H[1]):", self.mc_y)

        labels = (
            "Spawn Base ms (H[2]):",
            "Spawn Rand ms (H[3]):",
            "Target Count (H[4]):",
            "Aux Param (H[5]):",
            "Fall Speed px/s (H[6]):",
            "Walk Speed px/s (H[7]):",
            "Boss Speed px/s (H[8]):",
            "Drop Base ms (H[9]):",
            "Drop Rand ms (H[10]):",
        )
        self.mc_params: list[QtWidgets.QSpinBox] = []
        for lbl in labels:
            sb = self._make_spin(0, 65535)
            self.mc_params.append(sb)
            form.addRow(lbl, sb)

        self.mc_unk1 = self._make_spin(0, 255)
        self.mc_unk2 = self._make_spin(0, 255)
        unk_row = QtWidgets.QHBoxLayout()
        unk_row.addWidget(QtWidgets.QLabel("unk1:"))
        unk_row.addWidget(self.mc_unk1)
        unk_row.addWidget(QtWidgets.QLabel("unk2:"))
        unk_row.addWidget(self.mc_unk2)
        form.addRow("Header Bytes:", unk_row)
        return page

    def _build_rush_config_page(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        form = QtWidgets.QFormLayout(page)

        labels = (
            "Initial Rows (X[0]):",
            "Base Scroll Speed (X[1]):",
            "Ramp Increment (X[2]):",
            "Max Scroll Speed (X[3]):",
            "Ramp Divisor (X[4]):",
        )
        self.rc_params: list[QtWidgets.QSpinBox] = []
        for lbl in labels:
            sb = self._make_spin(0, 65535)
            self.rc_params.append(sb)
            form.addRow(lbl, sb)

        self.rc_header = QtWidgets.QLineEdit()
        self.rc_header.setPlaceholderText("6 hex bytes (e.g. 00 00 00 00 00 00)")
        form.addRow("Header Bytes (6B):", self.rc_header)
        return page

    def _build_speed_config_page(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        form = QtWidgets.QFormLayout(page)

        labels = (
            "Base Ball Speed (w[0]):",
            "Speed Step / Hit (w[1]):",
            "Max Bonus Speed (w[2]):",
            "Aux Param (w[3]):",
        )
        self.sc_params: list[QtWidgets.QSpinBox] = []
        for lbl in labels:
            sb = self._make_spin(0, 65535)
            self.sc_params.append(sb)
            form.addRow(lbl, sb)

        self.sc_header = QtWidgets.QLineEdit()
        self.sc_header.setPlaceholderText("6 hex bytes (e.g. 00 00 00 00 00 00)")
        form.addRow("Header Bytes (6B):", self.sc_header)
        return page

    def _build_raw_tail_page(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        layout.addWidget(QtWidgets.QLabel("Raw Trailing Hex Bytes (e.g. '01 00 ff' or '0100ff'):"))
        self.raw_hex_edit = QtWidgets.QPlainTextEdit()
        self.raw_hex_edit.setMaximumHeight(140)
        layout.addWidget(self.raw_hex_edit)
        return page

    def _on_type_changed(self, new_type: str) -> None:
        if self._is_new:
            self._event = default_event_for_type(new_type)
            self._load_event(self._event)

    def _load_event(self, ev: dict[str, Any]) -> None:
        ev_type = str(ev.get("type", "raw_tail"))
        if ev_type not in self._page_index:
            ev_type = "raw_tail"

        self.type_combo.blockSignals(True)
        self.type_combo.setCurrentText(ev_type)
        self.type_combo.blockSignals(False)
        self.stack.setCurrentIndex(self._page_index[ev_type])

        if ev_type in ("powerup", "star"):
            self.item_x.setValue(int(ev.get("x", 0)))
            self.item_y.setValue(int(ev.get("y", 0)))
            item_id = int(ev.get("item_id", 51 if ev_type == "star" else 1))
            idx = self.item_id_combo.findData(item_id)
            if idx < 0:
                self.item_id_combo.addItem(f"{item_id} - Custom Item", item_id)
                idx = self.item_id_combo.count() - 1
            self.item_id_combo.setCurrentIndex(idx)
            self.item_unk1.setValue(int(ev.get("unk1", 7)))
            self.item_unk2.setValue(int(ev.get("unk2", 0)))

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
                m_idx = self.mg_mode.count() - 1
            self.mg_mode.setCurrentIndex(m_idx)
            self.mg_speed.setValue(_u16_to_s16(int(params[1])))
            self.mg_damping.setValue(int(params[2]))
            self.mg_subgrid.setValue(int(params[3]))
            self.mg_subgrid_lbl.setText(f"/l[{self._subgrid_base + int(params[3])}]")
            self.mg_count.setValue(int(params[4]))
            self.mg_impulse.setValue(int(params[5]))
            self.mg_spacing.setValue(_u16_to_s16(int(params[6])))
            self.mg_min_rad.setValue(_u16_to_s16(int(params[7])))
            self.mg_max_rad.setValue(_u16_to_s16(int(params[8])))
            self.mg_unk1.setValue(int(ev.get("unk1", 0)))
            self.mg_unk2.setValue(int(ev.get("unk2", 0)))

        elif ev_type == "waypoint_path":
            vals = [int(v) for v in ev.get("values", [])]
            padded = vals + [0] * max(0, 12 - len(vals))
            self.wp_v0.setValue(padded[0])
            self.wp_v1.setValue(padded[1])
            self.wp_speed.setValue(padded[2])
            for idx in range(4):
                self.wp_points[idx][0].setValue(padded[3 + idx * 2])
                self.wp_points[idx][1].setValue(padded[4 + idx * 2])
            loop_val = padded[11]
            l_idx = self.wp_loop.findData(loop_val)
            if l_idx < 0:
                self.wp_loop.addItem(f"{loop_val} - Custom", loop_val)
                l_idx = self.wp_loop.count() - 1
            self.wp_loop.setCurrentIndex(l_idx)
            self.wp_raw_override.setText(", ".join(str(v) for v in vals) if len(vals) != 12 else "")

        elif ev_type == "control_marker":
            args = list(ev.get("args", [0, 0]))
            while len(args) < 2:
                args.append(0)
            self.cm_arg0.setValue(int(args[0]))
            self.cm_arg1.setValue(int(args[1]))

        elif ev_type == "boss_spawn":
            self.bs_x.setValue(int(ev.get("x", 0)))
            self.bs_y.setValue(int(ev.get("y", 0)))
            self.bs_param.setValue(int(ev.get("param", 0)))
            self.bs_unk1.setValue(int(ev.get("unk1", 0)))
            mids = list(ev.get("unk_mid", [0, 0, 0]))
            while len(mids) < 3:
                mids.append(0)
            for i in range(3):
                self.bs_mid[i].setValue(int(mids[i]))

        elif ev_type == "minigame_config":
            self.mc_x.setValue(int(ev.get("x", 0)))
            self.mc_y.setValue(int(ev.get("y", 0)))
            params = list(ev.get("params", [0] * 9))
            while len(params) < 9:
                params.append(0)
            for i in range(9):
                self.mc_params[i].setValue(int(params[i]))
            self.mc_unk1.setValue(int(ev.get("unk1", 0)))
            self.mc_unk2.setValue(int(ev.get("unk2", 0)))

        elif ev_type == "rush_config":
            params = list(ev.get("params", [0] * 5))
            while len(params) < 5:
                params.append(0)
            for i in range(5):
                self.rc_params[i].setValue(int(params[i]))
            hdr = [int(b) & 0xFF for b in ev.get("header", [0] * 6)]
            self.rc_header.setText(" ".join(f"{b:02X}" for b in hdr[:6]))

        elif ev_type == "speed_config":
            params = list(ev.get("params", [0] * 4))
            while len(params) < 4:
                params.append(0)
            for i in range(4):
                self.sc_params[i].setValue(int(params[i]))
            hdr = [int(b) & 0xFF for b in ev.get("header", [0] * 6)]
            self.sc_header.setText(" ".join(f"{b:02X}" for b in hdr[:6]))

        elif ev_type == "raw_tail":
            self.raw_hex_edit.setPlainText(str(ev.get("hex", "")))

    def _parse_hex_bytes(self, text: str, exact_len: int) -> list[int]:
        cleaned = "".join(text.split())
        raw = bytes.fromhex(cleaned) if cleaned else b""
        if len(raw) != exact_len:
            raise ValueError(f"Header must be exactly {exact_len} hex bytes (got {len(raw)}).")
        return list(raw)

    def _on_accept(self) -> None:
        try:
            self._event = self._collect_event()
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Invalid Event Data", str(exc))
            return
        self.accept()

    def _collect_event(self) -> dict[str, Any]:
        ev_type = self.type_combo.currentText()

        if ev_type in ("powerup", "star"):
            x = self.item_x.value()
            y = self.item_y.value()
            item_id = int(self.item_id_combo.currentData())
            min_id = 51 if ev_type == "star" else 1
            if item_id < min_id:
                raise ValueError(f"Item ID must be >= {min_id} for '{ev_type}'.")
            return {
                "type": ev_type,
                "opcode": 21 if ev_type == "star" else 20,
                "x": x,
                "y": y,
                "raw_x": x * self._tile_px,
                "raw_y": y * self._tile_px,
                "item_id": item_id,
                "unk1": self.item_unk1.value(),
                "unk2": self.item_unk2.value(),
            }

        if ev_type == "moving_group":
            return {
                "type": "moving_group",
                "opcode": 22,
                "x": self.mg_x.value(),
                "y": self.mg_y.value(),
                "unk1": self.mg_unk1.value(),
                "unk2": self.mg_unk2.value(),
                "params": [
                    int(self.mg_mode.currentData()),
                    _s16_to_u16(self.mg_speed.value()),
                    self.mg_damping.value(),
                    self.mg_subgrid.value(),
                    self.mg_count.value(),
                    self.mg_impulse.value(),
                    _s16_to_u16(self.mg_spacing.value()),
                    _s16_to_u16(self.mg_min_rad.value()),
                    _s16_to_u16(self.mg_max_rad.value()),
                ],
            }

        if ev_type == "waypoint_path":
            raw_txt = self.wp_raw_override.text().strip()
            if raw_txt:
                values = [int(tok.strip()) for tok in raw_txt.split(",") if tok.strip()]
                for v in values:
                    if not (-32768 <= v <= 32767):
                        raise ValueError(f"Waypoint value out of int16 range: {v}")
            else:
                values = [
                    self.wp_v0.value(),
                    self.wp_v1.value(),
                    self.wp_speed.value(),
                    self.wp_points[0][0].value(),
                    self.wp_points[0][1].value(),
                    self.wp_points[1][0].value(),
                    self.wp_points[1][1].value(),
                    self.wp_points[2][0].value(),
                    self.wp_points[2][1].value(),
                    self.wp_points[3][0].value(),
                    self.wp_points[3][1].value(),
                    int(self.wp_loop.currentData()),
                ]
            return {"type": "waypoint_path", "opcode": 8, "values": values}

        if ev_type == "control_marker":
            return {"type": "control_marker", "opcode": 1, "args": [self.cm_arg0.value(), self.cm_arg1.value()]}

        if ev_type == "boss_spawn":
            return {
                "type": "boss_spawn",
                "opcode": 30,
                "x": self.bs_x.value(),
                "y": self.bs_y.value(),
                "param": self.bs_param.value(),
                "unk1": self.bs_unk1.value(),
                "unk_mid": [sb.value() for sb in self.bs_mid],
            }

        if ev_type == "minigame_config":
            return {
                "type": "minigame_config",
                "opcode": 31,
                "x": self.mc_x.value(),
                "y": self.mc_y.value(),
                "unk1": self.mc_unk1.value(),
                "unk2": self.mc_unk2.value(),
                "params": [sb.value() for sb in self.mc_params],
            }

        if ev_type == "rush_config":
            return {
                "type": "rush_config",
                "opcode": 32,
                "header": self._parse_hex_bytes(self.rc_header.text(), 6),
                "params": [sb.value() for sb in self.rc_params],
            }

        if ev_type == "speed_config":
            return {
                "type": "speed_config",
                "opcode": 33,
                "header": self._parse_hex_bytes(self.sc_header.text(), 6),
                "params": [sb.value() for sb in self.sc_params],
            }

        cleaned_hex = "".join(self.raw_hex_edit.toPlainText().split())
        raw_bytes = bytes.fromhex(cleaned_hex)
        return {"type": "raw_tail", "hex": raw_bytes.hex()}

    def get_event(self) -> dict[str, Any]:
        return copy.deepcopy(self._event)
