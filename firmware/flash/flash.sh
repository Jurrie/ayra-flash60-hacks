#!/bin/sh
# Write firmware/aprom_patched.bin to a unit over SWD (Bus Pirate + OpenOCD).
# Only the 512-byte pages that differ from aprom_original.bin are written:
# patch/build.py generates them as page_<address>.bin in this folder.
# Pages go from the highest address down, so the new code (0x4600 and up) is
# in place before the hooks in the stock code point to it: an interrupted
# flash never leaves a hook pointing at missing code.
# Works on a unit with the stock firmware or any earlier build of this patch.
# Bus Pirate on /dev/ttyUSB0; fixture OFF mains (the Bus Pirate supplies 3.3 V).
set -e
cd "$(dirname "$0")"
pages=$(ls page_*.bin 2>/dev/null | sort -r)
[ -n "$pages" ] || { echo "no page_*.bin: run python3 firmware/patch/build.py first" >&2; exit 1; }
args=""
for p in $pages; do
  a=${p#page_}; a=${a%.bin}
  args="$args -c \"flash write_image erase $p 0x$a bin\" -c \"verify_image $p 0x$a bin\""
done
eval openocd -f interface/buspirate.cfg -c \"buspirate port /dev/ttyUSB0\" \
  -c \"buspirate vreg 1\" -c \"transport select swd\" -f target/numicro.cfg \
  -c init -c halt $args -c \"reset run\" -c shutdown
