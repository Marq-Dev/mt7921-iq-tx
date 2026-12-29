# SPDX-License-Identifier: MIT
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""The fast parts in C. They are compiled for this very computer when they are first needed, with whatever `cc` is."""
import ctypes
from functools import cache
from hashlib import sha256
import os
from pathlib import Path
import platform
import subprocess

FLAGS = '-O3', '-ffast-math', '-fno-finite-math-only', '-std=c11', '-Wall', '-Wextra', '-shared', '-fPIC'
TUNED = '-mcpu=native' if platform.machine() in ('arm64', 'aarch64') else '-march=native'


def _folder():
    folder = Path(os.environ.get('XDG_CACHE_HOME') or Path.home() / '.cache') / 'mt7921tx'
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    return folder


@cache
def library(name):
    """The shared library made of NAME.c in this package. FileNotFoundError without a compiler."""
    source, compiler = Path(__file__).parent / f'{name}.c', os.environ.get('CC', 'cc')
    key = '\n'.join((platform.node(), platform.machine(), compiler, *FLAGS, TUNED)).encode() + source.read_bytes()
    out = _folder() / f'{source.stem}-{sha256(key).hexdigest()[:16]}.so'
    if not out.exists():
        part = out.with_suffix(f'.{os.getpid()}')
        for flags in ([*FLAGS, TUNED], FLAGS):       # for this very processor, if the compiler can
            try:
                done = subprocess.run([compiler, *flags, '-o', part, source, '-lm'], capture_output=True, text=True, check=False)
            except FileNotFoundError as e:
                raise FileNotFoundError(f'a C compiler is needed, and there is no {e.filename}. CC can name another one') from e
            if not done.returncode:
                break
        else:
            raise RuntimeError(f'{source.name} does not compile:\n{done.stderr}')
        part.replace(out)
    return ctypes.CDLL(str(out))


def declare(lib, prefix, table):
    """Types for functions: {name: (result, *arguments)}."""
    for name, (result, *arguments) in table.items():
        call = getattr(lib, prefix + name)
        call.restype, call.argtypes = result, arguments
    return lib
