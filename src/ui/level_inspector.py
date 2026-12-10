from __future__ import annotations

from typing import Any

from Qt import QtCore, QtWidgets

from src.level_codec import POWERUP_NAMES


def format_event_summary(ev: dict[str, Any]) -> str:
    """Compact human-readable summary for any /l level event."""
    ev_type = str(ev.get("type", "unknown"))
    if ev_type in ("powerup", "star"):
        item_id = int(ev.get("item_id", 0))
        desc = POWERUP_NAMES.get(item_id, f"Item {item_id}")
        return f"({ev.get('x', 0)},{ev.get('y', 0)}) [{ev_type.upper()}] {desc}"
    if ev_type == "moving_group":
        p = ev.get("params", [0] * 9)
        mode = p[0] if len(p) > 0 else 0
        sub = 68 + (p[3] if len(p) > 3 else 0)
        cnt = p[4] if len(p) > 4 else 0
        return f"[MOVING] m={mode} /l[{sub}] n={cnt} @({ev.get('x', 0)},{ev.get('y', 0)})"
    if ev_type == "waypoint_path":
        vals = ev.get("values", [])
        spd = vals[2] if len(vals) > 2 else 0
        loop = "Loop" if (len(vals) > 11 and vals[11] == 1) else "PingPong"
        return f"[PATH] spd={spd} {loop} ({len(vals)} vals)"
    if ev_type == "control_marker":
        args = ev.get("args", [0, 0])
        return f"[MARKER] args={args}"
    if ev_type == "boss_spawn":
        return f"[BOSS] @({ev.get('x', 0)},{ev.get('y', 0)}) p={ev.get('param', 0)}"
    if ev_type == "minigame_config":
        p = ev.get("params", [0] * 9)
        goal = p[2] if len(p) > 2 else 0
        return f"[MINIGAME] @({ev.get('x', 0)},{ev.get('y', 0)}) goal={goal}"
    if ev_type == "raw_tail":
        n_bytes = len(str(ev.get("hex", ""))) // 2
        return f"[RAW_TAIL] {n_bytes} bytes"
    if ev_type == "rush_config":
        p = ev.get("params", [0] * 5)
        return f"[RUSH_CFG] rows={p[0]} spd={p[1]}..{p[3]} (+{p[2]}/{p[4]})"
    if ev_type == "speed_config":
        p = ev.get("params", [0] * 4)
        return f"[SPEED_CFG] base={p[0]} +{p[1]} max={p[2]}"
    return f"[{ev_type}]"


class LevelInspectorPanel(QtWidgets.QGroupBox):
    """Right panel: compact selected cell editor and full level event manager."""

    raw_tile_changed = QtCore.Signal(int)
    event_applied = QtCore.Signal(str, int)  # Quick powerup/star apply on selected cell
    event_selected = QtCore.Signal(int)
    event_add_requested = QtCore.Signal()
    event_edit_requested = QtCore.Signal(int)
    event_delete_requested = QtCore.Signal(int)

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__("Cell & Events", parent)
        self.setMinimumWidth(190)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(4, 6, 4, 4)
        layout.setSpacing(4)

        self.lbl_cell = QtWidgets.QLabel("Cell: None")
        layout.addWidget(self.lbl_cell)

        self.lbl_brick = QtWidgets.QLabel("Brick: None")
        self.lbl_brick.setWordWrap(True)
        layout.addWidget(self.lbl_brick)

        form = QtWidgets.QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(4)

        self.spin_raw_id = QtWidgets.QSpinBox()
        self.spin_raw_id.setRange(0, 255)
        self.spin_raw_id.valueChanged.connect(self.raw_tile_changed.emit)
        form.addRow("Raw ID:", self.spin_raw_id)

        self.combo_ev_type = QtWidgets.QComboBox()
        self.combo_ev_type.addItems(["none", "powerup", "star"])
        form.addRow("Type:", self.combo_ev_type)

        self.combo_item_id = QtWidgets.QComboBox()
        for item_id, label in sorted(POWERUP_NAMES.items()):
            self.combo_item_id.addItem(f"{item_id} - {label}", item_id)
        for souvenir_id in range(52, 84):
            self.combo_item_id.addItem(f"{souvenir_id} - Souvenir #{souvenir_id - 51}", souvenir_id)
        form.addRow("Item:", self.combo_item_id)

        layout.addLayout(form)

        btn_apply = QtWidgets.QPushButton("Apply Cell Item")
        btn_apply.clicked.connect(self._on_apply_clicked)
        layout.addWidget(btn_apply)

        layout.addWidget(QtWidgets.QLabel("Level Events (Double-click to edit):"))
        self.events_list = QtWidgets.QListWidget()
        self.events_list.currentRowChanged.connect(self.event_selected.emit)
        self.events_list.itemDoubleClicked.connect(self._on_item_double_clicked)
        layout.addWidget(self.events_list, 1)

        # Compact Add / Edit / Delete bar
        ev_btns = QtWidgets.QHBoxLayout()
        ev_btns.setSpacing(4)

        btn_add = QtWidgets.QPushButton("Add...")
        btn_add.clicked.connect(self.event_add_requested.emit)
        ev_btns.addWidget(btn_add)

        btn_edit = QtWidgets.QPushButton("Edit...")
        btn_edit.clicked.connect(self._on_edit_clicked)
        ev_btns.addWidget(btn_edit)

        btn_del = QtWidgets.QPushButton("Del")
        btn_del.clicked.connect(self._on_delete_clicked)
        ev_btns.addWidget(btn_del)

        layout.addLayout(ev_btns)

    def update_cell(
        self,
        col: int,
        row: int,
        raw_tile_id: int,
        covered_brick: tuple[int, int, int, int, int] | None,
        matched_event: dict[str, Any] | None,
    ) -> None:
        self.lbl_cell.setText(f"Cell: ({col}, {row})")
        if covered_brick is not None:
            b_col, b_row, b_tid, b_w, b_h = covered_brick
            self.lbl_brick.setText(f"Brick: #{b_tid} ({b_w}x{b_h}) @ ({b_col},{b_row})")
        else:
            self.lbl_brick.setText("Brick: None")

        self.spin_raw_id.blockSignals(True)
        self.spin_raw_id.setValue(raw_tile_id)
        self.spin_raw_id.blockSignals(False)

        if matched_event is None:
            self.combo_ev_type.setCurrentText("none")
        else:
            self.combo_ev_type.setCurrentText(str(matched_event["type"]))
            idx = self.combo_item_id.findData(int(matched_event["item_id"]))
            if idx >= 0:
                self.combo_item_id.setCurrentIndex(idx)

    def update_events_list(self, events: list[dict[str, Any]], select_row: int = -1) -> None:
        self.events_list.blockSignals(True)
        self.events_list.clear()
        for ev in events:
            self.events_list.addItem(format_event_summary(ev))
        if 0 <= select_row < len(events):
            self.events_list.setCurrentRow(select_row)
        self.events_list.blockSignals(False)
        self.event_selected.emit(self.events_list.currentRow())

    def _on_apply_clicked(self) -> None:
        self.event_applied.emit(self.combo_ev_type.currentText(), int(self.combo_item_id.currentData()))

    def _on_item_double_clicked(self, _: QtWidgets.QListWidgetItem) -> None:
        row = self.events_list.currentRow()
        if row >= 0:
            self.event_edit_requested.emit(row)

    def _on_edit_clicked(self) -> None:
        row = self.events_list.currentRow()
        if row >= 0:
            self.event_edit_requested.emit(row)

    def _on_delete_clicked(self) -> None:
        row = self.events_list.currentRow()
        if row >= 0:
            self.event_delete_requested.emit(row)
