#!/usr/bin/env python3
"""Parse register definitions from the M0517LBN TRM text.

Input: text made with `pdftotext -raw <TRM.pdf> trm_raw.txt`.
Output: JSON {address: {name, access, reset, desc, fields: [...], reserved: [...]}}

Usage: trm_parse.py trm_raw.txt out.json
"""
import json
import re
import sys

BASES = {
    "GCR_BA": [0x50000000], "CLK_BA": [0x50000200], "CLK_BA_": [0x50000200],
    "INT_BA": [0x50000300], "GP_BA": [0x50004000], "FMC_BA": [0x5000C000],
    "EBI_CTL_BA": [0x50010000], "SCS_BA": [0xE000E000],
    "TMR_BA01": [0x40010000], "TMR_BA23": [0x40110000],
    "PWMA_BA": [0x40040000], "PWMB_BA": [0x40140000],
    "UART0_BA": [0x40050000], "UART1_BA": [0x40150000],
    "I2C_BA": [0x40020000], "ADC_BA": [0x400E0000], "CMP_BA": [0x400D0000],
    "WDT_BA": [0x40004000], "SPI0_BA": [0x40030000], "SPI1_BA": [0x40034000],
    "SPIx_BA": [0x40030000, 0x40034000],
}
NAME = r"[A-Z][A-Z0-9_]*[A-Z0-9]"
hdr_named = re.compile(rf"^({NAME})\s+([A-Za-z0-9_]*BA[A-Za-z0-9_]*)\s*\+\s*(0x[0-9A-Fa-f_]+)\s+(R/WC|R/W|R|W)(?:\s+(.*))?$")
hdr_bare = re.compile(r"^([A-Za-z0-9_]*BA[A-Za-z0-9_]*)\s*\+\s*(0x[0-9A-Fa-f_]+)(?:\s+(R/WC|R/W|R|W)(?:\s+(.*))?)?$")
access_line = re.compile(r"^(R/WC|R/W|R|W)\s+(.*)$")
step_line = re.compile(r"^\+\s*0x([0-9A-Fa-f]+)\s*\*\s*n$")
lone = re.compile(rf"^({NAME}|[A-Z][A-Z0-9_]*\dn_[A-Z0-9_]*[A-Z0-9])$")  # also P0n_PDIO
heading = re.compile(r"\(([A-Za-z][A-Za-z0-9_\- ]*)\)\s*$")
field = re.compile(r"^\[([0-9n+ ]+)(?::([0-9n+ ]+))?\]\s+(\S+)\s*(.*)$")
reset_re = re.compile(r"(0x[0-9A-Fa-fXx_]{4,}|Undefined)")


def detect_bases(lines):
    """Add base addresses defined in the document itself ("UART0_BA = 0x4005_0000")."""
    found = {}
    for l in lines:
        m = re.match(r"^([A-Za-z0-9_]+_BA)\s*=\s*(0x[0-9A-Fa-f_]+)", l.strip())
        if m:
            found[m.group(1)] = [int(m.group(2).replace("_", ""), 16)]
    for name, addrs in list(found.items()):
        # UART0_BA + UART1_BA -> UARTx_BA
        m = re.match(r"^(.*?)(\d)(_BA)$", name)
        if m:
            found.setdefault(m.group(1) + "x" + m.group(3), [])
            found[m.group(1) + "x" + m.group(3)] += addrs
    for k, v in found.items():
        BASES.setdefault(k, sorted(set(v)))


def main(src, dst):
    lines = [re.sub(r"\+\s*0x\s+", "+0x", l.rstrip()) for l in open(src, errors="replace")]
    detect_bases(lines)
    regs = {}
    group = []          # addresses the next field table applies to
    in_fields = False
    pending = None      # last lone register name
    for i, line in enumerate(lines):
        s = line.strip()
        if s.startswith("Register Offset R/W Description"):
            group, in_fields, pending = [], False, None
            continue
        m = hdr_named.match(s)
        if m:
            name, base, off, acc, rest = m.groups()
        else:
            m = hdr_bare.match(s)
            if m:
                base, off, acc, rest = m.groups()
                name = pending
            else:
                lm = lone.match(s)
                if lm:
                    pending = lm.group(1)
                f = field.match(s)
                if f and group:
                    in_fields = True
                    hi_e = f.group(1).replace(" ", ""); lo_e = (f.group(2) or f.group(1)).replace(" ", "")
                    raw_name = f.group(3)
                    desc = f.group(4).strip()
                    if not desc or desc.lower() == raw_name.lower():
                        nxt = lines[i + 1].strip() if i + 1 < len(lines) else ""
                        desc = "" if field.match(nxt) else nxt
                    if "n" in hi_e:   # per-pin pattern like [2n+1:2n] PMDn or [n] DOUT[n]
                        inst = []
                        for n in range(8):
                            ev = lambda e: eval(re.sub(r"(\d)n", r"\1*n", e), {"n": n})
                            nm = re.sub(r"\[n\]$|n$", str(n), raw_name)
                            inst.append((ev(hi_e), ev(lo_e), nm))
                    else:
                        inst = [(int(hi_e), int(lo_e), raw_name)]
                    for hi, lo, nm in inst:
                        fname = re.sub(r"\[.*$", "", nm).upper()
                        for a in group:
                            r = regs[a]
                            if fname.startswith("RESERVE"):
                                r["reserved"].append([lo, hi - lo + 1])
                            else:
                                r["fields"].append({"name": fname, "lsb": lo, "width": hi - lo + 1, "desc": desc[:200]})
                continue
        if base not in BASES or not name:
            continue
        rest = rest or ""
        names_offs = [(name, int(off.replace("_", ""), 16))]
        j = i + 1
        if j < len(lines):
            sm = step_line.match(lines[j].strip())
            if sm:   # "GP_BA+0x200" / "+ 0x04 * n" with name like P0n_PDIO
                step = int(sm.group(1), 16)
                base_off = names_offs[0][1]
                names_offs = [(re.sub(r"n(?=_)|n$", str(k), name, count=1), base_off + step * k) for k in range(8)]
                j += 1
        if acc is None:   # access/description/reset on a following line
            for k in range(j, min(j + 4, len(lines))):
                am = access_line.match(lines[k].strip())
                if am:
                    acc, rest = am.group(1), am.group(2)
                    break
        if not rest.strip():  # description/reset on the next line(s)
            for k in range(i + 1, min(i + 5, len(lines))):
                if reset_re.search(lines[k]):
                    rest = " ".join(l.strip() for l in lines[i + 1:k + 1])
                    break
        if in_fields:
            group, in_fields = [], False
        rs = reset_re.findall(rest)
        reset = rs[-1].replace("_", "") if rs else None
        desc = reset_re.sub("", rest).strip()
        desc = re.sub(r"NuMicro M0517LBN.*$", "", desc).strip()
        for (name, offv), b in [(no, b) for no in names_offs for b in BASES[base]]:
            a = b + offv
            r = regs.setdefault(a, {"name": name, "access": acc, "reset": reset, "desc": desc,
                                    "fields": [], "reserved": []})
            # The register maps come before the detail sections; the detail table wins for fields.
            if r["fields"] and a not in group:
                r["fields"], r["reserved"] = [], []
            if reset and not r["reset"]:
                r["reset"] = reset
            if a not in group:
                group.append(a)
    # De-duplicate fields (multi-instance tables can repeat).
    for r in regs.values():
        seen, out = set(), []
        for f in r["fields"]:
            k = (f["name"], f["lsb"], f["width"])
            if k not in seen:
                seen.add(k); out.append(f)
        r["fields"] = out
    json.dump({f"0x{a:08X}": r for a, r in sorted(regs.items())}, open(dst, "w"), indent=1)
    nf = sum(1 for r in regs.values() if r["fields"])
    print(f"{len(regs)} registers, {nf} with bit fields")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
