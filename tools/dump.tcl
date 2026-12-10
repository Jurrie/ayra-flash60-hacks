# OpenOCD helper procs for dumping a NuMicro M0517LBN (M051 series).
# Load with:  -f tools/dump.tcl   (after target/numicro.cfg)
# All read-only: only ISP *read* commands are issued; flash is never erased or written.

# --- Low-level ISP access via the FMC registers ------------------------------
set FMC_ISPCON 0x5000C000
set FMC_ISPADR 0x5000C004
set FMC_ISPDAT 0x5000C008
set FMC_ISPCMD 0x5000C00C
set FMC_ISPTRG 0x5000C010

proc rd32 {addr} {
	return [lindex [read_memory $addr 32 1] 0]
}

# Read-modify-write: set bits in $set, clear bits in $clr.
proc rmw32 {addr set clr} {
	set v [rd32 $addr]
	mww $addr [expr {($v & ~$clr) | $set}]
}

proc isp_enable {} {
	# Unlock protected registers, enable ISP clock and ISP function.
	mww 0x50000100 0x59
	mww 0x50000100 0x16
	mww 0x50000100 0x88
	rmw32 0x50000204 0x4 0          ;# AHBCLK.ISP_EN
	rmw32 $::FMC_ISPCON 0x1 0       ;# ISPCON.ISPEN
}

# Run one ISP command, return ISPDAT.
proc isp_cmd {cmd addr} {
	mww $::FMC_ISPCMD $cmd
	mww $::FMC_ISPADR $addr
	mww $::FMC_ISPTRG 1
	set n 0
	while {[expr {[rd32 $::FMC_ISPTRG] & 1}]} {
		incr n
		if {$n > 100} { error "ISP timeout at $addr" }
	}
	if {[expr {[rd32 $::FMC_ISPCON] & 0x40}]} {
		rmw32 $::FMC_ISPCON 0x40 0   ;# clear ISPFF
		error [format "ISP fail flag at 0x%08x" $addr]
	}
	return [rd32 $::FMC_ISPDAT]
}

# Print a line "ISP <label> <addr> <value>" so a script can parse the log.
proc isp_print {label cmd addr} {
	set v [isp_cmd $cmd $addr]
	echo [format "ISP %s 0x%08x 0x%08x" $label $addr $v]
}

# Read a flash range via ISP (works for LDROM, which is not memory-mapped).
proc isp_dump_range {label start size} {
	for {set a $start} {$a < $start + $size} {incr a 4} {
		isp_print $label 0x00 $a
	}
}

proc dump_ids {} {
	isp_enable
	isp_print COMPANY_ID 0x0B 0
	isp_print DEVICE_ID  0x0C 0
	isp_print UID 0x04 0x0
	isp_print UID 0x04 0x4
	isp_print UID 0x04 0x8
	isp_print CONFIG 0x00 0x00300000
	isp_print CONFIG 0x00 0x00300004
	echo [format "REG PDID 0x%08x" [rd32 0x50000000]]
	echo [format "REG CPUID 0x%08x" [rd32 0xE000ED00]]
}

# Dump a memory range to a file, without aborting the whole run on error.
proc try_dump {file addr size} {
	if {[catch {dump_image $file $addr $size} err]} {
		echo "DUMPFAIL $file $err"
	} else {
		echo "DUMPOK $file"
	}
}

# Snapshot of the peripheral registers: shows how the firmware set up pins,
# clocks, UART (DMX), PWM, timers, I2C (EEPROM) etc.
proc dump_periph {dir} {
	file mkdir $dir
	try_dump $dir/gcr.bin    0x50000000 0x200
	try_dump $dir/clk.bin    0x50000200 0x40
	try_dump $dir/int.bin    0x50000300 0x80
	try_dump $dir/gpio.bin   0x50004000 0x140
	try_dump $dir/gpio_dbnce.bin 0x50004180 0x4
	try_dump $dir/fmc.bin    0x5000C000 0x20
	try_dump $dir/wdt.bin    0x40004000 0x8
	try_dump $dir/tmr01.bin  0x40010000 0x40
	try_dump $dir/i2c0.bin   0x40020000 0x40
	try_dump $dir/spi0.bin   0x40030000 0x40
	try_dump $dir/spi1.bin   0x40034000 0x40
	try_dump $dir/pwma.bin   0x40040000 0x80
	try_dump $dir/uart0.bin  0x40050004 0x2C
	try_dump $dir/acmp01.bin 0x400D0000 0xC
	try_dump $dir/adc.bin    0x400E0000 0x40
	try_dump $dir/tmr23.bin  0x40110000 0x40
	try_dump $dir/i2c1.bin   0x40120000 0x40
	try_dump $dir/pwmb.bin   0x40140000 0x80
	try_dump $dir/uart1.bin  0x40150004 0x2C
	try_dump $dir/acmp23.bin 0x401D0000 0xC
	try_dump $dir/scb.bin    0xE000ED00 0x40
	try_dump $dir/nvic.bin   0xE000E100 0x4
}

proc dump_coreregs {} {
	set ok 0
	foreach r {r0 r1 r2 r3 r4 r5 r6 r7 r8 r9 r10 r11 r12 sp lr pc xPSR msp psp primask control} {
		if {![catch {set v [get_reg -force $r]}]} {
			echo "COREREG $r [dict get $v $r]"
			set ok 1
		}
	}
	if {!$ok} { catch {reg} }
}

# Full dump into directory $dir.
#   $with_flash: 1 = also dump APROM, data flash and LDROM.
proc dump_all {dir with_flash} {
	file mkdir $dir
	halt
	echo "=== as found (halted) ==="
	dump_coreregs
	try_dump $dir/sram_asfound.bin 0x20000000 0x1000
	dump_periph $dir/periph_asfound
	dump_ids
	if {$with_flash} {
		try_dump $dir/aprom.bin     0x00000000 0x10000
		try_dump $dir/dataflash.bin 0x0001F000 0x1000
		isp_enable
		isp_dump_range LDROM 0x00100000 0x1000
	}
	echo "=== after reset, firmware running for 3 s ==="
	reset run
	sleep 3000
	halt
	dump_coreregs
	try_dump $dir/sram_running.bin 0x20000000 0x1000
	dump_periph $dir/periph_running
	echo "=== done ==="
}
