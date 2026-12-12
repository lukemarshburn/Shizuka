#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
# Plug in the phone (USB debugging on), then run ./install.sh
set -eu
cd "$(dirname "$0")"
command -v python3 >/dev/null || { echo 'python3 (3.10+) is required.' >&2; exit 1; }
exec python3 tools/install_to_phone.py "$@"
