# Block Breaker Deluxe 2 — Asset & Format Reference

This document describes the internal binary formats and resource conventions used by **Block Breaker Deluxe 2 (J2ME)** across its handset variants (`128×128` through `480×800`).

---

## 1. Binary Archive Container (`parser.py`)

Most game data lives in extensionless binary archives at the root of the `.jar` (`/l`, `/s`, `/si`, `/si1`, `/si2`, `/bg`, `/sm`, `/sb`, `/d1`, `/dF`, `/snd`).

| Field | Type | Description |
| :--- | :--- | :--- |
| `count` | `uint16` (LE) | Number of offset entries ($N$). Contains $N - 1$ payload entries. |
| `offsets` | `uint32[count]` (LE) | Byte offsets relative to the end of the offset table. Entry $i$ spans `[offsets[i], offsets[i+1])`. |
| `payloads` | `byte[]` | Concatenated raw entry blobs. Zero-length entries (`offsets[i] == offsets[i+1]`) are preserved as empty placeholders. |

---

## 2. Level & Rule Archive (`/l`, `src/level_codec.py`)

The `/l` archive stores brick metadata, game rules, campaign stages, the tileset lookup map, moving sub-grids, and extra game modes.

### Archive Layouts by Build Variant

| Build Type | Total Entries | Campaign Levels | Tileset Map | Moving Sub-Grids | Extra Modes | Stages / World |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **Standard Full** (`240×320`, `360×640`, `480×800`) | 91 | `2..65` (64 levels) | `67` | `68..86` (19) | `87..90` (4) | 8 |
| **Compact / N80** (`352×416`) | 83 | `2..58` (57 levels) | `59` | `60..78` (19) | `79..82` (4) | 7 |
| **Lite** (`128×128`, `128×160`) | 81+ | `13..79` | `80` | None | None | 7 |

### `/l[0]` — Brick Attributes (`brick_attributes`)
A flat byte array where index `tile_id - 1` defines the material and shape of tile ID `1..255`:
* **Low nibble (`byte & 0x0F`):** `material_type` (`0..15`).
* **High nibble (`(byte >> 4) & 0x0F`):** `shape_variant` (`0..15`).
  * Variants `0`, `14`, and `15` are reserved for interior fill and horizontal/vertical end-cap markers when stretching `Wx1`, `1xH`, or `WxH` bricks.

### `/l[1]` — Game Rules (`brick_properties`)
A sequential stream of tagged `int16` (LE) records: `[tag: u8] ([prefix: u16×2] if tag == 9) [count: u8] [values: int16[count]]`.

* **Tag 2 — Brick Definitions:** Defines material/variant behavior, HP tier, size rules, and external overlay sprites.
  * *Standard columns:* `0=ID`, `1=Mat`, `2=Var`, `3=HP Tier`, `5=Behavior`, `6=Rule W`, `7=Rule H`, `8=Overlay Offset`, `9=Idle Anim`, `12..13=Hit Anims`, `14..15=Aux`.
  * *Compact columns (some Lite builds):* `4=Behavior`, `5=Rule W`, `6=Rule H`, `7=Overlay Offset`, `8=Idle Anim`.
  * *Size rule:* `Rule W == 0` or `Rule H == 0` means the brick stretches dynamically until a `Var 14` (right cap) or `Var 15` (bottom cap) cell is reached.
* **Tag 3 — Power-Up Metadata:** `0=Aura Category`, `1=Tutorial Popup Flag`.
* **Tag 6 — World Configuration:**
  * `0=Portrait/Story`, `1=BG (/bg0(val+1))`, `3=Font Palette`, `4=HUD Palette`, `5=Brick Palette (/si[8])`, `8=Debris 1`, `9=Debris 2`, `10=World ID`, `11=Music (/snd[16+val])`.
* **Tag 13 — HP Tiers:** `0=Tier ID`, `1=HP`, `3=Elemental/Vulnerability Flag` (`0=Vulnerable`).
* **Tag 14 — Shop & Star Unlocks:**
  * `0=Item ID`, `1=Ref`, `2=Max Lv` (`0=Consumable`, `1=Single-buy`, `3=3-tier`), `3..5=Cost 1..3 (×1,000)`, `6..8=Stars 1..3` unlock thresholds (`111` = unused).

### Campaign Level Entries (`/l[campaign_start + N]`)
1. **Header (4 bytes):** `[width, height, num_waves, num_moving]`.
2. **Grids:** `1 + num_waves + num_moving` grids of `width × height` bytes.
   * **Tile byte encoding:** `0xFF → 0` (empty cell), `0x00..0xFE → 1..255` (1-based `tile_id`).
3. **Optional 3-byte pad** followed by the **Event Stream**:

| Opcode | Type | Payload | Notes |
| :---: | :--- | :--- | :--- |
| `1` | `control_marker` | 2 bytes | Control marker |
| `8` | `waypoint_path` | `count: u8`, `int16[count]` | Path coordinates for moving layers |
| `20` | `powerup` | `u8, x: i16, y: i16, u8, raw_id: u16` | `x, y` in pixels (`cell * tile_px`); `item_id = raw_id + 1` |
| `21` | `star` | `u8, x: i16, y: i16, u8, raw_id: u16` | `item_id = raw_id + 51` (51 = Secret Star, 52+ = Collectibles) |
| `22` | `moving_group` | `u8, x: u16, y: u16, u8, params: u16[9]` | Spawns bricks from `/l[subgrid_start + params[3]]` |
| `30` | `boss_spawn` | `u8, x: i16, y: i16, u8[3], param: u16` | Boss spawn point |
| `31` | `minigame_config` | `u8, x: i16, y: i16, u8, params: u16[9]` | Boss minigame parameters |
| `32` | `rush_config` | `u8[6], params: u16[5]` | Brick Rush configuration |
| `33` | `speed_config` | `u8[6], params: u16[4]` | Speed mode configuration |

---

## 3. BSprite Graphics (`/si`, `/si1`, `/si2`, `/bg`, `/d1`, `/dF`, `src/sprite_loader.py`)

Gameloft's `BSprite` format stores vector-assembled 2D sprites composed of:
1. **Modules:** Rectangular pixel images (`mod_w`, `mod_h`).
2. **Frames (`FMods`):** Lists of module (or sub-frame) placements with `(ox, oy)` offsets and flip/rotate flags. Builds use either **8-bit** or **16-bit** `FMod` offsets depending on resolution.
3. **Animations (`AFrames`):** Timed sequences of frames.

### Pixel & Compression Modes
* **Indexed (`flags & 0x1000000`):** Stores one or more palettes (ARGB4444 / ARGB8888 / RGB565) and per-module pixel data (raw indexed or RLE-encoded). Fully editable per pixel in `bbd2tools`.
* **PNG Atlas (`flags & 0x20000000`):** Stores an embedded PNG atlas with module crop rectangles (`mod_x`, `mod_y`, `mod_w`, `mod_h`). Palettes are editable directly in `bbd2tools`.
* **External Alpha Maps:** Some builds store an 8-bit alpha channel in the immediately following archive entry (e.g., `/si[18]` + `/si[19]`). `bbd2tools` auto-detects these pairs by matching byte length against the decoded module pixel area.
* **Split `/si` + `/si1`:** Memory-constrained builds split gameplay sprites across `/si` and `/si1`. `class_analyzer.py` extracts the exact `/si1` base offset and `loaded_entries` set so unused/residual entries are never misrendered.

---

## 4. Backgrounds

Depending on the handset build, world backgrounds are stored in one of three ways:
1. **Root PNGs (`/bg01`–`/bg08`):** Standard full-board PNG images (`240×320` and higher).
2. **`/si2[7]` BSprite (e.g., RAZR V8):** Composed from Frame `0` (top) and Frame `1` (bottom, drawn at `y = 150`) using the world's HUD palette.
3. **`/bg[0]` BSprite (Low-res `128×128` / `128×160`):**
   * *Full frame:* Rendered directly from Frame `0`.
   * *Mirrored halves (`128×128` Nokia S40):* Stores only the left half in 2 modules (`53×58` px each); the engine draws them at `x = 0` and horizontally mirrored at `x = 53` onto a `106×103` canvas, cropping the playfield at `(7, 3)`.

---

## 5. Fonts & Strings (`/d1`, `/dF`, `/s`)

* **Font Sprites:** Stored as standard `BSprite` entries in `/d1` (typically entries `1`, `2`, `3`) or `/dF`. Most fonts place all glyphs as `FMods` inside `Frame 0`.
* **Font Glyph Map (`/d1[12..15]`):** A raw lookup table mapping 8-bit character codes (plus optional 256-byte banks) to glyph indices (`255` = unmapped).
* **String Archive (`/s`, `src/string_codec.py`):** Entry `0` contains null-terminated UTF-8/single-byte strings (with control codes `0x01` for palette switch and `0x02` for extended chars), and entry `1` stores the `uint16` offset index table.

---

## 6. Static Bytecode Profiling (`src/class_analyzer.py`)

To avoid hardcoding version-specific constants, `bbd2tools` disassembles the JAR's `.class` files on load and follows a strict priority chain:

$$\text{Bytecode Profile (class\_analyzer)} \;\longrightarrow\; \text{Binary Heuristics} \;\longrightarrow\; \text{Standard Defaults}$$

This allows a single codebase to handle `FullCanvas` / `Canvas`, merged single-class `Object[]` engines, compact `/l[1]` tables, split `/si1` archives, and varying `tile_px` scales automatically.