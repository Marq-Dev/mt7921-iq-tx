/* SPDX-License-Identifier: MIT */
/* Copyright (c) 2026 unstablerobotgf */
/* Portions Copyright (c) 2026 Luigi C. (BirriaSDR) */
/* Copyright (c) 2026 the mt7921-iq-tx contributors */

/* Hardware addresses used by the program, as the Wi-Fi MCU sees them. docs/registers.md says what is known about each. */

/* ---- MCU and memory ---- */
.equ TIMER,          0x89020068    /* free-running 1 MHz counter */
.equ PHY_POWER_ON,   0x00837142    /* ROM function without arguments: powers the Wi-Fi PHY on */
.equ MAILBOX,        0x00407c00    /* SYSRAM block shared with the host, see mailbox.inc */
.equ VARS,           0x02043100    /* private variables in data RAM, see mailbox.inc */

/* The ring is one lap of 20,480 words in data RAM. Further laps wait in the memory of the capture block. */
.equ RING,           0x02044000
.equ RING_END,       0x02058000
.equ LAP_BYTES,      0x14000
.equ SHARED,         0xe0200000    /* capture memory, used here as a buffer that the host loads over USB */
.equ BLOCK,          4096          /* words that are played between two rounds of bookkeeping: five blocks make a lap */

/* ---- Copy engine (GDMA), two of its channels ---- */
.equ COPY,           0x80010200    /* moves a lap from the capture memory into the ring */
.equ FETCHER,        0x80010300    /* reads one word of the capture memory without stopping the CPU */
.equ DMA_START,      0x08
.equ DMA_SRC,        0x1c
.equ DMA_DST,        0x20
.equ DMA_LEN,        0x24
.equ DMA_WRAP,       0x28
.equ DMA_JUMP,       0x2c

/* ---- Download agent (PDA): takes USB bulk data straight into memory ---- */
.equ AGENT,          0x54000800    /* +0 target address, +4 length, +8 state (0x25: done) */

/* ---- Transmit path of the PHY ---- */
.equ TONE_CTL,       0x8308fc00    /* tone generator control: on, step and level */
.equ TONE_DC,        0x8308fc08    /* its constant: I in bits [11:0], Q in bits [27:16], both signed. This is where I/Q samples go */
.equ TONE_PATH0,     0x8308fc20    /* tone path enable, port 0 and port 1 */
.equ TONE_PATH1,     0x8309fc20
.equ TX_ARM,         0x830ad4d0    /* +0 and +8: switch the transmit path on */
.equ RST_CTRL,       0x83080014    /* 0x38048 and then 0 switch the transmit path off */

/* ---- Capture block (ICAP) ---- */
.equ ICAP_GRANT,     0x88009004    /* [27:24] = 0xf hands SYSRAM to the capture block. The mailbox is out of reach meanwhile */
.equ ICAP_CR0,       0x80021090    /* control */
.equ ICAP_CR9,       0x800210b4    /* write cursor in units of four bytes */
