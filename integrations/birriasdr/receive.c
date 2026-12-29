/* SPDX-License-Identifier: MIT
   Copyright (c) 2026 the mt7921-iq-tx contributors

   BirriaSDR's own recorder (examples/birria_rx.c, MIT), unmodified, for a chip on which iqtx already runs (attach.c).

     iqtx_receive [everything that birria_rx takes]

   It starts before it is needed, says "ready", and opens the adapter only when it gets a line on stdin: starting a program takes a while, and only
   one of two programs can have the adapter open. If stdin ends without a line, it ends too, and has opened nothing. */
#include "birriasdr.h"
#include <stdio.h>

static int open_it(birriasdr_dev_t **dev, uint32_t index) {
    int c;
    puts("ready"); fflush(stdout);
    while ((c = getchar()) != '\n') if (c == EOF) return BIRRIASDR_ERROR_NO_DEVICE;
    return birriasdr_open(dev, index);
}
#define birriasdr_open open_it
#include "examples/birria_rx.c"
