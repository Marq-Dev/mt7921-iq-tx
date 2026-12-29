/* SPDX-License-Identifier: MIT */
/* Copyright (c) 2026 the mt7921-iq-tx contributors */

/* The fast part of stream.py: I/Q values at any rate to words for the player, without a break between two calls. */
#include <math.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

enum { PHASES = 512, ROOM = 1 << 16, FRACTION = 44 };

struct converter {
    float *table;                                    /* (PHASES + 1) rows of `taps`: the filter between two input values */
    int taps;
    long filled;
    uint64_t at, step;                               /* where the next output is in `held`, and how far apart two are */
    double re, im, turn_re, turn_im;
    float scale, middle_i, middle_q;
    int64_t *late;                                   /* how much later than regular each value of a lap goes out, or NULL */
    long lap, turn_of;
    float held[2 * ROOM];
};

void *convert_new(const float *table, int taps, double step, double turn, float scale, float middle_i, float middle_q)
{
    if (taps < 8 || taps % 8 || taps > ROOM / 4 || !(step > 0) || step > 1024)
        return NULL;
    struct converter *s = calloc(1, sizeof *s);
    const size_t size = (size_t)(PHASES + 1) * (size_t)taps * sizeof *table;
    if (!s || !(s->table = malloc(size))) {
        free(s);
        return NULL;
    }
    memcpy(s->table, table, size);
    s->taps = taps;
    s->filled = taps / 2 - 1;                        /* silence before the first value, so that the output starts with it */
    s->step = (uint64_t)llround(step * (double)(1ULL << FRACTION));
    s->re = 1;
    s->turn_re = cos(turn);
    s->turn_im = sin(turn);
    s->scale = scale;
    s->middle_i = middle_i;
    s->middle_q = middle_q;
    return s;
}

/* Values that don't go out at regular times: `late` in input values, less than one, for each place in a lap. 0 if there's no memory. */
int convert_late(struct converter *s, const double *late, long lap)
{
    if (!(s->late = malloc((size_t)lap * sizeof *s->late)))
        return 0;
    for (long i = 0; i < lap; ++i)
        s->late[i] = llround(fmax(-.99, fmin(.99, late[i])) * (double)(1ULL << FRACTION));
    s->lap = lap;
    return 1;
}

/* Another distance between two outputs from the next value on. */
void convert_pace(struct converter *s, double step)
{
    s->step = (uint64_t)llround(step * (double)(1ULL << FRACTION));
}

/* Another frequency from the next value on, without a jump of the phase. */
void convert_turn(struct converter *s, double turn)
{
    s->turn_re = cos(turn);
    s->turn_im = sin(turn);
}

void convert_free(struct converter *s)
{
    if (s) {
        free(s->table);
        free(s->late);
    }
    free(s);
}

static float within(float x, long *cut)
{
    if (x >= -1 && x <= 1)
        return x;
    ++*cut;
    return x > 1 ? 1 : x < -1 ? -1 : 0;              /* the last: not a number */
}

/* `count` complex values in, words out. `out` has room for `most`. Returns how many came out, or -1 if they don't fit. */
long convert_run(struct converter *s, const float *in, long count, uint32_t *out, long most, long *cut)
{
    const int taps = s->taps;
    const long spare = s->late ? 1 : 0;
    long made = 0;
    while (count > 0) {
        const long part = count < ROOM - s->filled ? count : ROOM - s->filled;
        for (long i = 0; i < 2 * part; ++i)          /* one bad value would spoil all that the filter covers */
            s->held[2 * s->filled + i] = isfinite(in[i]) ? in[i] : 0;
        s->filled += part;
        in += 2 * part;
        count -= part;
        while ((long)(s->at >> FRACTION) + taps + spare <= s->filled) {
            if (made == most)
                return -1;
            uint64_t at = s->at;
            if (s->late) {
                const int64_t moved = (int64_t)at + s->late[s->turn_of];
                at = moved > 0 ? (uint64_t)moved : 0;
                s->turn_of = s->turn_of + 1 == s->lap ? 0 : s->turn_of + 1;
            }
            const float *x = s->held + 2 * (at >> FRACTION);
            const double place = (double)(at & ((1ULL << FRACTION) - 1)) / (double)(1ULL << FRACTION) * PHASES;
            const int row = (int)place;
            const float b = (float)(place - row), a = 1 - b, *u = s->table + (long)row * taps, *v = u + taps;
            float re[8] = {0}, im[8] = {0};
            for (int i = 0; i < taps; i += 8)
                for (int k = 0; k < 8; ++k) {
                    const float h = a * u[i + k] + b * v[i + k];
                    re[k] += h * x[2 * (i + k)];
                    im[k] += h * x[2 * (i + k) + 1];
                }
            float p = 0, q = 0;
            for (int k = 0; k < 8; ++k) {
                p += re[k];
                q += im[k];
            }
            const float c = (float)s->re, d = (float)s->im;
            const float i = within(p * c - q * d, cut), j = within(p * d + q * c, cut);
            out[made++] = ((uint32_t)lrintf(i * s->scale + s->middle_i) & 0xfff) | ((uint32_t)lrintf(j * s->scale + s->middle_q) & 0xfff) << 16;
            const double next = s->re * s->turn_re - s->im * s->turn_im;
            s->im = s->re * s->turn_im + s->im * s->turn_re;
            s->re = next;
            s->at += s->step;
        }
        const double size = 1.5 - .5 * (s->re * s->re + s->im * s->im);     /* rounding must not add up */
        s->re *= size;
        s->im *= size;
        long done = (long)(s->at >> FRACTION) - spare;     /* the next value may need the one before */
        if (done < 0)
            done = 0;
        if (done > s->filled)
            done = s->filled;
        memmove(s->held, s->held + 2 * done, (size_t)(s->filled - done) * 2 * sizeof *s->held);
        s->filled -= done;
        s->at -= (uint64_t)done << FRACTION;
    }
    return made;
}

uint64_t convert_sum(const uint32_t *words, long count)
{
    uint64_t sum = 0;
    for (long i = 0; i < count; ++i)
        sum += words[i];
    return sum;
}

/* Numbers that two processes share: what was written before put() is there for whoever sees the number with get(). */
void convert_put(_Atomic int64_t *at, int64_t value) { atomic_store_explicit(at, value, memory_order_release); }
int64_t convert_get(_Atomic int64_t *at) { return atomic_load_explicit(at, memory_order_acquire); }
