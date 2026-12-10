#!/usr/bin/env python3
"""Convert an OpenOCD dump log into files.

Usage: log_to_files.py <openocd.log> <outdir>

Handles two log formats for ISP reads:
  ISP <label> 0x<addr> 0x<value>          (from tools/dump.tcl)
  Info : 0x<addr>: 0x<value>              (from 'numicro read_isp')
Writes <outdir>/ldrom.bin (if LDROM words present) and <outdir>/ids.txt.
"""
import re
import struct
import sys

log, outdir = sys.argv[1], sys.argv[2]
ldrom = {}
ids = []
for line in open(log, errors="replace"):
    m = re.match(r"ISP (\S+) 0x([0-9a-f]+) 0x([0-9a-f]+)", line)
    if m:
        label, addr, val = m.group(1), int(m.group(2), 16), int(m.group(3), 16)
        if label == "LDROM":
            ldrom[addr] = val
        else:
            ids.append(f"{label} 0x{addr:08x} 0x{val:08x}")
        continue
    m = re.match(r"Info : 0x([0-9a-f]+): 0x([0-9a-f]+)", line)
    if m:
        addr, val = int(m.group(1), 16), int(m.group(2), 16)
        if 0x100000 <= addr < 0x101000:
            ldrom[addr] = val
        continue
    if line.startswith(("REG ", "COREREG ", "DUMPFAIL", "===")):
        ids.append(line.rstrip())

if ldrom:
    missing = [a for a in range(0x100000, 0x101000, 4) if a not in ldrom]
    if missing:
        sys.exit(f"LDROM incomplete: {len(missing)} words missing, first 0x{missing[0]:08x}")
    with open(f"{outdir}/ldrom.bin", "wb") as f:
        for a in range(0x100000, 0x101000, 4):
            f.write(struct.pack("<I", ldrom[a]))
    print(f"wrote {outdir}/ldrom.bin")
with open(f"{outdir}/ids.txt", "w") as f:
    f.write("\n".join(ids) + "\n")
print(f"wrote {outdir}/ids.txt ({len(ids)} lines)")
