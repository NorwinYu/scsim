# Continuous integration

`ci.yml` runs four things on every push, across Python 3.10–3.13:

| Step | Why |
|---|---|
| `pytest` | the invariants in `docs/DESIGN.md` §10 |
| `mypy src/scsim` | the package is typed and `py.typed` is shipped; the claim must hold |
| `ruff check` | unused imports and dead names accumulate silently otherwise |
| `python -m benchmarks` | a broken benchmark is a broken performance claim |

The benchmark step is a smoke test, not a performance gate: CI machines vary too
much for a timing threshold to be meaningful, and a flaky gate gets disabled.
