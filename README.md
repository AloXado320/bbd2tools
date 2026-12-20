# bbd2tools — Block Breaker Deluxe 2 Modding Studio

**bbd2tools** is an all-in-one modding suite and asset editor for the J2ME game **Block Breaker Deluxe 2** (Gameloft). It combines a PyQt/PySide desktop editor with a static `.class` bytecode analyzer, allowing seamless editing across dozens of handset builds—from `128×128` Lite editions up to `480×800` touch-screen releases.

![bbd2tools Screenshot](screenshot.png)

---

## Features

* **Adaptive Bytecode Analysis (`class_analyzer.py`)**
  * Automatically detects archive layouts (`/l` campaign start, tileset index, moving sub-grids, extra modes, stages per world), `tile_px`, brick tileset source (`/si`), font archive & glyph map entry (`/d1` or `/dF`), and sprite slot mappings directly from the JAR's `.class` files.
  * Supports `FullCanvas` and `Object[]`-based low-resolution builds (including symmetric `128×128` variants).
  * Falls back cleanly to structural heuristics for obfuscated JARs or standalone archives.
* **Levels & Sub-Grids (`ui_level.py`, `ui_subgrid.py`)**
  * Multi-layer level editor with Undo/Redo snapshots, drag & drop JAR loading, background rendering (`/bg` and `/bg0*`), and moving sub-grid overlays.
  * Includes a **"Hide empty blocks"** palette filter to hide tiles without graphics.
* **Blocks & Tileset Editor (`ui_tileset.py`)**
  * Zoomable pixel canvas for `/si` brick tileset patches with optional external sprite overlay guides, type filtering (`All`, `Tileset`, `Hybrid`, `Sprite-Only`), block rule editing (Tag 2), PNG import/export, and new block allocation.
  * Direct jump button to open external overlay sprites in the **Sprites** tab.
* **Rules Editor (`ui_rules.py`)**
  * Tabular editor for `/l[1]` (`brick_properties`) with JSON import/export across **Worlds (Tag 6)**, **Bricks (Tag 2)**, **HP Tiers (Tag 13)**, **Power-Ups (Tag 3)**, **Shop & Stars (Tag 14)**, and raw tags.
  * Fully decoded columns for **Shop & Stars (Tag 14)** (`Item ID`, `Ref`, `Max Lv`, `Cost 1..3 (x1K)`, `Stars 1..3`) and **World ID** in **Worlds (Tag 6)**.
* **Sprites & Root Images (`ui_sprites.py`, `ui_images.py`)**
  * Browse, preview, edit, and replace `BSprite` assets across `/si`, `/si1`, `/si2`, `/bg`, `/d1`, `/dF`, and other game archives, plus root PNG images.
* **Strings & Live Bitmap Font Preview (`ui_strings.py`, `ui_font.py`)**
  * Virtualized table editor for fast bank switching and filtering on large `/s` string pools (UTF-8 + `<HEX:XX>` tags) with JSON import/export.
  * Split-pane editor with a **live bitmap font preview** (`Font`, `Pal`, `Scale`, and `Wrap` controls) using the active `BSprite` font and detected glyph map.
  * Non-modal **Font Glyph Map** dialog (`Ctrl+G`) with live text preview, JSON import/export, and a quick **`Edit in Sprites ->`** button to jump straight to the active font sprite.
* **Archives (`ui_archive.py`)**
  * Low-level entry inspector and replacer for all Gameloft pack archives inside the JAR.
* **Unified Helper & Regression Verification (`bbd2_codec.py`, `verify_jars.py`)**
  * `src/bbd2_codec.py` centralizes archive metadata, power-up/event catalogs (`list_level_events`), and unified JAR loading (`load_bbd2_jar`) shared by the UI and CLI tooling.
  * `verify_jars.py` validates decoding and profile detection across a corpus of JARs against a JSON baseline.

---

## Requirements & Installation

* Python **3.10+**
* `Qt.py` with a Qt backend (`PySide6`, `PyQt6`, `PySide2`, or `PyQt5`)

```bash
pip install Qt.py PySide6
```

---

## Usage

### GUI Modding Studio
Launch the desktop application and open a `.jar` via **File → Open JAR...** (`Ctrl+O`) or drag-and-drop a `.jar` directly onto the window:

```bash
python main.py
```

### CLI Tools
Decode or recompile a `/l` level archive directly from the command line:

```bash
python src/level_codec.py --decode path/to/l -o out_levels/
python src/level_codec.py --encode out_levels/ -o rebuilt_l
```

### Regression Verification (`verify_jars.py`)
Validate that changes to the bytecode analyzer or codecs do not break compatibility across a corpus of `.jar` builds:

```bash
# Print a quick status summary for all JARs in ./jar
python verify_jars.py jar

# Save a regression baseline
python verify_jars.py jar --save baseline.json

# Compare current results against the saved baseline
python verify_jars.py jar --compare baseline.json
```

---

## Project Structure

```text
bbd2tools/
├── main.py                  # GUI entry point
├── parser.py                # Gameloft archive reader/writer
├── verify_jars.py           # Baseline-based regression checker
├── README.md
├── ASSETS.md                # Technical asset format reference
└── src/
    ├── __init__.py
    ├── bbd2_codec.py        # Metadata, catalogs, event listing, unified JAR loader
    ├── class_analyzer.py    # Static .class bytecode analyzer & GameClassProfile
    ├── jar_io.py            # JAR container reader/writer (signature stripping)
    ├── level_codec.py       # /l binary <-> JSON codec
    ├── sprite_loader.py     # BSprite parser & BrickTilesetResolver
    ├── string_codec.py      # /s string archive codec
    └── ui/
        ├── __init__.py
        ├── level_canvas.py
        ├── ui_archive.py
        ├── ui_font.py       # Font Glyph Map dialog (with Edit in Sprites ->)
        ├── ui_images.py     # Root images & ImagePreviewWidget
        ├── ui_level.py
        ├── ui_main.py       # MainWindow shell
        ├── ui_rules.py
        ├── ui_sprites.py
        ├── ui_strings.py
        ├── ui_subgrid.py
        └── ui_tileset.py
```

---

## Asset Documentation

For a deep dive into Gameloft's binary archive layout, `/l` level/rule formats, `BSprite` internals, fonts, and backgrounds, see **[ASSETS.md](ASSETS.md)**.