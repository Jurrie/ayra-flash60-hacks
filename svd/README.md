# SVD files for the Nuvoton M0517LBN

| File | What it is |
|---|---|
| **`M0517LBN.svd`** | **Use this one.** Generated for our chip, validates against the CMSIS-SVD schema. |
| `M0517LBN_report.md` | Every change made, and every TODO, register by register. |
| `M051BN_v1.svd` | Nuvoton original for the M0516LBN (NuMicro_DFP 1.3.26). Source of `M0517LBN.svd`. Does *not* validate against the CMSIS-SVD schema. |
| `M051BN_vs_M051BN-TRM.md` | Check of the Nuvoton SVD against its own manual (M051 BN/DN/DE TRM Rev 1.03). |
| `M051AN_v1.svd` | Older Nuvoton variant, for reference only. |
| `M051_Series_cmsis-svd-data.svd` | From github.com/cmsis-svd/cmsis-svd-data (v0.1, unchanged since 2015). Older M051 (AN) generation; not recommended, see `M051_Series_vs_M0517-TRM.md`. |
| `work/` | Intermediate files: TRM text (`pdftotext -raw`) and parsed register tables. |

Nuvoton's pack has no M0517LBN entry, so `M0517LBN.svd` is built from `M051BN_v1.svd` and
checked against `Datasheets/Nuvoton M0517LBN ARM microcontroller.pdf` (TRM V1.0, 2012-09-20).

## Regenerate

```
pdftotext -raw "Datasheets/Nuvoton M0517LBN ARM microcontroller.pdf" svd/work/trm_raw.txt
python3 tools/trm_parse.py svd/work/trm_raw.txt svd/work/trm_regs.json
python3 tools/make_m0517_svd.py svd/M051BN_v1.svd svd/work/trm_regs.json svd/M0517LBN.svd svd/M0517LBN_report.md
```

## What was changed (only where the TRM proves it)

- **Removed, not on the M0517:** blocks HDIV, WWDT, I2C1, ACMP23; registers `WDT.WTCRALT`,
  `I2C0.I2CWKUPCON/STS`, `SPIx.SPI_FIFO_CTL/SPI_STATUS`, `PWMx.TCON/TSTATUS/PSCR`, `ADC.ADTDCR`,
  `FMC.ISPSTA`, `EBI.EBICON2`, and `INT.IRQ16/17/19-24/26/27/30/31_SRC` (TRM: reserved).
- **Removed fields** (86) whose bits are reserved in the M0517 TRM, e.g. timer
  `TCSR.PERIODIC_SEL/TOUT_SEL/CAP_SRC/WAKE_EN/INTR_TRG_EN`, `TISR.TWF`, PWM `CHxPINV`,
  PWM duty interrupts `PWMDIEx/PWMDIFx`, SPI FIFO status bits, `CLKSEL1.SPI0_S/SPI1_S`,
  `ACMP_CRx.ACMPOINV`, clock/reset bits of the removed blocks.
- **Split** (46): where the SVD has one wide field and the TRM one field per pin/channel
  (e.g. `Px_PMD.PMDn` -> `PMD0..PMD7`, `Px_DOUT.DOUT` (16 bits!) -> `DOUT0..DOUT7`).
- **Added:** `INT.MCU_IRQ`; a `<cpu>` element (Cortex-M0 r0p0, 2 NVIC priority bits; r0p0 is
  confirmed by the chip's CPUID 0x410CC200); 20 interrupts from TRM table 5.2-2 (the Nuvoton
  file has none).
- **Reset values** (51) set from the TRM, with `resetMask` excluding bits the TRM marks X
  (e.g. `Px_PMD` = 0xFFFF, `Px_DOUT` = 0xFF, UART `FCR/MCR/MSR` = 0).
- Element order fixed so the file validates against the CMSIS-SVD schema.

## Verified vs TODO

- **213 registers verified:** the TRM bit table was parsed completely (fields + reserved bits
  cover 0..31 exactly once) and the SVD field positions now equal the TRM's exactly. This
  includes all GPIO port registers, all UART registers except `UA_ISR`, `CLKSEL1/2`, `APBCLK`,
  `AHBCLK`, `CLKDIV`, `Px_MFP`, `ISPCON`, timers, I2C, SPI (except `SPI1.SPI_SSR`), ADC (except
  `ADCMPR0/1`), WDT, `PWMx.PPR/CSR/PCR/CNRx/PIER/PIIR`.
- **108 registers marked `TODO`** in their description: their TRM bit table could not be parsed
  reliably, so the M051BN fields are kept unverified. Main groups: the 40 single-pin `Pxy_PDIO`
  registers, `INT.IRQx_SRC`, `PWMx.CMRx/PDRx/CCR0/CAPENR/POE`, `NVIC_IPRx`, `SHPR2/3`,
  `GCR.PDID/RSTSRC/IPRSTC2/PORCR/REGWRPROT`, `CLK.PWRCON/CLKSEL0/PLLCON`, `FMC.FATCON`,
  `UARTx.UA_ISR`, `ADC.ADCMPR0/1`, `GP.DBNCECON`, `SPI1.SPI_SSR`, `NMI_SEL`.
- Field **names** follow the Nuvoton SVD (common in code); where the TRM uses another name for
  the same bits this is listed in the report.
- Not checked: enumerated values and field descriptions copied from the M051BN SVD.

## Why the M051BN SVD has features the M0517 lacks

Checked against `Datasheets/Nuvoton M051BN ARM microcontroller (...).pdf` (M051 BN/DN/DE series
TRM Rev 1.03, 2015-04-13): the Nuvoton SVD matches that manual fully (375 registers in both;
299 with parsable bit tables match exactly, 0 conflicts). That manual covers three variants
(BN, DN, DE), and the SVD describes the **superset**. Everything removed for the M0517 is marked
"(M05xxDN/DE Only)" there (ACMPOINV: "DE Only"); see also its Table 1-1 difference list:
HDIV, IAP, WWDT, ACMP2/3, I2C1, SPI FIFO + PLL clock source, PWM-triggers-ADC, configurable I/O
mode after POR. So these were not SVD errors, but DN/DE features; the M0517LBN is a BN-type chip
and its TRM lacks them, consistently.

Open point: UART `FCR/MCR/MSR` reset values. M051 BN/DN/DE TRM and SVD: 0x101/0x200/0x110;
M0517 TRM: 0. `M0517LBN.svd` follows the M0517 TRM. Can be settled by reading UART1 on the chip
right after reset (its clock is off in the original firmware).
