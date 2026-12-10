#!/bin/sh
# Flash aprom_patched.bin onto a unit that still has the original firmware
# (or any earlier state of this patch): writes only the 5 pages that differ
# from aprom_original.bin. New code pages go first, hook pages last, so an
# interrupted flash never leaves a hook pointing at missing code.
# Bus Pirate on /dev/ttyUSB0; fixture OFF mains (Bus Pirate supplies 3.3 V).
# Regenerate the page files after a rebuild: see README in this folder.
set -e
cd "$(dirname "$0")"
args=""
for a in 04600 04800 04000 01400 00400; do
  args="$args -c \"flash write_image erase page_$a.bin 0x$a bin\" -c \"verify_image page_$a.bin 0x$a bin\""
done
eval openocd -f interface/buspirate.cfg -c \"buspirate port /dev/ttyUSB0\" \
  -c \"buspirate vreg 1\" -c \"transport select swd\" -f target/numicro.cfg \
  -c init -c halt $args -c \"reset run\" -c shutdown
