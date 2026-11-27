"""Build standalone DC-S5 OpenVG menu background engine payloads (v2 full-page)."""
import argparse
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
OUT = ROOT / "payloads"
BUILD = ROOT / ".build"

ROW_PROBE = 0x87266AA6
ROW_CALL = 0x8736D686
EMPTY_ROW_CALL = 0x8736D442
ROW_ORIG_TARGET = 0x87397AA6

CLEAR_PROBE = 0x87266C40
CLEAR_CALL = 0x87372D2C
CLEAR_ORIG_TARGET = 0x87372C40

SIDEBAR_PROBE = 0x8726102E
SIDEBAR_BG_CALL = 0x8736A51C
SIDEBAR_TAB_CALL = 0x8736A732
SIDEBAR_ORIG_TARGET = 0x8733902E

PAGE_PROBE = 0x87261354
PAGE_CALL = 0x87372D44
PAGE_ORIG_TARGET = 0x8736D354


def bl(source: int, target: int) -> bytes:
    offset = target - (source + 4)
    if offset % 2 or not (-(1 << 24) <= offset < (1 << 24)):
        raise ValueError(f"BL out of range: {source:#x} -> {target:#x}")
    imm = offset & ((1 << 25) - 1)
    s = (imm >> 24) & 1
    i1 = (imm >> 23) & 1
    i2 = (imm >> 22) & 1
    imm10 = (imm >> 12) & 0x3FF
    imm11 = (imm >> 1) & 0x7FF
    j1 = (~(i1 ^ s)) & 1
    j2 = (~(i2 ^ s)) & 1
    hw1 = 0xF000 | (s << 10) | imm10
    hw2 = 0xD000 | (j1 << 13) | (j2 << 11) | imm11
    return struct.pack("<HH", hw1, hw2)


def find_tool(name: str, toolchain_bin: Path | None) -> str:
    exe_names = (f"arm-none-eabi-{name}.exe", f"arm-none-eabi-{name}")
    if toolchain_bin is not None:
        for exe in exe_names:
            cand = toolchain_bin / exe
            if cand.is_file():
                return str(cand)
        raise FileNotFoundError(f"Could not find {exe_names[0]} under {toolchain_bin}")
    for exe in exe_names:
        found = shutil.which(exe)
        if found:
            return found
    raise FileNotFoundError(
        f"Could not find arm-none-eabi-{name} in PATH. "
        "Pass --toolchain-bin or set ARM_NONE_EABI_BIN to the GNU Arm Embedded toolchain bin directory."
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--toolchain-bin",
        default=os.environ.get("ARM_NONE_EABI_BIN", ""),
        help="Path to GNU Arm Embedded toolchain bin directory (defaults to ARM_NONE_EABI_BIN or PATH)",
    )
    parser.add_argument(
        "--out-dir",
        default=str(OUT),
        help="Output directory for compiled payload binaries and metadata JSON",
    )
    args = parser.parse_args()

    toolchain_bin = Path(args.toolchain_bin) if args.toolchain_bin else None
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    BUILD.mkdir(parents=True, exist_ok=True)

    obj_c = BUILD / "menu_bg_engine.o"
    obj_s = BUILD / "menu_bg_trampoline.o"
    elf = BUILD / "menu_bg_engine.elf"
    row_bin = out_dir / "menu_bg_row.bin"
    clear_bin = out_dir / "menu_bg_clear.bin"
    sidebar_bin = out_dir / "menu_bg_sidebar.bin"
    page_bin = out_dir / "menu_bg_page.bin"

    def tool(name, *tool_args):
        return [find_tool(name, toolchain_bin), *map(str, tool_args)]

    flags = (
        "-Os", "-mthumb", "-mcpu=cortex-a9", "-mfpu=vfpv3-d16", "-mfloat-abi=softfp",
        "-ffreestanding", "-fno-builtin", "-fno-pic", "-fno-stack-protector",
        "-Wall", "-Wextra", "-Werror",
    )
    subprocess.run(tool("gcc", *flags, "-c", SRC / "menu_bg_engine.c", "-o", obj_c), check=True)
    subprocess.run(tool("gcc", *flags, "-c", SRC / "menu_bg_trampoline.S", "-o", obj_s), check=True)
    subprocess.run(tool("ld", "--entry=menu_queue_probe", "-o", elf, obj_s, obj_c, "-T", SRC / "menu_bg.ld"), check=True)
    subprocess.run(tool("objcopy", "-O", "binary", "-j", ".text", elf, row_bin), check=True)
    subprocess.run(tool("objcopy", "-O", "binary", "-j", ".clear", elf, clear_bin), check=True)
    subprocess.run(tool("objcopy", "-O", "binary", "-j", ".sidebar", elf, sidebar_bin), check=True)
    subprocess.run(tool("objcopy", "-O", "binary", "-j", ".page", elf, page_bin), check=True)

    nm = subprocess.check_output(tool("nm", "-n", elf), text=True)
    symbols = {line.split()[-1]: int(line.split()[0], 16) for line in nm.splitlines() if len(line.split()) == 3}

    row_code = row_bin.read_bytes()
    clear_code = clear_bin.read_bytes()
    sidebar_code = sidebar_bin.read_bytes()
    page_code = page_bin.read_bytes()

    row_orig = bl(ROW_CALL, ROW_ORIG_TARGET)
    row_patch = bl(ROW_CALL, ROW_PROBE)
    empty_row_orig = bl(EMPTY_ROW_CALL, ROW_ORIG_TARGET)
    empty_row_patch = bl(EMPTY_ROW_CALL, ROW_PROBE)
    clear_orig = bl(CLEAR_CALL, CLEAR_ORIG_TARGET)
    clear_patch = bl(CLEAR_CALL, CLEAR_PROBE)
    sidebar_bg_orig = bl(SIDEBAR_BG_CALL, SIDEBAR_ORIG_TARGET)
    sidebar_bg_patch = bl(SIDEBAR_BG_CALL, SIDEBAR_PROBE)
    sidebar_tab_orig = bl(SIDEBAR_TAB_CALL, SIDEBAR_ORIG_TARGET)
    sidebar_tab_patch = bl(SIDEBAR_TAB_CALL, SIDEBAR_PROBE)
    page_orig = bl(PAGE_CALL, PAGE_ORIG_TARGET)
    page_patch = bl(PAGE_CALL, PAGE_PROBE)

    assert symbols["menu_queue_probe"] == ROW_PROBE and len(row_code) % 2 == 0
    assert symbols["menu_clear_probe"] == CLEAR_PROBE and len(clear_code) % 2 == 0
    assert symbols["menu_sidebar_probe"] == SIDEBAR_PROBE and len(sidebar_code) % 2 == 0
    assert symbols["menu_page_probe"] == PAGE_PROBE and len(page_code) % 2 == 0

    assert ROW_PROBE + len(row_code) <= CLEAR_PROBE and row_patch[2:] == row_orig[2:]
    assert empty_row_patch[2:] == empty_row_orig[2:]
    assert CLEAR_PROBE + len(clear_code) <= 0x87267000 and clear_patch[2:] == clear_orig[2:]
    assert SIDEBAR_PROBE + len(sidebar_code) <= PAGE_PROBE
    assert sidebar_bg_patch[2:] == sidebar_bg_orig[2:]
    assert sidebar_tab_patch[2:] == sidebar_tab_orig[2:]
    assert PAGE_PROBE + len(page_code) <= 0x87262000 and page_patch[2:] == page_orig[2:]

    meta = {
        "magic": 0x4D424733,
        "row_probe": ROW_PROBE,
        "row_size": len(row_code),
        "row_call": ROW_CALL,
        "row_orig": row_orig.hex(),
        "row_patch": row_patch.hex(),
        "empty_row_call": EMPTY_ROW_CALL,
        "empty_row_orig": empty_row_orig.hex(),
        "empty_row_patch": empty_row_patch.hex(),
        "clear_probe": CLEAR_PROBE,
        "clear_size": len(clear_code),
        "clear_call": CLEAR_CALL,
        "clear_orig": clear_orig.hex(),
        "clear_patch": clear_patch.hex(),
        "sidebar_probe": SIDEBAR_PROBE,
        "sidebar_size": len(sidebar_code),
        "sidebar_bg_call": SIDEBAR_BG_CALL,
        "sidebar_bg_orig": sidebar_bg_orig.hex(),
        "sidebar_bg_patch": sidebar_bg_patch.hex(),
        "sidebar_tab_call": SIDEBAR_TAB_CALL,
        "sidebar_tab_orig": sidebar_tab_orig.hex(),
        "sidebar_tab_patch": sidebar_tab_patch.hex(),
        "page_probe": PAGE_PROBE,
        "page_size": len(page_code),
        "page_call": PAGE_CALL,
        "page_orig": page_orig.hex(),
        "page_patch": page_patch.hex(),
        "config_addr": symbols["engine_cfg"],
        "state_addr": symbols["engine_state"],
        "page_state_addr": symbols["page_state"],
        "asset_base": 0x87C10000,
        "max_encoded": 63488,
        "decode_base": 0x87C20000,
        "staging_base": 0x87C40000,
        "max_pixels": 131072,
    }
    (out_dir / "menu_bg_meta.json").write_text(json.dumps(meta, indent=2), encoding="ascii")
    print(
        f"OK: row={len(row_code)}B @ {ROW_PROBE:#x}, clear={len(clear_code)}B @ {CLEAR_PROBE:#x}, "
        f"sidebar={len(sidebar_code)}B @ {SIDEBAR_PROBE:#x}, page={len(page_code)}B @ {PAGE_PROBE:#x}, "
        f"cfg={meta['config_addr']:#x}, state={meta['state_addr']:#x}"
    )


if __name__ == "__main__":
    main()
