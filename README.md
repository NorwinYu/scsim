# scsim

**Agent-based simulation framework for supply networks — chains or branching
DAGs, with a declarative scenario format, a pluggable policy layer, and a frame
protocol any client can visualize.**

`scsim` is a library, not an application. It gives you a simulation kernel with
well-defined semantics, a reference supply-chain domain, and a transport-agnostic
way to observe a running model. What you build on top of it — a notebook study, a
CI regression gate, a real-time 3D dashboard — is up to you.

**Reference application:** [`bullwhip-demo`](https://github.com/NorwinYu/bullwhip-demo) —
a 3D visualizer, [live here](https://norwinyu.github.io/bullwhip-demo/), with a
[60-second explainer](https://norwinyu.github.io/bullwhip-demo/watch.html).

| Start here | What it covers |
|---|---|
| **[Quickstart](docs/QUICKSTART.md)** | run a model, read it, change one thing — five minutes |
| **[Design](docs/DESIGN.md)** | why the kernel looks like this, and the bugs that shaped it |
| **[Frame protocol](docs/VIZ_PROTOCOL.md)** | what a client must implement to visualize a run |
| **[Extending](docs/EXTENDING.md)** | building a domain, a policy, a client |
| **[Contributing](CONTRIBUTING.md)** | what belongs here, and what does not |
| **[Changelog](CHANGELOG.md)** | what changed, and the known limitations |

---

## Why another ABM library

Most agent frameworks are either too small to trust (a loop over a list) or too
large to reason about (a modelling suite with a GUI). `scsim` takes a third
position: a small kernel with **explicit, testable semantics**, plus a clean
extension surface.

Three properties are non-negotiable:

| Property | What it means in practice |
|---|---|
| **Explicit activation semantics** | Synchronous and asynchronous activation are first-class, and switching between them changes results — because it is a modelling decision, not an implementation detail. |
| **Zero runtime dependencies** | The core is standard library only. Simulations run in offline CI, in air-gapped environments, and on interpreters with no package index. |
| **Observation is not an afterthought** | Every tick produces a frame. Metrics, persistence, and visualization all consume the same stream. |
| **Topology is data, not code** | A linear chain is the default; supplying `edges` describes any acyclic network, and the validator rejects cycles before a model is built. |

---

## Install

```bash
pip install -e ".[dev]"
```

Python 3.10+. No runtime dependencies.

---

## Thirty-second tour

```python
from scsim.domains.supply import ScenarioSpec, build_model, amplification

spec = ScenarioSpec.default()          # retailer -> wholesaler -> distributor -> factory -> supplier
model = build_model(spec)
model.demand_fn = lambda t: 8 if 8 <= t < 12 else 4    # demand doubles for four weeks
model.run(20)

for stage, factor in amplification(model).items():
    print(f"{stage:<12} {factor:>5.2f}x")
```

```
Retail        1.38x
Wholesale     2.00x
Distributor   3.00x
Factory       4.25x
Supplier      6.25x
```

End-customer demand doubled. Supplier orders rose **6.25×**. No stage behaved
irrationally — every stage applied a locally sensible replenishment rule.

That gap is the bullwhip effect, and reproducing it reliably is the fastest way
to know the engine is wired correctly.

---

## Architecture

```
                        ┌──────────────────────────────────────┐
                        │            your application          │
                        │  (scenario files, dashboards, CI)    │
                        └───────────────┬──────────────────────┘
                                        │
        ┌───────────────────────────────┼───────────────────────────────┐
        │                               │                               │
┌───────▼────────┐            ┌─────────▼─────────┐          ┌──────────▼─────────┐
│ scsim.domains  │            │    scsim.viz      │          │     scsim.core     │
│  .supply       │            │                   │          │                    │
│                │            │  SimRuntime       │          │  Agent             │
│  SupplyNode    │            │  SSE/HTTP host    │          │  AgentSet          │
│  policies      │            │  frame protocol   │          │  Topology          │
│  ScenarioSpec  │            │                   │          │  Model             │
│  metrics       │            │                   │          │                    │
└───────┬────────┘            └─────────┬─────────┘          └──────────┬─────────┘
        │                               │                               │
        └───────────────────────────────┴───────────────────────────────┘
                                        │
                             ┌──────────▼──────────┐
                             │  scsim.registry     │
                             │  extension points   │
                             └─────────────────────┘
```

The dependency arrow only ever points **downward**. `scsim.core` imports nothing
from the other layers — which is why you can use it for an epidemic model or a
queueing network without dragging supply-chain concepts along.

### Layer responsibilities

| Layer | Responsibility | Depends on |
|---|---|---|
| `scsim.core` | Agents, activation, topology, clock, frame snapshots | — |
| `scsim.registry` | String-keyed factories for policies, forecasters, stage kinds | — |
| `scsim.viz` | Generic playback runtime + HTTP/SSE host | `core` |
| `scsim.domains.supply` | Reference agents, policies, allocation rules, scenario schema, metrics | all of the above |

---

## Core concepts

### Two-phase activation

An agent never mutates shared state while deciding:

```python
class MyAgent(Agent):
    def decide(self):                    # pure: reads state, writes self._intent
        self._intent = {"delta": self.read_sensor()}

    def commit(self):                    # the only place shared state changes
        self.value += self._intent["delta"]
```

This is what makes the following two modes *actually different*:

```python
model = Model(activation="sync")    # everyone sees the same snapshot
model = Model(activation="async")   # downstream commits first, upstream sees it this tick
```

Both are legitimate models. The framework refuses to pretend one is the default
truth.

### Topology

`Topology` is a directed graph: `src` supplies `dst`, goods travel one way and
orders the other. The reference domain uses a chain, but the kernel is
graph-shaped — which is why branching networks are a policy problem, not an
engine limitation. See [docs/EXTENDING.md](docs/EXTENDING.md).

### Frames

`Model.step()` returns a JSON-serialisable dict:

```json
{
  "week": 9,
  "demand": 8,
  "nodes": [{"id": "Retail", "inventory": 12.0, "backlog": 0.0, "order_out": 8}],
  "edges": [{"src": "Wholesale", "dst": "Retail", "flow": 8.0}]
}
```

Any client — a browser, a notebook, a test assertion — consumes the same
structure. The visualizer is just one such client.

The supply domain adds what a viewer needs to *animate* a frame rather than
only draw its state. Each node probe carries `pipeline` (every consignment still
on the road, with its source, quantity, due tick and `eta`), `shipped_to`,
`orders_in` and `arrived_from`; a scenario runtime then attaches an `events`
object with three flat lists — `shipments`, `orders`, `receipts` — for the tick.
A truck on screen is therefore a consignment the model is actually holding, not
a decoration timed to look plausible.

---

## Branching networks

Omitting `edges` gives a chain. Adding them gives any acyclic network, with no
change to the engine:

```json
"edges": [
  {"from": "Supplier A", "to": "Factory"},
  {"from": "Supplier B", "to": "Factory"},
  {"from": "Factory",    "to": "Retail"}
]
```

A branching node faces two questions a chain never asks, and both are policies:

| Question | Policy | Built-in options |
|---|---|---|
| Several suppliers — how is the order split? | `AllocationPolicy` | `even`, `priority`, `weighted` |
| Several customers — who gets the units? | `FulfilmentPolicy` | `fair_share`, `sequential` |

```json
{"id": "Factory", "kind": "factory",
 "allocation": {"name": "even"},
 "fulfilment": {"name": "fair_share"}}
```

This is where the framework earns its keep. In the shipped dual-source scenario
the two suppliers are ordered from evenly, but the one with the longer lead time
still ends up with a visibly worse service level — an outcome no single-agent
model produces, because it is a property of the network rather than of any one
stage.

## Throughput ceilings

A stage may declare `capacity`, the maximum it can move in one tick. `null` means
unconstrained.

```json
{"id": "Factory", "kind": "factory", "capacity": 8}
```

Capacity binds **before** allocation, so a stage that can move eight units
decides who gets those eight rather than promising twenty and failing later.

The interesting result is not the shortage — it is the hoarding. A
capacity-constrained stage accumulates inventory *and* backlog simultaneously:
it has the goods, it cannot move them, and its customers wait. In the shipped
capacity scenario the factory sits at 100% utilisation with 108 units on hand and
a growing backlog, while the retailer downstream is fully served.

Two metrics separate the effects:

| Metric | Question | Typical reading |
|---|---|---|
| `service_level` | In what fraction of ticks was every order filled? | 0.30 at the constrained factory |
| `fill_rate` | Of everything ordered, how much was ever delivered? | 1.00 — the backlog clears eventually |

Reporting only the second would hide a five-week outage behind a perfect score.

## Disruptions

Noise shifts a distribution; a stop has a *duration*. Disruptions are scheduled,
discrete events:

```json
"disruptions": [
  {"stage": "Supplier", "start": 9,  "weeks": 5, "factor": 0.0},
  {"stage": "Factory",  "start": 26, "weeks": 6, "factor": 0.4}
]
```

`factor` is the throughput multiplier during the window — `0.0` is a full stop,
`0.4` is running at forty percent. Overlapping windows multiply, so two
half-speed events compound rather than averaging.

A stopped stage **neither ships nor orders**: applying the multiplier to shipments
alone would let the chain replenish itself from nowhere during the outage, which
is precisely the situation the event is meant to model.

The interesting output is not the stop, it is the recovery. After the outage ends
the chain overshoots — pushing hard to clear the backlog creates a fresh bulge
further upstream — and settles back to its steady-state backlog rather than to
zero, because this chain carries a small permanent shortage even when nothing
goes wrong.

## Unreliable supply

A stage can be given a stochastic lead time and a yield rate:

```json
{"id": "Factory", "kind": "factory", "lead_time": 3,
 "lead_jitter": 2, "yield_mean": 0.9, "yield_sd": 0.08}
```

`lead_jitter` adds `U(0, jitter)` ticks to the arrival; `yield_mean`/`yield_sd`
truncate a normal draw into `[0, 1]` and scale what actually arrives.

This matters because it changes *what the variance is attributable to*. In the
shipped unreliable-supply scenario, removing the noise entirely lifts the factory
from 0.73 to 0.87 service with no policy change at all — the volatility was
environmental, not behavioural.

Arrivals are dated rather than counted: an order is stored as `(due_tick,
quantity)` in a list, not placed in a fixed-length ring buffer. A ring buffer
cannot express a lead time that varies, and pretending otherwise would silently
round every jitter to zero.

## Replication and confidence intervals

Once lead times jitter or yield varies, a single run is a **sample**, not a
result. Two comparisons that look decisive can differ by nothing but the seed.

```python
from scsim.domains.supply import replicate, compare_paired, variant

result = replicate(spec, seeds=12, ticks=30)
for stage in result.stages:
    print(stage.aid, stage.service.mean, stage.service.lo, stage.service.hi)
```

`compare_paired` goes further: it gives both arms the **same seed**, so the
seed-to-seed variance cancels and the reported interval is the interval of the
*difference*.

```
Wholesale  +0.014  [+0.003, +0.025]  ✓
Factory    +0.092  [+0.073, +0.110]  ✓
Retail     +0.000  [+0.000, +0.000]  –
```

A `✓` means the 95% interval excludes zero. Anything else means the comparison
has not shown anything — including the case where the variant was a no-op and
the honest answer is "no difference", which the framework reports rather than
manufacturing a number.

The interval is a Student t-interval; the critical values live in a small table
so the framework keeps its zero-dependency promise.

## Comparing two scenarios

`compare()` runs two specifications against **one** demand signal and reports
per-stage deltas. Replaying a single materialised curve is what makes the result
attributable to the model change rather than to the demand.

```python
from scsim.domains.supply import ScenarioSpec, compare, variant

base = ScenarioSpec.from_dict(document)
result = compare(base, variant(base, "no_capacity"), ticks=30)

for tier in result.tiers:
    print(f"{tier.aid:<11} {tier.service_a:.2f} -> {tier.service_b:.2f}")
```

```
Wholesale   0.53 -> 0.90
Factory     0.30 -> 0.77
```

`variant()` ships six single-mechanism derivations — drop the capacity ceilings,
switch activation, lengthen lead times, double the safety stock, change the
fulfilment or allocation rule — each isolating exactly one decision so a
difference can be attributed to it.

The result is JSON-serialisable, and `scsim.viz` exposes it at `POST /api/compare`
so a client can render the comparison without reimplementing any of it.

## Configuration, not code

A scenario is data. The same document drives a script, a checked-in regression
fixture, and a browser editor:

```json
{
  "name": "Five-stage bullwhip",
  "activation": "sync",
  "tick_seconds": 0.85,
  "demand": {"base": 4, "peak": 8, "shock_length": 4, "noise": 0},
  "stages": [
    {"id": "Retail", "kind": "retailer", "lead_time": 2, "init_inventory": 20,
     "policy": {"name": "order_up_to", "params": {"safety_stock": 4.0}},
     "forecaster": {"name": "moving_average", "params": {"window": 4}}}
  ]
}
```

Validation is structural and returns a **field path**, so an editor can
highlight the offending control instead of showing a generic error:

```python
from scsim.domains.supply import ScenarioSpec, SpecError

try:
    ScenarioSpec.from_dict(document)
except SpecError as exc:
    print(exc.field_path, "->", exc)     # stages[1].lead_time -> lead_time must be between 1 and 8
```

---

## Parameter sweeps

A single run answers "what happened". A sweep answers "where is the turning
point".

```python
from scsim.domains.supply import ScenarioSpec, sweep, linspace

spec = ScenarioSpec.from_dict(document)
result = sweep(spec, "capacity", linspace(4, 18, 9), ticks=30)

print(result.best.value, result.best.total_cost)   # 16.25  227.72
```

Cost is three components — holding, stockout, installed capacity:

| Component | Default | Why it exists |
|---|---|---|
| holding | 1 per unit per period | the cost of carrying stock |
| stockout | 15 per unit per period | lost sale costs far more than a period of storage |
| capacity | 2 per unit per period | the counterweight that makes the curve bend back up |

The absolute values are illustrative; the **ratios** are what shape the curve,
and they are reported with the result so a reader can rescale them.

Two shapes, both informative:

- **Interior optimum** — holding and stockout genuinely compete; the minimum is
  a decision. Buying capacity up to 16 pays for itself and past 16 does not.
- **Monotonic** — there is no trade-off, only a cheaper direction. Sweeping
  safety stock on a capacity-bound chain is monotonic: extra stock does not fix a
  throughput problem, it only increases the oscillation.

Reporting the second honestly is as important as the first.

A sweep can target one stage (`stages[1].capacity`) or every stage
(`capacity`), and demand knobs (`demand.base`) move the signal they sweep rather
than being held fixed.

## Reports

A screenshot is not evidence. `build_report()` produces a self-contained record —
the source scenario, the demand that was replayed, every per-tick series, the
aggregates — so a reader can recompute any number in it without access to the
machine that produced it.

```bash
python -m scsim report --scenario scenarios/five-stage.json --ticks 30 --out build/
python -m scsim report --scenario scenarios/capacity-crunch.json --sweep capacity
```

```
report written to /path/build
  scenario digest : 04c0745dc7a5d64f
  horizon         : 30 periods
  stages          : 4
  comparison      : no_capacity (largest service change: Factory +0.47)
```

The markdown opens with the **schedule** — every disruption window and any
scheduled demand surge — because a dip in the series is unreadable without the
event that caused it:

```
## Schedule

- week 9–13: **Supplier** — full stop
- week 26–31: **Factory** — 40% throughput
```

`--sweep PARAMETER` adds a sensitivity table and names the optimum, which turns
the report from a description into a recommendation:

```
## Sensitivity — capacity

| value | service | backlog | holding | stockout | capacity | total |
|---|---|---|---|---|---|---|
|  4 | 0.10 | 60.0 | 33 | 899 |  32 | **964** |
| 10 | 0.44 | 14.7 | 16 | 220 |  80 | **317** |
| 14 | 0.56 | 11.3 | 16 | 170 | 112 | **298** ← |
| 18 | 0.61 |  9.6 | 16 | 145 | 144 | **305** |

> Lowest total cost at **capacity = 14** (298 vs 964 at the bottom of the range).
```

The recommendation is stated with the cost ratios that produced it, because those
ratios — not the model — decide where the minimum sits.

Three artefacts, one run:

| File | For |
|---|---|
| `report.md` | the summary a human reads first, including the caveat that a clean fill rate can hide a multi-week outage |
| `report.csv` | tidy long format — one row per (week, stage) — for a spreadsheet or plotting library |
| `report.json` | everything, including the scenario document, the optional sensitivity run, and a stable digest of it |

```bash
python -m scsim validate --scenario scenarios/dual-source.json
python -m scsim variants
```

`scsim.viz` serves the same artefacts at `GET /api/report`, so a client can
download exactly what the server just simulated rather than reconstructing it.

## Visualization

`scsim.viz` ships a dependency-free HTTP + Server-Sent-Events host. It serves a
static client from a directory **you** provide, so the client lives with your
application rather than inside the library.

```python
from scsim.domains.supply import ScenarioRuntime
from scsim.viz import serve

runtime = ScenarioRuntime()
server = serve(runtime, "path/to/your/client", port=8765)
server.serve_forever()
```

The host accepts a single runtime or a mapping of names to runtimes. With more
than one, each is addressed under its own prefix — `/api/A/stream`,
`/api/B/meta` — and the nameless form keeps addressing the default. That is what
lets a client render two arms side by side from one process:

```python
server = serve({"A": ScenarioRuntime(spec), "B": ScenarioRuntime(spec_b)}, client_dir)
```

A control command carrying `{"scope": "all"}` is applied to every arm, so the two
clocks stay in lockstep instead of drifting apart.

| Endpoint | Purpose |
|---|---|
| `GET /api/<arm>/meta` | Scenario document, policy catalog, limits |
| `GET /api/<arm>/frame` | Latest frame (for polling clients) |
| `GET /api/<arm>/report` | Markdown, CSV and JSON artefacts for that scenario |
| `POST /api/<arm>/compare` | Run the scenario against a named variant |
| `GET /api/stream` | SSE stream of frames |
| `POST /api/control` | `play` / `pause` / `step` / `reset` / `shock` / `speed` |
| `POST /api/scenario` | Validate and hot-swap a scenario document |

A complete reference client (3D scene + editor) ships as a separate project:
[`bullwhip-demo`](../bullwhip-demo). It is intentionally not part of this
repository.

---

## Extending

Every extension point is a registry key, so a plugin becomes available to the
scenario format and to any editor the moment it registers:

```python
from scsim.registry import register_policy

class MyPolicy:
    def order(self, *, forecast, position, lead_time):
        return max(0, round(forecast * (lead_time + 1) - position))

register_policy("my_policy", MyPolicy, defaults={"aggression": 1.2})
```

Now `{"name": "my_policy"}` is valid inside any scenario document.

See [docs/EXTENDING.md](docs/EXTENDING.md) for building a domain package, and
[docs/DESIGN.md](docs/DESIGN.md) for the reasoning behind the kernel's shape.

---

## Performance

```bash
python -m benchmarks
```

Measured on a laptop, Python 3.13, single core:

| workload | time | throughput |
|---|---|---|
| 5 stages × 200 ticks | 8.4 ms | 23,900 ticks/s |
| 20 stages × 200 ticks | 39.6 ms | 5,050 ticks/s |
| 50 stages × 200 ticks | 84.8 ms | 2,360 ticks/s |
| replicate, 24 seeds × 120 ticks | 172 ms | — |
| paired compare, 24 seeds × 120 ticks | 350 ms | — |

Cost is linear in stages and ticks. Two things had to be fixed to get there, and
both were invisible until the benchmark existed: the activation order was being
recomputed every tick (scanning every edge per node), and every snapshot probed
each node twice — once for the node list, once again for the edge flows.

The numbers are not impressive in absolute terms, and are not meant to be. They
are here so that "it scales" is a measurement rather than a claim.

## Testing

```bash
pip install -e ".[dev]"
pytest          # the invariants
mypy src/scsim  # the package ships py.typed, so the claim has to hold
ruff check src tests
```

The suite covers the properties that would silently invalidate every downstream
result if broken: lead-time accounting, activation semantics, backlog
accumulation, and monotonic amplification.

`.github/workflows/ci.yml` runs all three across Python 3.10–3.13, plus a
benchmark smoke test. The benchmark is a smoke test rather than a performance
gate: CI machines vary too much for a timing threshold to be meaningful, and a
flaky gate gets switched off.

---

## Scope and honesty

This framework is deliberately narrow.

- **Supported:** acyclic supply networks (chains and branching), multi-sourcing
  with allocation rules, multi-customer fulfilment rules, heterogeneous
  per-stage policies, lead times, demand shocks, synchronous and asynchronous
  activation.
- **Not supported out of the box:** stochastic lead times, price and contract
  mechanics, transshipment between peers, capacity shared across nodes.
- **Never a goal:** being a general-purpose OR solver or a replacement for a
  commercial digital-twin platform.

The reference domain exists to be read and then replaced. Production users
should write a domain package for their own problem rather than stretch this one.

---

## License

MIT. See [LICENSE](LICENSE) and [NOTICE.md](NOTICE.md) for third-party
attributions.
