/* SPDX-License-Identifier: MIT
   Copyright (c) 2026 the mt7921-iq-tx contributors

   Takes the place of BirriaSDR's src/chips/mt7921_boot.c when iqtx (firmware/) already runs on the chip. It starts the receive program that is
   inside iqtx instead of resetting the chip and loading one, and afterwards puts the digital registers back as they were. So the chip can go from
   sending to receiving and back without a reset.

   BirriaSDR's file is included unmodified, with its two entry points under other names that nothing calls. What is left out of its mt_prepare():
   the reset, the ROM's commands, the download and 10 ms of waiting. The steps after that are the same ones in the same order. Volatile registers
   only. On stderr: how long each step took.

   With MT7921TX_KEEP=FILE there is a short way for the second reception and those after it. The file begins with the frequency in Hz that its
   values are for, 0 for none yet, and then has a line "port address value" for each analog setting that sending changes (src/mt7921tx/turnaround.py
   writes it, without values). The first reception sets up everything and notes the values at its end. The next ones write only these and tune. */
#define mt_prepare prepare_from_rom
#define mt_reset reset_to_rom
#include "chips/mt7921_boot.c"
#undef mt_prepare
#undef mt_reset
#include <stdio.h>
#include <stdlib.h>
int mt_prepare(birriasdr_dev_t *dev, uint32_t packets);
int mt_reset(birriasdr_dev_t *dev);

enum { PLAYER = 0x00407c00, PLAYER_STATE = PLAYER + 0x1c, PLAYER_COMMAND = PLAYER + 0x3c, RECEIVE = 9, LENT = 0x88009004u };
/* What receiving changes in the digital part, from mt7921_capture.c and mt7921_rf.c, without the capture block itself and the clocks (0x7000....).
   A reset did this until now. mt7921_gain.c, _filter.c, _detect.c and _chain.c put their own registers back. */
static const uint32_t kept[] = {0x820e3000, 0x83080004, 0x83080008, 0x83090004, 0x83090008, 0x830a3008, 0x830a1000, 0x830a1004, 0x830a1008,
                                0x830ad440, 0x830ad448, 0x83088200};
enum { KEPT = sizeof kept / sizeof *kept };
static uint32_t before[KEPT];
static bool have_before;

/* 2,496 USB requests from here to the start (counted in test_attach.c), nearly all for the analog chip: most of the time it takes. */
static uint64_t since;
static void took(const char *what) { uint64_t now = bs_now_ns(); fprintf(stderr, "%s %.1f ms\n", what, (double)(now - since) / 1e6); since = now; }

static struct { unsigned port; uint32_t address, value; } setting[80];
static int settings;
static bool known, complete;                                                     /* values from an earlier reception; this one is all set up */

static void read_kept(birriasdr_dev_t *dev) {
    const char *name = getenv("MT7921TX_KEEP"); unsigned long long hz = 0; FILE *f = name ? fopen(name, "r") : NULL;
    settings = 0; known = complete = false;
    if (!f) return;
    if (fscanf(f, "%llu", &hz) == 1)
        while (settings < (int)(sizeof setting / sizeof *setting) &&
               fscanf(f, "%u %x %x", &setting[settings].port, &setting[settings].address, &setting[settings].value) == 3 && setting[settings].port < 2) settings++;
    known = settings && feof(f) && hz == dev->frequency;
    fclose(f);
}

static int note_kept(birriasdr_dev_t *dev) {
    const char *name = getenv("MT7921TX_KEEP"); FILE *f;
    if (!name || !settings || known || !complete) return 0;
    for (int i = 0; i < settings; i++) BS_TRY(mt_rf_read(dev, setting[i].port, setting[i].address, &setting[i].value));
    if (!(f = fopen(name, "w"))) return BIRRIASDR_ERROR_IO;
    fprintf(f, "%llu\n", (unsigned long long)dev->frequency);
    for (int i = 0; i < settings; i++) fprintf(f, "%u %#x %#x\n", setting[i].port, setting[i].address, setting[i].value);
    return fclose(f) ? BIRRIASDR_ERROR_IO : 0;
}

/* What is left of mt_configure_rf() after sending: its clocks, its tables and its two calibrations at 2437 MHz are all still in place. */
static int configure_again(birriasdr_dev_t *dev) {
    for (int i = 0; i < settings; i++) BS_TRY(mt_rf_write(dev, setting[i].port, setting[i].address, setting[i].value));
    BS_TRY(bs_update32(dev, BS_MMIO, 0x83090004, 0, 0x3840));
    BS_TRY(bs_update32(dev, BS_MMIO, 0x83090008, 0, 0x3840));
    BS_TRY(bs_update32(dev, BS_MMIO, 0x830ad448, 0xf00, 0x400));
    dev->mt7921.band_valid = false;
    return mt_set_frequency(dev, dev->frequency);
}

/* Only reads, and only while nothing is captured. The chip chooses its gain itself, and without a reset it starts from where it was.
   Port 1's 0x268 mirrors the index in use: LNA 23:21, filter 20:17 (BirriaSDR's docs/mt7921.md). */
static void gain_now(birriasdr_dev_t *dev, const char *when) {
    static const uint32_t words[] = {0x830000c4, 0x830000d0, 0x83000108, 0x83000150};
    uint32_t v[4], mirror, forced;
    for (int i = 0; i < 4; i++) if (bs_read32(dev, BS_MMIO, words[i], &v[i]) < 0) return;
    if (mt_rf_read(dev, MT_RX_PORT, 0x268, &mirror) < 0 || mt_rf_read(dev, MT_RX_PORT, 0x768, &forced) < 0) return;
    fprintf(stderr, "gain %s: LNA %u filter %u, 0x268 %#x 0x768 %#x digital %#x %#x %#x %#x\n", when, mirror >> 21 & 7, mirror >> 17 & 15, mirror, forced, v[0], v[1], v[2], v[3]);
}

/* The four registers of a fixed gain. After every reception they have to read as before it. */
static uint32_t gain_found[4];
static int gain_words(birriasdr_dev_t *dev, uint32_t v[4]) {
    BS_TRY(bs_read32(dev, BS_MMIO, 0x830000c4, &v[0]));
    BS_TRY(bs_read32(dev, BS_MMIO, 0x83000108, &v[1]));
    BS_TRY(bs_read32(dev, BS_MMIO, 0x83000150, &v[2]));
    return mt_rf_read(dev, MT_RX_PORT, 0x768, &v[3]);
}

static int gain_is_back(birriasdr_dev_t *dev) {
    uint32_t v[4];
    BS_TRY(gain_words(dev, v));
    bool same = !memcmp(v, gain_found, sizeof v);
    fprintf(stderr, "gain back: %s, %#x %#x %#x %#x\n", same ? "as before" : "NOT AS BEFORE", v[0], v[1], v[2], v[3]);
    return same ? 0 : BIRRIASDR_ERROR_STATE;
}

static int waits(birriasdr_dev_t *dev) {
    uint32_t magic, state, command, value;
    BS_TRY(bs_read32(dev, BS_MMIO, PLAYER, &magic));
    BS_TRY(bs_read32(dev, BS_MMIO, PLAYER_STATE, &state));
    BS_TRY(bs_read32(dev, BS_MMIO, PLAYER_COMMAND, &command));
    BS_TRY(bs_read32(dev, BS_MMIO, LENT, &value));
    if (magic != MT_BOOT_MAGIC || state != 1 || command || value >> 24 & 15) {
        fprintf(stderr, "iqtx does not wait for a command\n");
        return BIRRIASDR_ERROR_STATE;
    }
    return 0;
}

static int start_inside(birriasdr_dev_t *dev, uint32_t packets) {
    uint32_t value;
    BS_TRY(initialize_mailbox(dev, packets));
    BS_TRY(bs_write32(dev, BS_MMIO, PLAYER_COMMAND, RECEIVE));
    BS_TRY(bs_poll32(dev, BS_MMIO, MT_MAILBOX, UINT32_MAX, MT_BOOT_MAGIC, 100));
    BS_TRY(bs_read32(dev, BS_MMIO, MT_MAILBOX + 8, &value));
    if (value != (dev->nonce ^ MT_RESPONSE_XOR)) return BIRRIASDR_ERROR_PROTOCOL;
    BS_TRY(bs_read32(dev, BS_MMIO, MT_MAILBOX + 28, &value));
    return value == 1 ? 0 : BIRRIASDR_ERROR_STATE;
}

int mt_prepare(birriasdr_dev_t *dev, uint32_t packets) {
    if (dev->usb_lost) return BIRRIASDR_ERROR_NO_DEVICE;
    if (dev->needs_usb_reset || have_before) return BIRRIASDR_ERROR_STATE;       /* never resets anything, and starts once per process */
    since = bs_now_ns();
    read_kept(dev);
    dev->stats.stage = BIRRIASDR_STAGE_DOWNLOAD;
    BS_TRY(waits(dev));
    BS_TRY(gain_words(dev, gain_found));
    for (int i = 0; i < KEPT; i++) BS_TRY(bs_read32(dev, BS_MMIO, kept[i], &before[i]));
    dev->touched = have_before = true;                                           /* from here on there is something to put back */
    BS_TRY(start_inside(dev, packets));
    took("program");
    dev->stats.stage = BIRRIASDR_STAGE_CAPTURE; BS_TRY(mt_configure_capture(dev)); took("capture");
    dev->stats.stage = BIRRIASDR_STAGE_RF; BS_TRY(known ? configure_again(dev) : mt_configure_rf(dev)); took(known ? "radio again" : "radio");
    dev->stats.stage = BIRRIASDR_STAGE_GAIN; BS_TRY(mt_apply_gain(dev)); took("gain");
    BS_TRY(bs_update32(dev, BS_MMIO, 0x74000018, 0xffff, (1u << 21) | (128u << 8) | 100));
    BS_TRY(bs_update32(dev, BS_MMIO, 0x7400000c, 0xff, 30));
    dev->stats.stage = BIRRIASDR_STAGE_RF; BS_TRY(mt_configure_filter(dev)); took("filter");
    BS_TRY(mt_configure_chain(dev)); took("chain");
    gain_now(dev, "before");
    complete = true;
    return 0;
}

/* The receive program ends by itself after its last packet, after STOP, and 3 s after its start without GO. If it hasn't, stops it first:
   the player's mailbox can't be reached before the capture memory is back. */
int mt_reset(birriasdr_dev_t *dev) {
    uint32_t value; int first = 0, e;
    if (!have_before) return 0;
    since = bs_now_ns();
    if ((e = bs_read32(dev, BS_MMIO, MT_MAILBOX + 28, &value)) < 0) return e;
    if (value == 1) {
        BS_TRY(bs_write32(dev, BS_MMIO, MT_MAILBOX + 36, 1));
        for (int i = 0; i < 1000 && value == 1; i++) { bs_sleep_us(100); BS_TRY(bs_read32(dev, BS_MMIO, MT_MAILBOX + 28, &value)); }
    }
    BS_TRY(bs_read32(dev, BS_MMIO, LENT, &value));
    if (value >> 24 & 15) return BIRRIASDR_ERROR_STATE;                          /* it didn't end */
    gain_now(dev, "after");
    if ((e = note_kept(dev)) < 0) first = e;
    int (*const back[])(birriasdr_dev_t *) = {mt_restore_chain, mt_restore_detect, mt_restore_gain, mt_restore_filter};
    for (int i = 0; i < 4; i++) if ((e = back[i](dev)) < 0 && !first) first = e;
    for (int i = KEPT; i-- > 0;) if ((e = bs_write32(dev, BS_MMIO, kept[i], before[i])) < 0 && !first) first = e;
    if ((e = gain_is_back(dev)) < 0 && !first) first = e;
    if (!first) have_before = false;
    took("put back");
    return first;
}
