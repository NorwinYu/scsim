# Extending scsim

Three extension points, in increasing order of ambition:

1. **A policy** — a new ordering rule or forecaster. Ten lines.
2. **A domain package** — a new problem area reusing the kernel. A few hundred.
3. **A kernel change** — new activation semantics or topology. Rare; read
   [DESIGN.md](DESIGN.md) first.

---

## 1. A new ordering policy

A policy is anything matching the `OrderPolicy` Protocol:

```python
from scsim.registry import register_policy

class Aggressive:
    """Order the full lead-time demand plus a fixed buffer, ignoring position."""

    def __init__(self, buffer: int = 6) -> None:
        self.buffer = buffer

    def order(self, *, forecast: float, position: float, lead_time: int) -> int:
        return max(0, round(forecast * (lead_time + 1) + self.buffer))

register_policy("aggressive", Aggressive, defaults={"buffer": 6})
```

The `defaults` mapping matters: it is how an editor generates a parameter form
and how a scenario document can omit arguments. Keep it in sync with the
constructor signature.

Once registered, `{"name": "aggressive", "params": {"buffer": 10}}` is valid
inside any scenario document, with no further wiring.

### Notes

- Policies must be **pure**: same arguments, same result. Do not read
  `self.model` — a policy that inspects global state cannot be tested in
  isolation.
- Return an `int`. Fractional orders are quietly truncated by the node and the
  mismatch shows up later as a confusing inventory drift.
- Never mutate the position. The node owns it.

---

## 2. A new domain package

A domain package is a directory of agents, policies and a scenario schema. The
supply domain is the template; read it in this order:

```
policies.py   -> what a decision looks like
nodes.py      -> what an agent looks like
spec.py       -> how a model is described and validated
__init__.py   -> how it registers itself
```

### Checklist

- [ ] `Agent` subclass with `decide()` / `commit()` / `probe()`.
- [ ] A `ScenarioSpec`-like dataclass pair (`from_dict` / `to_dict`) with
      structured errors carrying `field_path`.
- [ ] `register_policy` / `register_forecaster` / `register_kind` on import.
- [ ] A `SimRuntime` subclass if the model has playable parameters.
- [ ] Tests asserting the **timing invariants** of your domain — not just that
      it runs.

### Wiring exogenous input

The kernel has no opinion about demand. Supply it:

```python
model.demand_sink = my_agent.receive_event
model.demand_fn = lambda t: 8 if 8 <= t < 12 else 4
```

`demand_fn` generates a quantity per tick; `demand_sink` delivers it. Keeping
these separate lets you replay a recorded demand series without touching the
model.

---

## 3. Branching networks

Branching is supported out of the box. Supply `edges` instead of relying on
stage order, and the engine builds a DAG:

```json
"edges": [
  {"from": "S1", "to": "Factory"},
  {"from": "S2", "to": "Factory"},
  {"from": "Factory", "to": "Retail"}
]
```

Two decisions that a linear chain never asks are exposed as policies:

```python
class AllocationPolicy(Protocol):
    def split(self, quantity: int, targets: Sequence[str]) -> dict[str, int]: ...

class FulfilmentPolicy(Protocol):
    def allocate(self, available: float, needs: dict[str, float]) -> dict[str, float]: ...
```

Registering a new one is identical to registering a policy:

```python
from scsim.registry import register_allocation

class ContractShare:
    """Honour a fixed minimum share before optimising the remainder."""
    def __init__(self, minimum: dict[str, float] | None = None) -> None:
        self.minimum = dict(minimum or {})

    def split(self, quantity, targets):
        ...

register_allocation("contract_share", ContractShare, defaults={"minimum": {}})
```

### Rules the engine assumes

- `split` must return an entry for **every** target, including zeroes.
- `allocate` receives the full need per customer and must not exceed `available`.
- Both must be deterministic. Randomised tie-breaking makes runs
  irreproducible for no modelling gain.

### What is still missing

- **Capacity limits.** A supplier currently absorbs whatever it is asked for.
  Adding a ceiling means tracking committed load per node and re-splitting the
  remainder — a policy concern, but one that needs an engine hook to expose
  remaining capacity.
- **Transshipment.** Peer-to-peer transfers create cycles unless time-lagged.
- **Multi-echelon contracts.** None of the price or commitment mechanics are
  modelled.

## 4. Custom visualization

The `scsim.viz` host is client-agnostic. To build your own client:

1. Serve your static files through `serve(runtime, "your/static/dir")`.
2. Open `/api/stream` and read `data: <json>` events.
3. Render `frame["nodes"]` however you like.

The frame contract is intentionally small:

| Field | Type | Meaning |
|---|---|---|
| `week` | int | Tick index, starting at 0 |
| `demand` | int | Exogenous demand injected this tick |
| `nodes` | list | One object per agent, from `Agent.probe()` |
| `edges` | list | `{src, dst, flow, lead_time}` |
| `events` | dict | Scenario runtimes add `{shipments, orders, receipts}` for the tick, derived from the supply domain's probes |

Anything else your client needs belongs in `probe()` of your own agent.

---

## 5. Changing the kernel

Before changing `core.py`, answer:

1. **Does this add domain vocabulary?** If yes, it belongs in a domain package.
2. **Does this make activation implicit?** If yes, it undermines the reason the
   kernel exists.
3. **Can it be expressed as a registry hook instead?** Usually yes.

If it survives those three questions, add a test to
`tests/test_core.py` asserting the new invariant, and record the decision in
`docs/DESIGN.md` so the next reader inherits the reasoning rather than
re-deriving it.
