#!/usr/bin/env python3
"""Build an SVD for the Nuvoton M0517LBN from Nuvoton's M051BN SVD and the M0517LBN TRM.

Usage:
  make_m0517_svd.py <M051BN_v1.svd> <trm_regs.json> <out.svd> <report.md>

trm_regs.json comes from tools/trm_parse.py.

Rules (only changes that the TRM proves are made; everything else is marked TODO):
  * Blocks/registers that do not exist on the M0517 (TRM) are removed (explicit lists below).
  * MCU_IRQ (in the TRM, missing in the SVD) is added.
  * Interrupts (TRM table 5.2-2) and a <cpu> element are added.
  * Reset values and register access are taken from the TRM when it gives them.
  * Bit fields: a register is "verified" when its TRM bit table could be parsed completely
    (fields + reserved bits cover bits 0..31 exactly once). For verified registers:
      - SVD fields lying in TRM-reserved bits are removed,
      - TRM fields missing in the SVD are added,
      - SVD fields that conflict with TRM fields get a TODO.
    Registers whose TRM table could not be parsed keep the SVD fields and get a TODO.
"""
import copy
import json
import re
import sys
import xml.etree.ElementTree as ET

SRC_SVD, TRM_JSON, OUT_SVD, REPORT = sys.argv[1:5]

REMOVE_PERIPHERALS = ["HDIV", "WWDT", "I2C1", "ACMP23"]
REMOVE_REGISTERS = {
    "WDT": ["WTCRALT"], "I2C0": ["I2CWKUPCON", "I2CWKUPSTS"],
    "SPI0": ["SPI_FIFO_CTL", "SPI_STATUS"], "SPI1": ["SPI_FIFO_CTL", "SPI_STATUS"],
    "PWMA": ["TCON", "TSTATUS", "PSCR"], "PWMB": ["TCON", "TSTATUS", "PSCR"],
    "ADC": ["ADTDCR"], "FMC": ["ISPSTA"], "EBI": ["EBICON2"],
    # TRM register map lists these as "Reserved" on the M0517LBN:
    "INT": [f"IRQ{n}_SRC" for n in (16, 17, 19, 20, 21, 22, 23, 24, 26, 27, 30, 31)],
}
# Addresses where the TRM has two registers (read/write views); keep SVD access there.
SHARED_ADDR = {0x40050000, 0x40150000}

# TRM table 5.2-2 (System Interrupt Map): (peripheral, name, IRQ number, description)
INTERRUPTS = [
    ("GCR", "BOD_OUT", 0, "Brown-out low voltage detected interrupt"),
    ("WDT", "WDT_INT", 1, "Watchdog timer interrupt"),
    ("GP", "EINT0", 2, "External signal interrupt from P3.2 pin"),
    ("GP", "EINT1", 3, "External signal interrupt from P3.3 pin"),
    ("GP", "GP01_INT", 4, "External signal interrupt from P0[7:0] / P1[7:0]"),
    ("GP", "GP234_INT", 5, "External interrupt from P2[7:0]/P3[7:0]/P4[7:0], except P3.2 and P3.3"),
    ("PWMA", "PWMA_INT", 6, "PWM0, PWM1, PWM2 and PWM3 interrupt"),
    ("PWMB", "PWMB_INT", 7, "PWM4, PWM5, PWM6 and PWM7 interrupt"),
    ("TMR01", "TMR0_INT", 8, "Timer 0 interrupt"),
    ("TMR01", "TMR1_INT", 9, "Timer 1 interrupt"),
    ("TMR23", "TMR2_INT", 10, "Timer 2 interrupt"),
    ("TMR23", "TMR3_INT", 11, "Timer 3 interrupt"),
    ("UART0", "UART0_INT", 12, "UART0 interrupt"),
    ("UART1", "UART1_INT", 13, "UART1 interrupt"),
    ("SPI0", "SPI0_INT", 14, "SPI0 interrupt"),
    ("SPI1", "SPI1_INT", 15, "SPI1 interrupt"),
    ("I2C0", "I2C_INT", 18, "I2C interrupt"),
    ("ACMP01", "ACMP_INT", 25, "Analog comparator 0 or comparator 1 interrupt"),
    ("CLK", "PWRWU_INT", 28, "Clock controller interrupt for chip wake-up from power-down"),
    ("ADC", "ADC_INT", 29, "ADC interrupt"),
]

REG_ORDER = ["name", "displayName", "description", "alternateGroup", "alternateRegister",
             "addressOffset", "size", "access", "protection", "resetValue", "resetMask",
             "dataType", "modifiedWriteValues", "writeConstraint", "readAction", "fields"]
PER_ORDER = ["name", "version", "description", "alternatePeripheral", "groupName",
             "prependToName", "appendToName", "headerStructName", "disableCondition",
             "baseAddress", "size", "access", "protection", "resetValue", "resetMask",
             "addressBlock", "interrupt", "registers"]
FIELD_ORDER = ["name", "description", "bitOffset", "bitWidth", "lsb", "msb", "bitRange", "access",
               "modifiedWriteValues", "writeConstraint", "readAction", "enumeratedValues"]
ACCESS = {"R": "read-only", "W": "write-only", "R/W": "read-write"}

report = {"removed": [], "added": [], "reset": [], "access": [], "verified": [],
          "todo_regs": [], "todo_fields": [], "field_removed": [], "field_added": [],
          "field_renamed": [], "field_split": []}


def num(s):
    return int(s.strip(), 0)


def set_child(el, tag, text, order):
    """Set (or insert in schema order) a simple child element."""
    c = el.find(tag)
    if c is None:
        c = ET.Element(tag)
        pos = len(el)
        idx = order.index(tag)
        for i, ch in enumerate(list(el)):
            if isinstance(ch.tag, str) and ch.tag in order and order.index(ch.tag) > idx:
                pos = i
                break
        el.insert(pos, c)
    c.text = text
    return c


def insert_ordered(el, child, order):
    """Insert child element at its schema position."""
    idx = order.index(child.tag)
    pos = len(el)
    for i, ch in enumerate(list(el)):
        if isinstance(ch.tag, str) and ch.tag in order and order.index(ch.tag) > idx:
            pos = i
            break
    el.insert(pos, child)


def add_todo(el, text, order):
    d = el.find("description")
    old = (d.text or "").strip() if d is not None else ""
    if "TODO" in old and text in old:
        return
    set_child(el, "description", (old + " " if old else "") + "TODO: " + text, order)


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


tree = ET.parse(SRC_SVD, parser=ET.XMLParser(target=ET.TreeBuilder(insert_comments=True)))
root = tree.getroot()
trm = {int(a, 16): r for a, r in json.load(open(TRM_JSON)).items()}

# --- Device header -----------------------------------------------------------
root.find("name").text = "M0517LBN"
root.find("version").text = "0.1"
root.find("description").text = (
    "Nuvoton NuMicro M0517LBN. Derived from Nuvoton M051BN_v1.svd (NuMicro_DFP 1.3.26) and "
    "checked against the NuMicro M0517LBN Technical Reference Manual V1.0 (2012-09-20). "
    "Items marked TODO could not be verified against the TRM.")
cpu = ET.Element("cpu")
for tag, val in [("name", "CM0"), ("revision", "r0p0"), ("endian", "little"),
                 ("mpuPresent", "false"), ("fpuPresent", "false"),
                 ("nvicPrioBits", "2"), ("vendorSystickConfig", "false")]:
    ET.SubElement(cpu, tag).text = val
root.insert(list(root).index(root.find("description")) + 1, cpu)

peripherals = root.find("peripherals")
per_by_name = {p.findtext("name"): p for p in peripherals.findall("peripheral")}

# --- Remove peripherals and registers that the M0517 does not have ------------
for pn in REMOVE_PERIPHERALS:
    p = per_by_name.pop(pn, None)
    if p is not None:
        peripherals.remove(p)
        report["removed"].append(f"peripheral {pn}")

all_regs = {}  # absolute address -> (peripheral element, register element)
for pn, p in per_by_name.items():
    regs = p.find("registers")
    if regs is None:
        continue
    reg_by_name = {r.findtext("name"): r for r in regs.findall("register")}
    # Materialise register-level derivedFrom, so each register can be edited on its own.
    for r in regs.findall("register"):
        base_name = r.get("derivedFrom")
        if base_name:
            base = reg_by_name[base_name]
            for ch in base:
                if isinstance(ch.tag, str) and r.find(ch.tag) is None:
                    insert_ordered(r, copy.deepcopy(ch), REG_ORDER)
            del r.attrib["derivedFrom"]
    for rn in REMOVE_REGISTERS.get(pn, []):
        r = reg_by_name.get(rn)
        if r is not None:
            regs.remove(r)
            report["removed"].append(f"register {pn}.{rn}")
    base_addr = num(p.findtext("baseAddress"))
    for r in regs.findall("register"):
        all_regs[base_addr + num(r.findtext("addressOffset"))] = (p, r)

# --- Add MCU_IRQ -------------------------------------------------------------
intp = per_by_name["INT"].find("registers")
mcu = ET.SubElement(intp, "register")
for tag, val in [("name", "MCU_IRQ"), ("description", "MCU Interrupt Request Source Register (from M0517LBN TRM)"),
                 ("addressOffset", "0x84"), ("access", "read-write"),
                 ("resetValue", "0x00000000"), ("resetMask", "0xFFFFFFFF")]:
    ET.SubElement(mcu, tag).text = val
fl = ET.SubElement(ET.SubElement(mcu, "fields"), "field")
for tag, val in [("name", "MCU_IRQ"), ("description", "MCU IRQ Source Register"),
                 ("bitOffset", "0"), ("bitWidth", "32")]:
    ET.SubElement(fl, tag).text = val
all_regs[0x50000384] = (per_by_name["INT"], mcu)
report["added"].append("register INT.MCU_IRQ (0x50000384)")

# --- Interrupts --------------------------------------------------------------
for pn, name, irq, desc in INTERRUPTS:
    p = per_by_name[pn]
    it = ET.Element("interrupt")
    ET.SubElement(it, "name").text = name
    ET.SubElement(it, "description").text = desc
    ET.SubElement(it, "value").text = str(irq)
    pos = list(p).index(p.find("registers"))
    p.insert(pos, it)
report["added"].append(f"{len(INTERRUPTS)} interrupts (TRM table 5.2-2)")

# --- Per register: reset, access, fields --------------------------------------
for addr, (p, r) in sorted(all_regs.items()):
    pn, rn = p.findtext("name"), r.findtext("name")
    label = f"{pn}.{rn} (0x{addr:08X})"
    t = trm.get(addr)
    if t is None:
        add_todo(r, "register not found in the parsed M0517LBN TRM; copied from M051BN SVD.", REG_ORDER)
        report["todo_regs"].append(f"{label}: not found in parsed TRM")
        continue
    if r is mcu:
        report["verified"].append(label)
        continue
    # Reset value
    rv = t["reset"]
    if rv and rv.lower() != "undefined":
        hexpart = rv[2:].upper()
        if len(hexpart) == 8:
            value = int(re.sub("X", "0", hexpart), 16)
            mask = int("".join("0" if c == "X" else "F" for c in hexpart), 16)
            old_v = r.findtext("resetValue")
            if old_v is None or num(old_v) & mask != value & mask:
                report["reset"].append(f"{label}: {old_v} -> 0x{value:08X} (mask 0x{mask:08X})")
            set_child(r, "resetValue", f"0x{value:08X}", REG_ORDER)
            set_child(r, "resetMask", f"0x{mask:08X}", REG_ORDER)
    elif rv and rv.lower() == "undefined":
        set_child(r, "resetMask", "0x00000000", REG_ORDER)
    # Access
    if addr not in SHARED_ADDR and t["access"] in ACCESS:
        acc = ACCESS[t["access"]]
        old_a = r.findtext("access") or p.findtext("access") or root.findtext("access")
        if old_a != acc:
            report["access"].append(f"{label}: {old_a} -> {acc}")
            set_child(r, "access", acc, REG_ORDER)
    # Fields
    fields_el = r.find("fields")
    svd_fields = fields_el.findall("field") if fields_el is not None else []
    if not t["fields"] or not tiles(t):
        why = "no bit table found" if not t["fields"] else "bit table incomplete in text extraction"
        add_todo(r, "bit fields not verified against the M0517LBN TRM (copied from M051BN SVD).", REG_ORDER)
        report["todo_regs"].append(f"{label}: {why}")
        continue
    reserved_bits = set()
    for lo, w in t["reserved"]:
        reserved_bits.update(range(lo, lo + w))
    trm_by_pos = {(f["lsb"], f["width"]): f for f in t["fields"]}
    trm_bits = {k: set(range(k[0], k[0] + k[1])) for k in trm_by_pos}
    todo_here = False
    matched = set()          # TRM fields represented in the output
    replace = []             # (svd field, [TRM keys]) to replace by TRM fields
    svd_pos = [(f, field_pos(f)) for f in svd_fields]
    for f, (lo, w) in svd_pos:
        bits = set(range(lo, lo + w))
        fname = f.findtext("name")
        if bits <= reserved_bits:
            fields_el.remove(f)
            report["field_removed"].append(f"{label}.{fname} (bits {lo}+{w} are reserved in TRM)")
            continue
        if (lo, w) in trm_by_pos:
            tf = trm_by_pos[(lo, w)]
            matched.add((lo, w))
            if tf["name"].upper() != fname.upper():
                report["field_renamed"].append(f"{label}.{fname} = TRM {tf['name']}")
            continue
        inside = [k for k, b in trm_bits.items() if b <= bits]
        partial = [k for k, b in trm_bits.items() if b & bits and not b <= bits]
        if inside and not partial and set().union(*(trm_bits[k] for k in inside)) == bits - reserved_bits:
            # SVD field spans several TRM fields (plus maybe reserved bits): use the TRM fields.
            replace.append((f, inside))
            continue
        if len(partial) == 1 and not inside:
            k = partial[0]
            others = [set(range(a, a + b)) for g, (a, b) in svd_pos if set(range(a, a + b)) <= trm_bits[k]]
            if bits <= trm_bits[k] and set().union(*others) == trm_bits[k]:
                # SVD is finer than the TRM here (e.g. P0_ALT split into bits): keep SVD fields.
                matched.add(k)
                report["field_renamed"].append(f"{label}.{fname} is part of TRM {trm_by_pos[k]['name']} (SVD finer, kept)")
                continue
        add_todo(f, f"position/size differs from the M0517LBN TRM (bits {lo}+{w}); check the TRM.",
                 FIELD_ORDER)
        report["todo_fields"].append(f"{label}.{fname} bits {lo}+{w}")
        todo_here = True
    for f, keys in replace:
        pos = list(fields_el).index(f)
        fields_el.remove(f)
        for k in sorted(keys, reverse=True):
            tf = trm_by_pos[k]
            nf = ET.Element("field")
            ET.SubElement(nf, "name").text = tf["name"]
            ET.SubElement(nf, "description").text = tf["desc"] or tf["name"]
            ET.SubElement(nf, "bitOffset").text = str(k[0])
            ET.SubElement(nf, "bitWidth").text = str(k[1])
            fields_el.insert(pos, nf)
            matched.add(k)
        report["field_split"].append(f"{label}.{f.findtext('name')} -> " + ", ".join(trm_by_pos[k]["name"] for k in sorted(keys)))
    occupied = set()
    for f in (fields_el.findall("field") if fields_el is not None else []):
        lo, w = field_pos(f)
        occupied.update(range(lo, lo + w))
    for (lo, w), tf in sorted(trm_by_pos.items()):
        if (lo, w) in matched:
            continue
        if set(range(lo, lo + w)) & occupied:
            report["todo_fields"].append(f"{label}: TRM field {tf['name']} bits {lo}+{w} overlaps differing SVD field")
            todo_here = True
            continue
        if fields_el is None:
            fields_el = set_child(r, "fields", None, REG_ORDER)
        nf = ET.SubElement(fields_el, "field")
        ET.SubElement(nf, "name").text = tf["name"]
        ET.SubElement(nf, "description").text = (tf["desc"] or tf["name"]) + " (added from M0517LBN TRM)"
        ET.SubElement(nf, "bitOffset").text = str(lo)
        ET.SubElement(nf, "bitWidth").text = str(w)
        report["field_added"].append(f"{label}.{tf['name']} bits {lo}+{w}")
    if todo_here:
        add_todo(r, "some bit fields differ from the M0517LBN TRM; see field TODOs.", REG_ORDER)
    else:
        report["verified"].append(label)

# --- Schema hygiene: element order and empty <fields> (also wrong in the Nuvoton original) ---
def reorder(el, order):
    kids = [k for k in el if isinstance(k.tag, str)]
    others = [k for k in el if not isinstance(k.tag, str)]  # comments
    for k in list(el):
        el.remove(k)
    kids.sort(key=lambda k: order.index(k.tag) if k.tag in order else len(order))
    for k in others + kids:
        el.append(k)

for r in root.iter("register"):
    reorder(r, REG_ORDER)
    fe = r.find("fields")
    if fe is not None and not fe.findall("field"):
        r.remove(fe)
for f in root.iter("field"):
    reorder(f, FIELD_ORDER)

ET.indent(tree, space="  ")
tree.write(OUT_SVD, encoding="utf-8", xml_declaration=True)

with open(REPORT, "w") as fh:
    fh.write("# M0517LBN.svd generation report\n\n")
    fh.write(f"Registers in output: {len(all_regs)}; bit fields verified against the TRM: "
             f"{len(report['verified'])}; registers with TODO: {len(report['todo_regs']) + len({x.split(' bits')[0].split(':')[0] for x in report['todo_fields']})}\n\n")
    titles = {"removed": "Removed (not on M0517)", "added": "Added", "reset": "Reset value changed to TRM value",
              "access": "Access changed to TRM value", "field_removed": "Fields removed (reserved in TRM)",
              "field_added": "Fields added from TRM", "field_renamed": "Same bits, different name or finer split (SVD kept)",
              "field_split": "SVD field replaced by the TRM's separate fields",
              "todo_fields": "TODO: fields that differ from the TRM", "todo_regs": "TODO: registers with unverified bit fields",
              "verified": "Registers whose bit fields match the TRM"}
    for k, title in titles.items():
        fh.write(f"## {title} ({len(report[k])})\n\n")
        for line in report[k]:
            fh.write(f"- {line}\n")
        fh.write("\n")
print({k: len(v) for k, v in report.items()})
