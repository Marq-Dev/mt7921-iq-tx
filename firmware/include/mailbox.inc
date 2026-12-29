/* SPDX-License-Identifier: MIT */
/* Copyright (c) 2026 unstablerobotgf */
/* Copyright (c) 2026 the mt7921-iq-tx contributors */

/* What the host and the program tell each other, as byte offsets from MAILBOX. src/mt7921tx/regs.py has the same names. */

.equ BOOT_MAGIC,     0x41495242
.equ RESPONSE_XOR,   0xb1771a5d

.equ MB_MAGIC,       0x000         /* BOOT_MAGIC once the program takes commands */
.equ MB_NONCE,       0x004         /* host: a number that no earlier start had */
.equ MB_RESPONSE,    0x008         /* the nonce xor RESPONSE_XOR: this program answers, not the one before */
.equ MB_STATE,       0x01c         /* 0x10 while the PHY powers on, then 1 */
.equ MB_LOOPS,       0x034         /* turns of the command loop */
.equ MB_COMMAND,     0x03c         /* host: the command. The program sets it back to 0 */
.equ MB_POWER_ON,    0x04c         /* what the ROM's power-on function returned */
.equ MB_DONE,        0x054         /* counts finished commands */
.equ MB_OPS,         0x100         /* host: up to 20 register operations, 20 bytes each: address, clear, set, after, before. Address 0 ends the list */
.equ MB_PHASE,       0x2a0         /* index of the operation under way, 0xf8 while playing */

/* Parameters and results of the transmit commands */
.equ MB_REARM,       0x360         /* host: blocks between two re-arms of the transmit path, 0 for never */
.equ MB_NULL_I,      0x368         /* host: the I/Q value to leave in the generator at the end */
.equ MB_NULL_Q,      0x36c
.equ MB_PERIOD,      0x370         /* host: time from one value to the next, in 1/256 CPU cycles */
.equ MB_COUNT,       0x374         /* host: how many values */
.equ MB_LIMIT_US,    0x378         /* host: how long a play may take. For command 10: the word that stops the capture */
.equ MB_MORE_COUNT,  0x37c         /* host: 4096 to play for as long as values arrive, else 0 */
.equ MB_PLAYED,      0x380         /* values played */
.equ MB_ELAPSED_US,  0x384
.equ MB_END,         0x388         /* why it ended: 1 all played, 3 too late, 4 ring empty, 5 refused */
.equ MB_MARK,        0x38c         /* host: the bit that marks every other lap */
.equ MB_PROGRESS,    0x390         /* values played, updated once per block. For command 10: where the capture stopped */
.equ MB_MORE_CYCLES, 0x394         /* host: the CPU cycles of 4096 values if MB_MORE_COUNT is set, else 0 */
.equ MB_LATE,        0x39c         /* values that left 16 or more cycles late */
.equ MB_WORST,       0x3a0         /* the latest one, in 1/256 cycles */
.equ MB_SUM,         0x3ac         /* sum of all words played. The host compares it with its own */
.equ MB_SHARED_END,  0x3b0         /* host: end of the capture memory that is used as a buffer */
.equ MB_LAPS,        0x3b4         /* host: laps still to come over USB when the play starts */
.equ MB_AGENT_STATE, 0x3b8         /* host: address of the download agent's state, or 0 for no check */
.equ MB_AGENT_BUSY,  0x3bc         /* checks that found the agent still loading */
.equ MB_BUS_NOTES,   0x3c0         /* four pairs of sum and count: how long a bus read took from each of four starting cycles */
.equ MB_PLACE,       0x3e0         /* host: 1 to 8, the cycle of the first value modulo 8, plus 1. 0 for any */
.equ MB_FIRST,       0x3e4         /* the first value's cycle */
.equ MB_ARM_OFFSET,  0x3e8         /* host, command 11: 1 to 8, the switching moment against the values' place, plus 1 */
.equ MB_ARM_CYCLE,   0x3ec         /* the cycle at which the transmit path was switched on */
.equ MB_ARM_LATE,    0x3f0         /* 0 if that was the cycle asked for */
.equ MB_LOOP_SIZE,   0x3f4         /* host, command 12: values per round */
.equ MB_LOOP_TONE,   0x3f8         /* host, command 12: 0 to write TONE_DC, else TONE_CTL */
.equ MB_LOOP_TIMES,  0x3fc         /* host, command 12: rounds, at most 100 */

/* Private variables, as byte offsets from VARS. A load from data RAM is free while a store is on the bus, one from the
 * mailbox is not: it waits behind the stores. So everything the player needs meanwhile is copied to here first. */
.equ V_NULL_I,       4
.equ V_NULL_Q,       8
.equ V_START,        16            /* CPU cycle at which the time limit starts */
.equ V_LIMIT,        20            /* time limit in cycles */
.equ V_LATE,         28
.equ V_WORST,        32
.equ V_TIMER,        36            /* TIMER at the start */
.equ V_COUNT,        68
.equ V_LAP_MARK,     72            /* the mark that this lap's words carry */
.equ V_MARK,         76
.equ V_REARM,        80            /* blocks to the next re-arm. For command 10: MB_LIMIT_US */
.equ V_REARM_EVERY,  84
.equ V_MORE_COUNT,   88
.equ V_MORE_CYCLES,  92
.equ V_NEXT,         96            /* the next lap to copy into the ring, and where its last 8 bytes are */
.equ V_NEXT_TAIL,    100
.equ V_LAST_WORD,    104           /* last word of the lap that the host loads now */
.equ V_SHARED_END,   108
.equ V_LOAD_MARK,    112           /* the mark that this word will carry */
.equ V_LAPS,         116           /* laps that the host has yet to load */
.equ V_FREE,         120           /* free places for which the agent has no target yet */
.equ V_FETCHED,      124           /* what the fetcher read */
.equ V_AGENT_STATE,  128
.equ V_BUS_NOTES,    132           /* 32 bytes */
.equ V_ROW_RETURN,   168
.equ V_LAP_RETURN,   172
.equ V_FIRST,        176
.equ V_PLACE,        184
.equ V_ARM_DUMMY,    192           /* three words for the rehearsal of command 11, then the word itself, then a place to store to */
.equ V_ARM_WORD,     204
.equ V_ARM_SINK,     208
