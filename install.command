#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
# macOS: double-click in Finder (opens Terminal). Plug in the phone with USB debugging on first.
cd "$(dirname "$0")" || exit 1
sh ./install.sh "$@"
status=$?
printf '\nPress Return to close this window.'
read -r _
exit $status
