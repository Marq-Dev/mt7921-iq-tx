#!/bin/sh
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 the mt7921-iq-tx contributors
#
# Builds the assembler, linker and objcopy for NDS32 from GNU binutils into firmware/toolchain/. Takes a few minutes and needs
# a C compiler, make, curl and xz. Nothing is installed outside of that folder.
#
# The version is fixed because the image has to come out the same everywhere: another one may pick other instruction
# encodings, and the program's timing depends on them.
set -eu

version=2.44
sha256=ce2017e059d63e67ddb9240e9d4ec49c2893605035cd60e92ad53177f4377237
here=$(cd "$(dirname "$0")" && pwd)
prefix=${1:-$here/toolchain}

if [ -x "$prefix/bin/nds32le-elf-as" ]; then
    echo "already there: $prefix/bin"
    exit 0
fi

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cd "$work"
curl -fsSL --retry 3 -o binutils.tar.xz "https://ftp.gnu.org/gnu/binutils/binutils-$version.tar.xz" ||
    curl -fsSL --retry 3 -o binutils.tar.xz "https://sourceware.org/pub/binutils/releases/binutils-$version.tar.xz"
if command -v sha256sum >/dev/null; then sum=$(sha256sum binutils.tar.xz); else sum=$(shasum -a 256 binutils.tar.xz); fi
if [ "${sum%% *}" != "$sha256" ]; then
    echo "binutils-$version.tar.xz has another checksum than expected" >&2
    exit 1
fi
tar xf binutils.tar.xz
mkdir build
cd build
case $(uname) in
    Darwin) zlib=--with-system-zlib ;;               # the old zlib inside binutils doesn't compile with Apple's headers, and macOS has its own
    *) zlib= ;;
esac
"../binutils-$version/configure" --target=nds32le-elf --prefix="$prefix" --disable-nls --disable-werror --disable-gdb \
    --disable-gprofng --disable-sim --without-zstd $zlib MAKEINFO=true >configure.log
jobs=$(getconf _NPROCESSORS_ONLN 2>/dev/null || echo 2)
make -j"$jobs" MAKEINFO=true >make.log 2>&1 || {
    grep -E -m 3 -B 3 -A 3 'error:|Error [0-9]' make.log >&2 || tail -40 make.log >&2
    exit 1
}
make install MAKEINFO=true >install.log 2>&1
"$prefix/bin/nds32le-elf-as" --version | head -n 1
