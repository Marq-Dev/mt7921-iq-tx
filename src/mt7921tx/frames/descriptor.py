# SPDX-License-Identifier: BSD-3-Clause-Clear AND MIT
# Copyright (C) 2020, 2022 MediaTek Inc. (Linux mt76): layout of the descriptor and of the driver's commands
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""The bytes that go to the vendor firmware: a frame with its descriptor, and three of the driver's commands. Nothing here talks to an adapter.

The descriptor is the one that Linux's mt76 driver writes (mt76_connac2_mac_write_txwi and mt7921_usb_sdio_tx_prepare_skb), with three choices of
our own: the rate, one attempt instead of 15, and no acknowledgement. Without the first the driver would send at the lowest rate of all."""
import struct

WIDTHS = {20: 0, 40: 1, 80: 2}                       # the chip's numbers for MHz
# Wi-Fi 6 for one user, 6.4 us of training, guard interval code 3: reserved in the standard, 0.4 us (measured)
HE_SU, TWICE_TRAINING, SHORT_GUARD = 8, 1, 3
DATA, QOS_DATA, SHORT_FORMAT, QUEUE = 2 << 4, 2 << 4 | 8, 1, 1
STATION_ENTRY = 19                                   # the monitor interface's own (mt76, mt7921/main.c)
LARGEST = 7800                                       # bytes of a frame. 11,218 hung the chip, the driver allows 7,935
EVENT, POWER_TABLE = 7, 162                          # an answer to a command, bytes of one power table


def seconds(symbols, short=True):
    """How long a transmission of so many symbols is on the air (measured)."""
    around, each = (43.2e-6, 13.2e-6) if short else (59.2e-6, 13.6e-6)
    return around + each * symbols


def _with_length(body):
    return struct.pack('<I', len(body)) + body + bytes(-(len(body) + 4) % 4 + 4)


def _number(frame):
    return struct.unpack_from('<H', frame, 22)[0] >> 4


def single(frame, mhz=20, short=True, mcs=11, ldpc=True, port=1):
    """The descriptor of a frame that goes out by itself, once, at a fixed rate, without an answer. `port`: 1 or 2."""
    rate = (HE_SU << 6 | mcs) << 16 | SHORT_GUARD * bool(short) << 14 | TWICE_TRAINING << 12 | bool(ldpc) << 11
    return struct.pack('<16I',
                       QUEUE << 25 | SHORT_FORMAT << 23 | len(frame) + 64,
                       1 << 31 | 2 << 16 | 24 // 2 << 11 | STATION_ENTRY,       # long format, 802.11 header, its length, station entry
                       1 << 31 | 1 << 13 | DATA,                                # fixed rate, HTC_VLD as in mt76, data frame
                       1 << 31 | _number(frame) << 16 | 1 << 28 | 1 << 11 | 1,  # our sequence number, no block ack, one attempt, no ack
                       0, 0,
                       rate | 1 << 2 | WIDTHS[mhz],                             # rate, fixed bandwidth
                       (port - 1) << 11,                                        # one path only, no aggregation
                       DATA, *[0] * 7)


def joinable(frame, tid=0):
    """The descriptor of a QoS frame that the chip may join with others of the same traffic number. Rate, width and path then come from the
    station table (`station`), because a fixed rate forbids joining."""
    return struct.pack('<16I',
                       QUEUE << 25 | SHORT_FORMAT << 23 | len(frame) + 64,
                       1 << 31 | tid << 20 | 2 << 16 | 26 // 2 << 11 | STATION_ENTRY,
                       QOS_DATA,
                       1 << 31 | _number(frame) << 16 | 1 << 11,
                       0, 0, 0, 0, QOS_DATA, *[0] * 7)


def packet(descriptor, frame):
    """One bulk transfer with one frame."""
    return _with_length(descriptor + frame)


def together(packets):
    """Several frames in one bulk transfer: each with its length in front, one empty word at the end, as the vendor's own driver does it."""
    return b''.join(p[:-4] for p in packets) + bytes(4)


def station(mhz=20, short=True, port=1):
    """What the station table has to say for joined frames at MCS 11 with LDPC: (word, bits, value). Field names as in the vendor's published
    cmm_asic_connac2x.h (gen4m)."""
    code, w = HE_SU << 6 | 11, 2 * WIDTHS[mhz]
    guard, longest = SHORT_GUARD if short else 0, 7                              # code 7: up to 64 frames in one transmission
    return [(2, 0xf << 27, 0xf << 27),                                           # QoS, HT, VHT and HE on
            (4, 1 << 27 | 7 << 29, 1 << 27 | 1 << 31),                           # LDPC, an answer is expected, nothing is dropped
            (5, 0xc30007ff | 0x3f << 16, 7 | 3 << 3),                            # longest joining, no request to send. The chip keeps bits 28 and 29 itself
            (6, 0xf | 0xf << 12, longest | longest << 12),                       # may be joined: traffic numbers 0 and 3
            # never narrower, path, training, guard interval
            (7, 7 | 0x1f << 7 | 3 << 16 + w | 3 << 24 + w, 7 | port - 1 << 7 | 1 << 16 + w | guard << 24 + w),
            (9, 0x1f << 16 | 3 << 21 | 7 << 29, WIDTHS[mhz] << 21)] + [(i, 0x3fff3fff, code << 16 | code) for i in range(10, 14)]


# ---- the driver's commands

def command(which, number, data):
    """As the driver packs its commands (mt7921_mcu_fill_message). `number`: 1 to 15, the answer has it too."""
    head = struct.pack('<8I', 0x20 << 25 | 2 << 23 | 64 + len(data), 1 << 31 | 1 << 16, *[0] * 6)
    return _with_length(head + struct.pack('<HHBBBBBBBB20x', 32 + len(data), 1 << 15 | 0x20 << 10, which, 0xa0, 1, number, 0, 0, 0, 0) + data)


def power_question(number=9):
    """Command 0xd0, "get transmit power" (mt7921_get_txpwr_info). It only reads."""
    return command(0xd0, number, struct.pack('<BBHB3x', 0, 0, 0, 0))


def no_waiting(number=10):
    """Command 0x1d, "set EDCA parameters" (mt7921_mcu_set_tx), for all four queues: no random wait, then the shortest usual pause, 16 us and
    two slots of 9 us. The chip still listens before it sends. Forgotten when the firmware is loaded again."""
    return command(0x1d, number, struct.pack('<HHHHBB', 0, 0, 0, 2, 0, 0) * 4 + bytes(4))


def power_answer(raw, number=9):
    """(channel, dBm as the hardware will use them) from the answer. None: some other message.

    The rows: four rates of 802.11b, eight of 802.11a/g, then twelve each for Wi-Fi 6 at 20, 40 and 80 MHz."""
    if len(raw) < 44 + 3 * POWER_TABLE or raw[3] >> 3 != EVENT or raw[29] != number:
        return None
    table = raw[44 + 2 * POWER_TABLE:44 + 3 * POWER_TABLE]                       # the third table is what the hardware gets
    rows = table[1:13] + table[114:150]
    return raw[40], [v / 2 for v in struct.unpack(f'{len(rows)}b', rows)]


def that_count(channel, dbm, mhz):
    """The rows that matter for transmissions up to this width. 802.11b exists only at 2.4 GHz, and at 5 GHz its rows hold no limit."""
    return dbm[4 * (channel > 14):24 + 12 * WIDTHS[mhz]]


def told(vector):
    """What the MAC told the radio for the last transmission, in words. `vector`: twelve words (names: gen4m, CONNAC2X_TXV_*). Checked
    with frames that were recorded."""
    power = vector[0] >> 16 & 255
    return {'mode': vector[0] >> 12 & 15, 'width': vector[0] >> 8 & 7, 'dbm': (power - 256 * (power > 127)) / 2,
            'rate': vector[8] & 127, 'ldpc': vector[8] >> 7 & 1, 'guard': vector[3] >> 26 & 3, 'symbols': vector[4] >> 16 & 511, 'bytes': vector[10] & 0xfffff}
