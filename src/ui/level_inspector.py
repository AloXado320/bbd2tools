from __future__ import annotations

from typing import Any

from Qt import QtCore, QtWidgets

from src.level_codec import POWERUP_NAMES


class LevelInspectorPanel(QtWidgets.QGroupBox):
    """Right panel: compact selected cell and level event inspector."""

    raw_tile_changed = QtCore.Signal(int)
    event_applied = QtCore.Signal(str, int)  # (ev_type, item_id)

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__("Cell & Events", parent)
        self.setMinimumWidth(185)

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

        layout.addWidget(QtWidgets.QLabel("Level Events:"))
        self.events_list = QtWidgets.QListWidget()
        layout.addWidget(self.events_list)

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

    def update_events_list(self, events: list[dict[str, Any]]) -> None:
        self.events_list.clear()
        for ev in events:
            ev_type = ev.get("type", "unknown")
            if ev_type in ("powerup", "star"):
                item_id = int(ev.get("item_id", 0))
                desc = POWERUP_NAMES.get(item_id, f"Item {item_id}")
                self.events_list.addItem(f"({ev['x']},{ev['y']}) [{ev_type.upper()}] {desc}")
            else:
                self.events_list.addItem(f"[{ev_type}]")

    def _on_apply_clicked(self) -> None:
        ev_type = self.combo_ev_type.currentText()
        item_id = int(self.combo_item_id.currentData())
        self.event_applied.emit(ev_type, item_id)
