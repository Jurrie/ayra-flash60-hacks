/* Patch code goes in the free flash right after the stock firmware (which
 * ends at 0x45FF). 0xFFF8-0xFFFF must stay erased: the LDROM reads an
 * optional length/CRC there. Patch variables go in SRAM that the stock
 * firmware never uses (its stack top is 0x200005E0). */
MEMORY
{
    FLASH (rx)  : ORIGIN = 0x00004600, LENGTH = 0x00001000
    RAM   (rw)  : ORIGIN = 0x20000F00, LENGTH = 0x00000100
}

SECTIONS
{
    .text : {
        KEEP(*(.text.bp_init))
        *(.text*)
        *(.rodata*)
        . = ALIGN(4);
    } > FLASH

    .bp_bss (NOLOAD) : { *(.bp_bss) *(.bss*) *(COMMON) } > RAM

    /DISCARD/ : { *(.data*) *(.ARM.exidx*) *(.comment) }
}
