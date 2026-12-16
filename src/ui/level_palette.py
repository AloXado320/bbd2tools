from __future__ import annotations

from typing import Callable

from Qt import QtCore, QtGui, QtWidgets

from src.level_codec import LevelArchiveModel
from src.sprite_loader import BrickTilesetResolver


class LevelPalettePanel(QtWidgets.QGroupBox):
    """Left panel: canonical brick palette list and multi-cell stamp size controls."""

    brush_changed = QtCore.Signal(int, int, int)  # (tile_id, stamp_w, stamp_h)

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__("Brick Palette", parent)
        self.setMinimumWidth(175)

        self._resolver: BrickTilesetResolver | None = None
        self._active_tile_id: int = 0
        self._stamp_w: int = 1
        self._stamp_h: int = 1
        self._last_populate_args: tuple[
            LevelArchiveModel,
            BrickTilesetResolver | None,
            int,
            Callable[[int, dict[int, dict[str, int]]], QtGui.QColor],
        ] | None = None

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(4, 6, 4, 4)
        layout.setSpacing(4)

        # Compact stamp size bar
        stamp_row = QtWidgets.QHBoxLayout()
        stamp_row.setSpacing(4)
        stamp_row.addWidget(QtWidgets.QLabel("W:"))

        self.spin_w = QtWidgets.QSpinBox()
        self.spin_w.setRange(1, 23)
        self.spin_w.setValue(1)
        self.spin_w.setEnabled(False)
        self.spin_w.valueChanged.connect(self._on_spin_changed)
        stamp_row.addWidget(self.spin_w)

        stamp_row.addWidget(QtWidgets.QLabel("H:"))
        self.spin_h = QtWidgets.QSpinBox()
        self.spin_h.setRange(1, 20)
        self.spin_h.setValue(1)
        self.spin_h.setEnabled(False)
        self.spin_h.valueChanged.connect(self._on_spin_changed)
        stamp_row.addWidget(self.spin_h)

        layout.addLayout(stamp_row)

        self.chk_hide_empty = QtWidgets.QCheckBox("Hide empty blocks")
        self.chk_hide_empty.setChecked(True)
        self.chk_hide_empty.setToolTip("Hide blocks that have no sprite graphics in /si[8]")
        self.chk_hide_empty.toggled.connect(self._on_hide_empty_toggled)
        layout.addWidget(self.chk_hide_empty)

        self.list_widget = QtWidgets.QListWidget()
        self.list_widget.setIconSize(QtCore.QSize(32, 20))
        self.list_widget.currentItemChanged.connect(self._on_item_changed)
        layout.addWidget(self.list_widget)

    def populate(
        self,
        level_model: LevelArchiveModel,
        resolver: BrickTilesetResolver | None,
        palette_idx: int,
        fallback_color_fn: Callable[[int, dict[int, dict[str, int]]], QtGui.QColor],
    ) -> None:
        self._last_populate_args = (level_model, resolver, palette_idx, fallback_color_fn)
        self._resolver = resolver
        attrs_map = {int(a["tile_id"]): a for a in level_model.brick_attributes}
        prev_tile = self._active_tile_id
        prev_w, prev_h = self._stamp_w, self._stamp_h

        self.list_widget.blockSignals(True)
        self.list_widget.clear()

        empty_item = QtWidgets.QListWidgetItem("[000] Empty (Eraser)")
        empty_item.setData(QtCore.Qt.UserRole, 0)
        self.list_widget.addItem(empty_item)

        if resolver is not None:
            brick_ids = resolver.get_canonical_palette_bricks()
        else:
            brick_ids = [
                tid
                for tid in sorted(attrs_map.keys())
                if int(attrs_map[tid]["shape_variant"]) not in (0, 14, 15)
            ]

        selected_item = empty_item
        for tile_id in brick_ids:
            info = attrs_map[tile_id]
            mat = info["material_type"]
            var = info["shape_variant"]
            pm = QtGui.QPixmap()
            size_tag = "1x1"

            if resolver is not None:
                _, _, def_w, _, _, def_h = resolver.get_stamp_constraints(tile_id)
                size_tag = resolver.get_size_mode_label(tile_id)
                pm = resolver.get_brick_pixmap(tile_id, def_w, def_h, palette_idx)
                if self.chk_hide_empty.isChecked() and pm.isNull():
                    continue

            item = QtWidgets.QListWidgetItem(f"[{tile_id:03d}] M:{mat} V:{var} ({size_tag})")
            item.setData(QtCore.Qt.UserRole, tile_id)
            if not pm.isNull():
                scaled = pm.scaled(32, 20, QtCore.Qt.KeepAspectRatio, QtCore.Qt.FastTransformation)
                item.setIcon(QtGui.QIcon(scaled))
            else:
                swatch = QtGui.QPixmap(20, 20)
                swatch.fill(fallback_color_fn(tile_id, attrs_map))
                item.setIcon(QtGui.QIcon(swatch))

            self.list_widget.addItem(item)
            if tile_id == prev_tile:
                selected_item = item

        self.list_widget.setCurrentItem(selected_item)
        self.list_widget.blockSignals(False)

        sel_tid = int(selected_item.data(QtCore.Qt.UserRole))
        self._sync_controls(
            sel_tid,
            preferred_w=prev_w if sel_tid == prev_tile else None,
            preferred_h=prev_h if sel_tid == prev_tile else None,
        )

    def select_brick(self, tile_id: int, preferred_w: int | None = None, preferred_h: int | None = None) -> None:
        """Programmatically select a brick (e.g. from middle-click eyedropper)."""
        for i in range(self.list_widget.count()):
            item = self.list_widget.item(i)
            if int(item.data(QtCore.Qt.UserRole)) == tile_id:
                self.list_widget.blockSignals(True)
                self.list_widget.setCurrentItem(item)
                self.list_widget.blockSignals(False)
                break
        self._sync_controls(tile_id, preferred_w=preferred_w, preferred_h=preferred_h)

    def _sync_controls(
        self,
        tile_id: int,
        preferred_w: int | None = None,
        preferred_h: int | None = None,
    ) -> None:
        self._active_tile_id = tile_id
        self.spin_w.blockSignals(True)
        self.spin_h.blockSignals(True)

        if tile_id <= 0 or self._resolver is None:
            self.spin_w.setRange(1, 1)
            self.spin_h.setRange(1, 1)
            self.spin_w.setValue(1)
            self.spin_h.setValue(1)
            self.spin_w.setEnabled(False)
            self.spin_h.setEnabled(False)
            self._stamp_w, self._stamp_h = 1, 1
        else:
            min_w, max_w, def_w, min_h, max_h, def_h = self._resolver.get_stamp_constraints(tile_id)
            target_w = def_w if preferred_w is None else max(min_w, min(max_w, preferred_w))
            target_h = def_h if preferred_h is None else max(min_h, min(max_h, preferred_h))

            self.spin_w.setRange(min_w, max_w)
            self.spin_h.setRange(min_h, max_h)
            self.spin_w.setValue(target_w)
            self.spin_h.setValue(target_h)
            self.spin_w.setEnabled(max_w > min_w)
            self.spin_h.setEnabled(max_h > min_h)
            self._stamp_w, self._stamp_h = target_w, target_h

        self.spin_w.blockSignals(False)
        self.spin_h.blockSignals(False)
        self.brush_changed.emit(self._active_tile_id, self._stamp_w, self._stamp_h)

    def _on_item_changed(
        self,
        current: QtWidgets.QListWidgetItem | None,
        _: QtWidgets.QListWidgetItem | None,
    ) -> None:
        if current is None:
            return
        self._sync_controls(int(current.data(QtCore.Qt.UserRole)))

    def _on_spin_changed(self, _: int) -> None:
        self._stamp_w = self.spin_w.value()
        self._stamp_h = self.spin_h.value()
        self.brush_changed.emit(self._active_tile_id, self._stamp_w, self._stamp_h)

    def _on_hide_empty_toggled(self, _: bool) -> None:
        if self._last_populate_args is not None:
            self.populate(*self._last_populate_args)
