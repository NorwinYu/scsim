# Contributing

Thanks for considering it. This project is deliberately small: a kernel, one
reference domain, and a transport. The rules below exist so it stays that way.

## Before you start

```bash
git clone https://github.com/NorwinYu/scsim
cd scsim
pip install -e ".[dev]"
pytest -q && mypy src/scsim
```

All three must pass before a change is proposed. CI runs the same commands on
Python 3.10–3.13, plus `ruff check` and a benchmark smoke test.

## What belongs in the framework

| Accepted | Not accepted |
|---|---|
| Kernel semantics: activation, message passing, topology | A UI, a chart library, a dashboard |
| New domains as separate packages under `domains/` | Domain logic leaking into `core.py` |
| Analysis that is a pure function of a scenario | Analysis that needs a running server |
| Performance work with a benchmark to prove it | Performance claims without numbers |

The framework has **zero runtime dependencies** and the intent is to keep it
that way. A dependency needs a strong argument and its own justification in the
PR description.

## The two things that get rejected fastest

1. **A change without a test that fails before it.** A bug fix lands with a test
   that reproduces the bug; a feature lands with a test that pins the property it
   promises.
2. **A change that silently alters published numbers.** Amplification, service
   levels and cost optima appear in the README, the docs and downstream projects.
   If a change moves them, say so in the PR and update every place that quotes
   them.

## Style

- Type annotations on public functions; `mypy src/scsim` must stay clean.
- Docstrings say *why* a thing exists, not what the line below does.
- Comments are for the non-obvious: an invariant, a trap, a decision.
- Tests are named for the property, not the method:
  `test_amplification_increases_upstream`, not `test_amplification_2`.

## Commits

Conventional prefix (`feat:`, `fix:`, `perf:`, `docs:`, `test:`, `chore:`), then a
short imperative subject. The body explains the reasoning, and any number in it
should be reproducible from a command in the repository.

## Reporting a bug

Include the scenario JSON (or a minimal one that reproduces it), the framework
version, and the command you ran. `python -m scsim report --scenario ... --out build/`
produces a digest and the full run in one step, which is usually the whole report.

## Security

Do not open a public issue for a vulnerability. Email the maintainer listed in
`pyproject.toml`.
