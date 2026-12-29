# SPDX-License-Identifier: MIT
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""One adapter from opening it to letting it go: start the program, tune, compare the clocks, practise, play, clean up."""
import sys
import time

import numpy as np

from . import analog, boot, engine, generator, player, realtime, regs, samples, settings, turnaround
from .chip import Chip
from .usb import Port

PRACTICE = 1.                                        # seconds


class Session:
    """An adapter with the program running and tuned.

    wanted: None for a warm start, where the vendor firmware has set the radio up since the adapter was plugged in. Else what
    settings.kept or settings.published give."""
    def __init__(self, image, mhz, wanted=None, port=None, real=None, log=lambda text: print(text, file=sys.stderr, flush=True)):
        self.image, self.mhz, self.wanted, self.log = image, mhz, wanted, log
        self.real, self.pace, self.port, self.changed = real or realtime.scheduler(), None, port or Port(), None
        if not self.port.identity.get('measured_layout'):
            log('This adapter has another USB layout than the one that was measured. Its antenna ports may differ, too.')
        self.chip = Chip(self.port)
        try:
            self.load()
        except BaseException:
            self.close()
            raise

    def load(self):
        if self.wanted:
            self.started = settings.load(self.chip, self.image, self.mhz, self.wanted)
        else:
            self.started = boot.start(self.chip, self.image)
            if not settings.set_up(self.chip):
                self.log('The clocks are not as the vendor firmware leaves them. Has it run since the adapter was plugged in? If not, nothing will be heard.')
            self.started['tuned'] = analog.tune(self.chip.analog, self.mhz)
        self.started['transmit_gain'] = self.gain()
        return self.started

    def gain(self):
        return analog.transmit_gain(self.chip.analog)

    def null(self, power=0):
        """The I/Q value at which no carrier is left, for the transmit gain that the adapter has now."""
        return generator.null(self.mhz, power, self.gain() != 79)

    def practise(self, period=player.USUAL):
        """A play with the generator off. The first one after a start sometimes gets stuck, and then a new start helps.

        Compares the clocks, too, unless that is done."""
        self.pace = self.pace or player.compare(self.chip, self.real.clock)
        count = int(PRACTICE * regs.TICKS / period) // player.CHUNK * player.CHUNK
        words = player.Words(player.mark(np.full(count, samples.words(np.array([generator.NULL]))[0], np.uint32)))
        for again in (True, False):
            try:
                got = player.play(self.chip, words, period, real=self.real, pace=self.pace)
                if got['fault']:
                    raise RuntimeError(got['fault'])
                return got
            except (OSError, RuntimeError) as e:
                if not again:
                    raise RuntimeError(f'the practice run failed twice: {e}') from e
                self.log(f'The practice run failed ({e}). Starting the program once more.')
                self.stop()
                self.load()

    def play(self, signal, period=player.USUAL, power=None, **options):
        got = player.play(self.chip, signal, period, power, real=self.real, **{'pace': self.pace, **options})
        self.chip.agent_ready = self.chip.agent_ready and not signal.endless     # so that the next load looks at the agent first
        return got

    def stop(self):
        """Generator and copy engine off, whatever state they are in. True if they are."""
        return all([generator.stop(self.chip), engine.halt(self.chip)])

    # ---- let another program receive in between

    def remember(self):
        """Note the settings that receiving changes, before the first time."""
        self.changed = {(b, a): self.chip.analog.get(b, a) for b, a in turnaround.CHANGED}

    def lend(self):
        """The transmitter goes off and the adapter is let go. The program on the chip goes on running, and can be told to receive."""
        if not self.changed:
            raise RuntimeError('remember() comes first')
        if not self.stop():
            raise RuntimeError('the transmitter does not go off')
        self.port.close(attach=False)

    def take_back(self, tries=50):
        """After receiving: open the adapter again, look whether the program waits, write back what has changed, and tune."""
        for n in range(tries):
            try:
                self.port = self.port.again()
                break
            except OSError:                          # the system may need a moment to let go of it
                if n == tries - 1:
                    raise
                time.sleep(.01)
        self.chip = Chip(self.port)
        turnaround.awake(self.chip)
        for (bank, address), value in self.changed.items():
            self.chip.analog.put(bank, address, value)
        self.started['tuned'] = analog.tune(self.chip.analog, self.mhz)

    def close(self):
        if not self.port.is_open():                  # lent, and it was confirmed before that the transmitter is off
            return
        try:
            if not self.stop():
                self.log('COULD NOT CONFIRM THAT THE TRANSMITTER IS OFF. UNPLUG THE ADAPTER.')
        except (OSError, RuntimeError) as e:
            self.log(f'COULD NOT CONFIRM THAT THE TRANSMITTER IS OFF ({e}). UNPLUG THE ADAPTER.')
        finally:
            self.port.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
