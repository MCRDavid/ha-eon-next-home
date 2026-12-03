#!/usr/bin/env bash
# Mutation testing with mutmut (config in pyproject.toml). Run in WSL on Windows:
#   MSYS_NO_PATHCONV=1 wsl -d Ubuntu -- bash <repo path in /mnt/c/...>/scripts/mutate.sh [run|results|show <name>]
# A surviving mutant means no test fails when that line is changed, so the tests don't pin it.
set -e
cd "$(dirname "$0")/.."
PY="${HATEST_ENV:-/root/hatest/env}/bin/python"
case "${1:-run}" in
  run) "$PY" -m mutmut run ;;
  *) "$PY" -m mutmut "$@" ;;
esac
