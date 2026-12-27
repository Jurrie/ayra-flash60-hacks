/*
 * Button patch for the Ayra Flash 60 (M0517LBN, stock APROM).
 * See ../BUTTON_PATCH_SPEC.md for the behaviour.
 *
 * This code lives in the free flash after the stock firmware and is reached
 * through four small patches in the stock code (see build.py):
 *
 *   main 0x047C  BL InitApplication      -> bp_init
 *   main 0x049E  BL CopyOutputCommands   -> bp_copy_outputs   (every 0.5 ms)
 *   main 0x0502  BL UpdateRunTimeCounters-> bp_tick_5ms       (every 5 ms)
 *   scan 0x15F8  load display segment    -> bp_display_segment (every 2.5 ms)
 *
 * All addresses below are from the stock firmware (sha256 ec222f1e...).
 */
#include <stdint.h>

/* ---- stock firmware RAM ---------------------------------------------- */
#define U8(a) (*(volatile uint8_t *)(a))

#define g_rxMode            U8(0x2000004E) /* 0 DMX, 1 slave, 2 stand-alone, 7 update */
#define g_startupState      U8(0x20000039) /* 0 = normal operation */
#define g_menuLevel         U8(0x200000B8) /* 1 = normal display (page list) */
#define g_keyHeld           U8(0x20000070) /* front key scanner: a key is held */
#define g_keyId             U8(0x2000007A) /* which key: 1 MODE, 2 UP, 3 DOWN, 4 ENTER */
#define g_displayColumn     U8(0x20000079) /* column the scanner is about to drive */
#define g_displaySegs       ((volatile uint8_t *)0x20000073) /* 5 columns */
#define g_autoDimmer        U8(0x2000012F) /* d-nn, 0..99 */
#define g_autoSpeed         U8(0x20000130) /* F-nn, 0..99 */
#define g_outLevelA         U8(0x20000132)
#define g_outDimmer         U8(0x20000133)
#define g_outStrobeSpeed    U8(0x20000134)
#define g_cmdLevelA         U8(0x20000135)
#define g_cmdDimmer         U8(0x20000136)
#define g_cmdEffect         U8(0x20000137)
#define g_txPayload         ((volatile uint8_t *)0x20000064) /* level, dimmer, effect */

/* stand-alone flash period table, indexed by F*20/99 (5 ms ticks) */
#define g_autoSpeedTable    ((const uint8_t *)0x00004540)

/* P1 pin register (GPIO base 0x50004000, port 1 at +0x40, PIN at +0x10) */
#define P1_PIN              (*(volatile uint32_t *)0x50004050)
#define PIN_STROBE          (1u << 5) /* STROBE pad, P1.5 */
#define PIN_BLINDER         (1u << 6) /* DIMMER pad, P1.6 */

/* ---- stock firmware functions (Thumb, so address | 1) ----------------- */
typedef void (*fn_void)(void);
typedef void (*fn_text)(const uint8_t *text);
#define InitApplication       ((fn_void)0x00000257)
#define CopyOutputCommands    ((fn_void)0x000031F3)
#define UpdateRunTimeCounters ((fn_void)0x00001CA7)
#define ShowTextOnDisplay     ((fn_text)0x0000177F)

/* ---- patch state (free SRAM at 0x20000F00, see buttons.ld) ------------ */
enum { OVR_NONE = 0, OVR_BLINDER = 1, OVR_STROBE = 2 };

/* An external line counts only after it has been seen released (high) once
 * since power-on. A line that is low from power-on, e.g. a mono plug in the
 * stereo socket shorting the ring to GND, is ignored until it goes high. */
enum { ARM_BLINDER = 1, ARM_STROBE = 2 };

#define DEBOUNCE_TICKS 7 /* 7 x 5 ms = 35 ms of stable input */

struct bp_state {
    uint8_t mode;          /* OVR_* currently applied */
    uint8_t ext_blinder;   /* debounced external inputs (1 = pressed) */
    uint8_t ext_strobe;
    uint8_t cnt_blinder;   /* debounce counters */
    uint8_t cnt_strobe;
    uint8_t level;         /* override output values */
    uint8_t dimmer;
    uint8_t effect;
    uint8_t armed;         /* ARM_* bits: line has been seen released */
    uint8_t flash_counter; /* stand-alone style flash generator */
    uint8_t text_mode;     /* OVR_* whose text is rendered in seg[] */
    uint8_t seg[4];        /* rendered text segments */
};

__attribute__((section(".bp_bss"))) static struct bp_state bp;

/* Text codes for ShowTextOnDisplay: the font index is code - 0x30. */
static const uint8_t TEXT_BLINDER[4] = { 0x3B, 0x4C, 0x4E, 0x3D }; /* b L n d */
static const uint8_t TEXT_STROBE[4]  = { 0x53, 0x54, 0x52, 0x3B }; /* S t r b */

/* ---- helpers ---------------------------------------------------------- */

static uint8_t debounce(uint8_t pressed_now, uint8_t *state, uint8_t *count)
{
    if (pressed_now == *state) {
        *count = 0;
    } else if (++*count >= DEBOUNCE_TICKS) {
        *state = pressed_now;
        *count = 0;
    }
    return *state;
}

/* Write the override into the command bytes and the master/slave payload. */
static void apply_override(void)
{
    g_cmdLevelA = bp.level;
    g_cmdDimmer = bp.dimmer;
    g_cmdEffect = bp.effect;
    g_txPayload[0] = bp.level;
    g_txPayload[1] = bp.dimmer;
    g_txPayload[2] = bp.effect;
}

/* Render a text with the stock renderer (handles the flipped display),
 * keeping the stock display buffer untouched. */
static void render_text(const uint8_t *text)
{
    uint8_t saved[4];
    for (int i = 0; i < 4; i++) saved[i] = g_displaySegs[i];
    ShowTextOnDisplay(text);
    for (int i = 0; i < 4; i++) {
        bp.seg[i] = g_displaySegs[i];
        g_displaySegs[i] = saved[i];
    }
}

/* Same flash pattern as the stock stand-alone program (RunStandaloneProgram):
 * F-00 is steady; otherwise one 15 ms flash per period from the stock table. */
static uint8_t next_strobe_effect(void)
{
    uint8_t speed = g_autoSpeed;
    if (speed == 0) {
        bp.flash_counter = 0;
        return 0xFF;
    }
    uint8_t period = g_autoSpeedTable[(speed * 20u) / 99u];
    if (bp.flash_counter > period) bp.flash_counter = period;
    if (bp.flash_counter == 0) {
        bp.flash_counter = period;
        return 0x00;
    }
    bp.flash_counter--;
    if (bp.flash_counter == 0) {
        bp.flash_counter = period;
        return 0x00;
    }
    if (bp.flash_counter == 3) return 0xFF;
    return bp.effect; /* keep the current on/off state */
}

/* ---- hooks ------------------------------------------------------------ */

/* Replaces "BL InitApplication" in main. SRAM is not cleared at reset. */
void bp_init(void)
{
    uint8_t *p = (uint8_t *)&bp;
    for (unsigned i = 0; i < sizeof bp; i++) p[i] = 0;
    /* Start the debounced inputs as "pressed": a line becomes "released"
     * (and armed) only after 35 ms of real high input. */
    bp.ext_blinder = 1;
    bp.ext_strobe = 1;
    InitApplication();
}

/* Replaces "BL CopyOutputCommands" in main (every 0.5 ms). */
void bp_copy_outputs(void)
{
    CopyOutputCommands();
    if (bp.mode != OVR_NONE) apply_override();
}

/* Replaces "BL UpdateRunTimeCounters" in main (every 5 ms). */
void bp_tick_5ms(void)
{
    UpdateRunTimeCounters();

    /* External buttons: active low, debounced. */
    uint32_t pins = P1_PIN;
    uint8_t ext_b = debounce((pins & PIN_BLINDER) == 0, &bp.ext_blinder, &bp.cnt_blinder);
    uint8_t ext_s = debounce((pins & PIN_STROBE) == 0, &bp.ext_strobe, &bp.cnt_strobe);
    if (!ext_b) bp.armed |= ARM_BLINDER;
    if (!ext_s) bp.armed |= ARM_STROBE;
    ext_b = ext_b && (bp.armed & ARM_BLINDER);
    ext_s = ext_s && (bp.armed & ARM_STROBE);

    /* Front UP/DOWN act as test buttons on the normal display only. */
    uint8_t on_normal_display = (g_startupState == 0) && (g_menuLevel == 1);
    uint8_t test_b = on_normal_display && g_keyHeld && g_keyId == 2; /* UP */
    uint8_t test_s = on_normal_display && g_keyHeld && g_keyId == 3; /* DOWN */

    uint8_t mode = OVR_NONE;
    if (g_startupState == 0 && g_rxMode != 7) { /* not during startup or a firmware update */
        if (ext_b || test_b)      mode = OVR_BLINDER; /* blinder wins */
        else if (ext_s || test_s) mode = OVR_STROBE;
    }

    if (mode == OVR_STROBE && bp.mode != OVR_STROBE) {
        bp.flash_counter = 4; /* first flash on the next tick */
        bp.effect = 0x00;
    }

    if (mode != OVR_NONE) {
        bp.level = 0xFF;
        bp.dimmer = (uint8_t)((g_autoDimmer * 255u) / 99u); /* as RunStandaloneProgram */
        bp.effect = (mode == OVR_BLINDER) ? 0xFF : next_strobe_effect();
        if (bp.text_mode != mode) {
            render_text(mode == OVR_BLINDER ? TEXT_BLINDER : TEXT_STROBE);
            bp.text_mode = mode;
        }
    }
    bp.mode = mode;
    if (mode == OVR_NONE) {
        bp.text_mode = OVR_NONE;
    } else {
        apply_override(); /* ApplyOutputCommands runs right after this */
    }
}

/* Replaces the segment load in ScanDisplayAndButtons; returns the byte for
 * the column being driven. Column 4 holds the mode indicator LEDs. */
uint8_t bp_display_segment(void)
{
    uint8_t col = g_displayColumn;
    if (bp.text_mode != OVR_NONE && col < 4) return bp.seg[col];
    return g_displaySegs[col];
}
