#!/usr/bin/env python3
"""Build firmware/aprom_patched.bin from aprom_original.bin + buttons.c.

Usage: python3 build.py
"""
import hashlib
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
FW = HERE.parent
ORIGINAL = FW / "aprom_original.bin"
PATCHED = FW / "aprom_patched.bin"
BUILD = HERE / "build"
ORIGINAL_SHA256 = "ec222f1e59130c21c51bd56a625bc75bdbea943bd3612693e152cb0465aee466"

PATCH_BASE = 0x4600
LDROM_INFO = 0xFFF8  # must stay 0xFF (LDROM length/CRC slot)
FLASH_DIR = FW / "flash"
PAGE = 512


def run(*cmd):
    subprocess.run(cmd, check=True)


def bl(src, dst):
    """Thumb BL instruction at src jumping to dst (both even addresses)."""
    off = dst - (src + 4)
    assert -(1 << 22) <= off < (1 << 22) and off % 2 == 0
    off = (off >> 1) & 0x3FFFFF
    hi = 0xF000 | (off >> 11)
    lo = 0xF800 | (off & 0x7FF)
    return hi.to_bytes(2, "little") + lo.to_bytes(2, "little")


def symbols(elf):
    out = subprocess.run(["arm-none-eabi-nm", str(elf)], check=True,
                         capture_output=True, text=True).stdout
    syms = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 3:
            syms[parts[2]] = int(parts[0], 16)
    return syms


def main():
    if not ORIGINAL.exists():
        sys.exit(f"{ORIGINAL} not found: dump your unit's APROM first; see the README")
    orig = ORIGINAL.read_bytes()
    if hashlib.sha256(orig).hexdigest() != ORIGINAL_SHA256:
        sys.exit("aprom_original.bin does not match the known original "
                 f"(sha256 {ORIGINAL_SHA256}); see the README")

    BUILD.mkdir(exist_ok=True)
    elf = BUILD / "buttons.elf"
    binf = BUILD / "buttons.bin"
    run("arm-none-eabi-gcc", "-mcpu=cortex-m0", "-mthumb", "-Os", "-std=c11",
        "-Wall", "-Wextra", "-Werror", "-ffreestanding", "-nostdlib",
        "-ffunction-sections", "-fno-common",
        "-T", str(HERE / "buttons.ld"), "-Wl,--gc-sections",
        "-Wl,-e,bp_init", "-Wl,-u,bp_copy_outputs", "-Wl,-u,bp_tick_5ms",
        "-Wl,-u,bp_display_segment", "-Wl,-Map," + str(BUILD / "buttons.map"),
        "-o", str(elf), str(HERE / "buttons.c"), "-lgcc")
    run("arm-none-eabi-objcopy", "-O", "binary", "-j", ".text", str(elf), str(binf))
    run("arm-none-eabi-objdump", "-d", str(elf))  # listing to stdout for review

    code = binf.read_bytes()
    syms = symbols(elf)
    img = bytearray(orig)

    # 1. place the patch code in free flash
    end = PATCH_BASE + len(code)
    assert all(b == 0xFF for b in img[PATCH_BASE:end]), "patch area not free"
    assert end <= LDROM_INFO
    img[PATCH_BASE:end] = code

    # 2. redirect calls / code in the stock firmware
    def patch(addr, expect, new):
        assert img[addr:addr + len(expect)] == expect, hex(addr)
        img[addr:addr + len(new)] = new

    patch(0x047C, bl(0x047C, 0x0256), bl(0x047C, syms["bp_init"]))
    patch(0x049E, bl(0x049E, 0x31F2), bl(0x049E, syms["bp_copy_outputs"]))
    patch(0x0502, bl(0x0502, 0x1CA6), bl(0x0502, syms["bp_tick_5ms"]))
    # ScanDisplayAndButtons 0x15F8: ldr r0,=0x2000006E; ldrb r1,[r0,#0xB];
    # adds r0,#5; ldrb r0,[r0,r1]  ->  bl bp_display_segment; nop; nop
    patch(0x15F8, bytes.fromhex("08 48 c1 7a 40 1d 40 5c"),
          bl(0x15F8, syms["bp_display_segment"]) + bytes.fromhex("c0 46 c0 46"))

    # Startup splash text (used by RunStartupSequence and EnterRxMode):
    # 'AyrA' -> 'Jurr' (7 segments cannot show a capital R).
    # Font: 'U' = lowercase u, 'W' = capital U.
    patch(0x410B, b":YR:", b"JURR")

    assert all(b == 0xFF for b in img[LDROM_INFO:]), "LDROM info slot touched"
    PATCHED.write_bytes(img)

    # 3. the 512-byte pages that differ from the original, for flash/flash.sh
    for old in FLASH_DIR.glob("page_*.bin"):
        old.unlink()
    pages = sorted({a // PAGE * PAGE for a in range(len(img)) if img[a] != orig[a]})
    for a in pages:
        (FLASH_DIR / f"page_{a:05x}.bin").write_bytes(img[a:a + PAGE])
    print(f"\npatch code 0x{PATCH_BASE:04X}-0x{end - 1:04X} ({len(code)} bytes)")
    for name in ("bp_init", "bp_copy_outputs", "bp_tick_5ms", "bp_display_segment"):
        print(f"  {name:20s} 0x{syms[name]:04X}")
    print(f"{PATCHED.name}: sha256 {hashlib.sha256(img).hexdigest()}")
    print("flash pages: " + ", ".join(f"0x{a:04X}" for a in pages))


if __name__ == "__main__":
    main()
