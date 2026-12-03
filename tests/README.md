# Tests

Run with pytest and `pytest-homeassistant-custom-component` (`requirements_test.txt`).
CI runs them on Linux (`.github/workflows/tests.yml`).

Home Assistant can't run on Windows (no `fcntl`), so locally use WSL:

```powershell
wsl -d Ubuntu -- bash /mnt/c/<path to repo>/scripts/test.sh
```

`scripts/test.sh` uses the venv at `$HATEST_ENV` (default `/root/hatest/env`). Pass pytest
arguments straight through, e.g. `-k backfill`.

Tests never touch the network: `FakeKraken` in `test_energy.py` answers the GraphQL
queries from canned data. Tests that freeze time must patch `energy.asyncio.sleep`
(see `_no_sleep`), otherwise the pause between pages never elapses and the test hangs.

## Mutation testing

Line coverage says code ran, not that a test would notice if it were wrong. mutmut
changes the code one small way at a time (`>` to `>=`, `+` to `-`, a guard removed) and
reruns the tests. A **surviving** mutant is a change no test caught.

```powershell
wsl -d Ubuntu -- bash /mnt/c/<path to repo>/scripts/mutate.sh run      # ~10 minutes for energy.py
wsl -d Ubuntu -- bash /mnt/c/<path to repo>/scripts/mutate.sh results  # list survivors
wsl -d Ubuntu -- bash /mnt/c/<path to repo>/scripts/mutate.sh show <mutant name>
```

Last full run on `energy.py`: 930 mutants, 922 killed, 8 survived. All 8 are equivalent
(`parse_datetime("XXXX")` is `None` like `""`; `resume_from = ""` is falsy like `None`; `/ 3600`
vs `// 3600` on whole hours), so any other survivor is a real gap.

WSL shuts itself down when no `wsl` session is attached, which kills a detached run. Run
mutmut in the foreground of a `wsl` command and keep it open.

Config is in `pyproject.toml`; only `energy.py` is mutated for now. Some survivors are
equivalent mutants (changing a log message or a sleep length changes no behaviour):
ignore those rather than writing brittle tests.
