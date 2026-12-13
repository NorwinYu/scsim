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

`Topology` already models a DAG. What blocks branching today is
`SupplyNode`, which holds a single `upstream` reference.

To support a node supplied by *n* upstream stages, replace the reference with a
list and add an allocation policy:

```python
class AllocationPolicy(Protocol):
    def split(self, quantity: int, suppliers: list["SupplyNode"]) -> dict[str, int]:
        """Return {supplier_id: quantity}."""

class Proportional:
    def split(self, quantity, suppliers):
        total = sum(s.capacity_hint for s in suppliers) or 1
        return {s.aid: round(quantity * s.capacity_hint / total) for s in suppliers}
```

Then, in `decide()`, distribute the order instead of assigning it to one
upstream. This is a **domain decision** — newsvendor logic and fair-share
allocation produce very different dynamics — which is why the kernel does not
ship one.

Similarly, a node serving multiple downstream customers needs a **fulfilment
policy** (priority, fair share, FIFO). Both are listed in
[DESIGN.md §9](DESIGN.md#9-known-limitations).

---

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
