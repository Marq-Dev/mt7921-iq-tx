/* SPDX-License-Identifier: MIT
 * Copyright (c) 2026 the mt7921-iq-tx contributors
 *
 * The slow part of encoder.py: a code word whose important bits are as wanted, by changing unimportant ones. Linear algebra with single bits.
 * A matrix comes by columns: for each column its rows as bits, `tall` words of 64. */
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

/* From one byte for each bit, row by row, to columns. */
void fit_pack(const uint8_t *matrix, long rows, long n, long tall, uint64_t *out)
{
    memset(out, 0, (size_t)n * (size_t)tall * 8);
    for (long r = 0; r < rows; ++r)
        for (long i = 0; i < n; ++i)
            out[i * tall + (r >> 6)] |= (uint64_t)(matrix[r * n + i] & 1) << (r & 63);
}

/* Bit j of word i goes to bit i of word j. */
static void turn(uint64_t a[64])
{
    uint64_t m = 0x00000000ffffffffull;
    for (int j = 32; j; j >>= 1, m ^= m << j)
        for (int k = 0; k < 64; k = ((k | j) + 1) & ~j) {
            const uint64_t t = (a[k] >> j ^ a[k | j]) & m;
            a[k] ^= t << j;
            a[k | j] ^= t;
        }
}

/* The rows of matrix times data, one bit in each byte. */
void fit_follow(const uint64_t *matrix, long rows, long n, long tall, const uint8_t *data, uint8_t *out)
{
    uint64_t sum[16] = {0};
    for (long i = 0; i < n; ++i) {
        const uint64_t on = -(uint64_t)(data[i] & 1);
        for (long w = 0; w < tall; ++w)
            sum[w] ^= matrix[i * tall + w] & on;
    }
    for (long r = 0; r < rows; ++r)
        out[r] = sum[r >> 6] >> (r & 63) & 1;
}

static int highest(const uint64_t *m, int words)
{
    while (words-- > 0)
        if (m[words])
            return words * 64 + 63 - __builtin_clzll(m[words]);
    return -1;
}

/* Changes `info` until as many as possible of the rows of matrix * info are as wanted, the important ones first.
 * columns: those bits of `info` that may change, the least important last. order: the rows, the most important first.
 * A row is only made right if there is a less important bit to pay for it: rank and row_rank, small is important.
 * wrong: which rows are wrong at first. Returns 0, or 1 without memory. */
int fit_bits(uint8_t *info, const uint64_t *matrix, long rows, long tall, const uint8_t *wrong, const int64_t *columns, long count,
        const double *rank, const int64_t *order, const double *row_rank)
{
    const long words = (count + 63) / 64, lines = (rows + 63) / 64 * 64;
    uint64_t *mask = malloc((size_t)(lines * words) * 8), *change = calloc((size_t)words, 8);
    int32_t *kept = malloc((size_t)count * sizeof *kept);         /* for each bit the row that has it as its highest one, or -1 */
    uint8_t *value = malloc((size_t)rows);
    const int bad = !mask || !change || !kept || !value;
    if (!bad) {
        for (long b = 0; b < words; ++b)
            for (long w = 0; w < lines / 64; ++w) {
                uint64_t a[64] = {0};
                for (long i = 0; i < 64 && 64 * b + i < count; ++i)
                    a[i] = matrix[columns[64 * b + i] * tall + w];
                turn(a);
                for (long r = 0; r < 64; ++r)
                    mask[(64 * w + r) * words + b] = a[r];
            }
        for (long i = 0; i < count; ++i)
            kept[i] = -1;
        for (long k = 0; k < rows; ++k) {
            const long r = order[k];
            uint64_t *m = mask + r * words;
            uint8_t v = wrong[r];
            int size = (int)words, top;
            while ((top = highest(m, size)) >= 0) {
                size = (top >> 6) + 1;
                const int32_t other = kept[top];
                if (other < 0) {
                    if (rank[columns[top]] > row_rank[r])
                        kept[top] = (int32_t)r;
                    break;
                }
                const uint64_t *o = mask + other * words;
                for (int w = 0; w < size; ++w)
                    m[w] ^= o[w];
                v ^= value[other];
            }
            value[r] = v;
        }
        for (long i = 0; i < count; ++i) {
            if (kept[i] < 0)
                continue;
            const uint64_t *m = mask + kept[i] * words;
            uint64_t sum = 0;
            for (long w = 0; w <= i >> 6; ++w)
                sum ^= m[w] & change[w];
            if (value[kept[i]] ^ __builtin_parityll(sum)) {
                change[i >> 6] |= (uint64_t)1 << (i & 63);
                info[columns[i]] ^= 1;
            }
        }
    }
    free(mask); free(change); free(kept); free(value);
    return bad;
}
