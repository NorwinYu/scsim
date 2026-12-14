# Quickstart

Five minutes, three steps: run a model, read it, change it.

For why the framework is shaped this way, see [DESIGN.md](DESIGN.md). For the
wire protocol a visualizer implements, see [VIZ_PROTOCOL.md](VIZ_PROTOCOL.md).

---

## 1. Run a model (60 seconds)

```bash
pip install -e ".[dev]"
```

```python
from scsim.domains.supply import ScenarioSpec, build_model, amplification, summary

spec = ScenarioSpec.default()          # retailer → wholesaler → distributor → factory → supplier
model = build_model(spec)

model.demand_fn = lambda week: 8 if 8 <= week < 12 else 4   # demand doubles for four weeks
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

Nothing in that chain wants to amplify anything. Each stage applies a locally
sensible rule, and the network turns a doubling of demand into a **6.25×** order
spike. That is the bullwhip effect, and reproducing it is the fastest way to know
the engine is wired correctly.

`summary(model)` returns the per-stage table a report is built from.

---

## 2. Read a run (2 minutes)

### As a table

```python
from scsim.domains.supply import summary, format_table

print(format_table(model))              # weekly orders, one column per stage
print(summary(model)["tiers"])          # the per-stage rows a report uses
```

| column | meaning |
|---|---|
| `service` | fraction of weeks with every order filled |
| `fill` | units shipped ÷ units demanded, cumulative |
| `bullwhip` | CV(orders) ÷ CV(demand) for this stage |
| `backlog` | mean unfilled orders |

`service` and `fill` answer different questions and disagree in useful ways: a
chain can ship 95% of everything it was asked for and still be out of stock in
half the weeks.

### As an artefact

```bash
python -m scsim report --scenario my-scenario.json --ticks 30 --sweep capacity --out build/
```

Writes `report.md`, `report.csv` and `report.json`. The markdown opens with the
scenario digest, the demand curve and the event schedule, so a reader can tie a
dip in the series to the week that caused it.

### As a picture

```bash
python -m scsim.viz.server --help       # or use the reference client
```

The framework ships no client. The reference one is
[`bullwhip-demo`](https://github.com/NorwinYu/bullwhip-demo) — a 3D view that
speaks the protocol in [VIZ_PROTOCOL.md](VIZ_PROTOCOL.md).

---

## 3. Change it (2 minutes)

Start from a chain that is actually constrained and noisy, otherwise a comparison
has nothing to show:

```python
from scsim.domains.supply import ScenarioSpec

spec = ScenarioSpec.default()
for stage in spec.stages:
    stage.capacity = 8          # at most 8 units a week
    stage.lead_jitter = 1       # ±1 week on every delivery
    stage.yield_mean = 0.92     # 8% of what ships is lost
```

### Change one mechanism

```python
from scsim.domains.supply import compare, variant

result = compare(spec, variant(spec, "no_capacity"), ticks=30)
for tier in result.tiers:
    print(f"{tier.aid:<12} {tier.service_a:.2f} → {tier.service_b:.2f}")
```

```
Retail       0.63 → 0.67
Wholesale    0.60 → 0.63
Distributor  0.60 → 0.63
Factory      0.40 → 0.63
Supplier     0.37 → 0.70
```

Removing the ceiling lifts service most at the stages the ceiling bound hardest.
Variants change exactly one thing — `no_capacity`, `reliable`, `async`,
`long_lead`, `perfect_forecast` — which is what makes a comparison an experiment
rather than two different runs.

### Change one number

```python
from scsim.domains.supply import sweep, linspace

curve = sweep(spec, "capacity", linspace(4, 18, 8), ticks=30)
print(curve.best.value, round(curve.best.total_cost))
```

```
10.0 249.0
```

The curve trades holding cost against stockout and capacity cost. The minimum
moves when those ratios move, which is why `curve.costs` reports the ratios used:
a "best capacity" without its cost model is not a recommendation.

### Be honest about noise

Once lead times jitter, one run is a sample:

```python
from scsim.domains.supply import compare_paired

paired = compare_paired(spec, variant(spec, "reliable"), seeds=12, ticks=30)
for tier in paired.stages:
    print(f"{tier.aid:<12} {tier.delta.mean:+.3f} {tier.significant}")
```

```
Retail       +0.036 True
Wholesale    +0.047 True
Distributor  +0.056 True
Factory      +0.056 True
Supplier     +0.000 False
```

`significant` is true only when the 95% interval excludes zero. Pairing gives both
arms the same seed, so the reported interval is the interval of the *difference*.
The supplier shows no change because the variant does not touch yield — and the
framework says so instead of printing a small positive number.

## Building your own domain

The supply domain is a reference implementation, not a required base class. A
domain is three things:

1. **Agents** with `decide()` (pure: write an intent) and `commit()` (apply and
   send messages).
2. **A topology** — edges plus an activation order the kernel computes.
3. **A demand sink** — whatever receives exogenous input.

```python
from scsim.core import Agent, Model

class Warehouse(Agent):
    def __init__(self, model, aid):
        super().__init__(model, aid)
        self.stock = 0

    def decide(self):
        self._intent = {"ship": min(self.stock, 4)}

    def commit(self):
        self.stock -= self._intent["ship"]

model = Model(activation="sync")
model.register(Warehouse(model, "w1"))
model.run(10)
```

`Model` knows nothing about supply chains. See [EXTENDING.md](EXTENDING.md) for
the full walkthrough, including how to keep the frame protocol working.

---

## Where things are

| path | what |
|---|---|
| `src/scsim/core.py` | kernel: `Agent`, `AgentSet`, `Topology`, `Model` |
| `src/scsim/domains/supply/` | reference domain: nodes, policies, metrics, report, sweep, replicate, record |
| `src/scsim/viz/` | frame transport: runtime, HTTP server, payload assembly |
| `docs/DESIGN.md` | why the kernel looks the way it does |
| `docs/VIZ_PROTOCOL.md` | what a client must implement |
| `tests/` | the invariants, one file per property |
