# Button patch for the Ayra Flash 60 (master unit)

Firmware patch for the Nuvoton M0517LBN on board LED-FL132-M that adds two
external buttons (blinder and strobe), testable with the front UP/DOWN keys.
Only the master unit gets this patch; the slaves keep the stock firmware.

## Preparation

- `firmware/aprom_original.bin` is the read-only original APROM, read from
  the fixture itself (two identical dumps; SHA-256
  `ec222f1e59130c21c51bd56a625bc75bdbea943bd3612693e152cb0465aee466`). It is
  Ayra's code, so it is not in Git; see the README for how to read it.
- All patching happens on a copy; the original is never modified.
- Flashing over SWD (Bus Pirate + OpenOCD) is done last, on one unit only.

## Hardware inputs

| Pad | MCU pin | Function |
|---|---|---|
| STROBE middle | P1.5 | strobe button |
| DIMMER middle | P1.6 | blinder button |

- Each button connects the middle pad to the GND pad (active low).
- External circuit per button, at the board end: 2.2 kΩ pull-up from the 5 V pad
  to the cable, 1 kΩ series resistor from the cable to the middle pad.
- Software debounce: 35 ms (7 samples of 5 ms).
- **Power-on rule:** an external line only counts after it has been seen
  released (high) once since power-on. A line that is low from power-on is
  ignored until it goes high. This covers a mono plug left alone in the stereo
  socket, whose sleeve grounds the ring (blinder) line; see the README's
  hardware section. A plug inserted while the unit is on still takes effect.
  The front UP/DOWN keys are not affected.

## Behaviour

- **Momentary**: the override lasts only while a button is held.
- **Both held**: blinder wins.
- **Blinder**: steady light at the stand-alone `d-nn` dimmer level; `F` is ignored.
  It uses the firmware's existing automatic soft fade.
- **Strobe**: the stand-alone `d-nn` dimmer and `F-nn` speed. `F-00` stays
  steady, as in the stock firmware. Switches instantly.
- **Works in every mode**:
  - Stand-alone (auto or sound): the override is also sent to the slaves over
    the unchanged master/slave protocol on the DMX line.
  - Slave (`SLAU`) or DMX mode: the override affects this unit only.
- **Release**: the unit immediately returns to what it was doing.
- **No timeout** on holding a button.

## Display

- While a button is held: `bLnd` (blinder) or `Strb` (strobe), on the pressed
  unit only. A 7-segment display cannot show capital B, N or D.
- This also overrides the menu display. On release, the previous display or
  menu returns; nothing is saved or lost.

## Startup text

- The startup splash shows `Jurr` instead of `AyrA` (a capital R cannot be
  shown on 7 segments).

## Front-panel test buttons

The stock menu is a ring of mode pages (`F-nn` → `d-nn` → `SUnn` → `Annn` →
`SLAU` → `F-nn` …). Stepping to a page switches to that mode and saves it at
once, so a test page in the ring would always change the mode. Instead:

- On the normal display (menu level 1, not while editing a value), the front
  **UP** key acts as the blinder button and **DOWN** as the strobe button,
  while held. In the stock firmware these keys do nothing there.
- They behave exactly like the external buttons: same text, same output, also
  sent to the slaves. The external buttons keep working at the same time.
- While editing a value (F, d, SU, DMX address) UP/DOWN keep their stock
  function; only the external buttons override then.

## Known limitations

- While a value is being edited, its display blinks; an override text shown
  during editing blinks along.
- Only one front key can be read at a time (stock key scanner), so "UP and
  DOWN together" is not possible from the front panel.

## Out of scope (for now)

- A configurable fade-in/fade-out.
- Any change to the master/slave protocol.
- Patching the slave units.

## Implementation and testing

- `patch/buttons.c`: the patch code (C, about 1 KB at 0x4600 in free flash,
  variables at 0x20000F00 in unused SRAM).
- `patch/build.py`: compiles it with `arm-none-eabi-gcc` and writes
  `aprom_patched.bin`. It verifies the original's checksum and the exact bytes
  it replaces. Four places in the stock code are changed:
  - `main` 0x047C: `BL InitApplication` → `bp_init` (clears the patch variables);
  - `main` 0x049E: `BL CopyOutputCommands` → `bp_copy_outputs` (every 0.5 ms);
  - `main` 0x0502: `BL UpdateRunTimeCounters` → `bp_tick_5ms` (every 5 ms);
  - `ScanDisplayAndButtons` 0x15F8: segment load → `bp_display_segment`.
- The override is written into the command bytes and the slave payload after
  the stock code fills them, so releasing a button returns to the stock values
  at once. The text is overlaid in the display scan; the stock display buffer
  is never changed.
- `emulator/fixture.py` + `emulator/test_buttons.py`: the original and the
  patched firmware run in a Cortex-M0 emulator (Unicorn) with the board's
  keys, pads, display, LED PWM, RS-485 line and EEPROM modelled. Run
  `python3 -I emulator/test_buttons.py`.
