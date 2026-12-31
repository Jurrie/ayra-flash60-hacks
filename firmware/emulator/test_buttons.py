#!/usr/bin/env python3
"""Emulator tests for the button patch (see ../BUTTON_PATCH_SPEC.md).

Usage: python3 -I test_buttons.py            (from any directory)

Needs firmware/aprom_original.bin (your own dump, see the README) and
firmware/aprom_patched.bin (made by patch/build.py); neither is in Git.

The EEPROM is seeded with the settings read from unit 1 (stand-alone auto
mode, d-99, F-50). Each test boots a fresh emulated fixture.
"""
import sys
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from fixture import Fixture, KEY_MODE, KEY_UP, KEY_DOWN  # noqa: E402

FW = HERE.parent
for _name, _hint in (("aprom_original.bin", "dump your unit's APROM, see the README"),
                     ("aprom_patched.bin", "run: python3 firmware/patch/build.py")):
    if not (FW / _name).exists():
        sys.exit(f"SKIPPED: firmware/{_name} not found ({_hint})")
ORIGINAL = (FW / "aprom_original.bin").read_bytes()
PATCHED = (FW / "aprom_patched.bin").read_bytes()

# AT24C02 settings 0x00-0x41 as read from unit 1 (the firmware keeps a copy in
# SRAM at 0x200000D4): stand-alone auto mode, d-99, F-50, DMX address 141.
EEPROM = bytes.fromhex(
    "00 00 00 00 00 00 42 40 40 40 40 40 40 40 40 40"
    "65 65 70 20 76 31 2e 30 31 40 40 40 40 40 40 40"
    "0f b1 07 3a 02 07 00 4e 00 00 00 00 00 00 01 00"
    "3c 3c ff ff ff 63 63 63 63 32 00 00 00 ff 02 ff"
    "8c 00")
assert len(EEPROM) == 0x42

EE_FLIP, EE_AUTO_MODE, EE_DIMMER, EE_SPEED, EE_RX_MODE = 0x2A, 0x2E, 0x35, 0x39, 0x3E
FULL = 5982            # brightness at d-99 (top of the stock PWM curve)
STARTUP_MS = 2000      # AyrA splash is over after ~1.6 s
STRB = "5trb"          # S and 5 look the same on 7 segments


def boot(fw=PATCHED, **ee):
    image = bytearray(EEPROM)
    for name, value in ee.items():
        image[globals()["EE_" + name.upper()]] = value
    f = Fixture(fw, bytes(image))
    f.run(STARTUP_MS)
    return f


def record(f, ms):
    """Run ms milliseconds; return per-0.5 ms (brightness, text) samples."""
    out = []
    for _ in range(int(ms * 2)):
        f.step()
        out.append((f.brightness, f.text()))
    return out


def flash_starts(samples):
    return [i / 2 for i in range(1, len(samples))
            if samples[i][0] > 0 and samples[i - 1][0] == 0]


def payloads(f, since):
    return [tuple(p) for _, p in f.frames(since)]


# --- tests ------------------------------------------------------------------

def test_no_buttons_identical_to_original():
    """Without any button the patched firmware behaves exactly like the original."""
    a, b = boot(ORIGINAL), boot(PATCHED)
    ra, rb = record(a, 5000), record(b, 5000)
    assert ra == rb, "brightness/display differ from original"
    assert a.tx == b.tx, "bytes sent to slaves differ from original"
    assert a.eeprom == b.eeprom


def test_blinder_button():
    f = boot()
    t0 = f.time_ms
    f.ext_blinder = True
    s = record(f, 1000)
    assert s[100][1] == "bLnd", s[100][1]                 # 50 ms after press
    assert all(b == FULL for b, _ in s[200:]), "not steady at full"
    assert set(payloads(f, t0 + 100)) == {(255, 255, 255)}, set(payloads(f, t0 + 100))
    f.ext_blinder = False
    t1 = f.time_ms
    s = record(f, 1000)
    assert s[100][1] == "F-50", s[100][1]
    assert {p[2] for p in payloads(f, t1 + 50)} <= {0, 255}
    assert any(b == 0 for b, _ in s[100:]), "LED did not return to the F-50 flashes"


def test_strobe_button_uses_f_and_d():
    f = boot()
    ref = flash_starts(record(boot(), 2000))
    f.ext_strobe = True
    t0 = f.time_ms
    s = record(f, 2000)
    starts = flash_starts(s)
    assert s[100][1] == STRB, s[100][1]
    assert starts and starts[0] <= 50, f"first flash too late: {starts[:1]}"
    assert abs((starts[1] - starts[0]) - (ref[1] - ref[0])) <= 1, (starts, ref)
    assert max(b for b, _ in s) == FULL
    effects = {p[2] for p in payloads(f, t0 + 50)}
    assert effects == {0, 255}, effects                    # slaves get the flashes
    assert {p[:2] for p in payloads(f, t0 + 50)} == {(255, 255)}


def test_both_buttons_blinder_wins():
    f = boot()
    f.ext_strobe = f.ext_blinder = True
    s = record(f, 500)
    assert s[-1][1] == "bLnd"
    assert all(b == FULL for b, _ in s[200:])


def test_debounce_ignores_short_glitch():
    f = boot()
    ref = record(boot(), 300)
    f.ext_blinder = True
    f.run(20)
    f.ext_blinder = False
    s = record(f, 280)
    assert [x[1] for x in s] == [x[1] for x in ref[40:]], "20 ms glitch changed display"
    assert all(t != "bLnd" for _, t in s)


def test_front_up_down_test_buttons():
    f = boot()
    f.key = KEY_UP
    s = record(f, 500)
    assert s[-1][1] == "bLnd" and s[-1][0] == FULL, s[-1]
    f.key = 0
    s = record(f, 200)
    assert s[-1][1] == "F-50", s[-1]
    f.key = KEY_DOWN
    s = record(f, 1000)
    assert s[-1][1] == STRB, s[-1]
    assert flash_starts(s), "DOWN did not strobe"
    f.key = 0
    s = record(f, 200)
    assert s[-1][1] == "F-50"
    assert f.eeprom == boot().eeprom, "test keys changed saved settings"


def test_f00_strobe_is_steady():
    f = boot(speed=0)
    f.ext_strobe = True
    s = record(f, 500)
    assert s[-1][1] == STRB
    assert all(b == FULL for b, _ in s[200:])


def test_dimmer_setting_used():
    f = boot(dimmer=50)
    f.ext_blinder = True
    record(f, 300)
    level = f.brightness
    assert 0 < level < FULL, level
    assert payloads(f, f.time_ms - 100)[-1] == (255, 50 * 255 // 99, 255)
    f2 = boot(dimmer=50, speed=0)          # stock F-00 at d-50 = same brightness
    record(f2, 300)
    assert f2.brightness == level, (f2.brightness, level)


def test_slave_mode_local_override():
    f = boot(rx_mode=1)
    for _ in range(40):                    # master says: dark
        f.send_master_frame(255, 0, 0)
        f.run(5)
    assert f.brightness == 0
    sent = len(f.tx)
    f.ext_blinder = True
    for _ in range(100):
        f.send_master_frame(255, 0, 0)
        f.run(5)
    assert f.brightness == FULL, f.brightness
    assert f.text() == "bLnd"
    assert len(f.tx) == sent, "slave transmitted"
    f.ext_blinder = False
    for _ in range(40):
        f.send_master_frame(255, 0, 0)
        f.run(5)
    assert f.brightness == 0


def test_dmx_mode_without_signal():
    f = boot(rx_mode=0)
    f.ext_strobe = True
    s = record(f, 1000)
    assert s[-1][1] == STRB
    assert flash_starts(s)
    assert len(f.tx) == 0, "DMX unit transmitted"


def test_buttons_ignored_during_startup():
    image = bytearray(EEPROM)
    f = Fixture(PATCHED, bytes(image))
    f.run(100)                              # released at power-on: armed
    f.ext_blinder = True
    s = record(f, 1400)
    assert all(b == 0 for b, _ in s), "light during startup"
    assert all(t == "Jurr" for _, t in s[100:]), {t for _, t in s[100:]}
    s = record(f, 1000)
    assert s[-1] == (FULL, "bLnd"), s[-1]


def test_line_low_at_power_on_is_ignored_until_released():
    """A mono plug in the stereo socket grounds the ring (blinder) from power-on."""
    f = Fixture(PATCHED, EEPROM)
    f.ext_blinder = True
    f.run(STARTUP_MS)
    s = record(f, 1000)
    assert all(t != "bLnd" for _, t in s), "stuck line was not ignored"
    ref = boot()
    assert [x[0] for x in s] == [x[0] for x in record(ref, 1000)], "output differs from no button"
    f.ext_strobe = True                     # the other line still works
    s = record(f, 300)
    assert s[-1][1] == STRB, s[-1]
    f.ext_strobe = False
    f.ext_blinder = False                   # plug removed: line seen high, now armed
    f.run(100)
    f.ext_blinder = True
    s = record(f, 300)
    assert s[-1] == (FULL, "bLnd"), s[-1]


def test_startup_text():
    a = Fixture(ORIGINAL, EEPROM)
    b = Fixture(PATCHED, EEPROM)
    a.run(500)
    b.run(500)
    assert a.text() == "AyrA", a.text()
    assert b.text() == "Jurr", b.text()


def test_flipped_display_text():
    f = boot(flip=1)
    f.ext_blinder = True
    record(f, 200)
    font_flipped = ORIGINAL[0x40D3:]
    expect = [font_flipped[c - 0x30] for c in (0x3D, 0x4E, 0x4C, 0x3B)]  # d n L b
    assert f.display[:4] == expect, (f.display[:4], expect)


def test_override_during_menu_edit():
    f = boot()
    f.key = KEY_MODE                        # select F page -> edit F value
    f.run(100)
    f.key = 0
    f.run(100)
    level = f.r8(0x200000B8)
    assert level == 2, f"menu level {level}"
    f.ext_blinder = True
    s = record(f, 500)
    assert s[-1] == (FULL, "bLnd"), s[-1]
    f.ext_blinder = False
    s = record(f, 1000)
    assert f.r8(0x200000B8) == 2, "edit screen was left"
    assert any(t == "F-50" for _, t in s), "edit display did not return"


def main():
    tests = [(n, fn) for n, fn in globals().items() if n.startswith("test_")]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"PASS  {name}")
        except Exception:  # noqa: BLE001
            failed += 1
            print(f"FAIL  {name}")
            traceback.print_exc(limit=1)
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
