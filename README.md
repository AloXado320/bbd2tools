# bbd2tools — Block Breaker Deluxe 2 Modding Studio

**bbd2tools** is an all-in-one modding suite and asset editor for the J2ME game **Block Breaker Deluxe 2** (Gameloft). It combines a PyQt/PySide desktop editor with a static `.class` bytecode analyzer, allowing seamless editing across dozens of handset builds—from `128×128` Lite editions up to `480×800` touch-screen releases.

![bbd2tools Screenshot](screenshot.png)

---

## Features

* **Automatic Bytecode Profiling (`src/class_analyzer.py`):**
  * Inspects the JAR's `.class` files on load to detect tile size (`tile_px`: 4, 5, 7, 10, 13, 15, 20 px), `/l` archive layout, `/l[1]` column offsets, `/si` & `/si1` overlay bases, loaded sprite slots, font glyph map index, and background crop offsets—falling back cleanly to binary heuristics when needed.
* **Level & Moving Sub-Grid Editors (`Levels`, `Sub-Grids`):**
  * Multi-layer editing for **Base Grid**, **Waves**, and **Moving Layers** with per-level Undo/Redo (`Ctrl+Z` / `Ctrl+Y`).
  * Multi-cell stamp brush (`W × H`), middle-click eyedropper, **"Hide empty blocks"** filter, and live event overlays (Power-Ups, Secret Stars, Moving Groups, Waypoint Paths).
  * Automatic world background rendering across PNG (`/bg01`–`/bg08`), `/si2[7]` BSprite, and mirrored `/bg[0]` (`128×128`) formats.
  * Full JSON Import/Export for individual levels.
* **Visual Tileset & Block Editor (`Blocks`):**
  * Pixel-level editor for `/si[8]` brick tiles with palette swatch picker, double-click ARGB color editing, PNG Import/Export, and external `/si[XX]` sprite overlay preview.
  * **`+ New Block...`** wizard to register custom bricks across `/l[0]`, `/l[1]`, the tileset map, and `/si[8]`.
  * Direct jump to the **Sprites** tab for hybrid and sprite-only blocks.
* **Rules Editor (`Rules`):**
  * Structured tabular editor for `/l[1]` (`Worlds`, `Bricks`, `HP Tiers`, `Power-Ups`, `Shop & Stars`, and raw tags) with JSON Import/Export.
* **BSprite, Font & Asset Editors (`Sprites`, `Images`, `Strings`, `Archives`):**
  * Inspect and edit `BSprite` archives (`/si`, `/si1`, `/si2`, `/bg`, `/d1`, `/dF`, `/sm`, `/sb`), including indexed modules, palettes, and external alpha maps.
  * **Font Glyph Map Editor (`Tools -> Font Glyph Map`, `Ctrl+G`):** Edit character-to-glyph mappings with live text preview and a quick **`Edit in Sprites ->`** jump.
  * Edit root PNG images, localized strings (`/s`), and raw archive entries.
  * Rebuilds and saves `.jar` files with automatic stripping of outdated `META-INF` signatures.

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
├── parser.py                # Low-level Gameloft binary archive reader/writer
├── verify_jars.py           # Multi-JAR regression verification script
├── ASSETS.md                # Technical specification of BBD2 game assets
└── src/
    ├── class_analyzer.py    # Static J2ME .class bytecode profiler
    ├── jar_io.py            # In-memory JAR session & signature stripping
    ├── level_codec.py       # /l archive decoder/encoder (grids, rules, events)
    ├── sprite_loader.py     # BSprite parser/serializer & BrickTilesetResolver
    ├── string_codec.py      # /s localized string archive codec
    └── ui/                  # PyQt/PySide tabs, canvases, and dialogs
```

---

## Asset Documentation

For a deep dive into Gameloft's binary archive layout, `/l` level/rule formats, `BSprite` internals, fonts, and backgrounds, see **[ASSETS.md](ASSETS.md)**.