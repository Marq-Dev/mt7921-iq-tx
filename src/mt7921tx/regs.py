# SPDX-License-Identifier: MIT
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""Addresses, mailbox offsets and measured constants.

The names are those of docs/registers.md and firmware/include. What is known about each register, and from where, is written
down there and not here.
"""

# The USB requests of the Wi-Fi interface: request type and number, as in Linux's mt76 driver.
READ, WRITE = (0xdf, 0x63), (0x5f, 0x66)             # chip registers and memory
BRIDGE_READ, BRIDGE_WRITE = (0xc0, 0x63), (0x40, 0x66)       # the SPI bridge to the analog chip needs these request types
USB_READ, USB_WRITE = (0xde, 1), (0x5e, 2)           # registers of the USB block itself
POWER_ON = (0x5f, 4)
READ_BLOCK, WRITE_BLOCK = 64, 512                    # bytes in one request
TIMEOUT_MS = 300
OUT_DATA, OUT_COMMAND, IN_EVENT = 0x04, 0x08, 0x84   # bulk endpoints: download agent, ROM commands, answers

# The program's place, and its mailbox (firmware/include/mailbox.inc)
ENTRY = 0x00915000
MAILBOX = 0x00407c00
BOOT_MAGIC, RESPONSE_XOR, UNSET, CANARY = 0x41495242, 0xb1771a5d, 0xffffffff, 0x5a17c0de
MB_NONCE, MB_RESPONSE, MB_STATE, MB_COMMAND, MB_POWER_ON, MB_DONE = 0x04, 0x08, 0x1c, 0x3c, 0x4c, 0x54
MB_CANARY, MB_OPS, MB_PHASE = 0xbc, 0x100, 0x2a0
MB_REARM, MB_NULL_I, MB_NULL_Q, MB_PERIOD, MB_COUNT, MB_LIMIT_US, MB_MORE_COUNT = 0x360, 0x368, 0x36c, 0x370, 0x374, 0x378, 0x37c
MB_PLAYED, MB_ELAPSED_US, MB_END, MB_MARK, MB_PROGRESS, MB_MORE_CYCLES = 0x380, 0x384, 0x388, 0x38c, 0x390, 0x394
MB_LATE, MB_WORST, MB_SUM, MB_SHARED_END, MB_LAPS, MB_AGENT_STATE, MB_AGENT_BUSY = 0x39c, 0x3a0, 0x3ac, 0x3b0, 0x3b4, 0x3b8, 0x3bc
MB_BUS_NOTES, MB_PLACE, MB_FIRST, MB_ARM_OFFSET, MB_ARM_CYCLE, MB_ARM_LATE = 0x3c0, 0x3e0, 0x3e4, 0x3e8, 0x3ec, 0x3f0
CMD_REGISTERS, CMD_PLAY_IQ, CMD_RECEIVE, CMD_LISTEN, CMD_ARM, CMD_LOOP, CMD_PLAY_TONES = 1, 8, 9, 10, 11, 12, 13

# The ring, the shared memory behind it, and the word in which the program looks for a lap's mark
RING, LAP, BLOCK = 0x02044000, 20480, 4096           # words
SHARED, FETCHED = 0xe0200000, 0x0204317c
MARK_IQ, MARK_TONES = 0x4000, 1                      # set in every second lap

TIMER = 0x89020068                                   # the chip's microseconds
CPU_HZ = 128e6
TICKS = CPU_HZ * 256                                 # a period is given in 1/256 of a CPU cycle

# Transmit path of the PHY, port 0. Port 1's registers are 0x10000 further, except for TX_ARM, whose second word follows by 8
TONE_CTL, TONE_DC, TONE_CFG, TONE_PATH = 0x8308fc00, 0x8308fc08, 0x8308fc0c, 0x8308fc20
TX_GAIN_CTL = 0x8300c000, 0x8301c000
TX_ARM, TX_ARM2 = 0x830ad4d0, 0x830ad4d8
TX_ARM_ON = 0x111f1f01
TX_POWER, TX_FRONT = 0x8300c508, (0x8300d008, 0x8301d008)
CLOCK_GATES = 0x83080004, 0x83080008, 0x83090004, 0x83090008
RST_CTRL = 0x83080014
MAC_CTRL, MAC_RX_OFF = 0x820e3000, 1 << 9

# The CPU's bus: 960 / (field + 2) MHz
BUS_CLOCK, BUS_FIELD = 0x81026004, 0xfc
BUS_MHZ = {80: 10, 160: 4}                           # the field for each

# Download agent, and the DMA direction that it needs
AGENT_ADDRESS, AGENT_LENGTH, AGENT_STATE, AGENT_DONE = 0x54000800, 0x54000804, 0x54000808, 0x25
DMA_CONFIG, DMA_RECEIVE, DMA_BUSY = 0x54000208, 1 << 2, 10
USB_DMA, USB_DOWNLOAD = 0x74000008, 1 << 3

# Copy engine: channels and offsets (names as in MediaTek's published mt_dma.c for the MT6582)
COPY, FETCHER = 0x80010200, 0x80010300
INT_FLAG, INT_EN, START, STOP, FLUSH, CON, SRC, DST, LEN, WRAP, JUMP = 0, 4, 8, 0x10, 0x14, 0x18, 0x1c, 0x20, 0x24, 0x28, 0x2c
CON_WORDS, CON_SOURCE_LOOPS, CON_SLOW = 0x22000000, 0x8000, 0x4

# The analog chip behind the SPI bridge. Bank: (number, offset of its command register, busy bit)
BRIDGE = 0x7c004000
BANKS = {'0': (0, 0x10, 2), '1': (1, 0x10, 2), 'top': (5, 0x50, 0x20)}
PATH_ASKED, PATH_HOLD, PATH_STATE, PATH_ROUTES = 0x1e4, 0x1e8, 0x250, (0x240, 0x950)
PATH_STANDBY, PATH_SENDING, PATH_HELD = 0x23c1, 0x1f823c5, 1 << 31

READY = 0x7c0600f0                                   # MT_CONN_ON_MISC
CHIP_ID = 0x70010200

# Frequencies that were tried, in MHz. A signal 5 MHz wide stays within 2400 to 2483.5 on all of the first ones
FREQUENCIES = (*range(2403, 2482), 5180, 5240, 5745, 5785, 5825)
