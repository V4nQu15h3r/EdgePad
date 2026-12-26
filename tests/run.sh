#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
sandbox=$(mktemp -d)
trap 'rm -rf -- "$sandbox"' EXIT
export XDG_CONFIG_HOME="$sandbox/config" XDG_DATA_HOME="$sandbox/data" XDG_RUNTIME_DIR="$sandbox"
export GSETTINGS_BACKEND=memory PYTHONDONTWRITEBYTECODE=1 XDG_CURRENT_DESKTOP=GNOME XDG_SESSION_TYPE=wayland
python3 tests/test_v3base.py
python3 tests/v3_integration.py
python3 tests/v3_exercise.py
python3 tests/portability.py
python3 tests/gnome/dials-check.py
gjs -m tests/gnome/dials-test.js
if [[ ${1:-} == --filter ]]; then python3 tests/v3_sim_filter.py; fi
for distro in fedora ubuntu kali arch; do bash install.sh --dry-run "$distro"; done
