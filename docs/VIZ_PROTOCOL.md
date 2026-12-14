# The frame protocol

A client needs three things from the framework: what the network is, what
happened this week, and how to act on it. This document defines all three, so a
visualizer can be written in any language without reading the kernel.

The reference client (`bullwhip-demo`) implements exactly this document, and its
static build implements it from recorded files.

---

## 1. Describing the network: `GET /api/<arm>/meta`

```jsonc
{
  "spec": { /* the scenario document; see §5 */ },
  "catalogs": {
    "policies":    [{ "name": "order_up_to", "label": "Order up to", "params": {...} }],
    "forecasters": [...],
    "allocations": [...],
    "fulfilments": [...],
    "kinds":       [...]
  },
  "limits":   { "min_stages": 2, "max_stages": 8, "max_lead_time": 8 },
  "variants": [{ "name": "no_capacity", "label": "No capacity limits" }],
  "state":    { "week": 0, "playing": true, "speed": 1.0, "tick_seconds": 0.85,
                "activation": "sync", "stages": 5 }
}
```

`catalogs` is what makes a scenario editor possible: every name a scenario may
use is listed with the parameters it accepts. A client that renders forms from
this document needs no knowledge of the domain.

`<arm>` is `A` or `B`. A server may host several runtimes so two arms can be
compared side by side; the nameless form `/api/meta` addresses the default.

---

## 2. Watching a run: `GET /api/<arm>/stream`

Server-Sent Events. Every message is one frame:

```
data: {"week":12,"demand":6,"nodes":[...],"edges":[...],"events":{...}}
```

The stream is *only* frames — no heartbeat, no replay of history. A client that
connects late paints the next frame; `GET /api/<arm>/frame` returns the current
one if it needs a starting point.

### Frame

```jsonc
{
  "week": 12,              // simulation tick this frame describes, 0-based
  "demand": 6,             // exogenous demand that entered the network this week
  "nodes": [ NodeProbe, ... ],
  "edges": [ EdgeProbe, ... ],
  "events": {              // derived; see §3
    "orders":    [{ "from": "Retail", "to": "Wholesale", "qty": 6 }],
    "shipments": [{ "from": "Wholesale", "to": "Retail", "qty": 6 }],
    "receipts":  [{ "at": "Retail", "qty": 6 }]
  },
  "activation": "sync",
  "playing": true,
  "speed": 1.0
}
```

### NodeProbe

| field | meaning |
|---|---|
| `id`, `kind` | identity and role |
| `inventory` | on hand, after this week's arrivals and departures |
| `backlog` | units owed to customers and not yet shipped |
| `on_order` | ordered upstream, not yet shipped to this node |
| `in_transit` | shipped to this node, not yet arrived |
| `pipeline` | `[{ due, qty }]` — dated arrivals in transit |
| `order_out` | units ordered upstream this week |
| `ship_out` | units shipped downstream this week |
| `arrived`, `arrived_from` | units that landed this week, and from whom |
| `orders_in`, `shipped_to` | per-counterparty breakdown of this week's flows |
| `lead_time`, `lead_jitter` | replenishment delay and its uniform spread |
| `yield_mean` | expected fraction delivered (1.0 = perfect) |
| `availability` | throughput multiplier this week (1.0 = running, 0 = stopped) |
| `capacity`, `utilization` | weekly ceiling and how much of it was used, or `null` |
| `upstreams`, `downstreams` | neighbour ids, for drawing |

Numbers are floats where the simulation accumulates and ints where the domain is
discrete. A client should not assume either.

### EdgeProbe

```jsonc
{ "src": "Wholesale", "dst": "Retail", "lead_time": 2, "flow": 6 }
```

`flow` is what moved along this edge this week. In a branching network a node's
`ship_out` is split across several edges, so a client that colours an edge must
use `flow`, not `ship_out`.

---

## 3. Events, and why they are separate

`events` is derived from the probes, never stored. It exists because a client
that wants to animate — trucks leaving a dock, an order travelling upstream —
needs to know what *moved* and in which direction, and getting the direction of
an edge wrong is the single easiest mistake to make in a visualizer.

Three lists, each entry naming both ends:

- `orders` — an order travelling **upstream** (customer → supplier)
- `shipments` — goods travelling **downstream** (supplier → customer)
- `receipts` — goods landing at a node

The lists are empty in a quiet week. A client must not assume one event per node.

---

## 4. Acting on a run: `POST /api/<arm>/control`

```jsonc
{ "action": "toggle", "scope": "all" }
```

| action | effect |
|---|---|
| `play` / `pause` / `toggle` | clock state |
| `step` | pause and advance exactly one week |
| `reset` | rebuild the model from the scenario, back to week 0 |
| `shock` | begin a demand surge now, for `demand.shock_length` weeks |
| `speed` | `{ "action": "speed", "value": 2.0 }` |

`"scope": "all"` applies the command to every runtime on the server, which is
what keeps two arms of a comparison in lockstep.

The response is `{ "ok": true, "state": {...} }` — the same `state` object as in
`meta`.

---

## 5. Scenarios

A scenario is a JSON document; `POST /api/<arm>/scenario` validates and
hot-swaps it. Validation errors return `422` with `{ "error": "...", "field":
"stages[2].capacity" }`, and leave the running scenario untouched.

```jsonc
{
  "name": "Capacity crunch",
  "activation": "sync",              // or "async"
  "tick_seconds": 0.85,
  "seed": 0,
  "demand": { "base": 6, "peak": 11, "shock_length": 5, "noise": 0, "auto_shock_week": 9 },
  "disruptions": [{ "stage": "Factory", "start": 26, "weeks": 6, "factor": 0.4 }],
  "stages": [
    { "id": "Factory", "kind": "factory", "lead_time": 3, "init_inventory": 24,
      "capacity": 8, "lead_jitter": 0, "yield_mean": 1.0,
      "policy":     { "name": "order_up_to", "params": { "safety_stock": 6.0 } },
      "forecaster": { "name": "moving_average", "params": { "window": 4 } },
      "allocation": { "name": "even" },
      "fulfilment": { "name": "fair_share" } }
  ],
  "edges": [{ "from": "Supplier", "to": "Factory" }]
}
```

Omitting `edges` means a chain in stage order, downstream first. `factor` is a
throughput multiplier for the disruption window: `0.0` is a full stop.

Every scenario has a **digest** — the first 16 hex characters of a SHA-256 over
its canonical JSON. It appears in reports and recordings so an artefact can be
tied to the exact input that produced it.

---

## 6. The analysis endpoints

| route | returns |
|---|---|
| `POST /api/<arm>/compare` | `{ tiers: [{ id, service_a, service_b, service_delta }], orders_b, variant_label, ... }` |
| `GET /api/<arm>/sweep?parameter=capacity&from=4&to=18&steps=8` | `{ points: [{ value, total_cost, holding_cost, stockout_cost, capacity_cost, service_mean }], best }` |
| `GET /api/<arm>/replicate?seeds=12&ticks=30&variant=reliable` | replication (`mode: "replication"`) or paired comparison (`mode: "paired"`) with 95% intervals |
| `GET /api/<arm>/report?ticks=30&variant=...&sweep=capacity` | `{ digest, markdown, csv, json, filename }` |

These are synchronous: a few dozen ticks of pure Python, returning in
milliseconds. All of them are also available as library calls
(`scsim.domains.supply.compare/sweep/replicate/build_report`), which is how the
static build precomputes them.

---

## 7. Implementing a client without a server

`sweep`, `replicate`, `compare` and `report` are pure functions of a scenario, and
a run can be recorded:

```python
from scsim.domains.supply import ScenarioSpec, record

recording = record(spec, ticks=44)        # 44 frames, weeks 0..43
recording.to_json()                        # one JSON document
```

Each frame is exactly what §2 defines, so a client written against the stream
works unchanged against a recording. The reference demo does this: the published
site loads recorded frames and replaces `EventSource` with a player.
