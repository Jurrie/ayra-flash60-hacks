"""Emulated Ayra Flash 60 control board (M0517LBN) for testing APROM images.

Runs the real firmware on Unicorn (Cortex-M0) with just enough peripheral
behaviour for the stock main loop:

* time: one call to step() is one 0.5 ms SysTick period of the super-loop
* front panel: 4 keys read through P3.3 per display column, 5-column display
  captured from the P0 writes of the display scan
* external pads: P1.5 (STROBE) and P1.6 (DIMMER), active low
* LED: PWMA channel 2 compare register -> brightness 0..6000
* RS-485 line (UART0): transmitted bytes with their 9th bit, received bytes
  injected through the UART interrupt handler
* EEPROM 24C02: EepromAccess() is replaced by a Python model
"""
import struct
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_MODE_MCLASS, UC_HOOK_CODE
from unicorn.arm_const import (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
                               UC_ARM_REG_R3, UC_ARM_REG_R12, UC_ARM_REG_SP,
                               UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_XPSR,
                               UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6,
                               UC_ARM_REG_R7, UC_ARM_REG_R8, UC_ARM_REG_R9,
                               UC_ARM_REG_R10, UC_ARM_REG_R11,
                               UC_CPU_ARM_CORTEX_M0)

# --- firmware addresses (stock APROM) ---------------------------------------
RESET = 0x169
LOOP_HEAD = 0x482          # main: BL ProcessReceivedFrame
LOOP_AFTER_RX = 0x486
UART0_ISR = 0x799
EEPROM_ACCESS = 0x2860
WAIT_EEPROM = 0x2880
ISR_RETURN = 0xFFF0        # erased flash used as a stop address
NEVER = 0xFFFFFFFE         # 'until' address that is never reached

G_TICK500US = 0x20000005
G_DISPLAY_COLUMN = 0x20000079

# --- peripherals --------------------------------------------------------------
P0_DOUT = 0x50004008
P1_DOUT = 0x50004048
P1_PIN = 0x50004050
P3_DOUT = 0x500040C8
P3_PIN = 0x500040D0
CLKSTATUS = 0x5000020C
UART0 = 0x40050000
UA_RBR_THR, UA_IER, UA_LCR, UA_FSR, UA_ISR = 0x00, 0x04, 0x0C, 0x18, 0x1C
PWMA_CMR2 = 0x40040028
ADC_ADDR0 = 0x400E0010
SYST_CVR = 0xE000E018

KEY_MODE, KEY_UP, KEY_DOWN, KEY_ENTER = 1, 2, 3, 4

SAVED_REGS = [UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
              UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7,
              UC_ARM_REG_R8, UC_ARM_REG_R9, UC_ARM_REG_R10, UC_ARM_REG_R11,
              UC_ARM_REG_R12, UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_XPSR]


class Fixture:
    def __init__(self, aprom: bytes, eeprom: bytes):
        assert len(aprom) == 0x10000
        self.uc = uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        uc.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_M0)
        uc.mem_map(0x00000000, 0x10000)
        uc.mem_write(0, aprom)
        uc.mem_map(0x20000000, 0x1000)
        # SRAM is not cleared at reset: fill with a pattern to catch reliance on zero
        uc.mem_write(0x20000000, bytes([0xA5]) * 0x1000)
        # GPIO Px_DOUT reset value is 0xFF (quasi-bidirectional pins pulled high)
        self.regs = {0x50004008 + 0x40 * n: 0xFF for n in range(5)}
        for base, size in ((0x40000000, 0x200000), (0x50000000, 0x200000),
                           (0xE000E000, 0x1000)):
            uc.mmio_map(base, size, self._mmio_read, base, self._mmio_write, base)

        self.eeprom = bytearray(eeprom.ljust(256, b"\xff"))
        self.time_ms = 0.0
        self.key = 0                     # front key held (KEY_*), 0 = none
        self.ext_strobe = False          # STROBE pad pulled low
        self.ext_blinder = False         # DIMMER pad pulled low
        self.display = [0] * 5           # last segments shown per column
        self.pwm_cmr = 0x1770
        self.tx = []                     # (byte, ninth_bit, time_ms)
        self.rx_queue = []               # (byte, ninth_bit)
        self.rx_current = None
        self.mic = 0

        uc.hook_add(UC_HOOK_CODE, self._hook_eeprom, begin=EEPROM_ACCESS, end=EEPROM_ACCESS)
        uc.hook_add(UC_HOOK_CODE, self._hook_return, begin=WAIT_EEPROM, end=WAIT_EEPROM)
        # Stop points. Unicorn's own 'until' is compiled into cached code
        # blocks, so it is unreliable when it changes between runs; these
        # hooks stop explicitly instead.
        self._stop_target = LOOP_HEAD
        for a in (LOOP_HEAD, LOOP_AFTER_RX, ISR_RETURN):
            uc.hook_add(UC_HOOK_CODE, self._hook_stop, begin=a, end=a)

        sp, = struct.unpack("<I", aprom[:4])
        uc.reg_write(UC_ARM_REG_SP, sp)
        self._run(RESET, LOOP_HEAD)

    # --- memory helpers ------------------------------------------------------
    def r8(self, addr):
        return self.uc.mem_read(addr, 1)[0]

    def w8(self, addr, val):
        self.uc.mem_write(addr, bytes([val & 0xFF]))

    # --- peripheral model ----------------------------------------------------
    def _mmio_read(self, uc, offset, size, base):
        addr = base + offset
        if addr == CLKSTATUS:
            return 0xFF
        if addr == P1_PIN:
            v = self.regs.get(P1_DOUT, 0xFF) & 0xFF
            if self.ext_strobe:
                v &= ~(1 << 5)
            if self.ext_blinder:
                v &= ~(1 << 6)
            return v
        if addr == P3_PIN:
            v = self.regs.get(P3_DOUT, 0xFF) & 0xFF | 0x08
            if self.key and self.key == self.r8(G_DISPLAY_COLUMN):
                v &= ~0x08
            return v
        if addr == UART0 + UA_RBR_THR:
            return self.rx_current[0] if self.rx_current else 0
        if addr == UART0 + UA_FSR:
            v = (1 << 28) | (1 << 22)                     # TE_FLAG, TX_EMPTY
            if self.rx_current and self.rx_current[1]:
                v |= 1 << 3                               # RS485_ADD_DETF
            return v
        if addr == UART0 + UA_ISR:
            ier = self.regs.get(UART0 + UA_IER, 0)
            v = 0
            if self.rx_current and ier & 1:
                v |= 0x101                                # RDA_IF + RDA_INT
            if ier & 2:
                v |= 0x202                                # THRE_IF + THRE_INT
            return v
        if addr == ADC_ADDR0:
            return (self.mic << 4) | (1 << 17)
        if addr == SYST_CVR:
            return int(self.time_ms * 1000) % 24000
        return self.regs.get(addr, 0)

    def _mmio_write(self, uc, offset, size, value, base):
        addr = base + offset
        self.regs[addr] = value
        if addr == P0_DOUT:
            cols = self.regs.get(P1_DOUT, 0) & 0x0F
            col = cols.bit_length() - 1 if cols else 4
            if value:  # 0 is written while switching columns and when blinking
                self.display[col] = value & 0xFF
        elif addr == PWMA_CMR2:
            self.pwm_cmr = value
        elif addr == UART0 + UA_RBR_THR:
            lcr = self.regs.get(UART0 + UA_LCR, 0)
            ninth = 1
            if lcr & 0x08 and lcr & 0x20:                 # stick parity
                ninth = 0 if lcr & 0x10 else 1
            self.tx.append((value & 0xFF, ninth, self.time_ms))

    # --- hooks -----------------------------------------------------------
    def _hook_eeprom(self, uc, address, size, _ud):
        addr = uc.reg_read(UC_ARM_REG_R0) & 0xFF
        buf = uc.reg_read(UC_ARM_REG_R1)
        read = uc.reg_read(UC_ARM_REG_R2)
        n = uc.reg_read(UC_ARM_REG_R3)
        if read:
            uc.mem_write(buf, bytes(self.eeprom[addr:addr + n]))
        else:
            data = uc.mem_read(buf, n)
            for i, b in enumerate(data):
                self.eeprom[(addr + i) & 0xFF] = b
        self._return_now(uc)

    def _hook_stop(self, uc, address, size, _ud):
        if address == self._stop_target:
            uc.emu_stop()

    def _run(self, start, stop):
        self._stop_target = stop
        self.uc.emu_start(start | 1, NEVER, timeout=2_000_000)
        pc = self.uc.reg_read(UC_ARM_REG_PC)
        if pc != stop:
            raise RuntimeError(f"emulation stopped at 0x{pc:X}, expected 0x{stop:X}")

    def _hook_return(self, uc, address, size, _ud):
        self._return_now(uc)

    @staticmethod
    def _return_now(uc):
        uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

    # --- running -------------------------------------------------------------
    def _call(self, addr):
        saved = [self.uc.reg_read(r) for r in SAVED_REGS]
        self.uc.reg_write(UC_ARM_REG_SP, (saved[13] - 0x40) & ~7)
        self.uc.reg_write(UC_ARM_REG_LR, ISR_RETURN | 1)
        self._run(addr, ISR_RETURN)
        for r, v in zip(SAVED_REGS, saved):
            self.uc.reg_write(r, v)

    def step(self):
        """Advance 0.5 ms: one SysTick period of the main loop."""
        # bytes on the line: about 11 bytes per 0.5 ms at 250 kbaud
        for _ in range(11):
            if self.rx_queue:
                self.rx_current = self.rx_queue.pop(0)
                self._call(UART0_ISR)
                self.rx_current = None
            elif self.regs.get(UART0 + UA_IER, 0) & 2:
                self._call(UART0_ISR)
            else:
                break
        self._run(LOOP_HEAD, LOOP_AFTER_RX)
        self.w8(G_TICK500US, 1)
        self._run(LOOP_AFTER_RX, LOOP_HEAD)
        self.time_ms += 0.5

    def run(self, ms):
        for _ in range(int(ms * 2)):
            self.step()

    # --- observations ----------------------------------------------------
    @property
    def brightness(self):
        """LED drive 0..6000 (PWM compare is 6000 - value)."""
        return max(0, 0x1770 - self.pwm_cmr)

    def text(self):
        return decode_segments(self.display[:4])

    def frames(self, since_ms=0.0):
        """Master frames sent: list of (time_ms, [payload bytes])."""
        out, cur = [], None
        for b, ninth, t in self.tx:
            if ninth == 0:
                cur = [t, []]
                out.append(cur)
            elif cur is not None:
                cur[1].append(b)
        return [(t, p[1:]) for t, p in out if t >= since_ms and p[:1] == [0xA5]]

    def send_master_frame(self, level, dimmer, effect):
        self.rx_queue += [(0x5A, 0), (0xA5, 1), (level, 1), (dimmer, 1), (effect, 1)]


SEGMENT_FONT = {
    0x3F: "0", 0x06: "1", 0x5B: "2", 0x4F: "3", 0x66: "4", 0x6D: "5", 0x7D: "6",
    0x07: "7", 0x7F: "8", 0x6F: "9", 0x77: "A", 0x7C: "b", 0x39: "C", 0x5E: "d",
    0x79: "E", 0x71: "F", 0x00: " ", 0x38: "L", 0x54: "n", 0x5C: "o", 0x73: "P",
    0x50: "r", 0x78: "t", 0x1C: "u", 0x3E: "U", 0x6E: "y", 0x40: "-", 0x58: "c",
    0x74: "h", 0x37: "M", 0x67: "q", 0x1E: "J",
}


def decode_segments(segs):
    return "".join(SEGMENT_FONT.get(s & 0x7F, "?") for s in segs)
