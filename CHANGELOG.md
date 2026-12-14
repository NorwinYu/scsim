# Changelog

Notable changes. This project follows [semantic versioning](https://semver.org/):
`0.x` means the public API may still change between minor versions.

## 0.1.0

First release: the kernel, the supply domain, and the frame transport.

### Kernel

- `Agent.decide()` / `Agent.commit()` two-phase activation, so a decision cannot
  observe another agent's side effects within the same tick.
- `AgentSet.do(order="sync" | "async", reverse=...)` with documented read-set
  semantics for both.
- `Topology` computes the activation order and rejects cycles; both orderings are
  cached and invalidated on link.
- `Model` with a pluggable `demand_fn` and `demand_sink`, so the kernel carries no
  domain assumptions.

### Supply domain

- Chains and branching DAGs, allocation policies (`even`, `priority`, `weighted`)
  and fulfilment policies (`fair_share`, `sequential`).
- Base-stock ordering with moving-average and exponential-smoothing forecasts.
- Per-stage throughput ceilings, jittered lead times, yield loss, and scheduled
  disruptions with cumulative throughput factors.
- Metrics: service level, fill rate, bullwhip coefficient, amplification,
  capacity hit rate.
- `compare()` against single-mechanism variants; `sweep()` for cost curves;
  `replicate()` and `compare_paired()` for 95% intervals with pairing.
- `build_report()` emits markdown, CSV and JSON with the scenario digest and the
  event schedule.
- `record()` captures a run as frames, for replay without a server.

### Transport

- `SimRuntime`: a background clock, fan-out to subscribers, and a drop-oldest
  policy that never blocks the simulation.
- Optional HTTP server with SSE streaming, a scenario editor API, and the analysis
  endpoints. Multiple runtimes can be hosted at once for side-by-side comparison.

### Known limitations

- One reference domain. The kernel is domain-free, but only supply is implemented.
- Cost models are ratios per unit per week, not accounting.
- Disruptions are binary throughput multipliers; there are no random failures,
  no repair times, and no partial recovery curves.
- Replication reports means and intervals, not distributions.
