"""Standalone DC-S5 OpenVG menu background engine controller & asset encoder (v2 full-page)."""
from collections import defaultdict, deque
import json
import os
from pathlib import Path
import struct
import sys
import time

ROOT = Path(__file__).resolve().parent
PAYLOADS_DIR = ROOT / "payloads"
ASSETS_DIR = ROOT / "assets"

# Prefer bundled s5svc.py in repo root; allow optional LUMIX_S5SVC override
_search_paths = [str(ROOT)]
_env_svc = os.environ.get("LUMIX_S5SVC", "").strip()
if _env_svc:
    _env_path = Path(_env_svc)
    _search_paths.insert(0, str(_env_path.parent if _env_path.is_file() else _env_path))
for p in _search_paths:
    if p not in sys.path:
        sys.path.insert(0, p)

from PIL import Image  # noqa: E402
import s5svc  # noqa: E402

LOW_MASK = 0x7FFFFFFF
LEGACY_CPU_CALL = 0x872895E4
LEGACY_CPU_PATCH = bytes.fromhex("d6f7e2fe")
LEGACY_CPU_STATE = 0x87260940

# Legacy v1 (2-hook MBG1) & v2 (6-hook MBG2) constants for seamless automatic upgrade/uninstall
V1_MAGIC = 0x4D424731
V1_CONFIG_ADDR = 0x87261B74
V1_STATE_ADDR = 0x87261B9C
V1_ROW_SIZE = 48
V1_PAGE_SIZE = 2184

V2_MAGIC = 0x4D424732
V2_CONFIG_ADDR = 0x87261D74
V2_STATE_ADDR = 0x87261D9C
V2_PAGE_SIZE = 2708
V2_CONFIG_STRUCT = struct.Struct("<IIIHHHHhhHHffI")

FLAG_FILL_TAIL = 1
FLAG_FULL_PAGE = 2
VG_BAD_HANDLE_ERROR = 0x1000

CONFIG_STRUCT = struct.Struct("<IIIHHHHhhHHffI4I")
# Live-tunable tail starting at offset +18: quality, x, y, disp_w, disp_h, normal_alpha, selected_alpha, flags
LIVE_STRUCT = struct.Struct("<HhhHHffI")
LIVE_OFFSET = 18
UI_COLORS_OFFSET = 40
UI_COLORS_ORDER = ("cat_icon", "sub_icon", "title_text", "list_text")

STATE_STRUCT = struct.Struct("<HH14I")
STATE_FIELDS = (
    "mode", "busy", "visits", "draws", "uploads", "retired", "image",
    "context", "stage", "error", "loaded_gen", "selected", "ordinary",
    "tail_draws", "clipped", "clear_draws",
)

V1_STATE_STRUCT = struct.Struct("<HH13I")
V1_STATE_FIELDS = STATE_FIELDS[:-1]

# All atomic single-halfword hook names in meta JSON
AUX_HOOKS = ("empty_row", "clear", "sidebar_bg", "sidebar_tab", "page")
ALL_HOOKS = ("row",) + AUX_HOOKS

# Full menu coordinate space & right-hand list pane bounds (720x480 space, 4/3 scale -> 960x640 LCD)
MENU_W, MENU_H = 720, 480
LIST_X0, LIST_Y0, LIST_X1, LIST_Y1 = 174, 53, 711, 468

# Runtime UI color palette (A, B, G, R per u32) & independent custom slots for unselected menu elements
PALETTE_BASE = 0x0B37430C
PALETTE_BANK_STRIDE = 512 * 4
PALETTE_SENTINEL_SLOT = 421  # Unused ROM-zero slot written with MBG3 magic to detect warm reboot

UI_COLOR_DEFAULTS = {
    "cat_icon": "#646464",
    "sub_icon": "#646464",
    "title_text": "#DCDCDC",
    "list_text": "#DCDCDC",
}

UI_COLOR_SPEC = {
    "cat_icon": {
        "slot": 420,
        "default": "#646464",
        "data_u32": (
            (0x8744DB28, 322),
            (0x8744DB3C, 322),
            (0x8744DB50, 322),
            (0x8744DB64, 322),
        ),
        "insn_u16": (),
    },
    "sub_icon": {
        "slot": 422,
        "default": "#646464",
        "data_u32": (
            (0x8744DBA0, 322),
            (0x8744DBB4, 322),
            (0x8744DBC8, 322),
        ),
        "insn_u16": (
            # movw r1/r2, #322 (0x142) -> #422 (0x1a6): single-halfword imm8/imm3 update on hw2
            (0x87369CFC, 0x1142, 0x11A6),
            (0x8736A030, 0x1242, 0x12A6),
        ),
    },
    "title_text": {
        "slot": 250,
        "default": "#DCDCDC",
        "data_u32": (),
        "insn_u16": (
            (0x8736DE66, 0x20EC, 0x20FA),
            (0x8736EC7C, 0x21EC, 0x21FA),
            (0x87371A00, 0x20EC, 0x20FA),
            (0x8737299C, 0x22EC, 0x22FA),
            (0x8736ABC2, 0x26EB, 0x26FA),
            (0x8736ABCE, 0x26EC, 0x26FA),
        ),
    },
    "list_text": {
        "slot": 423,
        "default": "#DCDCDC",
        "data_u32": (
            (0x8744DAD8, 236),
            (0x8744DB00, 236),
        ),
        "insn_u16": (),
    },
}


def normalize_hex_color(value: str) -> str:
    s = str(value).strip().lstrip("#")
    if len(s) != 6:
        raise ValueError(f"无效颜色值: {value!r}（需要 #RRGGBB）")
    int(s, 16)
    return f"#{s.upper()}"


def hex_to_abgr(hex_color: str, alpha: int = 255) -> bytes:
    h = normalize_hex_color(hex_color)[1:]
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return struct.pack("<4B", alpha & 0xFF, b, g, r)


def abgr_to_hex(raw: bytes) -> str:
    _a, b, g, r = struct.unpack("<4B", raw)
    return f"#{r:02X}{g:02X}{b:02X}"


def write_coherent(service: s5svc.Service, address: int, data: bytes) -> None:
    """Write to both cached (0x0xxxxxxx) and uncached (0x8xxxxxxx) RAM aliases to maintain D-cache coherency."""
    lo = address & LOW_MASK
    hi = address | 0x80000000
    write_mem(service, lo, data)
    write_mem(service, hi, data)
    got = read_mem(service, lo, len(data))
    if got != data:
        raise RuntimeError(f"Coherent write verify failed at {lo:#x}: got={got.hex()} exp={data.hex()}")


def _request_ui_cache_flush_in_session(service: s5svc.Service) -> int | None:
    """Ask the running v2 OpenVG engine to flush all 4 firmware UI icon/text caches on the next frame."""
    meta = load_meta()
    cfg = read_config(service, meta["config_addr"])
    if cfg["magic"] != meta["magic"]:
        return None
    epoch_addr = meta["config_addr"] + 38  # high 16 bits of uint32_t engine_cfg.flags
    cur_epoch = (cfg["flags"] >> 16) & 0xFFFF
    next_epoch = ((cur_epoch + 1) & 0xFFFF) or 1
    write_coherent(service, epoch_addr, struct.pack("<H", next_epoch))
    # Wait briefly for next frame to acknowledge flush if menu is actively redrawing
    page_state_addr = meta.get("page_state_addr")
    if page_state_addr:
        deadline = time.monotonic() + 1.2
        while time.monotonic() < deadline:
            ps = struct.unpack("<8H", read_mem(service, page_state_addr, 16))
            if ps[6] == next_epoch:
                return ps[7]  # last_evicted count
            time.sleep(0.05)
    return 0


def _read_engine_ui_colors_in_session(service: s5svc.Service) -> tuple[int, int, int, int] | None:
    meta = load_meta()
    cfg = read_config(service, meta["config_addr"])
    if cfg["magic"] != meta["magic"]:
        return None
    return cfg["ui_colors"]


def _collect_active_ui_color_u32s(service: s5svc.Service) -> list[int]:
    """Read the 4 channel ABGR u32s currently configured (from palette or MBG3 persisted config)."""
    persisted = _read_engine_ui_colors_in_session(service)
    out = []
    for idx, key in enumerate(UI_COLORS_ORDER):
        spec = UI_COLOR_SPEC[key]
        slot = spec["slot"]
        is_patched = True
        for addr, _orig in spec["data_u32"]:
            if struct.unpack("<I", read_mem(service, addr & LOW_MASK, 4))[0] != slot:
                is_patched = False
        for addr, _orig, patch in spec["insn_u16"]:
            if struct.unpack("<H", read_mem(service, addr & LOW_MASK, 2))[0] != patch:
                is_patched = False
        if not is_patched:
            out.append(0)
            continue
        pal_u32 = struct.unpack("<I", read_mem(service, PALETTE_BASE + slot * 4, 4))[0]
        if pal_u32 != 0:
            out.append(pal_u32)
        elif persisted is not None and persisted[idx] != 0:
            out.append(persisted[idx])
        else:
            out.append(0)
    return out


def _read_ui_colors_in_session(service: s5svc.Service) -> dict:
    persisted = _read_engine_ui_colors_in_session(service)
    colors = {}
    active = {}
    for idx, key in enumerate(UI_COLORS_ORDER):
        spec = UI_COLOR_SPEC[key]
        slot = spec["slot"]
        is_patched = True
        for addr, _orig in spec["data_u32"]:
            if struct.unpack("<I", read_mem(service, addr & LOW_MASK, 4))[0] != slot:
                is_patched = False
        for addr, _orig, patch in spec["insn_u16"]:
            if struct.unpack("<H", read_mem(service, addr & LOW_MASK, 2))[0] != patch:
                is_patched = False
        active[key] = is_patched
        if is_patched:
            raw = read_mem(service, PALETTE_BASE + slot * 4, 4)
            if raw == b"\x00\x00\x00\x00" and persisted is not None and persisted[idx] != 0:
                raw = struct.pack("<I", persisted[idx])
            colors[key] = abgr_to_hex(raw)
        else:
            colors[key] = spec["default"]
    return {"colors": colors, "active": active, "any_active": any(active.values())}


def read_ui_colors() -> dict:
    service = s5svc.Service(0.002)
    try:
        return _read_ui_colors_in_session(service)
    finally:
        service.close()


def _ensure_mbg3_installed_in_session(service: s5svc.Service, progress_cb=None) -> str | None:
    """Ensure MBG3 engine is installed so UI colors & OpenVG texture auto-recover across warm reboots.

    If legacy MBG2 is installed, upgrades in-place while preserving the existing 0x87C10000 wallpaper!
    If no engine is installed, installs MBG3 in mode=0 (wallpaper paused, UI palette guardian active).
    """
    meta, bins = load_payloads()
    calls = _read_hooks(service, meta)
    cur_cfg = read_config(service, meta["config_addr"])
    if all(calls[h] == bytes.fromhex(meta[f"{h}_patch"]) for h in ALL_HOOKS) and cur_cfg["magic"] == meta["magic"]:
        return None

    preserved_cfg = None
    preserved_mode = 0
    if _detect_v2_installed(service, meta, calls):
        preserved_cfg = read_v2_config(service)
        preserved_mode = struct.unpack("<H", read_mem(service, V2_STATE_ADDR, 2))[0]
        if preserved_mode not in (0, 1):
            preserved_mode = 1
        _uninstall_v2_in_session(service, meta, progress_cb=progress_cb)
        calls = _read_hooks(service, meta)
    elif _detect_v1_installed(service, meta, calls):
        _uninstall_v1_in_session(service, meta, progress_cb=progress_cb)
        calls = _read_hooks(service, meta)

    bad = {h: calls[h].hex() for h in ALL_HOOKS if calls[h] != bytes.fromhex(meta[f"{h}_orig"])}
    if bad:
        raise RuntimeError(f"检测到相机已有其他探针占用调用点 {bad}，无法安装热重启守护引擎。")
    for seg, code in bins.items():
        if read_both(service, meta[f"{seg}_probe"], len(code)) != b"\xff" * len(code):
            raise RuntimeError(f"{seg} 目标 RAM 区域非空 (非 0xFF)，请先卸载旧探针或拔电池重启。")

    staged_segs: list[str] = []
    attached_hooks: list[str] = []
    try:
        for seg in ("row", "clear", "sidebar", "page"):
            code = bins[seg]
            staged_segs.append(seg)
            write_mem(service, meta[f"{seg}_probe"], code)
            assert read_both(service, meta[f"{seg}_probe"], len(code)) == code

        ui_u32s = _collect_active_ui_color_u32s(service)
        if preserved_cfg is not None:
            cfg_bytes = CONFIG_STRUCT.pack(
                meta["magic"], preserved_cfg["generation"], preserved_cfg["encoded_size"],
                preserved_cfg["tex_w"], preserved_cfg["tex_h"], preserved_cfg["palette_count"],
                preserved_cfg["quality"], preserved_cfg["x"], preserved_cfg["y"],
                preserved_cfg["disp_w"], preserved_cfg["disp_h"],
                preserved_cfg["normal_alpha"], preserved_cfg["selected_alpha"],
                preserved_cfg["flags"],
                *ui_u32s,
            )
        else:
            cfg_bytes = CONFIG_STRUCT.pack(
                meta["magic"], 0, 0,
                0, 0, 0,
                0, 0, 0, 0, 0,
                0.0, 0.0,
                pack_flags(fill_tail=True, full_page=True),
                *ui_u32s,
            )
        write_coherent(service, meta["config_addr"], cfg_bytes)

        for h in ALL_HOOKS:
            patch = bytes.fromhex(meta[f"{h}_patch"])
            attached_hooks.append(h)
            write_mem(service, meta[f"{h}_call"], patch[:2])
            assert read_both(service, meta[f"{h}_call"], 4) == patch

        if preserved_mode == 1:
            write_mem(service, meta["state_addr"], struct.pack("<H", 1))
        return "upgraded_v2" if preserved_cfg is not None else "installed_guardian"
    except BaseException:
        for h in reversed(attached_hooks):
            write_mem(service, meta[f"{h}_call"], bytes.fromhex(meta[f"{h}_orig"])[:2])
        time.sleep(0.3)
        for seg in reversed(staged_segs):
            write_mem(service, meta[f"{seg}_probe"], b"\xff" * len(bins[seg]))
        raise


def apply_ui_colors(colors: dict[str, str]) -> dict:
    """Apply independent custom colors to unselected menu UI elements with warm-reboot persistence."""
    service = s5svc.Service(0.002)
    try:
        meta = load_meta()
        want_custom = any(
            normalize_hex_color(colors[k]) != UI_COLOR_SPEC[k]["default"]
            for k in UI_COLORS_ORDER if k in colors
        )
        engine_action = None
        if want_custom:
            engine_action = _ensure_mbg3_installed_in_session(service)

        mbg3_ready = read_config(service, meta["config_addr"])["magic"] == meta["magic"]

        for idx, key in enumerate(UI_COLORS_ORDER):
            if key not in colors:
                continue
            spec = UI_COLOR_SPEC[key]
            hex_col = normalize_hex_color(colors[key])
            slot = spec["slot"]
            is_default = (hex_col == spec["default"])

            cur_data = {addr: struct.unpack("<I", read_mem(service, addr & LOW_MASK, 4))[0] for addr, _ in spec["data_u32"]}
            cur_insn = {addr: struct.unpack("<H", read_mem(service, addr & LOW_MASK, 2))[0] for addr, _, _ in spec["insn_u16"]}

            for addr, orig in spec["data_u32"]:
                if cur_data[addr] not in (orig, slot):
                    raise RuntimeError(f"颜色表 {addr:#x} 存在未知值 {cur_data[addr]}，已中止写入。")
            for addr, orig, patch in spec["insn_u16"]:
                if cur_insn[addr] not in (orig, patch):
                    raise RuntimeError(f"指令 {addr:#x} 存在未知值 {cur_insn[addr]:#06x}，已中止写入。")

            if is_default:
                zero = b"\x00\x00\x00\x00"
                # Clear engine persisted color FIRST so engine never re-writes the old color
                if mbg3_ready:
                    write_coherent(service, meta["config_addr"] + UI_COLORS_OFFSET + idx * 4, zero)
                for addr, orig in spec["data_u32"]:
                    if cur_data[addr] != orig:
                        write_coherent(service, addr, struct.pack("<I", orig))
                for addr, orig, _patch in spec["insn_u16"]:
                    if cur_insn[addr] != orig:
                        write_coherent(service, addr, struct.pack("<H", orig))
                write_coherent(service, PALETTE_BASE + slot * 4, zero)
                write_coherent(service, PALETTE_BASE + PALETTE_BANK_STRIDE + slot * 4, zero)
            else:
                # Write palette color & persistent engine_cfg.ui_colors FIRST so redirect is 100% flicker-free
                abgr = hex_to_abgr(hex_col, 255)
                write_coherent(service, PALETTE_BASE + slot * 4, abgr)
                write_coherent(service, PALETTE_BASE + PALETTE_BANK_STRIDE + slot * 4, abgr)
                if mbg3_ready:
                    write_coherent(service, meta["config_addr"] + UI_COLORS_OFFSET + idx * 4, abgr)

                for addr, _orig in spec["data_u32"]:
                    if cur_data[addr] != slot:
                        write_coherent(service, addr, struct.pack("<I", slot))
                for addr, _orig, patch in spec["insn_u16"]:
                    if cur_insn[addr] != patch:
                        write_coherent(service, addr, struct.pack("<H", patch))

        evicted = _request_ui_cache_flush_in_session(service)
        res = _read_ui_colors_in_session(service)
        res["cache_evicted"] = evicted
        if engine_action:
            res["engine_action"] = engine_action
        return res
    finally:
        service.close()


def _reset_ui_colors_in_session(service: s5svc.Service) -> dict:
    meta = load_meta()
    # Clear persisted engine_cfg.ui_colors FIRST so engine won't re-populate palette slots
    if read_config(service, meta["config_addr"])["magic"] == meta["magic"]:
        write_coherent(service, meta["config_addr"] + UI_COLORS_OFFSET, b"\x00" * 16)
    for spec in UI_COLOR_SPEC.values():
        slot = spec["slot"]
        for addr, orig in spec["data_u32"]:
            cur = struct.unpack("<I", read_mem(service, addr & LOW_MASK, 4))[0]
            if cur == slot:
                write_coherent(service, addr, struct.pack("<I", orig))
        for addr, orig, patch in spec["insn_u16"]:
            cur = struct.unpack("<H", read_mem(service, addr & LOW_MASK, 2))[0]
            if cur == patch:
                write_coherent(service, addr, struct.pack("<H", orig))
        zero = b"\x00\x00\x00\x00"
        write_coherent(service, PALETTE_BASE + slot * 4, zero)
        write_coherent(service, PALETTE_BASE + PALETTE_BANK_STRIDE + slot * 4, zero)
    _request_ui_cache_flush_in_session(service)
    return _read_ui_colors_in_session(service)


def reset_ui_colors() -> dict:
    """Restore all menu text/icon colors back to factory defaults."""
    service = s5svc.Service(0.002)
    try:
        return _reset_ui_colors_in_session(service)
    finally:
        service.close()


def pack_flags(fill_tail: bool = True, full_page: bool = True) -> int:
    return (FLAG_FILL_TAIL if fill_tail else 0) | (FLAG_FULL_PAGE if full_page else 0)


def load_meta() -> dict:
    return json.loads((PAYLOADS_DIR / "menu_bg_meta.json").read_text(encoding="ascii"))


def load_payloads() -> tuple[dict, dict[str, bytes]]:
    meta = load_meta()
    bins = {
        "row": (PAYLOADS_DIR / "menu_bg_row.bin").read_bytes(),
        "clear": (PAYLOADS_DIR / "menu_bg_clear.bin").read_bytes(),
        "sidebar": (PAYLOADS_DIR / "menu_bg_sidebar.bin").read_bytes(),
        "page": (PAYLOADS_DIR / "menu_bg_page.bin").read_bytes(),
    }
    for name, code in bins.items():
        assert len(code) == meta[f"{name}_size"], f"{name} size mismatch"
    return meta, bins


def read_mem(service: s5svc.Service, address: int, size: int) -> bytes:
    out = bytearray()
    while len(out) < size:
        pos = address + len(out)
        aligned = pos & ~1023
        lead = pos - aligned
        rem = size - len(out)
        chunk = min(65536, ((lead + rem + 1023) & ~1023))
        take = min(rem, chunk - lead)
        block = s5svc.read_mem(service, aligned, chunk)
        if len(block) != chunk:
            raise RuntimeError(f"Short read at {aligned:#x}: {len(block)} != {chunk}")
        out.extend(block[lead:lead + take])
    return bytes(out)


def read_both(service: s5svc.Service, address: int, size: int) -> bytes:
    hi = read_mem(service, address, size)
    lo = read_mem(service, address & LOW_MASK, size)
    if hi != lo:
        raise RuntimeError(f"RAM aliases disagree at {address:#x}")
    return hi


def write_mem(service: s5svc.Service, address: int, data: bytes, progress_cb=None) -> None:
    if address & 1 or len(data) & 1:
        raise ValueError(f"Unaligned write: addr={address:#x}, len={len(data)}")
    total = len(data)
    original = read_mem(service, address, total)
    for offset in range(0, total, 2):
        if original[offset:offset + 2] != data[offset:offset + 2]:
            word = struct.unpack_from("<H", data, offset)[0]
            service.exchange_write(s5svc.build_0x9c(address + offset, word))
        if progress_cb and ((offset & 62) == 0 or offset + 2 >= total):
            progress_cb(offset + 2, total)


def lz_encode(data: bytes) -> bytes:
    offsets = defaultdict(lambda: deque(maxlen=24))
    literals = bytearray()
    output = bytearray()

    def emit_literals():
        if literals:
            output.append(len(literals) - 1)
            output.extend(literals)
            literals.clear()

    pos = 0
    n = len(data)
    while pos < n:
        seq = data[pos:pos + 3]
        best_count = 0
        best_offset = 0
        if len(seq) == 3:
            for last in reversed(offsets[seq]):
                back = pos - last
                if back > 65535:
                    break
                count = 3
                max_c = min(130, n - pos)
                while count < max_c and data[last + count] == data[pos + count]:
                    count += 1
                if count > best_count:
                    best_count = count
                    best_offset = back
                    if count == 130:
                        break
        if best_count >= 4:
            emit_literals()
            output.extend(struct.pack("<BH", 128 | (best_count - 3), best_offset))
            end = pos + best_count
        else:
            literals.append(data[pos])
            if len(literals) == 128:
                emit_literals()
            end = pos + 1
        while pos < end:
            if pos + 3 <= n:
                offsets[data[pos:pos + 3]].append(pos)
            pos += 1
    emit_literals()
    return bytes(output)


def prepare_source_image(
    image_path: str | Path,
    auto_trim: bool = True,
    remove_white_bg: bool = False,
    white_threshold: int = 242,
) -> Image.Image:
    img = Image.open(image_path).convert("RGBA")
    if remove_white_bg:
        px = bytearray(img.tobytes())
        thr = max(180, min(254, int(white_threshold)))
        for i in range(0, len(px), 4):
            r, g, b, a = px[i], px[i + 1], px[i + 2], px[i + 3]
            if a > 0 and r >= thr and g >= thr and b >= thr:
                px[i + 3] = 0
            elif a > 0 and r >= thr - 20 and g >= thr - 20 and b >= thr - 20:
                m = min(r, g, b)
                if m >= thr - 20:
                    factor = (thr - m) / 20.0
                    px[i + 3] = int(a * max(0.0, min(1.0, factor)))
        img = Image.frombytes("RGBA", img.size, bytes(px))
    if auto_trim:
        alpha = img.getchannel("A")
        bbox = alpha.point(lambda a: 255 if a >= 24 else 0).getbbox()
        if bbox:
            img = img.crop(bbox)
    return img


def encode_image_asset(
    img: Image.Image,
    max_dim: int = 160,
    colors: int = 160,
    max_encoded: int = 63488,
    max_pixels: int = 131072,
) -> dict:
    """Resize, quantize, premultiply (full alpha 0..255), and LZ-compress an RGBA image."""
    w0, h0 = img.size
    scale = min(max_dim / max(w0, h0), 1.0) if max_dim > 0 else 1.0
    tw = max(1, round(w0 * scale))
    th = max(1, round(h0 * scale))
    while tw * th > max_pixels:
        tw = max(1, int(tw * 0.9))
        th = max(1, int(th * 0.9))

    resized = img.resize((tw, th), Image.Resampling.LANCZOS)
    raw = bytearray(resized.tobytes())
    for i in range(0, len(raw), 4):
        if raw[i + 3] < 6:
            raw[i:i + 4] = b"\x00\x00\x00\x00"
    cleaned = Image.frombytes("RGBA", (tw, th), bytes(raw))

    cur_colors = max(16, min(256, int(colors)))
    while True:
        reduced = cleaned.quantize(colors=cur_colors, method=Image.Quantize.FASTOCTREE)
        indices = reduced.tobytes()
        encoded = lz_encode(indices)
        pal_raw = bytes(reduced.getpalette("RGBA"))
        pal_count = len(pal_raw) // 4
        if len(encoded) <= max_encoded or (tw <= 64 and th <= 64):
            break
        if cur_colors > 64:
            cur_colors = max(64, cur_colors // 2)
        else:
            tw = max(1, int(tw * 0.85))
            th = max(1, int(th * 0.85))
            cleaned = img.resize((tw, th), Image.Resampling.LANCZOS)

    if len(encoded) > max_encoded:
        raise ValueError(f"Compressed image still too large ({len(encoded)} > {max_encoded} bytes)")

    palette = bytearray()
    for r, g, b, a in struct.iter_unpack("4B", pal_raw):
        # Premultiplied 0xRRGGBBAA in little-endian memory = bytes (A, B_pre, G_pre, R_pre)
        palette.extend((a, round(b * a / 255), round(g * a / 255), round(r * a / 255)))

    pad = (-len(encoded)) % 4
    blob = encoded + (b"\x00" * pad) + bytes(palette)
    if len(blob) & 1:
        blob += b"\x00"

    return {
        "tex_w": tw,
        "tex_h": th,
        "encoded_size": len(encoded),
        "palette_count": pal_count,
        "blob": blob,
        "colors_used": cur_colors,
        "est_seconds": len(blob) / 160.0,
    }


def _wait_until(getter, predicate, timeout=12.0, interval=0.06):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        last = getter()
        if predicate(last):
            return last
        time.sleep(interval)
    raise TimeoutError(f"等待相机响应超时 (last={last})")


def read_config(service: s5svc.Service, addr: int) -> dict:
    raw = read_mem(service, addr, CONFIG_STRUCT.size)
    vals = CONFIG_STRUCT.unpack(raw)
    keys = (
        "magic", "generation", "encoded_size", "tex_w", "tex_h",
        "palette_count", "quality", "x", "y", "disp_w", "disp_h",
        "normal_alpha", "selected_alpha", "flags",
    )
    out = dict(zip(keys, vals[:14]))
    out["ui_colors"] = vals[14:18]
    return out


def read_v2_config(service: s5svc.Service) -> dict:
    raw = read_mem(service, V2_CONFIG_ADDR, V2_CONFIG_STRUCT.size)
    vals = V2_CONFIG_STRUCT.unpack(raw)
    keys = (
        "magic", "generation", "encoded_size", "tex_w", "tex_h",
        "palette_count", "quality", "x", "y", "disp_w", "disp_h",
        "normal_alpha", "selected_alpha", "flags",
    )
    return dict(zip(keys, vals))


def read_v2_state(service: s5svc.Service) -> dict:
    raw = read_mem(service, V2_STATE_ADDR, STATE_STRUCT.size)
    return dict(zip(STATE_FIELDS, STATE_STRUCT.unpack(raw)))


def read_state(service: s5svc.Service, meta: dict) -> dict:
    raw = read_mem(service, meta["state_addr"], STATE_STRUCT.size)
    return dict(zip(STATE_FIELDS, STATE_STRUCT.unpack(raw)))


def read_v1_state(service: s5svc.Service) -> dict:
    raw = read_mem(service, V1_STATE_ADDR, V1_STATE_STRUCT.size)
    return dict(zip(V1_STATE_FIELDS, V1_STATE_STRUCT.unpack(raw)))


def _read_hooks(service: s5svc.Service, meta: dict) -> dict[str, bytes]:
    return {h: read_both(service, meta[f"{h}_call"], 4) for h in ALL_HOOKS}


def _detect_v1_installed(service: s5svc.Service, meta: dict, calls: dict[str, bytes]) -> bool:
    if calls["row"] != bytes.fromhex(meta["row_patch"]) or calls["page"] != bytes.fromhex(meta["page_patch"]):
        return False
    for h in ("empty_row", "clear", "sidebar_bg", "sidebar_tab"):
        if calls[h] != bytes.fromhex(meta[f"{h}_orig"]):
            return False
    return read_v2_config(service)["magic"] != V2_MAGIC and struct.unpack("<I", read_mem(service, V1_CONFIG_ADDR, 4))[0] == V1_MAGIC


def _detect_v2_installed(service: s5svc.Service, meta: dict, calls: dict[str, bytes]) -> bool:
    if not all(calls[h] == bytes.fromhex(meta[f"{h}_patch"]) for h in ALL_HOOKS):
        return False
    return read_v2_config(service)["magic"] == V2_MAGIC


def _uninstall_v2_in_session(service: s5svc.Service, meta: dict, progress_cb=None) -> dict | None:
    """Cleanly retire & remove legacy 6-hook MBG2 engine (safe even after warm reboot!)."""
    if progress_cb:
        progress_cb(0, 100, "正在升级引擎 (MBG2 → MBG3)...")
    for h in AUX_HOOKS:
        orig = bytes.fromhex(meta[f"{h}_orig"])
        write_mem(service, meta[f"{h}_call"], orig[:2])
        assert read_both(service, meta[f"{h}_call"], 4) == orig

    retired = None
    st = read_v2_state(service)
    # After warm reboot, MBG2's VGImage handle returns 0x1000 (VG_BAD_HANDLE_ERROR); do NOT call DESTROY on it!
    if st["image"] != 0 and st["error"] != VG_BAD_HANDLE_ERROR:
        write_mem(service, V2_STATE_ADDR, struct.pack("<H", 2))
        try:
            retired = _wait_until(
                lambda: read_v2_state(service),
                lambda s: ((s["retired"] == 1 and s["image"] == 0) or s["error"] == VG_BAD_HANDLE_ERROR) and not s["busy"],
                timeout=10.0,
            )
        except TimeoutError:
            pass

    write_mem(service, V2_STATE_ADDR, struct.pack("<H", 0))
    row_orig = bytes.fromhex(meta["row_orig"])
    write_mem(service, meta["row_call"], row_orig[:2])
    assert read_both(service, meta["row_call"], 4) == row_orig
    v0 = read_v2_state(service)["visits"]
    time.sleep(0.5)
    st_after = read_v2_state(service)
    if st_after["busy"] or st_after["visits"] != v0:
        raise RuntimeError(f"旧版 MBG2 探针卸载后仍在被调用: {st_after}")

    for seg, sz in (
        ("row", meta["row_size"]),
        ("clear", meta["clear_size"]),
        ("sidebar", meta["sidebar_size"]),
        ("page", V2_PAGE_SIZE),
    ):
        write_mem(service, meta[f"{seg}_probe"], b"\xff" * sz)
        assert read_both(service, meta[f"{seg}_probe"], sz) == b"\xff" * sz
    return retired


def _uninstall_v1_in_session(service: s5svc.Service, meta: dict, progress_cb=None) -> dict:
    """Cleanly retire & remove legacy 2-hook MBG1 engine before upgrading to MBG2."""
    row_orig = bytes.fromhex(meta["row_orig"])
    page_orig = bytes.fromhex(meta["page_orig"])
    if progress_cb:
        progress_cb(0, 100, "正在平滑升级：释放旧版(v1)纹理...")
    write_mem(service, meta["page_call"], page_orig[:2])
    assert read_both(service, meta["page_call"], 4) == page_orig

    write_mem(service, V1_STATE_ADDR, struct.pack("<H", 2))
    retired = _wait_until(
        lambda: read_v1_state(service),
        lambda s: s["retired"] == 1 and s["image"] == 0 and not s["busy"],
        timeout=15.0,
    )
    write_mem(service, V1_STATE_ADDR, struct.pack("<H", 0))
    write_mem(service, meta["row_call"], row_orig[:2])
    assert read_both(service, meta["row_call"], 4) == row_orig
    v0 = read_v1_state(service)["visits"]
    time.sleep(0.5)
    st_after = read_v1_state(service)
    if st_after["busy"] or st_after["visits"] != v0:
        raise RuntimeError(f"旧版 v1 探针卸载后仍在被调用: {st_after}")

    write_mem(service, meta["row_probe"], b"\xff" * V1_ROW_SIZE)
    write_mem(service, meta["page_probe"], b"\xff" * V1_PAGE_SIZE)
    assert read_both(service, meta["row_probe"], V1_ROW_SIZE) == b"\xff" * V1_ROW_SIZE
    assert read_both(service, meta["page_probe"], V1_PAGE_SIZE) == b"\xff" * V1_PAGE_SIZE
    return retired


def get_status() -> dict:
    meta = load_meta()
    service = s5svc.Service(0.002)
    try:
        scene_a = struct.unpack("<H", read_mem(service, 0x08A9288C, 2))[0]
        scene_b = struct.unpack("<H", read_mem(service, 0x0B392E98, 2))[0]
        calls = _read_hooks(service, meta)
        cpu_call = read_both(service, LEGACY_CPU_CALL, 4)
        layout = struct.unpack("<16f", read_mem(service, 0x0B14C7AC, 64))[8:12]

        all_patched = all(calls[h] == bytes.fromhex(meta[f"{h}_patch"]) for h in ALL_HOOKS)
        all_orig = all(calls[h] == bytes.fromhex(meta[f"{h}_orig"]) for h in ALL_HOOKS)

        cfg = read_config(service, meta["config_addr"])
        engine_installed = all_patched and cfg["magic"] == meta["magic"]
        v2_installed = (not engine_installed) and _detect_v2_installed(service, meta, calls)
        v1_installed = (not engine_installed) and (not v2_installed) and _detect_v1_installed(service, meta, calls)
        if engine_installed:
            state = read_state(service, meta)
            active_cfg = cfg
        elif v2_installed:
            state = read_v2_state(service)
            active_cfg = read_v2_config(service)
        elif v1_installed:
            state = read_v1_state(service)
            active_cfg = read_v2_config(service) if False else dict(zip(
                ("magic", "generation", "encoded_size", "tex_w", "tex_h",
                 "palette_count", "quality", "x", "y", "disp_w", "disp_h",
                 "normal_alpha", "selected_alpha", "flags"),
                V2_CONFIG_STRUCT.unpack(read_mem(service, V1_CONFIG_ADDR, V2_CONFIG_STRUCT.size)),
            ))
        else:
            state = None
            active_cfg = None

        return {
            "connected": True,
            "scene": (scene_a, scene_b),
            "layout": layout,
            "calls": {h: calls[h].hex() for h in ALL_HOOKS},
            "all_orig": all_orig,
            "legacy_cpu_present": cpu_call == LEGACY_CPU_PATCH,
            "installed": engine_installed,
            "v2_installed": v2_installed,
            "v1_installed": v1_installed,
            "other_hook_active": (not all_orig) and not engine_installed and not v2_installed and not v1_installed,
            "config": active_cfg,
            "state": state,
            "ui_colors": _read_ui_colors_in_session(service),
        }
    finally:
        service.close()


def deploy_or_swap_image(
    asset: dict,
    x: int,
    y: int,
    disp_w: int,
    disp_h: int,
    normal_alpha: float,
    selected_alpha: float,
    quality: int = 0,
    fill_tail: bool = True,
    full_page: bool = True,
    progress_cb=None,
) -> dict:
    """Cold-install v2 full-page engine + asset, upgrade v1 automatically, or hot-swap asset."""
    meta, bins = load_payloads()
    blob = asset["blob"]
    if len(blob) > 65536:
        raise ValueError(f"Asset blob too large ({len(blob)} > 65536 bytes)")

    flags = pack_flags(fill_tail=fill_tail, full_page=full_page)
    service = s5svc.Service(0.002)
    staged_segs: list[str] = []
    attached_hooks: list[str] = []
    try:
        calls = _read_hooks(service, meta)
        cur_cfg = read_config(service, meta["config_addr"])
        already_installed = (
            all(calls[h] == bytes.fromhex(meta[f"{h}_patch"]) for h in ALL_HOOKS)
            and cur_cfg["magic"] == meta["magic"]
        )

        # Pause legacy CPU v2 overlay if still present in RAM
        if read_both(service, LEGACY_CPU_CALL, 4) == LEGACY_CPU_PATCH:
            write_mem(service, LEGACY_CPU_STATE, struct.pack("<H", 0))
            _wait_until(
                lambda: struct.unpack("<HH", read_mem(service, LEGACY_CPU_STATE, 4)),
                lambda v: v == (0, 0),
                timeout=5.0,
            )

        # Automatically upgrade legacy v1 (MBG1) or v2 (MBG2) to MBG3
        if not already_installed and _detect_v2_installed(service, meta, calls):
            _uninstall_v2_in_session(service, meta, progress_cb=progress_cb)
            calls = _read_hooks(service, meta)
        elif not already_installed and _detect_v1_installed(service, meta, calls):
            _uninstall_v1_in_session(service, meta, progress_cb=progress_cb)
            calls = _read_hooks(service, meta)

        if not already_installed:
            bad = {h: calls[h].hex() for h in ALL_HOOKS if calls[h] != bytes.fromhex(meta[f"{h}_orig"])}
            if bad:
                raise RuntimeError(
                    f"检测到相机已有其他探针占用调用点 {bad}。请先卸载旧探针或拔电池重启后再部署。"
                )
            for seg, code in bins.items():
                if read_both(service, meta[f"{seg}_probe"], len(code)) != b"\xff" * len(code):
                    raise RuntimeError(f"{seg} 目标 RAM 区域非空 (非 0xFF)，请先卸载旧探针或重启相机。")

            total_bytes = sum(len(c) for c in bins.values()) + len(blob) + CONFIG_STRUCT.size
            written_base = 0

            def sub_progress(done, _tot):
                if progress_cb:
                    progress_cb(written_base + done, total_bytes, "正在写入全屏引擎与图片素材...")

            for seg in ("row", "clear", "sidebar", "page"):
                code = bins[seg]
                staged_segs.append(seg)
                write_mem(service, meta[f"{seg}_probe"], code, sub_progress)
                assert read_both(service, meta[f"{seg}_probe"], len(code)) == code
                written_base += len(code)

            write_mem(service, meta["asset_base"], blob, sub_progress)
            assert read_mem(service, meta["asset_base"], len(blob)) == blob
            written_base += len(blob)

            gen = 1
            ui_u32s = _collect_active_ui_color_u32s(service)
            cfg_bytes = CONFIG_STRUCT.pack(
                meta["magic"], gen, asset["encoded_size"],
                asset["tex_w"], asset["tex_h"], asset["palette_count"],
                int(quality), int(x), int(y), int(disp_w), int(disp_h),
                float(normal_alpha), float(selected_alpha),
                flags,
                *ui_u32s,
            )
            write_coherent(service, meta["config_addr"], cfg_bytes)

            if progress_cb:
                progress_cb(total_bytes, total_bytes, "正在挂接 OpenVG 全屏钩子并上传纹理...")

            for h in ALL_HOOKS:
                patch = bytes.fromhex(meta[f"{h}_patch"])
                attached_hooks.append(h)
                write_mem(service, meta[f"{h}_call"], patch[:2])
                assert read_both(service, meta[f"{h}_call"], 4) == patch

            write_mem(service, meta["state_addr"], struct.pack("<H", 1))
            st = _wait_until(
                lambda: read_state(service, meta),
                lambda s: (s["loaded_gen"] == gen or s["error"] != 0) and not s["busy"],
                timeout=15.0,
            )
            if st["error"] != 0:
                raise RuntimeError(f"相机 OpenVG 上传纹理失败: error={st['error']:#x}, stage={st['stage']}")
            return {"action": "installed", "state": st}
        else:
            # Hot image swap!
            write_mem(service, meta["state_addr"], struct.pack("<H", 0))
            _wait_until(
                lambda: read_state(service, meta),
                lambda s: s["mode"] == 0 and s["busy"] == 0,
                timeout=8.0,
            )

            total_bytes = len(blob) + CONFIG_STRUCT.size

            def sub_progress(done, _tot):
                if progress_cb:
                    progress_cb(done, total_bytes, "正在热上传新图片素材...")

            write_mem(service, meta["asset_base"], blob, sub_progress)
            assert read_mem(service, meta["asset_base"], len(blob)) == blob

            gen = (cur_cfg["generation"] + 1) & 0xFFFFFFFF
            if gen == 0:
                gen = 1
            cfg_bytes = CONFIG_STRUCT.pack(
                meta["magic"], gen, asset["encoded_size"],
                asset["tex_w"], asset["tex_h"], asset["palette_count"],
                int(quality), int(x), int(y), int(disp_w), int(disp_h),
                float(normal_alpha), float(selected_alpha),
                (cur_cfg["flags"] & 0xFFFF0000) | flags,
                *cur_cfg["ui_colors"],
            )
            write_coherent(service, meta["config_addr"], cfg_bytes)
            if progress_cb:
                progress_cb(total_bytes, total_bytes, "正在更新配置...")

            if progress_cb:
                progress_cb(total_bytes, total_bytes, "正在切换 OpenVG 纹理...")

            write_mem(service, meta["state_addr"], struct.pack("<H", 1))
            st = _wait_until(
                lambda: read_state(service, meta),
                lambda s: (s["loaded_gen"] == gen or s["error"] != 0) and not s["busy"],
                timeout=15.0,
            )
            if st["error"] != 0:
                raise RuntimeError(f"相机热替换纹理失败: error={st['error']:#x}, stage={st['stage']}")
            return {"action": "swapped", "state": st}
    except BaseException:
        for h in reversed(attached_hooks):
            if h != "row":
                write_mem(service, meta[f"{h}_call"], bytes.fromhex(meta[f"{h}_orig"])[:2])
        if "row" in attached_hooks:
            try:
                write_mem(service, meta["state_addr"], struct.pack("<H", 2))
                _wait_until(
                    lambda: read_state(service, meta),
                    lambda s: s["retired"] == 1 and not s["busy"],
                    timeout=5.0,
                )
            except BaseException:
                pass
            write_mem(service, meta["state_addr"], struct.pack("<H", 0))
            write_mem(service, meta["row_call"], bytes.fromhex(meta["row_orig"])[:2])
            time.sleep(0.5)
        for seg in reversed(staged_segs):
            write_mem(service, meta[f"{seg}_probe"], b"\xff" * len(bins[seg]))
        raise
    finally:
        service.close()


def apply_live_params(
    x: int,
    y: int,
    disp_w: int,
    disp_h: int,
    normal_alpha: float,
    selected_alpha: float,
    quality: int = 0,
    fill_tail: bool = True,
    full_page: bool = True,
) -> dict:
    """Update display geometry, scope & opacity in ~60 ms without re-uploading texture."""
    meta = load_meta()
    service = s5svc.Service(0.002)
    try:
        cfg = read_config(service, meta["config_addr"])
        if cfg["magic"] != meta["magic"]:
            raise RuntimeError("相机尚未部署新版(v2)全屏背景引擎，请先点击「部署 / 热换图到相机」完成升级。")
        flags = (cfg["flags"] & 0xFFFF0000) | pack_flags(fill_tail=fill_tail, full_page=full_page)
        payload = LIVE_STRUCT.pack(
            int(quality), int(x), int(y), int(disp_w), int(disp_h),
            float(normal_alpha), float(selected_alpha),
            flags,
        )
        write_coherent(service, meta["config_addr"] + LIVE_OFFSET, payload)
        return read_state(service, meta)
    finally:
        service.close()


def set_enabled(enabled: bool) -> dict:
    meta = load_meta()
    service = s5svc.Service(0.002)
    try:
        cfg = read_config(service, meta["config_addr"])
        if cfg["magic"] != meta["magic"]:
            raise RuntimeError("相机尚未部署新版(v2) OpenVG 菜单背景引擎。")
        val = 1 if enabled else 0
        write_mem(service, meta["state_addr"], struct.pack("<H", val))
        return _wait_until(
            lambda: read_state(service, meta),
            lambda s: s["mode"] == val and not s["busy"],
            timeout=5.0,
        )
    finally:
        service.close()


def uninstall(progress_cb=None) -> dict:
    """Cleanly destroy OpenVG texture, restore all hooks, and wipe RAM back to 0xFF."""
    meta = load_meta()
    service = s5svc.Service(0.002)
    try:
        calls = _read_hooks(service, meta)

        if _detect_v1_installed(service, meta, calls):
            retired = _uninstall_v1_in_session(service, meta, progress_cb=progress_cb)
            _reset_ui_colors_in_session(service)
            return {"uninstalled": True, "version": "v1", "retired": retired}

        if _detect_v2_installed(service, meta, calls):
            retired = _uninstall_v2_in_session(service, meta, progress_cb=progress_cb)
            _reset_ui_colors_in_session(service)
            return {"uninstalled": True, "version": "v2", "retired": retired}

        # Capture warm-reboot sentinel BEFORE unhooking clear_call, and flush restored factory UI colors while clear_call is live
        sentinel = struct.unpack("<I", read_mem(service, PALETTE_BASE + PALETTE_SENTINEL_SLOT * 4, 4))[0]
        _reset_ui_colors_in_session(service)

        # Unhook auxiliary hooks first while keeping row_call alive to retire OpenVG image
        for h in AUX_HOOKS:
            orig = bytes.fromhex(meta[f"{h}_orig"])
            patch = bytes.fromhex(meta[f"{h}_patch"])
            if calls[h] == patch:
                write_mem(service, meta[f"{h}_call"], orig[:2])
                assert read_both(service, meta[f"{h}_call"], 4) == orig

        retired_info = None
        row_orig = bytes.fromhex(meta["row_orig"])
        row_patch = bytes.fromhex(meta["row_patch"])
        if calls["row"] == row_patch:
            cfg = read_config(service, meta["config_addr"])
            if cfg["magic"] != meta["magic"]:
                raise RuntimeError("当前挂接的不是本工具的独立引擎，请使用对应脚本卸载或拔电池重启。")
            st_cur = read_state(service, meta)
            # Only ask GPU to vgDestroyImage if image is still live in current boot's OpenVG context
            if st_cur["image"] != 0 and sentinel == meta["magic"] and st_cur["error"] != VG_BAD_HANDLE_ERROR:
                if progress_cb:
                    progress_cb(0, 100, "正在释放相机 OpenVG 纹理（请确保相机停在菜单界面）...")
                write_mem(service, meta["state_addr"], struct.pack("<H", 2))
                retired_info = _wait_until(
                    lambda: read_state(service, meta),
                    lambda s: s["retired"] == 1 and s["image"] == 0 and not s["busy"],
                    timeout=15.0,
                )
            write_mem(service, meta["state_addr"], struct.pack("<H", 0))
            write_mem(service, meta["row_call"], row_orig[:2])
            assert read_both(service, meta["row_call"], 4) == row_orig
            v0 = read_state(service, meta)["visits"]
            time.sleep(0.5)
            st_after = read_state(service, meta)
            if st_after["busy"] or st_after["visits"] != v0:
                raise RuntimeError(f"探针卸载后仍在被调用: {st_after}")

        # Clear warm-reboot sentinel slot now that all hooks are removed
        write_coherent(service, PALETTE_BASE + PALETTE_SENTINEL_SLOT * 4, b"\x00\x00\x00\x00")

        # Wipe all code RAM segments back to 0xFF
        segs = ("row", "clear", "sidebar", "page")
        total = sum(meta[f"{s}_size"] for s in segs)
        done_base = 0

        def sub_cb(d, _t):
            if progress_cb:
                progress_cb(done_base + d, total, "正在清理 RAM 区域...")

        for seg in segs:
            sz = meta[f"{seg}_size"]
            write_mem(service, meta[f"{seg}_probe"], b"\xff" * sz, sub_cb)
            assert read_both(service, meta[f"{seg}_probe"], sz) == b"\xff" * sz
            done_base += sz

        return {"uninstalled": True, "version": "v3", "retired": retired_info}
    finally:
        service.close()
