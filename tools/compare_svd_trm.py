#!/usr/bin/env python3
"""Compare an SVD file with register tables parsed from a TRM (tools/trm_parse.py). Read-only.

Usage: compare_svd_trm.py <file.svd> <trm_regs.json> [<trm_raw.txt>]

With trm_raw.txt, every SVD-only register/field name is also searched in the whole TRM text.
Prints a Markdown report to stdout.
"""
import json
import re
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict

svd_file, trm_file = sys.argv[1], sys.argv[2]
raw = open(sys.argv[3], errors="replace").read() if len(sys.argv) > 3 else None
trm = {int(a, 16): r for a, r in json.load(open(trm_file)).items()}


def num(s):
    return int(s.strip(), 0)


def field_pos(f):
    if f.find("bitOffset") is not None:
        return num(f.findtext("bitOffset")), num(f.findtext("bitWidth"))
    if f.find("lsb") is not None:
        lo, hi = num(f.findtext("lsb")), num(f.findtext("msb"))
        return lo, hi - lo + 1
    hi, lo = [int(x) for x in f.findtext("bitRange").strip("[]").split(":")]
    return lo, hi - lo + 1


def tiles(r):
    cov = [0] * 32
    for lo, w in [(f["lsb"], f["width"]) for f in r["fields"]] + [tuple(x) for x in r["reserved"]]:
        for b in range(lo, min(32, lo + w)):
            cov[b] += 1
    return all(c == 1 for c in cov)


def in_text(name):
    if raw is None:
        return None
    return re.search(rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])", raw) is not None


root = ET.parse(svd_file).getroot()
pers = {p.findtext("name"): p for p in root.iter("peripheral")}
svd = {}
for pn, p in pers.items():
    base = num(p.findtext("baseAddress"))
    src_p = p
    while src_p.find("registers") is None and src_p.get("derivedFrom"):
        src_p = pers[src_p.get("derivedFrom")]   # peripheral-level derivedFrom (GP1 -> GP0 etc.)
    regs = src_p.find("registers")
    if regs is None:
        continue
    byname = {r.findtext("name"): r for r in regs.findall("register")}
    for r in regs.findall("register"):
        src = r
        while src.get("derivedFrom") and src.find("fields") is None:
            src = byname[src.get("derivedFrom")]
        fields = [(f.findtext("name"), *field_pos(f)) for f in (src.find("fields").findall("field") if src.find("fields") is not None else [])]
        rv = r.findtext("resetValue") or src.findtext("resetValue")
        svd[base + num(r.findtext("addressOffset"))] = (pn, r.findtext("name"), fields, rv)

out = defaultdict(list)
for a in sorted(set(svd) | set(trm)):
    if a not in trm:
        pn, rn, _, _ = svd[a]
        found = in_text(rn)
        out["svd_only_reg"].append(f"{pn}.{rn} (0x{a:08X})" + ("" if found is None else f" - name in TRM text: {'yes' if found else 'NO'}"))
        continue
    if a not in svd:
        out["trm_only_reg"].append(f"{trm[a]['name']} (0x{a:08X})")
        continue
    pn, rn, fields, rv = svd[a]
    t = trm[a]
    label = f"{pn}.{rn}"
    if t["name"].upper() != rn.upper():
        out["reg_renamed"].append(f"{label}: TRM {t['name']}")
    if t["reset"] and t["reset"].lower() != "undefined" and rv is not None:
        h = t["reset"][2:].upper()
        if len(h) == 8:
            mask = int("".join("0" if c == "X" else "F" for c in h), 16)
            val = int(h.replace("X", "0"), 16)
            if num(rv) & mask != val & mask:
                out["reset"].append(f"{label}: TRM {t['reset']}, SVD {rv}")
    if not t["fields"] or not tiles(t):
        out["unverified"].append(label)
        continue
    reserved = set()
    for lo, w in t["reserved"]:
        reserved.update(range(lo, lo + w))
    tpos = {(f["lsb"], f["width"]): f["name"] for f in t["fields"]}
    tbits = {k: set(range(k[0], k[0] + k[1])) for k in tpos}
    ok = True
    for fname, lo, w in fields:
        bits = set(range(lo, lo + w))
        if (lo, w) in tpos:
            continue
        if bits <= reserved:
            found = in_text(fname)
            out["svd_field_in_reserved"].append(f"{label}.{fname} bits {lo}+{w}" + ("" if found is None else f" - name in TRM text: {'yes' if found else 'NO'}"))
            ok = False
            continue
        inside = [k for k, b in tbits.items() if b <= bits]
        partial = [k for k, b in tbits.items() if b & bits and not b <= bits]
        if inside and not partial and set().union(*(tbits[k] for k in inside)) == bits - reserved:
            extra = "" if set().union(*(tbits[k] for k in inside)) == bits else " (SVD field also covers TRM-reserved bits)"
            out["split"].append(f"{label}.{fname} = TRM " + ", ".join(tpos[k] for k in sorted(inside)) + extra)
            if extra:
                ok = False
            continue
        if len(partial) == 1 and not inside and bits <= tbits[partial[0]]:
            continue  # SVD finer than TRM
        out["conflict"].append(f"{label}.{fname} bits {lo}+{w}")
        ok = False
    covered = set()
    for _, lo, w in fields:
        covered.update(range(lo, lo + w))
    for k, n in tpos.items():
        if not tbits[k] & covered:
            out["trm_field_missing"].append(f"{label}.{n} bits {k[0]}+{k[1]}")
            ok = False
    if ok:
        out["verified"].append(label)

titles = [
    ("svd_only_reg", "Registers in SVD, not in TRM register tables"),
    ("trm_only_reg", "Registers in TRM, not in SVD"),
    ("svd_field_in_reserved", "SVD fields in bits the TRM marks reserved"),
    ("trm_field_missing", "TRM fields missing in SVD"),
    ("conflict", "SVD fields conflicting with TRM fields"),
    ("split", "SVD field = several TRM fields (same bits, grouped differently)"),
    ("reset", "Reset values differ"),
    ("reg_renamed", "Register name differs"),
    ("unverified", "Registers whose TRM bit table could not be parsed (not compared)"),
    ("verified", "Registers whose bit fields fully match"),
]
print(f"# {svd_file} vs {trm_file}\n")
print("| Category | Count |\n|---|---|")
for k, t in titles:
    print(f"| {t} | {len(out[k])} |")
for k, t in titles:
    if k == "verified":
        continue
    print(f"\n## {t} ({len(out[k])})\n")
    for line in out[k]:
        print(f"- {line}")
