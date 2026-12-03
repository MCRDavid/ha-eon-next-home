#!/usr/bin/env bash
# Mutation testing with mutmut (config in pyproject.toml). Run in WSL on Windows and keep
# the `wsl` command open for the whole run (WSL shuts down when no session is attached):
#   MSYS_NO_PATHCONV=1 wsl -d Ubuntu -- bash <repo path in /mnt/c/...>/scripts/mutate.sh [run|results|show <name>]
# A surviving mutant means no test fails when that line is changed, so the tests don't pin it.
set -e
cd "$(dirname "$0")/.."
PY="${HATEST_ENV:-/root/hatest/env}/bin/python"
case "${1:-run}" in
  run)
    # A mutant can make a loop run forever and eat all memory; cap each process so it fails
    # with MemoryError (a killed mutant) instead of taking the whole machine down.
    ulimit -v 3000000
    "$PY" -m mutmut run --max-children 8 ;;
  *) "$PY" -m mutmut "$@" ;;
esac
