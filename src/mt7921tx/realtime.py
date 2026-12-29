# SPDX-License-Identifier: MIT
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""Keeping the feeding thread on time.

The adapter holds a few milliseconds of signal, so a play ends when the host pauses for longer. An ordinary thread does pause: 32 ms
at worst in five minutes on a busy Mac. With a time-constraint policy it was never more than 0.01 ms late there (measured). On Linux
the counterpart is SCHED_FIFO, which needs root or CAP_SYS_NICE. That way is untested with an adapter.
"""
from array import array
import ctypes
import os
import sys
import time

ORDINARY, TIME_CONSTRAINT = 1, 2                     # THREAD_EXTENDED_POLICY, THREAD_TIME_CONSTRAINT_POLICY
PRIORITY = 50                                        # of 1 to 99 for SCHED_FIFO
SPIN = 3e-4                                          # seconds before the time at which waiting turns into looking at the clock


def lock_memory(view, on=True):
    """Keep this memory from being paged out (mlock), or no longer. True if the system agreed."""
    call = getattr(ctypes.CDLL(None), 'mlock' if on else 'munlock')
    return not call(ctypes.c_void_p(view.ctypes.data), ctypes.c_size_t(view.nbytes))


class Notes:
    """Rows of numbers in memory that is set aside beforehand.

    A list that grows asks for more memory now and then. One such moment took 5 to 44 ms (measured on a Mac), and the ring ran empty."""
    def __init__(self, rows, columns):
        self.columns, self.count, self.values = columns, 0, array('d', bytes(8 * rows * columns))

    def add(self, *row):
        at = self.count * self.columns
        for i, v in enumerate(row):
            self.values[at + i] = v
        self.count += 1

    def rows(self):
        return [tuple(self.values[n * self.columns:(n + 1) * self.columns]) for n in range(self.count)]


class MacOS:
    """Every thread of this process gets a time-constraint policy, also the one in which libusb hears that a transfer has ended."""
    def __init__(self):
        lib = self.lib = ctypes.CDLL(None)
        lib.mach_wait_until.argtypes, lib.mach_absolute_time.restype = [ctypes.c_uint64], ctypes.c_uint64
        scale = (ctypes.c_uint32 * 2)()
        lib.mach_timebase_info(scale)
        self.ticks = scale[1] / scale[0] * 1e9       # per second

    def start(self, period=3e-3, work=1e-3, within=2e-3):
        self._policy(TIME_CONSTRAINT, *(int(x * self.ticks) for x in (period, work, within)), 1)
        return True

    def stop(self):
        """Back to an ordinary thread. macOS slowed long work under the other policy to a fifth (measured)."""
        self._policy(ORDINARY, 1)

    def _policy(self, kind, *values):
        task = ctypes.c_uint32.in_dll(self.lib, 'mach_task_self_')
        threads, count = ctypes.POINTER(ctypes.c_uint32)(), ctypes.c_uint32()
        if self.lib.task_threads(task, ctypes.byref(threads), ctypes.byref(count)):
            raise OSError('no list of threads')
        for i in range(count.value):
            if self.lib.thread_policy_set(ctypes.c_uint32(threads[i]), kind, (ctypes.c_uint32 * len(values))(*values), len(values)):
                raise OSError('macOS refused the policy')

    def clock(self):
        """The counter that wait() goes by, in seconds."""
        return self.lib.mach_absolute_time() / self.ticks

    def wait(self, clock, at):
        self.lib.mach_wait_until(int(at * self.ticks) + 1)


class Linux:
    """SCHED_FIFO if the system allows it. Otherwise everything works the same, only with less room for a busy computer."""
    def start(self):
        try:
            os.sched_setscheduler(0, os.SCHED_FIFO, os.sched_param(PRIORITY))
        except (PermissionError, AttributeError):
            return False
        return True

    def stop(self):
        if hasattr(os, 'sched_setscheduler') and os.sched_getscheduler(0) == os.SCHED_FIFO:
            os.sched_setscheduler(0, os.SCHED_OTHER, os.sched_param(0))

    @staticmethod
    def clock():
        """Not the ordinary monotonic clock: that one is pulled towards internet time, by 0.4 % for a while after a start (measured)."""
        return time.clock_gettime(time.CLOCK_MONOTONIC_RAW) if hasattr(time, 'CLOCK_MONOTONIC_RAW') else time.monotonic()

    def wait(self, clock, at):
        while (left := at - clock()) > 0:
            if left > SPIN:
                time.sleep(left - SPIN)


def scheduler():
    return MacOS() if sys.platform == 'darwin' else Linux()


def hurry():
    """Keep the calling thread on the fast cores of a Mac while other programs keep it busy. Each thread has to ask by itself."""
    if sys.platform == 'darwin':
        ctypes.CDLL(None).pthread_set_qos_class_self_np(0x21, 0)       # QOS_CLASS_USER_INTERACTIVE
