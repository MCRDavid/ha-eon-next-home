#!/usr/bin/env bash
# Run the test suite. Home Assistant can't run on Windows (no fcntl), so on
# Windows run this inside WSL:
#   MSYS_NO_PATHCONV=1 wsl -d Ubuntu -- bash <repo path in /mnt/c/...>/scripts/test.sh [pytest args]
# Uses a venv at $HATEST_ENV (default /root/hatest/env) with requirements_test.txt installed.
set -e
cd "$(dirname "$0")/.."
"${HATEST_ENV:-/root/hatest/env}/bin/python" -m pytest "$@"
