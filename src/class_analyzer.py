from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass, field
import json
import os
import sys
from typing import Any
import zipfile

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from src.lib import classfile


KNOWN_ARCHIVES = {
    "/l", "/si", "/si1", "/si2", "/d1", "/df", "/sm", "/sm1",
    "/smap1", "/smap2", "/sb", "/s", "/bg", "/snd",
}
VALID_TILE_PX = (4, 5, 7, 10, 13, 15, 20)
FIXED_POINT_TILE_PX = {tp << 8: tp for tp in VALID_TILE_PX}


@dataclass
class GameClassProfile:
    """Parameters auto-extracted from the JAR's .class bytecode."""
    canvas_class: str | None = None
    sprite_class: str | None = None
    loader_classes: list[str] = field(default_factory=list)

    tile_px: int | None = None

    # /l archive layout
    l_campaign_start: int | None = None
    l_tileset_index: int | None = None
    l_subgrid_start: int | None = None
    l_has_subgrids: bool | None = None
    l_extra_mode_entries: list[int] = field(default_factory=list)
    l_stages_per_world: int | None = None

    # /l[1] tag-2 column indices
    rule_w_col: int | None = None
    rule_h_col: int | None = None
    overlay_col: int | None = None

    # /si & /si1 sprite layout
    sprite_slots: dict[int, tuple[str, int]] = field(default_factory=dict)
    loaded_entries: set[tuple[str, int]] = field(default_factory=set)
    alpha_pairs: dict[str, dict[int, int]] = field(default_factory=dict)
    brick_tileset_source: tuple[str, int] | None = None
    overlay_slot_base: int | None = None
    overlay_source_base: tuple[str, int] | None = None
    switch_source: tuple[str, int] | None = None

    # Font & glyph map (/d1 or /dF)
    font_archive: str | None = None
    font_entries: list[int] = field(default_factory=list)
    glyph_map_entry: int | None = None

    # Board background mode
    bg_mode: str = "unknown"  # "png_bg0", "bsprite_si2", "bsprite_bg", "unknown"
    bg_bsprite_source: tuple[str, int] | None = None
    board_origin: tuple[int, int] | None = None
    bg_draw_origin: tuple[int, int] | None = None
    bg_crop_offset: tuple[int, int] | None = None

    # BSprite decoder capabilities detected in sprite_class
    has_lzma: bool = False
    has_png_atlas: bool = False

    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "canvas_class": self.canvas_class,
            "sprite_class": self.sprite_class,
            "loader_classes": list(self.loader_classes),
            "tile_px": self.tile_px,
            "l_layout": {
                "campaign_start": self.l_campaign_start,
                "tileset_index": self.l_tileset_index,
                "subgrid_start": self.l_subgrid_start,
                "has_subgrids": self.l_has_subgrids,
                "extra_mode_entries": list(self.l_extra_mode_entries),
                "stages_per_world": self.l_stages_per_world,
            },
            "brick_prop_cols": {
                "rule_w_col": self.rule_w_col,
                "rule_h_col": self.rule_h_col,
                "overlay_col": self.overlay_col,
            },
            "si_layout": {
                "brick_tileset_source": list(self.brick_tileset_source) if self.brick_tileset_source else None,
                "overlay_slot_base": self.overlay_slot_base,
                "overlay_source_base": list(self.overlay_source_base) if self.overlay_source_base else None,
                "switch_source": list(self.switch_source) if self.switch_source else None,
                "alpha_pairs": {k: dict(v) for k, v in self.alpha_pairs.items()},
                "loaded_slots_count": len(self.sprite_slots),
                "loaded_si_entries": sorted([list(x) for x in self.loaded_entries if x[0] in ("si", "si1")]),
            },
            "font_layout": {
                "archive": self.font_archive,
                "font_entries": list(self.font_entries),
                "glyph_map_entry": self.glyph_map_entry,
            },
            "bg_layout": {
                "mode": self.bg_mode,
                "bsprite_source": list(self.bg_bsprite_source) if self.bg_bsprite_source else None,
                "board_origin": list(self.board_origin) if self.board_origin else None,
                "bg_draw_origin": list(self.bg_draw_origin) if self.bg_draw_origin else None,
                "bg_crop_offset": list(self.bg_crop_offset) if self.bg_crop_offset else None,
            },
            "bsprite_features": {
                "has_lzma": self.has_lzma,
                "has_png_atlas": self.has_png_atlas,
            },
            "notes": list(self.notes),
        }

    def summary(self) -> str:
        parts = []
        if self.canvas_class:
            parts.append(f"canvas={self.canvas_class}")
        if self.sprite_class:
            parts.append(f"sprite={self.sprite_class}")
        if self.tile_px is not None:
            parts.append(f"tile={self.tile_px}px")
        if self.l_campaign_start is not None or self.l_tileset_index is not None:
            parts.append(f"/l(start={self.l_campaign_start}, ts={self.l_tileset_index}, sub={self.l_subgrid_start})")
        if self.overlay_source_base is not None:
            parts.append(f"ov=/{self.overlay_source_base[0]}[{self.overlay_source_base[1]}]")
        if self.glyph_map_entry is not None:
            parts.append(f"glyph=/{self.font_archive or 'd1'}[{self.glyph_map_entry}]")
        if self.has_lzma:
            parts.append("LZMA")
        return " | ".join(parts) if parts else "No BBD2 class signatures found"


# ---------------------------------------------------------------------------
# Constant pool & bytecode helpers
# ---------------------------------------------------------------------------

def _cp_utf8(cp: list[dict[str, Any]], idx: int) -> str:
    idx &= 0xFFFF
    if 0 < idx < len(cp):
        ent = cp[idx]
        if ent.get("01_tag") == 1:
            return str(ent.get("03_bytes", ""))
    return ""


def _cp_class_name(cp: list[dict[str, Any]], idx: int) -> str:
    idx &= 0xFFFF
    if 0 < idx < len(cp):
        ent = cp[idx]
        if ent.get("01_tag") == 7:
            return _cp_utf8(cp, ent.get("02_name_index", 0))
    return ""


def _cp_const(cp: list[dict[str, Any]], idx: int) -> tuple[str, Any]:
    idx &= 0xFFFF
    if 0 < idx < len(cp):
        ent = cp[idx]
        tag = ent.get("01_tag", 0)
        if tag == 3:
            return ("int", int(ent.get("00_value", 0)))
        if tag == 8:
            return ("str", str(ent.get("00_value", "")))
        if tag == 1:
            return ("str", str(ent.get("03_bytes", "")))
        if tag in (4, 5, 6):
            return ("num", ent.get("00_value"))
    return ("unk", None)


def _cp_member_ref(cp: list[dict[str, Any]], idx: int) -> tuple[str, str, str]:
    idx &= 0xFFFF
    if 0 < idx < len(cp):
        ent = cp[idx]
        if ent.get("01_tag") in (9, 10, 11):
            cls_name = _cp_class_name(cp, ent.get("02_class_index", 0))
            nat_idx = ent.get("03_name_and_type_index", 0) & 0xFFFF
            if 0 < nat_idx < len(cp):
                nat = cp[nat_idx]
                m_name = _cp_utf8(cp, nat.get("02_name_index", 0))
                m_desc = _cp_utf8(cp, nat.get("03_descriptor_index", 0))
                return (cls_name, m_name, m_desc)
    return ("", "", "")


def _parse_code_lines(code_lines: list[str]) -> list[tuple[int, str, list[int]]]:
    out: list[tuple[int, str, list[int]]] = []
    for line in code_lines:
        left = line.split("#", 1)[0]
        if left.count(":") < 2:
            continue
        pc_str, _ln_str, instr_str = left.split(":", 2)
        parts = instr_str.strip().split()
        if not parts:
            continue
        try:
            pc = int(pc_str.strip())
            mnem = parts[0]
            args = [int(tok) for tok in parts[1:]]
        except ValueError:
            continue
        out.append((pc, mnem, args))
    return out


def _descriptor_arg_count(desc: str) -> tuple[int, bool]:
    """Return (param_count, has_return_value) for a JVM method descriptor."""
    if not desc.startswith("(") or ")" not in desc:
        return (0, False)
    param_part, ret_part = desc[1:].split(")", 1)
    count = 0
    i = 0
    n = len(param_part)
    while i < n:
        ch = param_part[i]
        if ch == "[":
            i += 1
            continue
        if ch == "L":
            end = param_part.find(";", i)
            if end < 0:
                break
            i = end + 1
            count += 1
        else:
            i += 1
            count += 1
    return (count, ret_part != "V")


def _pop(stack: list[tuple[Any, ...]]) -> tuple[Any, ...]:
    return stack.pop() if stack else ("unk",)


def _step_basic_opcode(
    mnem: str,
    args: list[int],
    cp: list[dict[str, Any]],
    stack: list[tuple[Any, ...]],
) -> tuple[str, Any] | None:
    """Update abstract operand stack for one JVM instruction.

    Returns a semantic event tuple for calls/stores/arithmetic when useful.
    """
    if mnem.startswith("iconst_"):
        suffix = mnem[7:]
        val = -1 if suffix == "m1" else int(suffix)
        stack.append(("int", val))
    elif mnem == "bipush":
        v = args[0] if args else 0
        stack.append(("int", v - 256 if v >= 128 else v))
    elif mnem == "sipush":
        stack.append(("int", args[0] if args else 0))
    elif mnem in ("ldc", "ldc_w", "ldc2_w"):
        stack.append(_cp_const(cp, args[0] if args else 0))
    elif mnem == "aconst_null":
        stack.append(("null", None))
    elif mnem in ("lconst_0", "lconst_1", "fconst_0", "fconst_1", "fconst_2", "dconst_0", "dconst_1"):
        stack.append(("num", 0))
    elif mnem.startswith("iload_") or mnem.startswith("aload_"):
        stack.append(("local", int(mnem[-1])))
    elif mnem in ("iload", "aload"):
        stack.append(("local", args[0] if args else -1))
    elif mnem in ("lload", "fload", "dload") or mnem.startswith(("lload_", "fload_", "dload_")):
        stack.append(("unk",))
    elif mnem == "dup":
        val = stack[-1] if stack else ("unk",)
        stack.append(val)
    elif mnem == "dup2":
        if len(stack) >= 2:
            stack.extend(stack[-2:])
        elif stack:
            stack.append(stack[-1])
    elif mnem == "swap":
        if len(stack) >= 2:
            stack[-1], stack[-2] = stack[-2], stack[-1]
    elif mnem == "pop":
        _pop(stack)
    elif mnem == "pop2":
        _pop(stack)
        _pop(stack)
    elif mnem in ("istore", "astore", "lstore", "fstore", "dstore") or mnem.startswith(
        ("istore_", "astore_", "lstore_", "fstore_", "dstore_")
    ):
        _pop(stack)
    elif mnem == "getstatic":
        ref = _cp_member_ref(cp, args[0] if args else 0)
        stack.append(("field", ref[0], ref[1], ref[2]))
    elif mnem == "putstatic":
        ref = _cp_member_ref(cp, args[0] if args else 0)
        val = _pop(stack)
        return ("putstatic", ref, val)
    elif mnem == "getfield":
        ref = _cp_member_ref(cp, args[0] if args else 0)
        _pop(stack)
        stack.append(("inst_field", ref[0], ref[1], ref[2]))
    elif mnem == "putfield":
        _pop(stack)
        _pop(stack)
    elif mnem == "aaload":
        idx = _pop(stack)
        arr = _pop(stack)
        stack.append(("row", arr, idx))
    elif mnem in ("iaload", "baload", "saload", "caload"):
        idx = _pop(stack)
        arr = _pop(stack)
        if arr[0] == "row" and idx[0] == "int":
            stack.append(("arr_elem", arr[1], idx[1]))
            return ("arr_elem", arr[1], idx[1])
        stack.append(("unk",))
    elif mnem in ("laload", "faload", "daload"):
        _pop(stack)
        _pop(stack)
        stack.append(("unk",))
    elif mnem in ("iastore", "bastore", "sastore", "castore", "aastore", "lastore", "fastore", "dastore"):
        _pop(stack)
        _pop(stack)
        _pop(stack)
    elif mnem == "iadd":
        b = _pop(stack)
        a = _pop(stack)
        if a[0] == "int" and b[0] == "int":
            stack.append(("int", a[1] + b[1]))
        else:
            node = ("add", a, b)
            stack.append(node)
            return ("iadd", a, b)
    elif mnem == "isub":
        b = _pop(stack)
        a = _pop(stack)
        if a[0] == "int" and b[0] == "int":
            stack.append(("int", a[1] - b[1]))
        else:
            stack.append(("sub", a, b))
    elif mnem == "idiv":
        b = _pop(stack)
        a = _pop(stack)
        stack.append(("div", a, b))
        return ("idiv", a, b)
    elif mnem == "imul":
        b = _pop(stack)
        a = _pop(stack)
        stack.append(("mul", a, b))
        return ("imul", a, b)
    elif mnem == "irem":
        b = _pop(stack)
        a = _pop(stack)
        stack.append(("rem", a, b))
        return ("irem", a, b)
    elif mnem == "ishr":
        b = _pop(stack)
        a = _pop(stack)
        stack.append(("shr", a, b))
        return ("ishr", a, b)
    elif mnem in ("ishl", "iushr", "iand", "ior", "ixor", "ladd", "lsub", "lmul", "ldiv", "lrem", "lshl", "lshr", "lushr", "land", "lor", "lxor", "fadd", "fsub", "fmul", "fdiv", "frem", "dadd", "dsub", "dmul", "ddiv", "drem", "lcmp", "fcmpl", "fcmpg", "dcmpl", "dcmpg"):
        _pop(stack)
        _pop(stack)
        stack.append(("unk",))
    elif mnem in ("i2b", "i2s", "i2c"):
        # Preserve underlying expression for (byte)(BASE + (byte)arr[i][col])
        pass
    elif mnem in ("ineg", "lneg", "fneg", "dneg", "i2l", "i2f", "i2d", "l2i", "l2f", "l2d", "f2i", "f2l", "f2d", "d2i", "d2l", "d2f", "arraylength", "newarray", "anewarray"):
        _pop(stack)
        stack.append(("unk",))
    elif mnem == "new":
        cls_name = _cp_class_name(cp, args[0] if args else 0)
        stack.append(("new", cls_name))
    elif mnem == "multianewarray":
        dims = args[1] if len(args) > 1 else 1
        for _ in range(dims):
            _pop(stack)
        stack.append(("unk",))
    elif mnem in ("invokestatic", "invokevirtual", "invokespecial", "invokeinterface"):
        ref = _cp_member_ref(cp, args[0] if args else 0)
        argc, has_ret = _descriptor_arg_count(ref[2])
        call_args = [_pop(stack) for _ in range(argc)][::-1]
        if mnem != "invokestatic":
            _pop(stack)
        call_node = ("call", ref[0], ref[1], ref[2], call_args)
        if has_ret:
            stack.append(call_node)
        return ("invoke", mnem, ref, call_args)
    elif mnem in ("if_icmpeq", "if_icmpne", "if_icmplt", "if_icmpge", "if_icmpgt", "if_icmple", "if_acmpeq", "if_acmpne"):
        b = _pop(stack)
        a = _pop(stack)
        return ("cmp", mnem, a, b)
    elif mnem in ("ifeq", "ifne", "iflt", "ifge", "ifgt", "ifle", "ifnull", "ifnonnull"):
        _pop(stack)
    elif mnem in ("return", "ireturn", "lreturn", "freturn", "dreturn", "areturn", "athrow", "goto", "goto_w", "tableswitch", "lookupswitch"):
        stack.clear()
    elif mnem in ("monitorenter", "monitorexit"):
        _pop(stack)
    return None


# ---------------------------------------------------------------------------
# Core JAR / Class Analyzer
# ---------------------------------------------------------------------------

def _extract_method_code(cf: dict[str, Any]) -> list[tuple[str, str, int, list[tuple[int, str, list[int]]]]]:
    cp = cf["05_cp_info"]
    out: list[tuple[str, str, int, list[tuple[int, str, list[int]]]]] = []
    for m in cf.get("14_method_info", []):
        m_name = _cp_utf8(cp, m["02_name_index"])
        m_desc = _cp_utf8(cp, m["03_descriptor_index"])
        flags = int(m["01_access_flags"])
        insns: list[tuple[int, str, list[int]]] = []
        for ai in m.get("05_attribute_info", []):
            if ai.get("00_attribute_name") == "Code":
                insns = _parse_code_lines(ai.get("06_code", []))
                break
        out.append((m_name, m_desc, flags, insns))
    return out


def analyze_class_map(class_files: dict[str, bytes]) -> GameClassProfile:
    """Analyze all parsed .class files from a BBD2 JAR and return a GameClassProfile."""
    profile = GameClassProfile()
    parsed: dict[str, dict[str, Any]] = {}
    methods_by_class: dict[str, list[tuple[str, str, int, list[tuple[int, str, list[int]]]]]] = {}
    cp_strings_by_class: dict[str, set[str]] = {}
    cp_ints_by_class: dict[str, set[int]] = {}

    for fname, raw in class_files.items():
        try:
            cf = classfile.loads(raw)
        except Exception as exc:
            profile.notes.append(f"Skipped {fname}: {exc}")
            continue

        cp = cf["05_cp_info"]
        cls_name = _cp_class_name(cp, cf["07_this_class"]) or fname
        super_name = _cp_class_name(cp, cf["08_super_class"])
        parsed[cls_name] = cf
        methods_by_class[cls_name] = _extract_method_code(cf)

        strs: set[str] = set()
        ints: set[int] = set()
        for ent in cp:
            tag = ent.get("01_tag", 0)
            if tag == 8:
                strs.add(str(ent.get("00_value", "")))
            elif tag == 1:
                strs.add(str(ent.get("03_bytes", "")))
            elif tag == 3:
                ints.add(int(ent.get("00_value", 0)))
        cp_strings_by_class[cls_name] = strs
        cp_ints_by_class[cls_name] = ints

        is_canvas = super_name in ("javax/microedition/lcdui/Canvas", "com/nokia/mid/ui/FullCanvas")
        if is_canvas and "/l" in strs:
            profile.canvas_class = cls_name
        elif is_canvas and profile.canvas_class is None:
            profile.canvas_class = cls_name

    if not parsed:
        return profile

    # 1. Identify BSprite class (checks constants 0x20000000 / 0x1000000 / 17476 / 25840 / Image)
    best_sprite_cls = None
    best_sprite_score = 0
    for cls_name, ints in cp_ints_by_class.items():
        strs = cp_strings_by_class[cls_name]
        score = 0
        if 0x20000000 in ints:
            score += 4
        if 0x1000000 in ints:
            score += 4
        if 17476 in ints or 25861 in ints:
            score += 3
        if 25840 in ints or 10225 in ints or 22018 in ints:
            score += 3
        if "javax/microedition/lcdui/Image" in strs:
            score += 1
        # Also check sipush constants inside methods (e.g. 17476, 25840, 10225 are sipush, not CP ints!)
        for _mn, _md, _mf, insns in methods_by_class[cls_name]:
            s_vals = {a[0] for _pc, mn, a in insns if mn == "sipush" and a}
            if 17476 in s_vals or 25861 in s_vals:
                score += 3
            if 25840 in s_vals or 10225 in s_vals or 22018 in s_vals:
                score += 3
            if 1846 in s_vals and 1332 in s_vals:
                profile.has_lzma = True
        if score > best_sprite_score:
            best_sprite_score = score
            best_sprite_cls = cls_name

    if best_sprite_score >= 4 and best_sprite_cls is not None:
        profile.sprite_class = best_sprite_cls
        profile.has_png_atlas = 0x20000000 in cp_ints_by_class[best_sprite_cls]

    # 2. Identify loader classes (any class mentioning /l, /si, /d1, /dF, /sm, /bg)
    loader_markers = {"/l", "/si", "/si1", "/si2", "/d1", "/dF", "/bg"}
    for cls_name, strs in cp_strings_by_class.items():
        if strs & loader_markers:
            profile.loader_classes.append(cls_name)
    if profile.canvas_class and profile.canvas_class not in profile.loader_classes:
        profile.loader_classes.insert(0, profile.canvas_class)

    # 3. Identify open_archive, close_archive, read_entry, load_sprite, load_sprite_with_alpha
    open_methods: set[tuple[str, str, str]] = set()
    close_methods: set[tuple[str, str, str]] = set()
    read_entry_methods: set[tuple[str, str, str]] = set()
    load_sprite_methods: set[tuple[str, str, str]] = set()
    load_alpha_methods: set[tuple[str, str, str]] = set()

    # Pass 3a: Find open_archive from calls with known archive literals, and read_entry / close_archive by body
    for cls_name, methods in methods_by_class.items():
        cp = parsed[cls_name]["05_cp_info"]
        for m_name, m_desc, m_flags, insns in methods:
            is_static = (m_flags & 0x0008) != 0

            # Check if this method itself is read_entry(I)[B
            if is_static and m_desc == "(I)[B":
                field_descs = set()
                called_names = set()
                for _pc, mn, args in insns:
                    if mn in ("getstatic", "putstatic") and args:
                        field_descs.add(_cp_member_ref(cp, args[0])[2])
                    elif mn in ("invokevirtual", "invokestatic") and args:
                        called_names.add(_cp_member_ref(cp, args[0])[1])
                if (
                    ("getResourceAsStream" in called_names or "[I" in field_descs or "[[B" in field_descs)
                    and "[[S" not in field_descs
                ):
                    read_entry_methods.add((cls_name, m_name, m_desc))

            # Check if this method itself is close_archive()V
            if is_static and m_desc == "()V" and len(insns) <= 20:
                null_puts = set()
                for idx_i, (_pc, mn, args) in enumerate(insns):
                    if mn == "putstatic" and idx_i > 0 and insns[idx_i - 1][1] == "aconst_null" and args:
                        null_puts.add(_cp_member_ref(cp, args[0])[2])
                if "Ljava/lang/String;" in null_puts and ("[I" in null_puts or "[[B" in null_puts):
                    close_methods.add((cls_name, m_name, m_desc))

            # Scan calls inside method to discover open_archive targets
            stack: list[tuple[Any, ...]] = []
            for _pc, mn, args in insns:
                ev = _step_basic_opcode(mn, args, cp, stack)
                if ev and ev[0] == "invoke" and ev[1] == "invokestatic":
                    ref, call_args = ev[2], ev[3]
                    if ref[2] in ("(Ljava/lang/String;Z)Z", "(Ljava/lang/String;Z)V", "(Ljava/lang/String;)Z"):
                        if call_args and call_args[0][0] == "str":
                            s_val = str(call_args[0][1])
                            if s_val.lower() in KNOWN_ARCHIVES:
                                open_methods.add(ref)

    # Pass 3b: Find load_sprite((II)V / (III)V) and load_sprite_with_alpha((IIII)V) by counting read_entry calls
    for cls_name, methods in methods_by_class.items():
        cp = parsed[cls_name]["05_cp_info"]
        for m_name, m_desc, m_flags, insns in methods:
            if (m_flags & 0x0008) == 0:
                continue
            if m_desc not in ("(II)V", "(III)V", "(IIII)V"):
                continue
            read_calls = 0
            creates_sprite = False
            for _pc, mn, args in insns:
                if mn == "invokestatic" and args:
                    if _cp_member_ref(cp, args[0]) in read_entry_methods:
                        read_calls += 1
                elif mn == "new" and args and profile.sprite_class:
                    if _cp_class_name(cp, args[0]) == profile.sprite_class:
                        creates_sprite = True
            if (
                m_desc in ("(II)V", "(III)V")
                and read_calls == 1
                and (creates_sprite or profile.sprite_class is None or cls_name == profile.sprite_class)
            ):
                load_sprite_methods.add((cls_name, m_name, m_desc))
            elif m_desc == "(IIII)V" and read_calls == 2:
                load_alpha_methods.add((cls_name, m_name, m_desc))

    # 4. Walk all methods in all classes tracking active archive & extracting exact indices
    tile_px_div_votes: Counter[int] = Counter()
    tile_px_fixed_votes: Counter[int] = Counter()
    overlay_slot_votes: Counter[tuple[int, int]] = Counter()
    rule_col_votes: Counter[tuple[int, int]] = Counter()
    stages_per_world_votes: Counter[int] = Counter()
    extra_mode_candidates: set[int] = set()
    neg_draw_votes: Counter[tuple[int, int]] = Counter()
    bg_draw_votes: Counter[tuple[int, int]] = Counter()
    si2_bg_slot_hit = False
    bg_arch_slot0_hit = False

    for cls_name, methods in methods_by_class.items():
        cp = parsed[cls_name]["05_cp_info"]
        for m_name, m_desc, _m_flags, insns in methods:
            stack: list[tuple[Any, ...]] = []
            current_archive: str | None = None
            method_opens_l = False
            method_reads_l0 = False
            method_l_const_reads: list[int] = []
            method_has_event_20_21 = False
            method_has_span_14_15 = False
            method_row_cols: list[int] = []
            last_read_entry: tuple[str, int] | None = None
            method_has_bg0 = any(
                mn in ("ldc", "ldc_w") and a and str(_cp_const(cp, a[0])[1]).startswith("/bg0")
                for _pc, mn, a in insns
            )

            # Quick pre-scan of method for opcode 20/21 and shape_variant 14/15
            bipush_vals = {
                (a[0] - 256 if a[0] >= 128 else a[0])
                for _pc, mn, a in insns
                if mn == "bipush" and a
            }
            if 20 in bipush_vals and 21 in bipush_vals:
                method_has_event_20_21 = True
            if 14 in bipush_vals and 15 in bipush_vals and any(mn == "ishr" for _pc, mn, _a in insns):
                method_has_span_14_15 = True

            for _pc, mn, args in insns:
                ev = _step_basic_opcode(mn, args, cp, stack)

                # Fixed-point tile_px constants (e.g. 2560 = 10<<8, 1280 = 5<<8)
                if mn == "sipush" and args and args[0] in FIXED_POINT_TILE_PX:
                    if cls_name in profile.loader_classes:
                        tile_px_fixed_votes[FIXED_POINT_TILE_PX[args[0]]] += 1

                if not ev:
                    continue

                kind = ev[0]
                if kind == "invoke":
                    _inv_mn, ref, call_args = ev[1], ev[2], ev[3]

                    # Board/background drawImage coordinates
                    if ref == (
                        "javax/microedition/lcdui/Graphics",
                        "drawImage",
                        "(Ljavax/microedition/lcdui/Image;III)V",
                    ) and len(call_args) >= 3 and call_args[1][0] == "int" and call_args[2][0] == "int":
                        dx, dy = int(call_args[1][1]), int(call_args[2][1])
                        if -60 <= dx < 0 and -80 <= dy < 0:
                            neg_draw_votes[(-dx, -dy)] += 1
                        elif method_has_bg0 and 0 <= dx <= 60 and 0 <= dy <= 120:
                            bg_draw_votes[(dx, dy)] += 1

                    # Archive open
                    if ref in open_methods and call_args and call_args[0][0] == "str":
                        arch_raw = str(call_args[0][1])
                        current_archive = arch_raw.lstrip("/")
                        if current_archive.lower() == "l":
                            method_opens_l = True
                        last_read_entry = None
                        continue

                    # Archive close
                    if ref in close_methods:
                        current_archive = None
                        last_read_entry = None
                        continue

                    # Sprite load (no alpha)
                    if ref in load_sprite_methods and current_archive is not None:
                        if len(call_args) >= 2 and call_args[0][0] == "int" and call_args[1][0] == "int":
                            slot_id = int(call_args[0][1])
                            entry_idx = int(call_args[1][1])
                            arch_key = current_archive.lower()
                            profile.sprite_slots[slot_id] = (arch_key, entry_idx)
                            profile.loaded_entries.add((arch_key, entry_idx))
                            if arch_key in ("d1", "df") and entry_idx in (1, 2, 3, 4):
                                if entry_idx not in profile.font_entries:
                                    profile.font_entries.append(entry_idx)
                                profile.font_archive = current_archive
                            elif arch_key == "si" and entry_idx == 8:
                                profile.brick_tileset_source = ("si", 8)
                            elif arch_key == "si2" and entry_idx == 7 and m_desc.endswith("Ljavax/microedition/lcdui/Image;"):
                                si2_bg_slot_hit = True
                            elif arch_key == "bg" and entry_idx == 0:
                                bg_arch_slot0_hit = True
                        last_read_entry = None
                        continue

                    # Sprite load WITH alpha map
                    if ref in load_alpha_methods and current_archive is not None:
                        if (
                            len(call_args) >= 3
                            and call_args[0][0] == "int"
                            and call_args[1][0] == "int"
                            and call_args[2][0] == "int"
                        ):
                            slot_id = int(call_args[0][1])
                            sp_idx = int(call_args[1][1])
                            al_idx = int(call_args[2][1])
                            arch_key = current_archive.lower()
                            profile.sprite_slots[slot_id] = (arch_key, sp_idx)
                            profile.loaded_entries.add((arch_key, sp_idx))
                            profile.alpha_pairs.setdefault(arch_key, {})[sp_idx] = al_idx
                        last_read_entry = None
                        continue

                    # Raw archive entry read
                    if ref in read_entry_methods and call_args:
                        arg0 = call_args[0]
                        arch_key = current_archive.lower() if current_archive else None

                        if arg0[0] == "int":
                            idx_val = int(arg0[1])
                            if arch_key:
                                last_read_entry = (current_archive, idx_val)
                            if arch_key == "l":
                                if idx_val == 0:
                                    method_reads_l0 = True
                                elif 40 <= idx_val <= 95:
                                    method_l_const_reads.append(idx_val)
                            elif arch_key is None and 70 <= idx_val <= 95 and cls_name in profile.loader_classes:
                                extra_mode_candidates.add(idx_val)

                        elif arg0[0] == "add" and arch_key == "l":
                            # e.g. read_entry(2 + n), read_entry(13 + n), read_entry(60 + sub_id), read_entry(68 + sub_id)
                            a_op, b_op = arg0[1], arg0[2]
                            const_part = a_op[1] if a_op[0] == "int" else (b_op[1] if b_op[0] == "int" else None)
                            other_part = b_op if a_op[0] == "int" else a_op
                            if const_part is not None:
                                if 2 <= const_part <= 20 and other_part[0] == "local":
                                    profile.l_campaign_start = int(const_part)
                                elif 55 <= const_part <= 85:
                                    profile.l_subgrid_start = int(const_part)
                                    profile.l_has_subgrids = True
                        else:
                            last_read_entry = None
                        continue

                elif kind == "putstatic":
                    ref, _val = ev[1], ev[2]
                    # Font glyph map: SpriteClass.glyph_map = read_entry(15 / 14 / 12) while /d1 or /dF is open
                    if (
                        last_read_entry is not None
                        and last_read_entry[0].lower() in ("d1", "df")
                        and ref[2] == "[B"
                        and (ref[0] == profile.sprite_class or ref[0] != cls_name)
                    ):
                        profile.font_archive = last_read_entry[0]
                        profile.glyph_map_entry = last_read_entry[1]
                    last_read_entry = None

                elif kind == "idiv":
                    _a, b = ev[1], ev[2]
                    if b[0] == "int" and b[1] in VALID_TILE_PX and (method_opens_l or method_has_event_20_21):
                        tile_px_div_votes[int(b[1])] += 1

                elif kind == "irem":
                    _a, b = ev[1], ev[2]
                    if b[0] == "int" and b[1] in (7, 8) and cls_name in profile.loader_classes:
                        stages_per_world_votes[int(b[1])] += 1

                elif kind == "arr_elem":
                    _arr_ref, col_idx = ev[1], ev[2]
                    if method_has_span_14_15 and col_idx in (5, 6, 7):
                        method_row_cols.append(int(col_idx))

                elif kind == "iadd":
                    a_op, b_op = ev[1], ev[2]
                    # Pattern: (byte)(BASE_SLOT + (byte)brick_props[f][7 or 8])
                    if a_op[0] == "int" and b_op[0] == "arr_elem":
                        base_slot, col = int(a_op[1]), int(b_op[2])
                        if 60 <= base_slot <= 85 and col in (7, 8):
                            overlay_slot_votes[(base_slot, col)] += 1
                    elif b_op[0] == "int" and a_op[0] == "arr_elem":
                        base_slot, col = int(b_op[1]), int(a_op[2])
                        if 60 <= base_slot <= 85 and col in (7, 8):
                            overlay_slot_votes[(base_slot, col)] += 1

            # Finalize per-method /l tileset index (only from the method that reads /l[0] & opens /l)
            if method_opens_l and method_reads_l0 and method_l_const_reads:
                profile.l_tileset_index = method_l_const_reads[0]

            # Finalize per-method rule width/height column pair
            if method_has_span_14_15 and len(method_row_cols) >= 2:
                col_set = set(method_row_cols)
                if 6 in col_set and 7 in col_set and 5 not in col_set:
                    rule_col_votes[(6, 7)] += 1
                elif 5 in col_set and 6 in col_set and 7 not in col_set:
                    rule_col_votes[(5, 6)] += 1

    # 5. Consolidate votes into profile fields
    if tile_px_div_votes:
        profile.tile_px = tile_px_div_votes.most_common(1)[0][0]
    elif tile_px_fixed_votes:
        profile.tile_px = tile_px_fixed_votes.most_common(1)[0][0]

    if rule_col_votes:
        rw, rh = rule_col_votes.most_common(1)[0][0]
        profile.rule_w_col = rw
        profile.rule_h_col = rh
        profile.overlay_col = rh + 1

    if overlay_slot_votes:
        ov_slot_base, ov_col = overlay_slot_votes.most_common(1)[0][0]
        profile.overlay_slot_base = ov_slot_base
        if profile.overlay_col is None:
            profile.overlay_col = ov_col

        # Derive (archive, base_entry) from loaded sprite_slots in range [ov_slot_base .. ov_slot_base + 12]
        base_votes: Counter[tuple[str, int]] = Counter()
        for slot_id, (arch, ent_idx) in profile.sprite_slots.items():
            if arch in ("si", "si1") and ov_slot_base <= slot_id <= ov_slot_base + 12:
                base_entry = ent_idx - (slot_id - ov_slot_base)
                if base_entry >= 0:
                    base_votes[(arch, base_entry)] += 1
        if base_votes:
            best_ov = base_votes.most_common(1)[0][0]
            profile.overlay_source_base = best_ov
            profile.switch_source = (best_ov[0], best_ov[1] + 9)

    # Detect whether moving sub-grids exist at all in this build
    if profile.l_has_subgrids is None and profile.l_campaign_start is not None:
        profile.l_has_subgrids = False

    if extra_mode_candidates:
        profile.l_extra_mode_entries = sorted(extra_mode_candidates)

    if stages_per_world_votes:
        profile.l_stages_per_world = stages_per_world_votes.most_common(1)[0][0]

    # Background mode resolution
    all_strs = set().union(*cp_strings_by_class.values()) if cp_strings_by_class else set()
    if si2_bg_slot_hit:
        profile.bg_mode = "bsprite_si2"
        profile.bg_bsprite_source = ("si2", 7)
    elif bg_arch_slot0_hit:
        profile.bg_mode = "bsprite_bg"
        profile.bg_bsprite_source = ("bg", 0)
    elif any(s.startswith("/bg0") for s in all_strs):
        profile.bg_mode = "png_bg0"

    if neg_draw_votes:
        profile.board_origin = neg_draw_votes.most_common(1)[0][0]
    if bg_draw_votes:
        profile.bg_draw_origin = bg_draw_votes.most_common(1)[0][0]

    if profile.board_origin is not None:
        bx, by = profile.board_origin
        if profile.bg_mode == "bsprite_bg":
            profile.bg_crop_offset = (bx, by)
        elif profile.bg_mode == "bsprite_si2":
            profile.bg_crop_offset = (max(0, bx - 4), max(0, by - 38))
        elif profile.bg_draw_origin is not None:
            gx, gy = profile.bg_draw_origin
            if by >= gy:
                profile.bg_crop_offset = (max(0, bx - gx), by - gy)

    if profile.font_entries:
        profile.font_entries.sort()

    return profile


def analyze_jar_session(jar_session: Any) -> GameClassProfile:
    """Analyze all .class entries inside an open JarSession."""
    class_files: dict[str, bytes] = {}
    for name in jar_session.list_files():
        if name.lower().endswith(".class"):
            try:
                class_files[name] = jar_session.read_file(name)
            except Exception:
                continue
    return analyze_class_map(class_files)


def analyze_jar_file(jar_path: str) -> GameClassProfile:
    """Analyze all .class entries directly from a .jar file on disk."""
    class_files: dict[str, bytes] = {}
    with zipfile.ZipFile(jar_path, "r") as zf:
        for name in zf.namelist():
            if name.lower().endswith(".class"):
                class_files[name] = zf.read(name)
    return analyze_class_map(class_files)


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="class_analyzer.py",
        description="Analyze BBD2 J2ME .class bytecode inside a .jar to auto-detect resource layouts.",
    )
    parser.add_argument("jar", help="Path to a Block Breaker Deluxe 2 .jar file.")
    args = parser.parse_args()

    if not os.path.isfile(args.jar):
        print(f"File not found: {args.jar}", file=sys.stderr)
        sys.exit(1)

    profile = analyze_jar_file(args.jar)
    print(profile.summary())
    print(json.dumps(profile.to_dict(), indent=2))


if __name__ == "__main__":
    main()
