from __future__ import annotations

import os
import traceback

from Qt import QtGui, QtWidgets

from src.bbd2_codec import BBD2_KNOWN_ARCHIVES, BBD2_SPRITE_ARCHIVES, resolve_tileset_entry
from src.class_analyzer import GameClassProfile, analyze_jar_session
from parser import read_archive_bytes, write_archive_bytes
from src.jar_io import JarSession
from src.level_codec import LevelArchiveModel, decode_levels_bytes, encode_levels_bytes
from src.sprite_loader import BrickTilesetResolver, detect_tile_px_from_si
from src.string_codec import decode_string_archive_model, encode_string_archive_model
from src.ui.ui_archive import ArchiveManagerTab
from src.ui.ui_font import FontGlyphMapDialog
from src.ui.ui_images import RootImagesTab
from src.ui.ui_level import LevelEditorTab
from src.ui.ui_rules import RulesEditorTab
from src.ui.ui_sprites import SpriteEditorTab
from src.ui.ui_strings import StringEditorTab
from src.ui.ui_subgrid import MovingSubgridTab
from src.ui.ui_tileset import TilesetBlockEditorTab


KNOWN_ARCHIVES = BBD2_KNOWN_ARCHIVES
QAction = getattr(QtGui, "QAction", None) or QtWidgets.QAction


class MainWindow(QtWidgets.QMainWindow):
    """Block Breaker Deluxe 2 All-in-One Modding Suite."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Block Breaker Deluxe 2 - Modding Studio (bbd2tools)")
        self.setMinimumSize(800, 600)
        self.resize(900, 640)
        self.setAcceptDrops(True)

        self.jar_session: JarSession | None = None
        self.class_profile: GameClassProfile | None = None
        self.level_model: LevelArchiveModel | None = None
        self.tileset_resolver: BrickTilesetResolver | None = None
        self.font_dialog: FontGlyphMapDialog | None = None
        self.dirty: bool = False

        self._build_menu()
        self._build_ui()

    def _build_menu(self) -> None:
        menu_bar = self.menuBar()

        file_menu = menu_bar.addMenu("&File")

        open_act = QAction("&Open JAR...", self)
        open_act.setShortcut("Ctrl+O")
        open_act.triggered.connect(self.action_open_jar)
        file_menu.addAction(open_act)

        save_act = QAction("&Save JAR As...", self)
        save_act.setShortcut("Ctrl+S")
        save_act.triggered.connect(self.action_save_jar)
        file_menu.addAction(save_act)

        file_menu.addSeparator()

        exit_act = QAction("E&xit", self)
        exit_act.triggered.connect(self.close)
        file_menu.addAction(exit_act)

        edit_menu = menu_bar.addMenu("&Edit")

        self.undo_act = QAction("&Undo", self)
        self.undo_act.setShortcut("Ctrl+Z")
        self.undo_act.setEnabled(False)
        self.undo_act.triggered.connect(self.action_undo)
        edit_menu.addAction(self.undo_act)

        self.redo_act = QAction("&Redo", self)
        self.redo_act.setShortcuts([
            QtGui.QKeySequence("Ctrl+Y"),
            QtGui.QKeySequence("Ctrl+Shift+Z"),
        ])
        self.redo_act.setEnabled(False)
        self.redo_act.triggered.connect(self.action_redo)
        edit_menu.addAction(self.redo_act)

        tools_menu = menu_bar.addMenu("&Tools")

        self.font_map_act = QAction("&Font Glyph Map...", self)
        self.font_map_act.setShortcut("Ctrl+G")
        self.font_map_act.triggered.connect(self.action_open_font_map)
        tools_menu.addAction(self.font_map_act)

    def _build_ui(self) -> None:
        self.tabs = QtWidgets.QTabWidget()
        self.tabs.currentChanged.connect(self._update_undo_redo_actions)
        self.setCentralWidget(self.tabs)

        self.level_tab = LevelEditorTab()
        self.level_tab.modified.connect(self._on_level_modified)
        self.level_tab.history_changed.connect(self._update_undo_redo_actions)
        self.level_tab.status_message.connect(self.statusBar().showMessage)
        self.tabs.addTab(self.level_tab, "Levels")

        self.subgrid_tab = MovingSubgridTab()
        self.subgrid_tab.subgrid_modified.connect(self._on_subgrid_modified)
        self.subgrid_tab.history_changed.connect(self._update_undo_redo_actions)
        self.subgrid_tab.status_message.connect(self.statusBar().showMessage)
        self.tabs.addTab(self.subgrid_tab, "Sub-Grids")

        self.blocks_tab = TilesetBlockEditorTab()
        self.blocks_tab.tileset_modified.connect(self._on_tileset_modified)
        self.blocks_tab.open_sprite_requested.connect(self._on_open_sprite_requested)
        self.blocks_tab.status_message.connect(self.statusBar().showMessage)
        self.tabs.addTab(self.blocks_tab, "Blocks")

        self.rules_tab = RulesEditorTab()
        self.rules_tab.rules_modified.connect(self._on_rules_modified)
        self.rules_tab.status_message.connect(self.statusBar().showMessage)
        self.tabs.addTab(self.rules_tab, "Rules")

        self.sprite_tab = SpriteEditorTab()
        self.sprite_tab.sprite_modified.connect(self._on_sprite_modified)
        self.sprite_tab.status_message.connect(self.statusBar().showMessage)
        self.tabs.addTab(self.sprite_tab, "Sprites")

        self.images_tab = RootImagesTab()
        self.images_tab.image_modified.connect(self._on_root_image_modified)
        self.images_tab.status_message.connect(self.statusBar().showMessage)
        self.tabs.addTab(self.images_tab, "Images")

        self.string_tab = StringEditorTab()
        self.string_tab.modified.connect(self._mark_dirty)
        self.string_tab.status_message.connect(self.statusBar().showMessage)
        self.tabs.addTab(self.string_tab, "Strings")

        self.archive_tab = ArchiveManagerTab()
        self.archive_tab.modified.connect(self._mark_dirty)
        self.archive_tab.archive_entry_replaced.connect(self._on_archive_entry_replaced)
        self.archive_tab.status_message.connect(self.statusBar().showMessage)
        self.tabs.addTab(self.archive_tab, "Archives")

        self.statusBar().showMessage("Ready. Use File -> Open JAR... or drag & drop a .jar file here.")

    def _extract_dropped_jar(self, mime_data) -> str | None:
        if mime_data is None or not mime_data.hasUrls():
            return None
        for url in mime_data.urls():
            if url.isLocalFile():
                local_path = url.toLocalFile()
                if local_path.lower().endswith(".jar") and os.path.isfile(local_path):
                    return local_path
        return None

    def dragEnterEvent(self, event) -> None:
        if self._extract_dropped_jar(event.mimeData()) is not None:
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:
        if self._extract_dropped_jar(event.mimeData()) is not None:
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event) -> None:
        jar_path = self._extract_dropped_jar(event.mimeData())
        if jar_path is not None:
            event.acceptProposedAction()
            self.load_jar_path(jar_path)
        else:
            event.ignore()

    def _update_undo_redo_actions(self, *_: object) -> None:
        cur = self.tabs.currentWidget()
        if cur is self.level_tab:
            self.undo_act.setEnabled(self.level_tab.can_undo())
            self.redo_act.setEnabled(self.level_tab.can_redo())
        elif cur is self.subgrid_tab:
            self.undo_act.setEnabled(self.subgrid_tab.can_undo())
            self.redo_act.setEnabled(self.subgrid_tab.can_redo())
        else:
            self.undo_act.setEnabled(False)
            self.redo_act.setEnabled(False)

    def action_undo(self) -> None:
        fw = QtWidgets.QApplication.focusWidget()
        if isinstance(fw, (QtWidgets.QLineEdit, QtWidgets.QPlainTextEdit, QtWidgets.QTextEdit)):
            fw.undo()
            return
        cur = self.tabs.currentWidget()
        if cur is self.level_tab:
            self.level_tab.undo()
        elif cur is self.subgrid_tab:
            self.subgrid_tab.undo()

    def action_redo(self) -> None:
        fw = QtWidgets.QApplication.focusWidget()
        if isinstance(fw, (QtWidgets.QLineEdit, QtWidgets.QPlainTextEdit, QtWidgets.QTextEdit)):
            fw.redo()
            return
        cur = self.tabs.currentWidget()
        if cur is self.level_tab:
            self.level_tab.redo()
        elif cur is self.subgrid_tab:
            self.subgrid_tab.redo()

    def action_open_font_map(self) -> None:
        if self.font_dialog is None:
            self.font_dialog = FontGlyphMapDialog(self)
            self.font_dialog.glyph_map_modified.connect(self._on_glyph_map_modified)
            self.font_dialog.open_sprite_requested.connect(self._on_open_sprite_requested)
            self.font_dialog.status_message.connect(self.statusBar().showMessage)
        self.font_dialog.load_archives(self.archive_tab.archive_buffers, class_profile=self.class_profile)
        self.font_dialog.show()
        self.font_dialog.raise_()
        self.font_dialog.activateWindow()

    def _update_font_menu_label(self) -> None:
        prof = self.class_profile
        if prof is not None and getattr(prof, "glyph_map_entry", None) is not None:
            arch = getattr(prof, "font_archive", None) or "d1"
            self.font_map_act.setText(f"&Font Glyph Map (/{arch}[{prof.glyph_map_entry}])...")
        else:
            self.font_map_act.setText("&Font Glyph Map...")

    def _mark_dirty(self) -> None:
        self.dirty = True

    def _on_level_modified(self) -> None:
        self.dirty = True
        self.subgrid_tab.refresh_usage()

    def _on_subgrid_modified(self) -> None:
        self.dirty = True
        self.level_tab.refresh_moving_overlays()

    def _on_rules_modified(self) -> None:
        self.dirty = True
        self._rebuild_tileset_resolver()
        self._reload_level_tabs()

    def _on_root_image_modified(self, jar_name: str) -> None:
        self.dirty = True
        if jar_name.lstrip("/").lower().startswith("bg0"):
            self.level_tab.refresh_backgrounds()

    def _on_glyph_map_modified(self, archive_name: str, _: int, __: bytes) -> None:
        self.dirty = True
        if self.archive_tab.archive_combo.currentText() == archive_name:
            self.archive_tab._populate_table(archive_name)
        self.string_tab.load_font_archives(self.archive_tab.archive_buffers, class_profile=self.class_profile)

    def _rebuild_tileset_resolver(self) -> None:
        self.tileset_resolver = None
        if self.jar_session is None or self.level_model is None:
            return
        si_name = self.jar_session.resolve_name("si")
        if si_name is None:
            return
        si_entries = self.archive_tab.archive_buffers.get(si_name)
        if not si_entries:
            si_entries = read_archive_bytes(self.jar_session.read_file(si_name))
        if si_entries:
            si1_entries = self._archive_entries_ref("si1")
            self.tileset_resolver = BrickTilesetResolver(
                si_entries=si_entries,
                brick_attributes=self.level_model.brick_attributes,
                brick_properties=self.level_model.brick_properties,
                tileset_map=self.level_model.tileset_map,
                tile_px=self.level_model.tile_px,
                si1_entries=si1_entries,
                class_profile=self.class_profile,
            )

    def _archive_entries_ref(self, logical_name: str) -> list[bytes] | None:
        if self.jar_session is None:
            return None
        actual = self.jar_session.resolve_name(logical_name)
        return self.archive_tab.archive_buffers.get(actual) if actual is not None else None

    def _si_entries_ref(self) -> list[bytes] | None:
        return self._archive_entries_ref("si")

    def _reload_level_tabs(self) -> None:
        self.level_tab.load_data(self.jar_session, self.level_model, self.tileset_resolver)
        self.subgrid_tab.load_data(self.level_model, self.tileset_resolver)
        subgrid_idx = self.tabs.indexOf(self.subgrid_tab)
        if subgrid_idx >= 0:
            has_subgrids = bool(self.level_model and self.level_model.moving_subgrids)
            self.tabs.setTabEnabled(subgrid_idx, has_subgrids)
            self.tabs.setTabToolTip(
                subgrid_idx,
                "" if has_subgrids else "This JAR version does not contain moving sub-grids.",
            )
            if not has_subgrids and self.tabs.currentIndex() == subgrid_idx:
                self.tabs.setCurrentWidget(self.level_tab)
        self.blocks_tab.load_data(self.level_model, self.tileset_resolver, self._si_entries_ref())
        self._update_undo_redo_actions()

    def _on_tileset_modified(self) -> None:
        self.dirty = True
        self._rebuild_tileset_resolver()
        self._reload_level_tabs()
        self.rules_tab.load_model(self.level_model)
        self.sprite_tab.load_archives(self.archive_tab.archive_buffers)
        if self.archive_tab.archive_combo.currentText().lstrip("/").lower() in ("si", "l"):
            self.archive_tab._populate_table(self.archive_tab.archive_combo.currentText())

    def _on_open_sprite_requested(self, archive_name: str, entry_idx: int, view_mode: str, item_idx: int) -> None:
        if self.sprite_tab.select_entry(archive_name, entry_idx, view_mode, item_idx):
            self.tabs.setCurrentWidget(self.sprite_tab)
            self.statusBar().showMessage(
                f"Opened /{archive_name}[{entry_idx:02d}] ({view_mode} #{item_idx}) in Sprites."
            )
        else:
            self.statusBar().showMessage(
                f"Could not find BSprite /{archive_name}[{entry_idx:02d}] in Sprites tab."
            )

    def _on_sprite_modified(self, archive_name: str, _: int, __: bytes) -> None:
        self.dirty = True
        if self.archive_tab.archive_combo.currentText() == archive_name:
            self.archive_tab._populate_table(archive_name)
        logical = archive_name.lstrip("/").lower()
        if logical in ("si", "si1") and self.level_model is not None:
            self._rebuild_tileset_resolver()
            self._reload_level_tabs()
        elif logical in ("bg", "si2"):
            payloads = self.archive_tab.archive_buffers.get(archive_name)
            if self.jar_session is not None and payloads is not None:
                self.jar_session.write_file(archive_name, write_archive_bytes(payloads))
            self.level_tab.refresh_backgrounds()
        elif logical in ("d1", "df"):
            self.string_tab.load_font_archives(self.archive_tab.archive_buffers, class_profile=self.class_profile)
            if self.font_dialog is not None and self.font_dialog.isVisible():
                self.font_dialog.load_archives(self.archive_tab.archive_buffers, class_profile=self.class_profile)

    def _on_archive_entry_replaced(self, archive_name: str, _: int) -> None:
        logical = archive_name.lstrip("/").lower()
        payloads = self.archive_tab.archive_buffers.get(archive_name)
        if payloads is None:
            return

        if logical == "l":
            si_tile_px = detect_tile_px_from_si(
                self._si_entries_ref(),
                tileset_entry=resolve_tileset_entry(self.class_profile),
            )
            self.level_model = decode_levels_bytes(
                write_archive_bytes(payloads),
                tile_px=si_tile_px,
                class_profile=self.class_profile,
            )
            self._rebuild_tileset_resolver()
            self._reload_level_tabs()
            self.rules_tab.load_model(self.level_model)
        elif logical in BBD2_SPRITE_ARCHIVES:
            self.sprite_tab.load_archives(self.archive_tab.archive_buffers)
            if logical in ("si", "si1") and self.level_model is not None:
                self._rebuild_tileset_resolver()
                self._reload_level_tabs()
            elif logical in ("bg", "si2"):
                if self.jar_session is not None:
                    self.jar_session.write_file(archive_name, write_archive_bytes(payloads))
                self.level_tab.refresh_backgrounds()
            elif logical in ("d1", "df"):
                self.string_tab.load_font_archives(self.archive_tab.archive_buffers, class_profile=self.class_profile)
                if self.font_dialog is not None and self.font_dialog.isVisible():
                    self.font_dialog.load_archives(self.archive_tab.archive_buffers, class_profile=self.class_profile)
        elif logical == "s":
            self.string_tab.load_model(decode_string_archive_model(write_archive_bytes(payloads)))

    def action_open_jar(self) -> None:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Open Block Breaker Deluxe 2 JAR", "", "JAR Archives (*.jar);;All Files (*)"
        )
        if path:
            self.load_jar_path(path)

    def load_jar_path(self, path: str) -> None:
        if not path or not os.path.isfile(path):
            return

        stage = "Opening JAR container"
        try:
            session = JarSession(path)
            self.jar_session = session

            stage = "Analyzing .class bytecode"
            try:
                self.class_profile = analyze_jar_session(self.jar_session)
            except Exception:
                self.class_profile = None

            buffers: dict[str, list[bytes]] = {}
            for name in KNOWN_ARCHIVES:
                actual = session.resolve_name(name)
                if actual is not None:
                    stage = f"Reading archive '{actual}'"
                    buffers[actual] = read_archive_bytes(session.read_file(actual))

            stage = "Loading Archives / Sprites / Images tabs"
            self.archive_tab.load_archives(buffers)
            self.sprite_tab.load_archives(buffers)
            self.images_tab.load_jar(session)
            self.string_tab.load_font_archives(buffers, class_profile=self.class_profile)
            self._update_font_menu_label()
            if self.font_dialog is not None and self.font_dialog.isVisible():
                self.font_dialog.load_archives(buffers, class_profile=self.class_profile)

            if session.resolve_name("l") is not None:
                stage = "Decoding levels archive '/l'"
                si_tile_px = detect_tile_px_from_si(
                    self._si_entries_ref(),
                    tileset_entry=resolve_tileset_entry(self.class_profile),
                )
                self.level_model = decode_levels_bytes(
                    session.read_file("l"),
                    tile_px=si_tile_px,
                    class_profile=self.class_profile,
                )
                stage = "Building BrickTilesetResolver (/si[8] + /l)"
                self._rebuild_tileset_resolver()
            else:
                self.level_model = None
                self.tileset_resolver = None

            stage = "Loading Levels / Sub-Grids / Blocks / Rules tabs"
            self._reload_level_tabs()
            self.rules_tab.load_model(self.level_model)

            if session.resolve_name("s") is not None:
                stage = "Decoding strings archive '/s'"
                self.string_tab.load_model(decode_string_archive_model(session.read_file("s")))
            else:
                self.string_tab.load_model(None)

            self.dirty = False
            self.setWindowTitle(f"bbd2tools - {os.path.basename(path)}")
            if self.tileset_resolver is not None:
                fmod_bits = 16 if self.tileset_resolver.sprite.fmod_offset_bytes == 2 else 8
                tex_status = f"{self.tileset_resolver.tile_px}px tiles / {fmod_bits}-bit BSprite"
            else:
                tex_status = "color-block mode"

            self.statusBar().showMessage(f"Loaded '{path}' ({tex_status}).")
        except Exception as exc:
            tb = traceback.format_exc()
            print(tb)
            box = QtWidgets.QMessageBox(self)
            box.setIcon(QtWidgets.QMessageBox.Critical)
            box.setWindowTitle("Open JAR Error")
            box.setText(f"Failed during: {stage}\n\n{exc}")
            box.setDetailedText(tb)
            box.exec_() if hasattr(box, "exec_") else box.exec()

    def action_save_jar(self) -> None:
        if self.jar_session is None:
            QtWidgets.QMessageBox.information(self, "No JAR Loaded", "Please open a .jar file first.")
            return

        out_path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "Save Modified JAR", self.jar_session.jar_path, "JAR Archives (*.jar)"
        )
        if not out_path:
            return

        try:
            for archive_name, payloads in self.archive_tab.archive_buffers.items():
                self.jar_session.write_file(archive_name, write_archive_bytes(payloads))

            if self.level_model is not None and self.jar_session.resolve_name("l") is not None:
                self.jar_session.write_file("l", encode_levels_bytes(self.level_model))

            if self.string_tab.string_model is not None and self.jar_session.resolve_name("s") is not None:
                self.jar_session.write_file(
                    "s",
                    encode_string_archive_model(self.string_tab.string_model),
                )

            stripped = self.jar_session.save_jar(out_path, strip_signatures=True)
            self.dirty = False
            msg = f"Saved JAR to '{out_path}'."
            if stripped:
                msg += f" Stripped old signatures: {', '.join(stripped)}."
            self.statusBar().showMessage(msg)
            QtWidgets.QMessageBox.information(self, "JAR Saved", msg)
        except Exception as exc:
            QtWidgets.QMessageBox.critical(self, "Save JAR Error", str(exc))
