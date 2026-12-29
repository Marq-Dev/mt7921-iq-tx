/* SPDX-License-Identifier: MIT */
/* Copyright (c) 2026 unstablerobotgf */
/* Copyright (c) 2026 the mt7921-iq-tx contributors */

/* The streaming player: values from a ring in data RAM into one PHY register, each at its own CPU cycle.
 *
 * It follows command 8 of sdr_fw.S in snokvist/waybeam-sdr. What is new here is the timing and where the values come from:
 * every value is stored to the cycle, and the program itself refills the ring from the capture memory with the copy engine
 * and aims the download agent for the next lap. So the host only has to send bulk data.
 *
 * Registers during a play:
 *   r2   the value                          r8   VARS
 *   r3   where the next value comes from    r9   the PHY register
 *   r4   where the current run ends         r10  period, 1/256 cycle
 *   r5   deadline, 1/256 cycle              r15  values that were 16 or more cycles late
 *   r6   values left when the block began   lp   sum of the words played
 *   r7   worst lateness (negative)          fp   the store behind a row of nops, elsewhere the mailbox
 *
 * MARK is the spare bit of a word that marks every other lap. SEC_LATE and SEC_ROW are subsections for branches that are
 * rarely taken, so that the usual way runs straight on. All three are set before the player is instantiated. */

.equ ROW, 26                       /* longest period of the bookkeeping part, in cycles */
.equ LONG_ROW, 40                  /* and of the rows for whole runs */

    /* Next word into r2, and how long to wait for its deadline into r1. The order avoids waiting for the load */
    .macro fetch
    lwi.bi  $r2, [$r3], 4
    mfsr    $r1, $PFMC0
    bitci   $r2, $r2, MARK
    sub_slli $r1, $r5, $r1, 8
    add     $lp, $lp, $r2
    .endm

    /* One value, to the cycle. The wait is a jump into a row of nops that take one cycle each, so the store comes at the
     * deadline whatever the code before it took. Bookkeeping goes between two of these, a few instructions at a time.
     * FAR 1: the deadline may be far off, as at the very start. Then look at the counter until it is near. Uses r0 */
    .macro timed far=0
    sethi   $fp, hi20(timed_store_\@)
    ori     $fp, $fp, lo12(timed_store_\@)
    fetch
    .if \far
.Lcheck\@:
    sltsi   $r0, $r1, (ROW << 8)
    beqz    $r0, .Lfar\@
    .endif
    add     $r5, $r5, $r10
    blez    $r1, .Llate\@
    srli    $r1, $r1, 8
    sub_slli $r1, $fp, $r1, 2
    ret     $r1
    .align 3
    .rept ROW
    nop
    .endr
timed_store_\@:
    swi     $r2, [$r9]
.Lnext\@:
    .subsection SEC_LATE
.Llate\@:
    swi     $r2, [$r9]
    min     $r7, $r7, $r1
    sltsi   $r1, $r1, -4095
    add     $r15, $r15, $r1
    j       .Lnext\@
    .if \far
.Lfar\@:
    mfsr    $r1, $PFMC0
    sub_slli $r1, $r5, $r1, 8
    j       .Lcheck\@
    .endif
    .previous
    .endm

    /* N values, to the cycle, while the bus catches up with a store. r0 counts, r4 stays */
    .macro burst name, n
    movi    $r0, (\n - 1)
    sethi   $r1, hi20(.Lback\@)
    ori     $r1, $r1, lo12(.Lback\@)
    swi     $r1, [$r8 + V_ROW_RETURN]
    timed
    j       \name\()_row
.Lback\@:
    .endm

    /* From r3 up to r4 (at least one value), to the cycle. FAR 0 is for periods of up to LONG_ROW cycles, FAR 1 first waits
     * until the deadline is that near. The value before went out after its own deadline, so there is never more than one
     * period to wait and the jump stays inside the row. That holds until a play is 65 ms late, and every block checks for
     * half of that. The jump is `ret`: `jr` takes two cycles less whenever it goes where it went last */
    .macro run name, far, out
    .align 3
.Lrun\@:
    fetch
    .if \far
.Lfar\@:
    sltsi   $r0, $r1, (LONG_ROW << 8)
    bnez    $r0, .Lnear\@
    mfsr    $r1, $PFMC0
    sub_slli $r1, $r5, $r1, 8
    j       .Lfar\@
.Lnear\@:
    .endif
    add     $r5, $r5, $r10
    blez    $r1, .Llate\@
    srli    $r1, $r1, 8
    sub_slli $r1, $fp, $r1, 2
    ret     $r1
    .align 3
    .rept LONG_ROW
    nop
    .endr
\name\()_store\far:
    swi     $r2, [$r9]
    bne     $r3, $r4, .Lrun\@
    j       \out
.Llate\@:
    swi     $r2, [$r9]
    min     $r7, $r7, $r1
    sltsi   $r1, $r1, -4095
    add     $r15, $r15, $r1
    bne     $r3, $r4, .Lrun\@
    j       \out
    .endm

    /* The player itself. NAME: prefix of its labels. PORT: the PHY register that it feeds. SECTION: the subsection it is in */
    .macro player name, port, section
\name:
    movi    $r0, 0xf8
    swi     $r0, [$fp + MB_PHASE]
    load32  $r8, VARS
    load32  $r9, \port
    load32  $r10, TIMER
    movi    $r2, 0
    swi     $r2, [$r8 + V_LATE]
    swi     $r2, [$r8 + V_WORST]
    swi     $r2, [$fp + MB_SUM]
    lwi     $r0, [$fp + MB_NULL_I]
    swi     $r0, [$r8 + V_NULL_I]
    lwi     $r0, [$fp + MB_NULL_Q]
    swi     $r0, [$r8 + V_NULL_Q]
    lwi     $r0, [$r10]
    swi     $r0, [$r8 + V_TIMER]
    lwi     $r4, [$fp + MB_COUNT]
    swi     $r4, [$r8 + V_COUNT]
    mfsr    $r0, $MSC_CFG
    andi    $r0, $r0, 4                /* a cycle counter? */
    movi    $r3, 5
    beqz    $r0, stop
    movi    $r3, 1
    beqz    $r4, stop
    move    $r6, $r4
    movi    $r0, 1
    mtsr    $r0, $PFM_CTL
    isb
    lwi     $r0, [$fp + MB_LIMIT_US]
    load32  $r1, MOST_US
    slt     $r2, $r1, $r0
    beqz    $r2, 1f
    move    $r0, $r1
1:
    slli    $r0, $r0, 7                /* 128 cycles per microsecond */
    swi     $r0, [$r8 + V_LIMIT]
    lwi     $r10, [$fp + MB_PERIOD]
    movi    $r3, 5
    addi    $r0, $r10, -((ROW << 8) + 1)
    bgez    $r0, stop                  /* a longer period than the rows have nops */
    load32  $r3, RING_END              /* as if a lap were over: the first block goes back to the start, and the mark becomes 0 */
    lwi     $r0, [$fp + MB_MARK]
    swi     $r0, [$r8 + V_LAP_MARK]
    swi     $r0, [$r8 + V_MARK]
    lwi     $r0, [$fp + MB_REARM]
    swi     $r0, [$r8 + V_REARM]
    swi     $r0, [$r8 + V_REARM_EVERY]
    lwi     $r0, [$fp + MB_MORE_COUNT]
    swi     $r0, [$r8 + V_MORE_COUNT]
    lwi     $r0, [$fp + MB_MORE_CYCLES]
    swi     $r0, [$r8 + V_MORE_CYCLES]
    load32  $r0, (SHARED + LAP_BYTES)
    swi     $r0, [$r8 + V_NEXT]
    load32  $r0, (SHARED + 2 * LAP_BYTES - 8)
    swi     $r0, [$r8 + V_NEXT_TAIL]
    lwi     $r0, [$fp + MB_SHARED_END]
    swi     $r0, [$r8 + V_SHARED_END]
    addi    $r0, $r0, -4
    swi     $r0, [$r8 + V_LAST_WORD]
    movi    $r0, 0
    swi     $r0, [$r8 + V_LOAD_MARK]
    swi     $r0, [$r8 + V_FREE]
    swi     $r0, [$fp + MB_AGENT_BUSY]
    lwi     $r0, [$fp + MB_LAPS]
    swi     $r0, [$r8 + V_LAPS]
    lwi     $r0, [$fp + MB_AGENT_STATE]
    swi     $r0, [$r8 + V_AGENT_STATE]

    /* A note for later: how long a read over the bus takes from each of the four places that a CPU cycle can have against
     * the bus clock. 128 reads of TIMER, after waits of different lengths */
    addi    $r15, $r8, V_BUS_NOTES
    movi    $r0, 0
    movi    $r7, 8
1:
    swi.bi  $r0, [$r15], 4
    addi    $r7, $r7, -1
    bnez    $r7, 1b
    addi    $r15, $r8, V_BUS_NOTES
    load32  $r1, TIMER
    movi    $r7, 128
1:
    andi    $r0, $r7, 7
2:
    addi    $r0, $r0, -1
    nop
    bgez    $r0, 2b
    andi    $r0, $r7, 8
    beqz    $r0, 3f
    nop
3:
    andi    $r0, $r7, 16
    beqz    $r0, 3f
    nop
    nop
    nop
3:
    mfsr    $r4, $PFMC0
    lwi     $r2, [$r1]
    add     $r2, $r2, $r2              /* waits for what was read */
    mfsr    $r5, $PFMC0
    sub     $r5, $r5, $r4
    andi    $r4, $r4, 3
    slli    $r4, $r4, 3
    add     $r4, $r4, $r15
    lwi     $r0, [$r4 + 0]
    add     $r0, $r0, $r5
    swi     $r0, [$r4 + 0]
    lwi     $r0, [$r4 + 4]
    addi    $r0, $r0, 1
    swi     $r0, [$r4 + 4]
    addi    $r7, $r7, -1
    bnez    $r7, 1b
    addi    $r1, $fp, MB_BUS_NOTES
    movi    $r7, 8
1:
    lwi     $r0, [$r15 + 0]
    addi    $r15, $r15, 4
    swi.bi  $r0, [$r1], 4
    addi    $r7, $r7, -1
    bnez    $r7, 1b

    /* The first deadline: 256 cycles from now, or up to 7 more for the place that was asked for */
    lwi     $r2, [$fp + MB_PLACE]
    movi    $r7, 0
    movi    $r15, 0
    movi    $lp, 0
    mfsr    $r5, $PFMC0
    swi     $r5, [$r8 + V_START]
    addi    $r5, $r5, 256
    beqz    $r2, 1f
    addi    $r2, $r2, -1
    sub     $r2, $r2, $r5
    andi    $r2, $r2, 7
    add     $r5, $r5, $r2
1:
    swi     $r5, [$fp + MB_FIRST]
    slli    $r5, $r5, 8

    /* ---- Every BLOCK values: bookkeeping, spread over the first values of the block ---- */
\name\()_block:
    slti    $r0, $r6, 32
    bnez    $r0, \name\()_tail
    sethi   $r0, (RING_END >> 12)
    bne     $r3, $r0, 1f
    sethi   $r3, (RING >> 12)
1:
    timed 1
    sethi   $r0, 0xc0000               /* 32.8 ms late: it can't catch up, and from 65 ms on the wait would wrap */
    timed
    slts    $r0, $r7, $r0
    addi    $r4, $r6, -2
    bnez    $r0, \name\()_deadline
    timed

    /* Has the host delivered this block? The last word that must be there carries this lap's mark, or the next lap's */
    sethi   $r0, (RING >> 12)
    addi    $r0, $r0, 12               /* at the start of a lap three values are out by now */
    sub     $r0, $r0, $r3
    timed
    lwi     $r4, [$r8 + V_MARK]
    beqz    $r0, 1f
    movi    $r4, 0
1:
    timed
    lwi     $r0, [$r8 + V_LAP_MARK]
    xor     $r4, $r4, $r0
    swi     $r4, [$r8 + V_LAP_MARK]
    timed
    movi    $r0, (BLOCK + 16)
    min     $r0, $r0, $r6
    slli    $r0, $r0, 2
    timed
    add     $r0, $r0, $r3
    addi    $r0, $r0, -(4 * 7 + 4)
    timed
    sethi   $r1, (RING_END >> 12)
    slt     $r1, $r0, $r1
    bnez    $r1, 1f
    sethi   $r1, ((RING_END - RING) >> 12)
    sub     $r0, $r0, $r1
    timed
    lwi     $r1, [$r8 + V_MARK]
    xor     $r4, $r4, $r1
    timed
    j       2f
1:
    timed
    timed
2:
    lwi     $r0, [$r0]
    xor     $r0, $r0, $r4
    andi    $r0, $r0, MARK
    timed
    addi    $r4, $r6, -11              /* what is left if it ends here */
    bnez    $r0, \name\()_empty

    /* The time limit, and how far it got */
    mfsr    $r0, $PFMC0
    lwi     $r4, [$r8 + V_START]
    timed
    sub     $r0, $r0, $r4
    lwi     $r4, [$r8 + V_LIMIT]
    slt     $r0, $r0, $r4
    timed
    addi    $r4, $r6, -13
    beqz    $r0, \name\()_deadline
    lwi     $r0, [$r8 + V_COUNT]
    sub     $r0, $r0, $r6
    timed
    load32  $fp, MAILBOX
    swi     $r0, [$fp + MB_PROGRESS]
    timed
    lwi     $r0, [$r8 + V_START]       /* endless play: limit and count move on with every block */
    lwi     $r4, [$r8 + V_MORE_CYCLES]
    add     $r0, $r0, $r4
    timed
    swi     $r0, [$r8 + V_START]
    lwi     $r0, [$r8 + V_MORE_COUNT]
    lwi     $r4, [$r8 + V_COUNT]
    timed
    add     $r6, $r6, $r0
    add     $r4, $r4, $r0
    swi     $r4, [$r8 + V_COUNT]
    timed

    /* Now and then switch the transmit path on again, if the host asked for it */
    lwi     $r0, [$r8 + V_REARM]
    beqz    $r0, 1f
    addi    $r0, $r0, -1
    swi     $r0, [$r8 + V_REARM]
    bnez    $r0, 1f
    lwi     $r0, [$r8 + V_REARM_EVERY]
    swi     $r0, [$r8 + V_REARM]
    load32  $r1, TX_ARM
    load32  $r0, 0x01010101
    swi     $r0, [$r1]
    swi     $r0, [$r1 + 8]
    load32  $r0, 0x111f1f01
    swi     $r0, [$r1]
    load32  $r0, 0x111f1f00
    swi     $r0, [$r1 + 8]
1:
    timed

    /* In the second block of a lap: let the copy engine fetch the next lap, if there is one. It overwrites the ring from
     * the start and stays behind the values that are played, since it is faster by far and the first block is out. The
     * lap's last 8 bytes go in a second piece. 100 values between two stores let the bus catch up */
    bitci   $r4, $r3, 0x3fff
    load32  $r0, (RING + 4 * BLOCK)
    bne     $r4, $r0, \name\()_no_copy
    load32  $r0, (LAP_BYTES / 4 - BLOCK + 1)
    slt     $r0, $r6, $r0
    bnez    $r0, \name\()_no_copy
    burst   \name, 100
    load32  $r4, COPY
    lwi     $r1, [$r8 + V_NEXT]
    swi     $r1, [$r4 + DMA_SRC]
    burst   \name, 100
    load32  $r1, RING
    swi     $r1, [$r4 + DMA_DST]
    burst   \name, 100
    load32  $r1, (LAP_BYTES - 8)
    swi     $r1, [$r4 + DMA_LEN]
    burst   \name, 100
    movi    $r1, 8
    swi     $r1, [$r4 + DMA_WRAP]
    burst   \name, 100
    lwi     $r1, [$r8 + V_NEXT_TAIL]
    swi     $r1, [$r4 + DMA_JUMP]
    burst   \name, 100
    movi    $r1, 1
    swi     $r1, [$r4 + DMA_START]
    burst   \name, 100
    lwi     $r4, [$r8 + V_NEXT]
    load32  $r0, LAP_BYTES
    add     $r4, $r4, $r0
    timed
    lwi     $r0, [$r8 + V_SHARED_END]
    bne     $r4, $r0, 1f
    load32  $r4, SHARED
1:
    swi     $r4, [$r8 + V_NEXT]
    timed
    load32  $r0, (LAP_BYTES - 8)
    add     $r4, $r4, $r0
    swi     $r4, [$r8 + V_NEXT_TAIL]
    timed
    lwi     $r0, [$r8 + V_LAPS]        /* the place of the lap that plays now is free, if the host has more for it */
    beqz    $r0, \name\()_no_copy
    addi    $r0, $r0, -1
    swi     $r0, [$r8 + V_LAPS]
    timed
    lwi     $r0, [$r8 + V_FREE]
    addi    $r0, $r0, 1
    swi     $r0, [$r8 + V_FREE]
\name\()_no_copy:
    timed

    /* With a free place: has the lap under way arrived? Then aim the agent at the next place. The fetcher reads the lap's
     * last word, because a load from there by the CPU would stop the values for too long */
    lwi     $r0, [$r8 + V_FREE]
    beqz    $r0, \name\()_no_aim
    slti    $r0, $r6, BLOCK
    bnez    $r0, \name\()_no_aim
    burst   \name, 100
    lwi     $r1, [$r8 + V_LOAD_MARK]
    load32  $r4, FETCHER
    xori    $r1, $r1, MARK
    swi     $r1, [$r8 + V_FETCHED]     /* the other mark, in case nothing comes */
    timed
    lwi     $r1, [$r8 + V_LAST_WORD]
    swi     $r1, [$r4 + DMA_SRC]
    burst   \name, 100
    load32  $r1, (VARS + V_FETCHED)
    swi     $r1, [$r4 + DMA_DST]
    burst   \name, 100
    movi    $r1, 4
    swi     $r1, [$r4 + DMA_LEN]
    burst   \name, 100
    movi    $r1, 1
    swi     $r1, [$r4 + DMA_START]
    burst   \name, 24
    lwi     $r0, [$r8 + V_FETCHED]
    lwi     $r4, [$r8 + V_LOAD_MARK]
    xor     $r0, $r0, $r4
    andi    $r0, $r0, MARK
    timed
    bnez    $r0, \name\()_no_aim
    lwi     $r4, [$r8 + V_AGENT_STATE]
    beqz    $r4, 1f
    lwi     $r4, [$r4]                 /* only to check this program: takes about 30 cycles */
    burst   \name, 26
    addi    $r4, $r4, -0x25
    beqz    $r4, 1f
    load32  $fp, MAILBOX
    lwi     $r4, [$fp + MB_AGENT_BUSY]
    addi    $r4, $r4, 1
    swi     $r4, [$fp + MB_AGENT_BUSY]
    j       \name\()_no_aim
1:
    timed
    lwi     $r4, [$r8 + V_LAST_WORD]
    lwi     $r0, [$r8 + V_SHARED_END]
    addi    $r4, $r4, 4
    timed
    bne     $r4, $r0, 1f
    load32  $r4, SHARED
1:
    lwi     $r0, [$r8 + V_LOAD_MARK]
    xori    $r0, $r0, MARK
    swi     $r0, [$r8 + V_LOAD_MARK]
    timed
    load32  $r1, AGENT
    swi     $r4, [$r1]
    burst   \name, 100
    load32  $r1, AGENT
    load32  $r0, LAP_BYTES
    swi     $r0, [$r1 + 4]
    add     $r4, $r4, $r0
    burst   \name, 100
    addi    $r4, $r4, -4
    swi     $r4, [$r8 + V_LAST_WORD]
    lwi     $r0, [$r8 + V_FREE]
    addi    $r0, $r0, -1
    swi     $r0, [$r8 + V_FREE]
\name\()_no_aim:

    /* r0 values with one shared row of nops, for burst */
    .subsection SEC_ROW
\name\()_row:
    sethi   $fp, hi20(\name\()_store_row)
    ori     $fp, $fp, lo12(\name\()_store_row)
    .align 3
1:
    fetch
    add     $r5, $r5, $r10
    blez    $r1, 2f
    srli    $r1, $r1, 8
    sub_slli $r1, $fp, $r1, 2
    ret     $r1
2:
    swi     $r2, [$r9]
    min     $r7, $r7, $r1
    sltsi   $r1, $r1, -4095
    add     $r15, $r15, $r1
    addi    $r0, $r0, -1
    bnez    $r0, 1b
    j       5f
    .align 3
    .rept LONG_ROW
    nop
    .endr
\name\()_store_row:
    swi     $r2, [$r9]
    addi    $r0, $r0, -1
    bnez    $r0, 1b
5:
    lwi     $r1, [$r8 + V_ROW_RETURN]
    ret     $r1
    .subsection \section

    /* ---- The rest of the block in one run ---- */
    timed
    movi    $r4, BLOCK
    min     $r4, $r4, $r6
    sub     $r6, $r6, $r4
    timed
    slli    $r4, $r4, 2
    bitci   $r0, $r3, 0x3fff
    add     $r4, $r4, $r0
    timed
    load32  $r0, (LONG_ROW << 8)
    slt     $r0, $r0, $r10
    timed
    timed
    sethi   $fp, hi20(\name\()_store0)
    ori     $fp, $fp, lo12(\name\()_store0)
    bnez    $r0, \name\()_run_far
    run     \name, 0, \name\()_block
\name\()_run_far:
    sethi   $fp, hi20(\name\()_store1)
    ori     $fp, $fp, lo12(\name\()_store1)
    run     \name, 1, \name\()_block

    /* ---- The last values, fewer than 32: no bookkeeping any more ---- */
\name\()_tail:
    load32  $fp, MAILBOX
    move    $r4, $r6
    movi    $r0, 1
    beqz    $r6, \name\()_exit
    sethi   $r0, (RING_END >> 12)
    bne     $r3, $r0, 1f
    sethi   $r3, (RING >> 12)
    lwi     $r0, [$r8 + V_LAP_MARK]
    lwi     $r1, [$r8 + V_MARK]
    xor     $r0, $r0, $r1
    swi     $r0, [$r8 + V_LAP_MARK]
1:
    slli    $r0, $r6, 2
    add     $r4, $r3, $r0
    lwi     $r0, [$r4 + -4]
    lwi     $r1, [$r8 + V_LAP_MARK]
    xor     $r0, $r0, $r1
    andi    $r0, $r0, MARK
    bnez    $r0, \name\()_tail_empty
    movi    $r6, 0
    j       \name\()_run_far           /* a play of fewer than 32 values starts here, too far from its first deadline for the row */
\name\()_tail_empty:
    move    $r4, $r6
\name\()_empty:
    movi    $r0, 4
    j       \name\()_exit
\name\()_deadline:
    movi    $r0, 3
\name\()_exit:                         /* r0: why it ended, r4: values left */
    load32  $fp, MAILBOX
    move    $r3, $r0
    subri   $r7, $r7, 0
    swi     $r7, [$r8 + V_WORST]
    swi     $r15, [$r8 + V_LATE]
    swi     $lp, [$fp + MB_SUM]
    j       stop
    .endm
