# Flashing

`aprom_patched.bin` differs from `aprom_original.bin` in five 512-byte pages:
0x0400, 0x1400, 0x4000, 0x4600 and 0x4800. `page_*.bin` are those pages cut
from `aprom_patched.bin`; `flash.sh` writes and verifies them.

Regenerate the pages after a rebuild:

    python3 -I -c "p=open('aprom_patched.bin','rb').read()
    for a in (0x400,0x1400,0x4000,0x4600,0x4800): open('flash/page_%05x.bin'%a,'wb').write(p[a:a+512])"

(If a rebuild changes other pages, add them here and in `flash.sh`.)

Optional full read-back (about 13 minutes), then compare with `aprom_patched.bin`:

    openocd ... -c init -c halt -c "dump_image readback_aprom.bin 0x0 0x10000" -c shutdown

Current build: sha256
f0c35dd1cb25449507529a44619436f19b91a0ebe51e358f55d5af056519f26a.
The master unit still runs the previous build (sha256 0d132dc6…, without the
power-on rule for the external buttons).
