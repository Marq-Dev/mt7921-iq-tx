/* SPDX-License-Identifier: MIT */
/* Copyright (c) 2026 unstablerobotgf */
/* Portions Copyright (c) 2026 Luigi C. (BirriaSDR) */
/* Copyright (c) 2026 the mt7921-iq-tx contributors */

/* I/Q transmit and receive program for the Wi-Fi MCU (NDS32, 128 MHz) of the MediaTek MT7921.
 *
 * The chip's boot ROM loads it into instruction RAM in place of the vendor firmware, after a reset and without any patch. It
 * lives in RAM only: unplugging the adapter removes it. It talks to the host through a block of SYSRAM, the mailbox, which the
 * host reads and writes with USB control requests.
 *
 * Commands. The host writes the number to MB_COMMAND and waits for MB_DONE to count up:
 *    1  registers     up to 20 read-modify-writes from MB_OPS
 *    8  play I/Q      values from the ring to TONE_DC, for as long as the host sends more (player.inc)
 *    9  receive       continuous I/Q to the host (receive.inc)
 *   10  play + listen up to one lap of values, while the capture block records the second antenna port
 *   11  arm           switch the transmit path on, at a given CPU cycle modulo 8
 *   12  loop          up to one lap of values, up to 100 times, without the host
 *   13  play tones    like 8, but the values go to TONE_CTL: a frequency and a level each
 *
 * The transmit commands never switch the output on by themselves. The host sets the PHY up first, with the generator on its
 * null value (src/mt7921tx/generator.py). When a transmit command ends, for whatever reason, the program switches the
 * generator and the path off itself, so a host that has died leaves nothing on the air.
 *
 * Derived from mediatek/firmware/sdr_fw.S of snokvist/waybeam-sdr (commit cfb55bc) and firmware/iq_stream.S of
 * Tangy-Soup/BirriaSDR-research (commit 207af09), both MIT.
 *
 * TIMING DEPENDS ON THE LAYOUT. Every value has to leave at its own cycle, and how long the way there takes also depends on
 * where the instructions lie. This source builds to exactly the image that was measured (firmware/images.json). After a change,
 * run the emulator tests, and treat the result as untested until someone has looked at its signal. */

.include "registers.inc"
.include "mailbox.inc"

.equ MOST_US,   0x007a1200         /* 8 s: how far a play may fall behind, whatever the host asks for */
.equ PLAYER_AT, 0x64e              /* where the player begins, from the start of the program. It was measured there */
.equ LOOP_ROW,  18                 /* longest wait of commands 10 to 12 that the row of nops covers, in cycles */
.equ MOST_ROUNDS, 100              /* command 12 */

    .section .text.entry,"ax"
    .global _start
    .type _start, @function

    .macro load32 reg, value
    sethi   \reg, (\value >> 12)
    ori     \reg, \reg, (\value & 0xfff)
    .endm

/* The player's macros come first, for both of its instances. MARK and the subsections are set before each */
.include "player.inc"

/* ------------------------------------------------------------------------------------------------ start and commands ---- */
_start:
    load32  $fp, MAILBOX
    lwi     $r0, [$fp + MB_NONCE]
    load32  $r1, RESPONSE_XOR
    xor     $r0, $r0, $r1
    swi     $r0, [$fp + MB_RESPONSE]
    movi    $r0, 0x10
    swi     $r0, [$fp + MB_STATE]
    dsb
    load32  $r2, PHY_POWER_ON
    jral5   $r2
    swi     $r0, [$fp + MB_POWER_ON]
    movi    $r0, 1
    swi     $r0, [$fp + MB_STATE]
    dsb
    load32  $r0, BOOT_MAGIC
    swi     $r0, [$fp + MB_MAGIC]
    dsb
    movi    $r3, 0
wait_command:
    addi    $r3, $r3, 1
    swi     $r3, [$fp + MB_LOOPS]
    lwi     $r0, [$fp + MB_COMMAND]
    beqz    $r0, wait_command
    movi    $r1, 0
    swi     $r1, [$fp + MB_COMMAND]
    movi    $r1, 1
    beq     $r0, $r1, registers
    movi    $r1, 2
    beq     $r0, $r1, unused
    movi    $r1, 8
    beq     $r0, $r1, play_iq
    j       more_commands

command_done:
    lwi     $r0, [$fp + MB_DONE]
    addi    $r0, $r0, 1
    dsb
    swi     $r0, [$fp + MB_DONE]
    j       wait_command

/* ------------------------------------------------------------------------------------------ command 1: registers ---- */
    /* new = old & ~clear | set. With clear and set both 0 it only reads. The index goes to MB_PHASE before each one, so if the
     * bus hangs, the host can see at which address */
registers:
    addi    $r1, $fp, MB_OPS
    movi    $r4, 0
1:
    lwi     $r2, [$r1 + 0]
    beqz    $r2, command_done
    swi     $r4, [$fp + MB_PHASE]
    dsb
    lwi     $r3, [$r2]
    swi     $r3, [$r1 + 16]            /* before */
    lwi     $r0, [$r1 + 4]
    lwi     $r5, [$r1 + 8]
    or      $r10, $r0, $r5
    beqz    $r10, 2f
    bitc    $r3, $r3, $r0
    or      $r3, $r3, $r5
    swi     $r3, [$r2]
    dsb
    load32  $r0, RST_CTRL              /* a pulse there has to last: at least 60 us for each value */
    bne     $r2, $r0, 2f
    movi    $r0, 4000
3:
    addi    $r0, $r0, -1
    bnez    $r0, 3b
2:
    lwi     $r3, [$r2]
    swi     $r3, [$r1 + 12]            /* after */
    addi    $r1, $r1, 20
    addi    $r4, $r4, 1
    j       1b

    /* Command 2 was the receive command of the program that this one comes from. Command 9 replaces it */
unused:
    j       wait_command

/* ------------------------------------------------------------------------------- one lap, for commands 10 and 11 ---- */
    /* Values from r3 up to r4 into r9, each to the cycle. The first deadline is 256 to 263 cycles from now, so that its last
     * three bits are those of r0. Everything stored by this code takes the same time from its deadline to the store.
     * Returns with the sum in lp */
one_lap:
    swi     $lp, [$r8 + V_LAP_RETURN]
    movi    $lp, 0
    mfsr    $r5, $PFMC0
    addi    $r5, $r5, 256
    sub     $r0, $r0, $r5
    andi    $r0, $r0, 7
    add     $r5, $r5, $r0
    swi     $r5, [$r8 + V_FIRST]
    slli    $r5, $r5, 8
    sethi   $fp, hi20(one_lap_store)
    ori     $fp, $fp, lo12(one_lap_store)
one_lap_next:
    lwi.bi  $r2, [$r3], 4
    add     $lp, $lp, $r2
1:
    mfsr    $r1, $PFMC0
    sub_slli $r1, $r5, $r1, 8
    sltsi   $r0, $r1, (LOOP_ROW << 8)
    beqz    $r0, 1b
    add     $r5, $r5, $r10
    blez    $r1, one_lap_late
    srli    $r1, $r1, 8
    sub_slli $r1, $fp, $r1, 2
    ret     $r1
    .align 3
    .rept LOOP_ROW
    nop
    .endr
one_lap_store:
    swi     $r2, [$r9]
    bne     $r3, $r4, one_lap_next
    lwi     $r1, [$r8 + V_LAP_RETURN]
    ret     $r1
one_lap_late:
    min     $r7, $r7, $r1
    addi    $r15, $r15, 1
    j       one_lap_store

/* ------------------------------------------------------------------------------------------------ command 11: arm ---- */
    /* The host's sequence would switch the transmit path on at any moment, and then some starts are noisy. What decides is the
     * CPU cycle of this one store, modulo 8, against the cycles of the values (docs/noisy-starts.md). So the program does it.
     * It waits 50 us first, until the request that brought the command is over and no longer stops the CPU. Then it takes the
     * same way three times with stores that go nowhere, so that nothing about it is new to the CPU when it counts */
arm:
    load32  $r8, VARS
    movi    $r0, 1
    mtsr    $r0, $PFM_CTL
    isb
    mfsr    $r1, $PFMC0
1:
    mfsr    $r0, $PFMC0
    sub     $r0, $r0, $r1
    srli    $r0, $r0, 8
    slti    $r0, $r0, 25
    bnez    $r0, 1b
    load32  $r1, 0x111f1f01
    swi     $r1, [$r8 + V_ARM_WORD]
    addi    $r3, $r8, V_ARM_DUMMY
    addi    $r4, $r8, V_ARM_WORD
    addi    $r9, $r8, V_ARM_SINK
    sethi   $r10, (64 << 8 >> 12)
    movi    $r0, 0
    jal     one_lap
    movi    $r7, 0
    movi    $r15, 0
    load32  $fp, MAILBOX
    lwi     $r0, [$fp + MB_PLACE]
    lwi     $r1, [$fp + MB_ARM_OFFSET]
    add     $r0, $r0, $r1
    addi    $r0, $r0, -2
    load32  $r9, TX_ARM
    addi    $r4, $r8, V_ARM_SINK
    jal     one_lap
    dsb
    load32  $fp, MAILBOX
    lwi     $r0, [$r8 + V_FIRST]
    swi     $r0, [$fp + MB_ARM_CYCLE]
    swi     $r15, [$fp + MB_ARM_LATE]
    j       command_done

/* -------------------------------------------------------------------------------------- command 10: play + listen ---- */
    /* Up to one lap (3.8 ms at 5.33 M/s) while the capture block records what the host has selected, usually the second port.
     * The mailbox is out of reach until it ends, so the host waits before it asks */
listen:
    load32  $r8, VARS
    load32  $r9, TONE_DC
    movi    $r15, 0
    movi    $r7, 0
    lwi     $r0, [$fp + MB_NULL_I]
    swi     $r0, [$r8 + V_NULL_I]
    lwi     $r0, [$fp + MB_NULL_Q]
    swi     $r0, [$r8 + V_NULL_Q]
    load32  $r1, TIMER
    lwi     $r0, [$r1]
    swi     $r0, [$r8 + V_TIMER]
    movi    $r0, 0
    swi     $r0, [$fp + MB_AGENT_BUSY]
    lwi     $r0, [$fp + MB_LIMIT_US]   /* here: the word that stops the capture */
    swi     $r0, [$r8 + V_REARM]
    lwi     $r4, [$fp + MB_COUNT]
    movi    $r0, ((RING_END - RING) / 4)
    min     $r4, $r4, $r0
    swi     $r4, [$r8 + V_COUNT]
    movi    $r3, 5
    bgtz    $r4, 1f
    j       stop
1:
    movi    $r0, 1
    mtsr    $r0, $PFM_CTL
    isb
    lwi     $r0, [$fp + MB_PLACE]
    addi    $r0, $r0, -1
    swi     $r0, [$r8 + V_PLACE]
    lwi     $r10, [$fp + MB_PERIOD]
    load32  $r1, ICAP_GRANT
    lwi     $r0, [$r1]
    sethi   $r2, (0x0f000000 >> 12)
    or      $r0, $r0, $r2
    swi     $r0, [$r1]
    dsb
    load32  $r6, ICAP_CR0              /* reset the capture while it has the memory, as BirriaSDR and waybeam-sdr do */
    movi    $r0, 0x4f1
    swi     $r0, [$r6]
    dsb
    movi    $r0, 0x24f3
    swi     $r0, [$r6]
    dsb
    load32  $r9, TONE_DC
    load32  $r3, RING
    lwi     $r4, [$r8 + V_COUNT]
    slli    $r4, $r4, 2
    add     $r4, $r4, $r3
    lwi     $r0, [$r8 + V_PLACE]
    jal     one_lap
    lwi     $r1, [$r6 + (ICAP_CR9 - ICAP_CR0)]
    lwi     $r0, [$r8 + V_REARM]
    swi     $r0, [$r6]
    dsb
    move    $r6, $r1
    load32  $r1, ICAP_GRANT
    lwi     $r0, [$r1]
    sethi   $r2, (0x0f000000 >> 12)
    bitc    $r0, $r0, $r2
    swi     $r0, [$r1]
    dsb
    load32  $fp, MAILBOX
    swi     $r6, [$fp + MB_PROGRESS]
    swi     $lp, [$fp + MB_SUM]
    lwi     $r0, [$r8 + V_FIRST]
    swi     $r0, [$fp + MB_FIRST]
    subri   $r7, $r7, 0
    swi     $r7, [$r8 + V_WORST]
    swi     $r15, [$r8 + V_LATE]
    movi    $r4, 0
    movi    $r3, 1
    j       stop

/* ----------------------------------------------------------------------------------------------- command 12: loop ---- */
    /* A lap of values round after round, to TONE_DC or TONE_CTL. Nothing comes over USB meanwhile. With more rounds than
     * MOST_ROUNDS or a longer period than the player takes it refuses, so it is over after 0.42 s at the latest. From the last
     * value of a round to the first of the next it needs three cycles more than between two others. The wait makes up for it */
loop_asked:
    movi    $r1, 12
    beq     $r0, $r1, loop
    j       tones_asked
loop:
    load32  $r8, VARS
    load32  $r9, TONE_DC
    movi    $r15, 0
    movi    $r7, 0
    lwi     $r0, [$fp + MB_NULL_I]
    swi     $r0, [$r8 + V_NULL_I]
    lwi     $r0, [$fp + MB_NULL_Q]
    swi     $r0, [$r8 + V_NULL_Q]
    load32  $r1, TIMER
    lwi     $r0, [$r1]
    swi     $r0, [$r8 + V_TIMER]
    swi     $r7, [$r8 + V_LATE]
    swi     $r7, [$r8 + V_WORST]
    lwi     $r4, [$fp + MB_COUNT]
    swi     $r4, [$r8 + V_COUNT]
    lwi     $r10, [$fp + MB_PERIOD]
    lwi     $r6, [$fp + MB_LOOP_TIMES]
    lwi     $r2, [$fp + MB_LOOP_SIZE]
    movi    $r3, 5
    addi    $r0, $r10, -((ROW << 8) + 1)
    bgez    $r0, loop_refused
    blez    $r6, loop_refused
    addi    $r0, $r6, -(MOST_ROUNDS + 1)
    bgez    $r0, loop_refused
    blez    $r2, loop_refused
    movi    $r1, ((RING_END - RING) / 4)
    slt     $r0, $r1, $r2
    beqz    $r0, 1f
loop_refused:
    j       stop
1:
    movi    $r0, 1
    mtsr    $r0, $PFM_CTL
    isb
    lwi     $r0, [$fp + MB_LOOP_TONE]
    lwi     $r1, [$fp + MB_PLACE]
    beqz    $r0, 1f
    load32  $r9, TONE_CTL
1:
    sethi   $r3, (RING >> 12)
    slli    $r4, $r2, 2
    add     $r4, $r4, $r3
    addi    $r0, $r1, -1
    movi    $lp, 0
    mfsr    $r5, $PFMC0
    addi    $r5, $r5, 256
    sub     $r0, $r0, $r5
    andi    $r0, $r0, 7
    add     $r5, $r5, $r0
    swi     $r5, [$fp + MB_FIRST]
    slli    $r5, $r5, 8
    sethi   $fp, hi20(loop_store)
    ori     $fp, $fp, lo12(loop_store)
loop_next:
    lwi.bi  $r2, [$r3], 4
    add     $lp, $lp, $r2
1:
    mfsr    $r1, $PFMC0
    sub_slli $r1, $r5, $r1, 8
    sltsi   $r0, $r1, (LOOP_ROW << 8)
    beqz    $r0, 1b
    add     $r5, $r5, $r10
    blez    $r1, loop_late
    srli    $r1, $r1, 8
    sub_slli $r1, $fp, $r1, 2
    ret     $r1
    .align 3
    .rept LOOP_ROW
    nop
    .endr
loop_store:
    swi     $r2, [$r9]
    bne     $r3, $r4, loop_next
    addi    $r6, $r6, -1
    sethi   $r3, (RING >> 12)
    bnez    $r6, loop_next
    load32  $fp, MAILBOX
    load32  $r9, TONE_DC
    swi     $lp, [$fp + MB_SUM]
    subri   $r7, $r7, 0
    swi     $r7, [$r8 + V_WORST]
    swi     $r15, [$r8 + V_LATE]
    movi    $r4, 0
    movi    $r3, 1
    j       stop
loop_late:
    min     $r7, $r7, $r1
    addi    $r15, $r15, 1
    j       loop_store

/* ------------------------------------------------------------------------------------------- command 8: play I/Q ---- */
    .org PLAYER_AT
    .set MARK, 0x4000                  /* bit 14 lies between the I and the Q part of a word */
    .set SEC_LATE, 1
    .set SEC_ROW, 2
    player  play_iq, TONE_DC, 0

/* --------------------------------------------------------------------------------- the end of every transmit command ---- */
    /* r3: why it ended, r4: values left. The null value first, then the generator and its path off, then the host's list of
     * register operations, which restores the rest and ends with the pulse at RST_CTRL */
stop:
    load32  $r10, TIMER
    lwi     $r0, [$r8 + V_NULL_I]
    andi    $r0, $r0, 0xfff
    lwi     $r1, [$r8 + V_NULL_Q]
    andi    $r1, $r1, 0xfff
    slli    $r1, $r1, 16
    or      $r0, $r0, $r1
    swi     $r0, [$r9]
    movi    $r0, 0
    load32  $r1, TONE_CTL
    swi     $r0, [$r1]
    load32  $r1, TONE_PATH0
    swi     $r0, [$r1]
    load32  $r1, TONE_PATH1
    swi     $r0, [$r1]
    dsb
    lwi     $r0, [$r10]
    lwi     $r1, [$r8 + V_TIMER]
    sub     $r0, $r0, $r1
    swi     $r0, [$fp + MB_ELAPSED_US]
    lwi     $r0, [$r8 + V_COUNT]
    sub     $r0, $r0, $r4
    swi     $r0, [$fp + MB_PLAYED]
    swi     $r3, [$fp + MB_END]
    lwi     $r0, [$r8 + V_LATE]
    swi     $r0, [$fp + MB_LATE]
    lwi     $r0, [$r8 + V_WORST]
    swi     $r0, [$fp + MB_WORST]
    j       registers
    .size _start, .-_start

/* -------------------------------------------------------------------------------- the other commands, and command 9 ---- */
    .section .text.entry,"ax"
    .subsection 2
more_commands:
    movi    $r1, 9
    beq     $r0, $r1, receive
    movi    $r1, 10
    beq     $r0, $r1, listen
    movi    $r1, 11
    beq     $r0, $r1, arm
    j       loop_asked
receive_done:
    load32  $fp, MAILBOX
    j       command_done
.include "receive.inc"

/* ---------------------------------------------------------------------------------------- command 13: play tones ---- */
    /* The player once more. A word for TONE_CTL uses bit 14 for its step, so here bit 0 marks the laps */
    .set MARK, 1
    .set SEC_LATE, 4
    .set SEC_ROW, 5
    .subsection 3
tones_asked:
    movi    $r1, 13
    beq     $r0, $r1, play_tones
    j       wait_command
    .align 3
    .rept (PLAYER_AT % 8) / 2          /* the same place in an 8-byte line as the first instance, so the same timing */
    nop16
    .endr
    player  play_tones, TONE_CTL, 3
    .subsection 0
