/*
MIT License

Copyright (c) 2026 Luigi C.
Copyright (c) 2026 the mt7921-iq-tx contributors (changes named below)

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
*/
/* SPDX-License-Identifier: MIT */

/* Command 9: continuous I/Q receive. This is firmware/iq_stream.S of Tangy-Soup/BirriaSDR-research (commit 207af09), a fork of
 * BirriaSDR, joined to the transmit program so that nothing has to be loaded between sending and receiving. Changes:
 *   - its names carry the prefix rx_, because both programs use some of the same ones
 *   - it doesn't call the ROM to power on the PHY, which has been on since the program started
 *   - at the end it gives the capture memory back and returns to the command loop, where it stood still before
 *
 * It keeps its own mailbox at 0x02038360. The main one is out of reach while the capture block has the SYSRAM (ICAP_GRANT), so
 * the host sends command 9 first and grants the memory after that, as BirriaSDR's host side does anyway. What it captures
 * overwrites the laps in the shared memory, so they are loaded again before the next play. */
.equ rx_MAILBOX, 0x2038360
.equ rx_RING, 0x2040000
.equ rx_HEADERS, 0x2040100
.equ rx_PAYLOAD, 0x2041000
.equ rx_SLOT_STRIDE, 0x3000
.equ rx_RING_COUNT, 0x4
.equ rx_PAYLOAD_BYTES, 0x2000
.equ rx_CTRL, 0x2041000
.equ rx_CTRL_MAGIC, 0x31525446
.equ rx_SPI_BASE, 0x7c004000
/*
 * Original continuous I/Q exporter from capture SRAM to serial USB DMA.
 * The host owns RF tuning and gain, then releases GO after queuing USB reads.
 * All descriptors and headers reside in dedicated MCU data memory.
 * After publishing a terminal state it returns to the command loop.
 * Opted-in continuous reads instead recover source faults inside this program.
 *
 * Mailbox offsets are bytes from rx_MAILBOX. The host supplies the nonce at +4,
 * packet limit at +32 (zero means until STOP), STOP at +36 and GO at +60.
 * The program reports state at +28, submitted/completed counts at +40/+44,
 * elapsed microseconds at +48 and DMA error status at +52.
 * The exporter submits one SRAM descriptor at a time and waits for completion
 * before releasing its source bytes. It tracks producer progress while waiting
 * for both data and DMA, reporting source overrun or ambiguous producer timing
 * as explicit gaps or terminal failures rather than hiding overwritten samples.
 *
 * State values: 1 ready/running, 2 finite done, 3 host stop, 4 DMA timeout,
 * 5 GO timeout, 6 initial DMA busy, 8 ambiguous wrap, 9 source overrun and
 * 10 source timeout. Source faults and normal stops drain the descriptor before
 * stopping capture.
 * Extra mailbox offsets: +64 produced units, +68 final capture control,
 * +72 producer position, +76 ROM power-on result, +80 maximum backlog and
 * +84 maximum poll interval in microseconds. The scratch words at +88/+92
 * hold the preceding poll time and completed source units.
 * The host enables local recovery with bit 0 of +96 and sets the producer
 * poll guard in microseconds in its bits 31:16. The words at +100/+104 hold the
 * packet count at the current SRAM epoch and the cumulative gap count.
 * The scratch flag at +108 records whether ICAP is actively producing.
 * A 128-byte event (extended ID 0xf6) precedes each new epoch. It carries the
 * fault at header +8, gap count at +12, next data sequence at +36 and nonce
 * at +40. Its four-byte trailer is not data. The host must discard the last
 * held data packet because DMA may have read it while ICAP overwrote it.
 * Recovery drains DMA, stops ICAP, sends and drains this marker, then restarts
 * ICAP at offset zero. It does not reset USB, the PHY, gain or the synthesizer.
 * Only known source faults are recoverable. DMA errors and timeouts still end it.
 *
 * RF script engine (live retune), after BirriaSweep's fast-sweep patch
 * (ZeroTasteGuy, MIT). The control block at rx_CTRL, in data memory this program
 * otherwise leaves alone (payloads go from capture SRAM straight to DMA), is
 * cleared at boot and then advertises magic "FTR1" at +0. The host stores a
 * script of 12-byte operations and rings the doorbell with one 8-byte write of
 * the script address (+4) and a new request number (+8). Between packets the
 * stream loop calls rx_script_step, which performs at most one SPI-bridge step and
 * returns, so the stream never waits for it. When the script ends with the
 * bridge idle it publishes status (+16: 0 ok, 1 poll timeout, 3 bad op), the
 * elapsed microseconds (+20) and finally the done number (+12) = request.
 * Words +24 to +44 are its scratch; op 5 stores read values at +48 to +60.
 * Operation word 0: op << 24 | port << 13 | address; words 1 and 2 are a, b.
 *   1 write a; 2 read, clear a, set b, write; 3 poll until (value & a) == b,
 *   at most 2 ms; 4 read the register named by a's low 16 bits, keep bits 2:0
 *   at 24:22, then read this register, replace its bits 24:22 and write it;
 *   5 read and store the value at +48 + 4 * b; 0 end.
 * The host never touches the bridge while a script runs: it holds the control
 * mutex and waits for the done number.
 */
    /* Observe the live capture even while USB is stalled. One address unit is
     * four SRAM bytes, or one complex sample in the dense format at either
     * rate. The ring contains 65536 units: 1.6384 ms at 40 MSps, 0.8192 ms at
     * 80 MSps. The host's poll guard (750 us at 40 MSps, 375 us at 80 MSps)
     * rejects ambiguous producer movement before a whole ring can pass unnoticed.
     * Scratch r0/r1/r3, preserve the DMA wait counter (r2) and ring registers. */
    .macro rx_observe_source
    load32 $r0, 0x89020068
    lwi $r0, [$r0]
    lwi $r1, [$fp + 88]
    swi $r0, [$fp + 88]
    sub $r1, $r0, $r1
    lwi $r3, [$fp + 84]
    slt $r3, $r3, $r1
    beqz $r3, 90f
    swi $r1, [$fp + 84]
90:
    lwi $r3, [$fp + 96]
    srli $r3, $r3, 16
    slt $r3, $r1, $r3
    beqz $r3, rx_timing_fault
    load32 $r0, 0x800210b4
    lwi $r0, [$r0]
    zeh33 $r0, $r0
    lwi $r1, [$fp + 72]
    swi $r0, [$fp + 72]
    sub $r1, $r0, $r1
    zeh33 $r1, $r1
    lwi $r0, [$fp + 64]
    add $r0, $r0, $r1
    swi $r0, [$fp + 64]
    lwi $r1, [$fp + 92]
    sub $r0, $r0, $r1
    lwi $r3, [$fp + 80]
    slt $r3, $r3, $r0
    beqz $r3, 91f
    swi $r0, [$fp + 80]
91:
    movi $r3, 61440
    slt $r3, $r0, $r3
    beqz $r3, rx_source_overrun
    .endm
receive:
    load32 $fp, rx_MAILBOX
    mfsr $r0, $psw
    swi $r0, [$fp + 12]
    swi $sp, [$fp + 16]
    swi $gp, [$fp + 20]
    swi $lp, [$fp + 24]
    lwi $r0, [$fp + 4]
    load32 $r1, RESPONSE_XOR
    xor $r0, $r0, $r1
    swi $r0, [$fp + 8]
    movi $r0, 0          /* the PHY has been on since the program started */
    swi $r0, [$fp + 76]
    load32 $r6, 0x54000300
    load32 $r7, rx_RING
    /* ROM handoff disables both directions. Only take an idle engine. */
    lwi $r0, [$r6 - 248]
    andi $r1, $r0, 10
    bnez $r1, rx_initial_busy
    bitci $r0, $r0, 5
    bclr $r0, $r0, 30
    swi $r0, [$r6 - 248]
    /* 0x540002b4[15:8]: TX FIFO 1 ready threshold, 2. At the reset value of 4 the
     * last 128-byte read of a descriptor came out one 8-byte beat late now and then,
     * at 5 often and from 6 always; 1 to 3 were clean, at full rate. */
    lwi $r0, [$r6 - 76]
    load32 $r1, 0xffff00ff
    and $r0, $r0, $r1
    ori $r0, $r0, (2 << 8)
    swi $r0, [$r6 - 76]
    movi $r0, 0
    swi $r0, [$r6 - 252]  /* 0x54000204: mask DMA interrupts */
    /* Clear all our ring slots and 128-byte event headers. */
    load32 $r1, rx_RING
    movi $r2, (rx_RING_COUNT * 4)
rx_clear_ring:
    swi.bi $r0, [$r1], 4
    addi $r2, $r2, -1
    bnez $r2, rx_clear_ring
    load32 $r1, rx_HEADERS
    movi $r2, (rx_RING_COUNT * 32)
rx_clear_headers:
    swi.bi $r0, [$r1], 4
    addi $r2, $r2, -1
    bnez $r2, rx_clear_headers
    /* Initialize each event header with this acquisition's nonce. */
    load32 $r8, rx_HEADERS
    load32 $r9, rx_PAYLOAD
    movi $r10, rx_RING_COUNT
rx_initialize_slot:
    load32 $r0, (0x3800007c + rx_PAYLOAD_BYTES)
    swi $r0, [$r8 + 0]
    load32 $r0, (0x38000014 + rx_PAYLOAD_BYTES)
    swi $r0, [$r8 + 24]
    movi $r0, 0xed
    swi $r0, [$r8 + 28]
    movi $r0, 0xf5
    swi $r0, [$r8 + 32]
    lwi $r0, [$fp + 4]
    swi $r0, [$r8 + 40]
    addi $r8, $r8, 128
    addi $r9, $r9, rx_SLOT_STRIDE
    addi $r10, $r10, -1
    bnez $r10, rx_initialize_slot
    dsb
    swi $r7, [$r6 + 0]
    movi $r0, rx_RING_COUNT
    swi $r0, [$r6 + 4]
    movi $r0, 1
    swi $r0, [$r6 - 244] /* 0x5400020c: reset TX0 DMA index */
    movi $r0, 0
    swi $r0, [$r6 + 8]
    lwi $r0, [$r6 - 248]
    ori $r0, $r0, 1      /* TX enabled; RX remains disabled */
    swi $r0, [$r6 - 248]
    movi $r0, 1
    swi $r0, [$fp + 28]
    dsb
    /* RF script control block: clear, then advertise support. */
    load32 $r1, rx_CTRL
    movi $r0, 0
    movi $r2, 16
rx_clear_ctrl:
    swi.bi $r0, [$r1], 4
    addi $r2, $r2, -1
    bnez $r2, rx_clear_ctrl
    load32 $r1, rx_CTRL
    load32 $r0, rx_CTRL_MAGIC
    swi $r0, [$r1]
    dsb
    load32 $r0, BOOT_MAGIC
    swi $r0, [$fp]
    dsb
    movi $r4, 0          /* sequence */
    movi $r5, 0          /* producer index */
    swi $r4, [$fp + 108]
    load32 $r2, 100000000
rx_wait_go:
    lwi $r0, [$fp + 60]
    bnez $r0, rx_begin_stream
    lwi $r0, [$fp + 36]
    bnez $r0, rx_stopped
    addi $r2, $r2, -1
    bnez $r2, rx_wait_go
    movi $r0, 5
    j rx_finish
rx_begin_stream:
    load32 $r0, 0x89020068
    lwi $r0, [$r0]
    swi $r0, [$fp + 56]
    movi $r1, 0
    swi $r1, [$fp + 104]
    swi $r1, [$fp + 80]
    swi $r1, [$fp + 84]
rx_restart_capture:
    /* Reset only ICAP's capture cursor, after all DMA readers have drained. */
    load32 $r0, 0x80021090
    movi $r1, 0x4f1
    swi $r1, [$r0]
    dsb
    swi $r4, [$fp + 100]
    load32 $r0, 0x89020068
    lwi $r0, [$r0]
    swi $r0, [$fp + 88]
    movi $r0, 0
    swi $r0, [$fp + 64]  /* produced address units, modulo 2^32 */
    swi $r0, [$fp + 72]  /* last 16-bit producer index */
    swi $r0, [$fp + 92]  /* completed address units, modulo 2^32 */
    load32 $r0, 0x80021090
    movi $r1, 0x24f3
    movi $r3, 1
    swi $r3, [$fp + 108]
    swi $r1, [$r0]
rx_publish:
    lwi $r0, [$fp + 36]
    bnez $r0, rx_stopped
    jal rx_script_step
    lwi $r0, [$fp + 32]
    beqz $r0, rx_next_packet
    beq $r4, $r0, rx_done
rx_next_packet:
    /* Wait for the preceding SRAM descriptor before publishing the next one. */
    addi $r10, $r5, 1
    andi $r10, $r10, (rx_RING_COUNT - 1)
    load32 $r2, 100000000
rx_wait_space:
    lwi $r0, [$r6 + 12]
    sub $r1, $r5, $r0
    andi $r1, $r1, (rx_RING_COUNT - 1)
    sub $r1, $r4, $r1
    swi $r1, [$fp + 44]
    lwi $r0, [$fp + 100]
    sub $r1, $r1, $r0
    slli $r1, $r1, 11
    swi $r1, [$fp + 92]
    rx_observe_source
    jal rx_script_step
    lwi $r0, [$r6 + 12]
    /* SRAM reads require serial descriptors on this part. Multiple queued
     * SRAM packets have reproduced silent payload corruption. */
    beq $r0, $r5, rx_space_ready
    lwi $r0, [$fp + 36]
    bnez $r0, rx_stopped
    addi $r2, $r2, -1
    bnez $r2, rx_wait_space
    movi $r0, 4
    j rx_finish
rx_space_ready:
    lwi $r1, [$fp + 100]
    sub $r1, $r4, $r1
    slli $r1, $r1, 11
    swi $r1, [$fp + 92]
    load32 $r2, 1000000
rx_wait_source:
    lwi $r0, [$fp + 36]
    bnez $r0, rx_stopped
    jal rx_script_step      /* before rx_observe_source, whose r0 the test below uses */
    rx_observe_source
    slti $r3, $r0, (rx_PAYLOAD_BYTES / 4)
    beqz $r3, rx_source_ready
    addi $r2, $r2, -1
    bnez $r2, rx_wait_source
    movi $r10, 10
    j rx_drain
rx_source_ready:
    slli $r0, $r5, 7
    load32 $r8, rx_HEADERS
    add $r8, $r8, $r0
    /* A slot previously used for a gap must become an ordinary data header. */
    load32 $r0, (0x3800007c + rx_PAYLOAD_BYTES)
    swi $r0, [$r8]
    load32 $r0, (0x38000014 + rx_PAYLOAD_BYTES)
    swi $r0, [$r8 + 24]
    movi $r0, 0xf5
    swi $r0, [$r8 + 32]
    movi $r0, 0
    swi $r0, [$r8 + 8]
    swi $r0, [$r8 + 12]
    /* Direct DMA from SRAM: no CPU copying or sample conversion.
     * USB consumes four bytes past the length in the event's RXD0 word. They come
     * from the header slot, as zeros after its 124 bytes: read from SRAM after the
     * payload instead, 8,196 bytes in all, the odd tail left the DMA engine one
     * 8-byte beat off now and then, and a later 128-byte line of the payload came
     * out with its first unit doubled and its last lost, at every rate.
     * The header is 128 bytes, not the 48 it needs, so every event is a whole
     * number of 128-byte lines and keeps the payload's lines aligned in the USB
     * aggregate: with 48, an aggregate that reached about 44.6 KiB had the same
     * lines written eight bytes late. */
    lwi $r0, [$fp + 100]
    sub $r0, $r4, $r0
    andi $r0, $r0, 31
    slli $r0, $r0, 13
    load32 $r9, 0xe0200000
    add $r9, $r9, $r0
    swi $r4, [$r8 + 36]
    slli $r0, $r5, 4
    add $r0, $r7, $r0
    swi $r8, [$r0]
    swi $r9, [$r0 + 8]
    movi $r1, 0
    swi $r1, [$r0 + 12]
    load32 $r1, ((128 << 16) | (1 << 14) | rx_PAYLOAD_BYTES)
    swi $r1, [$r0 + 4]
    dsb
    addi $r5, $r10, 0
    swi $r5, [$r6 + 8]
    addi $r4, $r4, 1
    swi $r4, [$fp + 40]
    j rx_publish
rx_done:
    movi $r10, 2
    j rx_drain
rx_stopped:
    movi $r10, 3
rx_drain:
    /* Drain before disabling SRAM. The final source packet is untrusted after
     * a source fault, so the ordered marker tells the host to discard it. */
    load32 $r2, 100000000
rx_wait_dma:
    /* A normal STOP must still detect overwrite of its final descriptor. */
    lwi $r0, [$fp + 108]
    beqz $r0, rx_drain_fault
    slti $r0, $r10, 8
    beqz $r0, rx_drain_fault
    rx_observe_source
rx_drain_fault:
    lwi $r0, [$r6 + 12]
    beq $r0, $r5, rx_completed
    addi $r2, $r2, -1
    bnez $r2, rx_wait_dma
    movi $r0, 4
    j rx_finish
rx_completed:
    swi $r4, [$fp + 44]
    slti $r0, $r10, 8
    bnez $r0, rx_terminal
    slti $r0, $r10, 10
    beqz $r0, rx_terminal
    lwi $r0, [$fp + 96]
    andi $r0, $r0, 1
    beqz $r0, rx_terminal
    lwi $r0, [$fp + 32]
    bnez $r0, rx_terminal
    lwi $r0, [$r6 - 496]
    bnez $r0, rx_terminal
    j rx_recover_source
rx_terminal:
    addi $r0, $r10, 0
    j rx_finish
rx_recover_source:
    /* The RF chain stays configured. Stop only the SRAM writer, and keep it
     * stopped until the ordered gap marker has left the device DMA engine. */
    load32 $r0, 0x80021090
    movi $r1, 0x4f0
    swi $r1, [$r0]
    movi $r1, 0
    swi $r1, [$fp + 108]
    dsb
    slli $r0, $r5, 7
    load32 $r8, rx_HEADERS
    add $r8, $r8, $r0
    load32 $r0, 0x3800007c
    swi $r0, [$r8]
    swi $r10, [$r8 + 8]
    lwi $r0, [$fp + 104]
    addi $r0, $r0, 1
    swi $r0, [$fp + 104]
    swi $r0, [$r8 + 12]
    load32 $r0, 0x38000014
    swi $r0, [$r8 + 24]
    movi $r0, 0xf6
    swi $r0, [$r8 + 32]
    swi $r4, [$r8 + 36]
    /* Both marker fragments are in MCU data RAM, not the stopped SRAM path. The
     * marker is 128 bytes, like a data header, so the events after it in the
     * same USB aggregate stay 128-byte aligned. */
    slli $r0, $r5, 4
    add $r0, $r7, $r0
    swi $r8, [$r0]
    addi $r1, $r8, 124
    swi $r1, [$r0 + 8]
    movi $r1, 0
    swi $r1, [$r0 + 12]
    load32 $r1, ((124 << 16) | (1 << 14) | 4)
    swi $r1, [$r0 + 4]
    dsb
    addi $r5, $r5, 1
    andi $r5, $r5, (rx_RING_COUNT - 1)
    swi $r5, [$r6 + 8]
    load32 $r2, 100000000
rx_wait_marker:
    lwi $r0, [$r6 + 12]
    beq $r0, $r5, rx_marker_complete
    addi $r2, $r2, -1
    bnez $r2, rx_wait_marker
    movi $r0, 4
    j rx_finish
rx_marker_complete:
    lwi $r0, [$r6 - 496]
    bnez $r0, rx_terminal
    lwi $r0, [$fp + 36]
    bnez $r0, rx_stopped
    j rx_restart_capture
rx_initial_busy:
    movi $r0, 6
rx_finish:
    addi $r10, $r0, 0
    load32 $r0, 0x80021090
    movi $r1, 0x4f0
    swi $r1, [$r0]
    lwi $r1, [$r0]
    swi $r1, [$fp + 68]
    lwi $r1, [$r0 + 36]
    lwi $r2, [$fp + 72]
    swi $r1, [$fp + 72]
    sub $r1, $r1, $r2
    zeh33 $r1, $r1
    lwi $r2, [$fp + 64]
    add $r1, $r1, $r2
    swi $r1, [$fp + 64]
    load32 $r0, 0x89020068
    lwi $r0, [$r0]
    lwi $r1, [$fp + 56]
    sub $r0, $r0, $r1
    swi $r0, [$fp + 48]
    lwi $r0, [$r6 - 496] /* 0x54000110: DMA errors */
    swi $r0, [$fp + 52]
    dsb
    /* The capture has stopped and the last descriptor is drained. Give the SRAM back before the host may see that it is over. */
    load32 $r1, 0x88009004
    lwi $r0, [$r1]
    sethi $r2, 0xf0fff
    ori $r2, $r2, 0xfff
    and $r0, $r0, $r2
    swi $r0, [$r1]
    dsb
    swi $r10, [$fp + 28] /* Publish terminal state after all result fields. */
    dsb
    j receive_done       /* back to the command loop */
rx_timing_fault:
    movi $r10, 8
    j rx_drain
rx_source_overrun:
    movi $r10, 9
    j rx_drain

    /* SPI launch helpers: r3 = port << 13 | address. Scratch r0/r1. */
    .macro rx_spi_launch_read
    load32 $r1, rx_SPI_BASE
    lwi $r0, [$r1 + 16]
    srli $r0, $r0, 16
    slli $r0, $r0, 16
    or $r0, $r0, $r3
    ori $r0, $r0, 0x1000
    swi $r0, [$r1 + 16]
    movi $r0, 0
    swi $r0, [$r1 + 20]
    .endm
    /* r3 = port << 13 | address, r8 = value. */
    .macro rx_spi_launch_write
    load32 $r1, rx_SPI_BASE
    lwi $r0, [$r1 + 16]
    srli $r0, $r0, 16
    slli $r0, $r0, 16
    or $r0, $r0, $r3
    swi $r0, [$r1 + 16]
    swi $r8, [$r1 + 20]
    .endm
    .macro rx_low24 reg
    slli \reg, \reg, 8
    srli \reg, \reg, 8
    .endm
    .macro rx_set_phase value
    movi $r0, \value
    swi $r0, [$r9 + 32]
    .endm

    /* One step of the RF script, called from the stream loop. Uses r0, r1, r3,
     * r8, r9 and lp only; none is live at the call sites. */
rx_script_step:
    load32 $r9, rx_CTRL
    lwi $r0, [$r9 + 8]
    lwi $r1, [$r9 + 12]
    bne $r0, $r1, rx_step_active
    ret
rx_step_active:
    lwi $r8, [$r9 + 44]
    bnez $r8, rx_step_started
    lwi $r8, [$r9 + 4]
    swi $r8, [$r9 + 44]
    movi $r0, 0
    swi $r0, [$r9 + 16]
    swi $r0, [$r9 + 32]
    load32 $r0, 0x89020068
    lwi $r0, [$r0]
    swi $r0, [$r9 + 36]
rx_step_started:
    load32 $r0, rx_SPI_BASE
    lwi $r0, [$r0]
    andi $r0, $r0, 2
    beqz $r0, rx_step_idle
    ret
rx_step_idle:
    lwi $r3, [$r8]
    srli $r0, $r3, 24
    beqz $r0, rx_step_end
    lwi $r1, [$r9 + 32]
    bnez $r1, rx_step_result
    /* Phase 0: launch the operation's first transaction. */
    movi $r1, 1
    beq $r0, $r1, rx_launch_write_a
    movi $r1, 2
    beq $r0, $r1, rx_launch_own_read
    movi $r1, 3
    beq $r0, $r1, rx_launch_poll
    movi $r1, 4
    beq $r0, $r1, rx_launch_latch
    movi $r1, 5
    beq $r0, $r1, rx_launch_own_read
    movi $r0, 3
    swi $r0, [$r9 + 16]
    j rx_step_end
rx_launch_write_a:
    rx_low24 $r3
    lwi $r8, [$r8 + 4]
    rx_spi_launch_write
    j rx_step_advance
rx_launch_poll:
    load32 $r0, 0x89020068
    lwi $r0, [$r0]
    swi $r0, [$r9 + 24]
rx_launch_own_read:
    rx_low24 $r3
    rx_spi_launch_read
    rx_set_phase 1
    ret
rx_launch_latch:
    lwi $r3, [$r8 + 4]
    rx_low24 $r3
    rx_spi_launch_read
    rx_set_phase 1
    ret
rx_step_result:
    /* Phase 1 or 2: the bridge is idle, so the read result is valid. */
    load32 $r1, rx_SPI_BASE
    lwi $r0, [$r1 + 24]
    lwi $r1, [$r9 + 32]
    movi $r8, 2
    beq $r1, $r8, rx_latch_write
    srli $r1, $r3, 24
    movi $r8, 3
    beq $r1, $r8, rx_poll_result
    movi $r8, 4
    beq $r1, $r8, rx_latch_source
    movi $r8, 5
    beq $r1, $r8, rx_capture_result
    /* Read-modify-write. */
    lwi $r8, [$r9 + 44]
    lwi $r1, [$r8 + 4]
    bitc $r0, $r0, $r1
    lwi $r1, [$r8 + 8]
    or $r8, $r0, $r1
    rx_low24 $r3
    rx_spi_launch_write
    j rx_step_advance
rx_capture_result:
    lwi $r8, [$r9 + 44]
    lwi $r1, [$r8 + 8]
    andi $r1, $r1, 3
    slli $r1, $r1, 2
    add $r1, $r1, $r9
    swi $r0, [$r1 + 48]
    j rx_step_advance
rx_poll_result:
    lwi $r8, [$r9 + 44]
    lwi $r1, [$r8 + 4]
    and $r0, $r0, $r1
    lwi $r1, [$r8 + 8]
    beq $r0, $r1, rx_step_advance
    load32 $r0, 0x89020068
    lwi $r0, [$r0]
    lwi $r1, [$r9 + 24]
    sub $r0, $r0, $r1
    movi $r1, 2000
    slt $r0, $r1, $r0
    beqz $r0, rx_poll_again
    movi $r0, 1
    swi $r0, [$r9 + 16]
    j rx_step_advance
rx_poll_again:
    rx_low24 $r3
    rx_spi_launch_read
    ret
rx_latch_source:
    andi $r0, $r0, 7
    slli $r0, $r0, 22
    swi $r0, [$r9 + 40]
    rx_low24 $r3
    rx_spi_launch_read
    rx_set_phase 2
    ret
rx_latch_write:
    load32 $r1, 0x01c00000
    bitc $r0, $r0, $r1
    lwi $r1, [$r9 + 40]
    or $r8, $r0, $r1
    rx_low24 $r3
    rx_spi_launch_write
rx_step_advance:
    lwi $r8, [$r9 + 44]
    addi $r8, $r8, 12
    swi $r8, [$r9 + 44]
    rx_set_phase 0
    ret
rx_step_end:
    load32 $r0, 0x89020068
    lwi $r0, [$r0]
    lwi $r1, [$r9 + 36]
    sub $r0, $r0, $r1
    swi $r0, [$r9 + 20]
    movi $r0, 0
    swi $r0, [$r9 + 44]
    dsb
    lwi $r0, [$r9 + 8]
    swi $r0, [$r9 + 12]   /* publish completion last */
    dsb
    ret

