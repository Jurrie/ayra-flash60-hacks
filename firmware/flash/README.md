# Flashing

`python3 firmware/patch/build.py` writes the 512-byte pages in which
`aprom_patched.bin` differs from `aprom_original.bin` to this folder as
`page_<address>.bin` (currently 0x0400, 0x1400, 0x4000, 0x4600 and 0x4800).
`flash.sh` writes and verifies them, highest address first. The page files are
generated, so they are not in Git.

Optional full read-back (about 13 minutes), then compare with `aprom_patched.bin`:

    openocd ... -c init -c halt -c "dump_image readback_aprom.bin 0x0 0x10000" -c shutdown

See the main README for the wiring, the full commands and how to go back to
the stock firmware.
