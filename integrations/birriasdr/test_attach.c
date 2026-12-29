/* SPDX-License-Identifier: MIT
   Copyright (c) 2026 the mt7921-iq-tx contributors

   attach.c with the register model of BirriaSDR's own tests (tests/test_rf.c, MIT), and in it the mailboxes of iqtx and of its receive program.
   No adapter, no USB. The argument is a file as turnaround.py writes it for MT7921TX_KEEP. */
#define main their_main
#include "tests/test_rf.c"
#undef main
#include "attach.c"

/* Not needed here: only the ROM's commands and the stream use USB itself. */
int bs_usb_discover(uint32_t i, struct birriasdr_device_info *n, birriasdr_dev_t *d) { (void)i; (void)n; (void)d; abort(); }
void bs_usb_close(birriasdr_dev_t *d) { (void)d; abort(); }
int bs_stream(birriasdr_dev_t *d, birriasdr_read_async_cb_t f, void *c, uint32_t n, uint32_t s, uint32_t p) { (void)d; (void)f; (void)c; (void)n; (void)s; (void)p; abort(); }
int bs_control(birriasdr_dev_t *d, uint8_t t, uint8_t r, uint16_t v, uint16_t i, uint8_t *b, uint16_t n) { (void)d; (void)t; (void)r; (void)v; (void)i; (void)b; (void)n; abort(); }
int bs_bulk_out(birriasdr_dev_t *d, uint8_t e, const uint8_t *b, int n) { (void)d; (void)e; (void)b; (void)n; abort(); }
int bs_usb_prepare_endpoints(birriasdr_dev_t *d) { (void)d; abort(); }
int bs_usb_recover(birriasdr_dev_t *d) { (void)d; abort(); }

static unsigned requests; static bool stays; static size_t started_at, lent_at;
static int model_read(void *c, enum bs_space s, uint32_t a, uint32_t *v) {
    requests++;
    CHECK(s != BS_UHW);                                                         /* the reset is there */
    if (a >= PLAYER && a < PLAYER + 0x400) CHECK(!(get(c, 0, LENT) >> 24 & 15));
    return read32(c, s, a, v);
}
static int model_write(void *c, enum bs_space s, uint32_t a, uint32_t v) {
    struct model *m = c;
    requests++;
    CHECK(s != BS_UHW);
    if (a >= PLAYER && a < PLAYER + 0x400) CHECK(!(get(c, 0, LENT) >> 24 & 15) && a == PLAYER_COMMAND && v == RECEIVE);
    if (s == BS_MMIO && a == LENT) { CHECK(started_at && !((get(c, 0, a) ^ v) & 0xffffff)); lent_at = m->written; }
    int e = write32(c, s, a, v);
    if (a == PLAYER_COMMAND) {                                                  /* the program takes it, and the receive program answers */
        started_at = m->written;
        put(m, 0, a, 0); put(m, 0, MT_MAILBOX + 8, get(m, 0, MT_MAILBOX + 4) ^ MT_RESPONSE_XOR); put(m, 0, MT_MAILBOX + 28, 1); put(m, 0, MT_MAILBOX, MT_BOOT_MAGIC);
    }
    if (a == MT_MAILBOX + 36 && v && !stays) { put(m, 0, MT_MAILBOX + 28, 3); put(m, 0, LENT, get(m, 0, LENT) & 0xf0ffffff); }
    return e;
}
static struct model m; static birriasdr_dev_t dev;
static unsigned pairs_of(const struct model *a, struct model *b) {                  /* analog registers that differ */
    unsigned n = 0;
    for (size_t i = 0; i < a->count; i++) if (a->values[i].space >= 16 && get(b, a->values[i].space, a->values[i].address) != a->values[i].value) {
        n++; fprintf(stderr, "bank %u %#x: %#x, not %#x\n", a->values[i].space - 16, a->values[i].address, get(b, a->values[i].space, a->values[i].address), a->values[i].value); }
    return n;
}
static void again(uint64_t hz) {
    initialize(&m, &dev);
    dev.io.read32 = model_read; dev.io.write32 = model_write;
    dev.frequency = hz; dev.bandwidth = 40000000;
    put(&m, 0, PLAYER, MT_BOOT_MAGIC); put(&m, 0, PLAYER_STATE, 1); put(&m, 0, LENT, 0x00123456);
    for (int i = 0; i < KEPT; i++) put(&m, 0, kept[i], 0x01010101u * (unsigned)(i + 1));
    have_before = stays = false; started_at = lent_at = requests = 0;
}

int main(int n_, char **arg) {
    CHECK(n_ == 2);                                                              /* a file as turnaround.py writes it */
    again(UINT64_C(2424000000));
    CHECK(mt_prepare(&dev, 0) == 0 && lent_at > started_at && dev.touched);
    CHECK(get(&m, 17, 0x1e4) == 0x3fb0b && get(&m, 16, 0x1e4) == 0x23c1);         /* as after BirriaSDR's own start */
    printf("start %u requests", requests); requests = 0;
    CHECK(mt_reset(&dev) == 0 && !(get(&m, 0, LENT) >> 24));                      /* it was still running: stopped first */
    for (int i = 0; i < KEPT; i++) CHECK(get(&m, 0, kept[i]) == 0x01010101u * (unsigned)(i + 1));
    CHECK(get(&m, 0, LENT) == 0x00123456);
    CHECK(!get(&m, 17, 0x768) && !get(&m, 0, 0x830000c4) && !get(&m, 0, 0x83000108) && !get(&m, 0, 0x83000150));   /* and the fixed gain is off again */
    printf(", end %u requests\n", requests);
    CHECK(mt_reset(&dev) == 0);                                                  /* a second time: nothing left to do */

    again(UINT64_C(2424000000)); put(&m, 0, 0x83000108, 0xf18); CHECK(mt_prepare(&dev, 0) == 0);   /* a gain register that isn't as before: an error */
    dev.mt7921.gain_baseline[0][1] ^= 1u << 16; CHECK(mt_reset(&dev) == BIRRIASDR_ERROR_STATE);

    again(UINT64_C(2424000000)); put(&m, 0, PLAYER_STATE, 0);                     /* another program, or none: touches nothing */
    CHECK(mt_prepare(&dev, 0) == BIRRIASDR_ERROR_STATE && !m.written && !dev.touched);
    again(UINT64_C(2424000000)); put(&m, 0, PLAYER_COMMAND, 8);                   /* it still plays */
    CHECK(mt_prepare(&dev, 0) == BIRRIASDR_ERROR_STATE && !m.written && !dev.touched);
    again(UINT64_C(2424000000)); dev.needs_usb_reset = true;
    CHECK(mt_prepare(&dev, 0) == BIRRIASDR_ERROR_STATE && !m.written);

    again(UINT64_C(2424000000)); put(&m, 21, 0x2c, 0);                            /* fails on the way: still put back */
    CHECK(mt_prepare(&dev, 0) < 0 && dev.touched && mt_reset(&dev) == 0);
    for (int i = 0; i < KEPT; i++) CHECK(get(&m, 0, kept[i]) == 0x01010101u * (unsigned)(i + 1));

    again(UINT64_C(2424000000)); CHECK(mt_prepare(&dev, 0) == 0); stays = true;   /* the program hangs: says so, touches nothing more */
    size_t n = m.written; CHECK(mt_reset(&dev) == BIRRIASDR_ERROR_STATE && m.written == n + 1);
    /* The short way: after a first reception and a play, all is as after setting up everything, and no clock is touched. */
    static struct model full; CHECK(!setenv("MT7921TX_KEEP", arg[1], 1));
    again(UINT64_C(2424000000)); CHECK(mt_prepare(&dev, 0) == 0 && !known && settings > 40); full = m;
    CHECK(mt_reset(&dev) == 0); read_kept(&dev); CHECK(known);
    for (int round = 0; round < 2; round++) {
        for (int i = 0; i < settings; i++) put(&m, 16 + setting[i].port, setting[i].address, 0x5a5a0000u + (unsigned)i);
        put(&m, 16, 0xca8, 0x5288889); put(&m, 16, 0xcac, 0x4d5e);                  /* another frequency for sending */
        m.written = 0; requests = 0; CHECK(mt_prepare(&dev, 0) == 0 && known);
        CHECK(!pairs_of(&full, &m));
        for (size_t i = 0; i < full.count; i++) if (full.values[i].space < 16 && full.values[i].address >> 16 != 0x40 && full.values[i].address >> 12 != MT_MAILBOX >> 12)
            CHECK(get(&m, full.values[i].space, full.values[i].address) == full.values[i].value);
        for (size_t i = 0; i < m.written; i++) CHECK(m.writes[i].space != 21 && m.writes[i].address >> 16 != 0x7000);
        printf("again %u requests\n", requests);
        CHECK(mt_reset(&dev) == 0);
    }
    dev.frequency = UINT64_C(2437000000); CHECK(mt_prepare(&dev, 0) == 0 && !known && mt_reset(&dev) == 0);   /* another frequency: everything again */
    puts("good");
    return 0;
}
