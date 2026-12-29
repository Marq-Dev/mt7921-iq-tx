#!/bin/sh
# SPDX-FileCopyrightText: 2026 the mt7921-iq-tx contributors
# SPDX-License-Identifier: MIT
# Puts the site together in site/_build: the page, its fonts and the tables that it draws from.
#   site/build.sh && python3 -m http.server -d site/_build
set -e
cd "$(dirname "$0")"
rm -rf _build
mkdir -p _build/data
cp -r index.html fonts _build
cp ../data/band-spectrum.csv ../data/band-signals.csv ../data/starts.csv _build/data
