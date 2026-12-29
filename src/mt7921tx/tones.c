// SPDX-License-Identifier: MIT
// Copyright (c) 2026 the mt7921-iq-tx contributors
/* The search of tones.py's search(), word by word, for signals of any length: of all ways to go on, the best ones are kept.
 *
 * Everything is in the units of that file. A way is the error that is still in the receiver's filter (three complex numbers), the
 * generator's phase and what it has cost. Which way was best is known some hundred words later, so the steps come out in blocks.
 * tests/test_tones.py compares it with the Python version. */
#include <float.h>
#include <math.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#define MOST 64                                      /* ways that are kept */
#define KINDS 160                                    /* steps times levels */
#define DEPTH 1536                                   /* words that can be looked back */
#define SURE 512                                     /* after so many the ways have met */
#define TURN 96
#define PI 3.14159265358979323846

typedef struct {
    int choices, keep, now;                          /* now: ways there are */
    int step[KINDS];
    float later[6];                                  /* lower triangle: 00 10 11 20 21 22 */
    float c[TURN], s[TURN];
    float re[3][MOST], im[3][MOST], cost[MOST];
    int at[MOST];
    uint8_t old[DEPTH][MOST], choice[DEPTH][MOST];
    long done, out;                                  /* words looked at, and given back */
} Search;

Search *tones_new(int choices, int keep, const int *step, const double *later, int phase)
{
    Search *h = calloc(1, sizeof *h);
    if (!h || choices > KINDS || keep > MOST) {
        free(h);
        return NULL;
    }
    h->choices = choices, h->keep = keep, h->now = 1, h->at[0] = phase;
    memcpy(h->step, step, sizeof(int) * (size_t)choices);
    for (int i = 0; i < 6; i++)
        h->later[i] = (float)later[i];
    for (int i = 0; i < TURN; i++)
        h->c[i] = (float)cos(2 * PI * i / TURN), h->s[i] = (float)sin(2 * PI * i / TURN);
    return h;
}

void tones_free(Search *h) { free(h); }

/* The `keep` smallest of n costs, as their places, in no order */
static int smallest(const float *v, int n, int keep, int *place)
{
    static _Thread_local float w[KINDS * MOST];
    int count = 0;
    if (n <= keep) {
        for (int i = 0; i < n; i++)
            place[count++] = i;
        return count;
    }
    memcpy(w, v, sizeof(float) * (size_t)n);
    int a = 0, b = n - 1, k = keep - 1;
    while (a < b) {                                  /* Hoare's selection: w[k] becomes the k-th smallest */
        float pivot = w[(a + b) / 2];
        int i = a, j = b;
        while (i <= j) {
            while (w[i] < pivot)
                i++;
            while (w[j] > pivot)
                j--;
            if (i <= j) {
                float t = w[i];
                w[i++] = w[j], w[j--] = t;
            }
        }
        if (k <= j)
            b = j;
        else if (k >= i)
            a = i;
        else
            break;
    }
    float limit = w[k];
    for (int i = 0; i < n && count < keep; i++)
        if (v[i] < limit)
            place[count++] = i;
    for (int i = 0; i < n && count < keep; i++)
        if (v[i] == limit)
            place[count++] = i;
    return count;
}

static long back(Search *h, uint8_t *out, long upto)
{
    int way = 0;
    for (int i = 1; i < h->now; i++)
        if (h->cost[i] < h->cost[way])
            way = i;
    for (long n = h->done - 1; n >= h->out; n--) {
        long k = n % DEPTH;
        if (n < upto)
            out[n - h->out] = h->choice[k][way];
        way = h->old[k][way];
    }
    long given = upto - h->out;
    h->out = upto;
    return given;
}

/* count words. For each: which kind of length it has, its three complex wanted values, and the factor of the wanted frequency at its beginning. For each kind: 9 numbers of
 * the filter, and for each choice what it adds. Gives the choices back that are certain by now, with last all of them. */
long tones_go(Search *h, long count, const uint8_t *kind, const float *wanted, const float *factor, const float *keeps, const float *adds, const int *length, uint8_t *out, int last)
{
    static _Thread_local float ahead[KINDS * MOST], nr[3][KINDS * MOST], ni[3][KINDS * MOST];
    const float *l = h->later;
    long given = 0;
    int place[MOST];
    for (long n = 0; n < count; n++) {
        const float *a = keeps + 9 * kind[n], *p = adds + 6 * (long)h->choices * kind[n], *w = wanted + 6 * n;
        float fr = factor[2 * n], fi = factor[2 * n + 1], br[3][MOST], bi[3][MOST], tr[MOST], ti[MOST];
        int now = h->now, long_ = length[kind[n]];
        for (int k = 0; k < 3; k++)                  /* state times filter, less what is wanted */
            for (int i = 0; i < now; i++) {
                br[k][i] = h->re[0][i] * a[k] + h->re[1][i] * a[3 + k] + h->re[2][i] * a[6 + k] - w[2 * k];
                bi[k][i] = h->im[0][i] * a[k] + h->im[1][i] * a[3 + k] + h->im[2][i] * a[6 + k] - w[2 * k + 1];
            }
        for (int c = 0; c < h->choices; c++) {
            const float *q = p + 6 * c;
            float *cost = ahead + (long)c * now;
            for (int i = 0; i < now; i++) {          /* where the generator stands at the word's beginning. Step 0 puts it to 0 */
                int at = h->step[c] ? h->at[i] : 0;
                tr[i] = h->c[at] * fr - h->s[at] * fi;
                ti[i] = h->c[at] * fi + h->s[at] * fr;
            }
            float *r0 = nr[0] + (long)c * now, *r1 = nr[1] + (long)c * now, *r2 = nr[2] + (long)c * now, *i0 = ni[0] + (long)c * now, *i1 = ni[1] + (long)c * now, *i2 = ni[2] + (long)c * now;
            for (int i = 0; i < now; i++) {
                r0[i] = br[0][i] + tr[i] * q[0] - ti[i] * q[1], i0[i] = bi[0][i] + tr[i] * q[1] + ti[i] * q[0];
                r1[i] = br[1][i] + tr[i] * q[2] - ti[i] * q[3], i1[i] = bi[1][i] + tr[i] * q[3] + ti[i] * q[2];
                r2[i] = br[2][i] + tr[i] * q[4] - ti[i] * q[5], i2[i] = bi[2][i] + tr[i] * q[5] + ti[i] * q[4];
                float x0 = r0[i] * l[0] + r1[i] * l[1] + r2[i] * l[3], y0 = i0[i] * l[0] + i1[i] * l[1] + i2[i] * l[3];
                float x1 = r1[i] * l[2] + r2[i] * l[4], y1 = i1[i] * l[2] + i2[i] * l[4], x2 = r2[i] * l[5], y2 = i2[i] * l[5];
                cost[i] = x0 * x0 + y0 * y0 + x1 * x1 + y1 * y1 + x2 * x2 + y2 * y2 + h->cost[i];
            }
        }
        int next = smallest(ahead, h->choices * now, h->keep, place), at[MOST];
        float cost[MOST], least = FLT_MAX;
        uint8_t *old = h->old[h->done % DEPTH], *choice = h->choice[h->done % DEPTH];
        for (int i = 0; i < next; i++) {
            int c = place[i] / now, from = place[i] % now;
            float r = nr[2][place[i]], im = ni[2][place[i]];
            for (int k = 0; k < 3; k++)
                br[k][i] = nr[k][place[i]], bi[k][i] = ni[k][place[i]];
            cost[i] = h->cost[from] + r * r + im * im;
            least = fminf(least, cost[i]);
            int s = h->step[c];
            at[i] = s ? ((h->at[from] + long_ * s) % TURN + TURN) % TURN : 0;
            old[i] = (uint8_t)from, choice[i] = (uint8_t)c;
        }
        memcpy(h->re, br, sizeof br), memcpy(h->im, bi, sizeof bi), memcpy(h->at, at, sizeof at);
        for (int i = 0; i < next; i++)               /* only the differences count, and so the numbers stay small */
            h->cost[i] = cost[i] - least;
        h->now = next;
        if (++h->done - h->out == DEPTH)
            given += back(h, out + given, h->done - SURE);
    }
    if (last)
        given += back(h, out + given, h->done);
    return given;
}
