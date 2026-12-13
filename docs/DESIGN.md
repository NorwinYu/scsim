# Design notes

This document records *why* the kernel looks the way it does. It is written for
the person who will have to change it, and it assumes you will disagree with
some of it — that is the point of writing it down.

---

## 1. The problem being solved

Agent-based modelling has a documentation problem disguised as a technical one.
Two models that both claim to "simulate a supply chain" can disagree completely
because they made different, unstated choices:

1. **Activation order.** Does an agent see its neighbour's update from this tick
   or the previous one?
2. **What is shared.** Is inventory a property of an agent, or of an edge, or a
   global array?
3. **Time granularity.** Is a tick a day, a week, or "the next event"?
4. **Boundary conditions.** Where does exogenous demand enter, and what happens
   at the ends of the chain?

Most frameworks answer these implicitly, inside the loop. `scsim` answers them
explicitly, in types, so that a reviewer can see the answer in a diff.

---

## 2. Two-phase activation

### The decision

`Agent` exposes `decide()` and `commit()` rather than a single `step()`.

### The reasoning

The classical way to implement synchronous activation is to snapshot the world,
run everyone against the snapshot, then install the results. That is correct but
expensive and forces every field to be copyable, which pushes you toward
array-of-structs and away from objects.

The two-phase protocol gets the same guarantee for free: `decide()` may not
mutate state another agent can read, so the read set is automatically the state
as of the start of the tick. `commit()` then applies every intent.

The cost is a discipline requirement on subclass authors, which is why the
contract is stated in the base class docstring, enforced by tests, and repeated
in every example.

### The consequence

Switching `activation` from `"sync"` to `"async"` is a one-word change that
materially alters the emergent result: under synchronous activation, oscillation
is preserved because every stage reacts simultaneously; under asynchronous
activation, downstream information propagates upstream within the tick and the
oscillation is damped. The framework treats this as a **model parameter**, not a
performance knob. `tests/test_supply.py::test_async_activation_dampens_amplification`
exists to fail loudly if that stops being true.

---

## 3. The kernel knows nothing about supply chains

### The decision

`scsim.core` contains no supply-chain vocabulary. Demand enters through a
pluggable `demand_sink`; `Model.inject_demand` is a no-op when no sink is
registered.

### The reasoning

The first draft had `Model.step()` call `entry.receive_order(...)`. That worked
until a kernel-level test needed an agent without an inventory — at which point
the kernel crashed with an `AttributeError` on a domain method it should never
have known about.

The fix was not to add a guard, but to remove the knowledge: the domain wires
`model.demand_sink = nodes[0].receive_order` at build time. The kernel gained a
seam, the test gained an identity, and the dependency arrow stopped pointing
sideways.

### The consequence

`scsim.core` is reusable for non-supply problems. That is not a hypothetical:
the same kernel drives queueing and diffusion models without modification.

---

## 4. Scenario as data

### The decision

A model definition is a JSON-serialisable document (`ScenarioSpec`), validated
before anything is built.

### The reasoning

Three consumers need to express a model: a researcher writing a script, a
reviewer checking a regression fixture, and a product user dragging boxes in a
browser. If these three go through different code paths, they drift, and the
drift is discovered only when results disagree.

Routing all three through `ScenarioSpec.from_dict` means the editor cannot
construct a model the library would reject, and a saved dashboard state is a
legitimate reproducibility artefact.

### The consequence

Validation must return **structured** errors. A message like "invalid scenario"
is useless to a UI. `SpecError.field_path` carries a path such as
`stages[1].lead_time`, which is what lets an editor highlight a control instead
of showing a toast.

---

## 5. Frames, not callbacks

### The decision

`Model.step()` returns a plain dict. There is no observer interface, no event
bus, no listener registration.

### The reasoning

Callbacks invert control and make the simulation's output depend on who
subscribed in what order. Returning a value keeps `step()` a function: same
inputs, same output, no ambient state.

Subscribers exist — but one layer up, in `SimRuntime`, where they are explicitly
a **broadcast buffer with drop-oldest semantics**. A slow browser tab must not
be able to stall the clock, and a dropped frame is harmless because the viewer
only cares about the latest state.

### The consequence

The frame schema is a public contract. Changing it breaks clients, so it is
versioned by convention and kept minimal: `week`, `demand`, `nodes`, `edges`.

---

## 6. Registry over inheritance

### The decision

Policies, forecasters, and stage kinds are addressed by **string key** through
`scsim.registry`, not by subclassing a base class.

### The reasoning

Inheritance couples the extension to the library's release cycle: adding a
constructor argument to a base class breaks every subclass in the field. A
registry couples the extension only to a Protocol — a shape, not a hierarchy.

It also solves the serialisation problem directly: a scenario document can name
`"order_up_to"` without importing Python.

### The consequence

There is no single place to read "all policies"; that is what the catalog
functions are for, and it is why the editor can build a parameter form without
knowing any class names.

---

## 7. The reference domain is a specimen, not a product

### The decision

`scsim.domains.supply` ships a complete worked example — nodes, policies,
schema, metrics — and is documented as something to **replace**, not extend.

### The reasoning

A framework without a worked example is unusable: nobody can tell whether their
first model is wrong or the framework is. A framework whose example is its de
facto API is also unusable: every adopter accumulates assumptions the library
never promised.

The resolution is to make the specimen complete and small, and to state the
boundary in the README. Multi-sourcing, capacity constraints, and stochastic
lead times are listed as *not* supported, with the extension point named —
`Topology` already models a DAG; what is missing is an allocation policy on the
node, and that is a domain decision, not an engine one.

---

## 7a. Branching, and why allocation had to become a policy

Supporting multiple suppliers was not a data-structure change; it was a
modelling change. The moment a node has two suppliers, "how much do I order"
stops being a single number, and "who do I ship to" stops being implied by the
graph.

The first attempt hard-coded an even split and fair-share fulfilment. That was
wrong for the same reason a hard-coded forecast would be wrong: the interesting
behaviour lives in the choice, not in the arithmetic. Ordering from the cheaper
supplier first and protecting a key account are ordinary business decisions, and
a framework that cannot express them will be bypassed.

Both are therefore Protocols, registered under string keys like every other
extension point, and the scenario document names them per stage.

The consequence is visible in the shipped dual-source scenario: two suppliers
are ordered from evenly, but the one with the longer lead time carries a lower
service level. No single stage decided that; the network did.

## 7b. Capacity had to bind before allocation

The first implementation capped shipments after choosing who to serve, which
produced an incoherent state: a stage promised its customers more than it could
move, so the backlog it recorded disagreed with what actually left the dock.

Applying the ceiling first is not a detail. It changes the question from "how do
I divide what I have" to "how do I divide what I can move", and those have
different answers whenever capacity is the binding constraint.

It also exposed a metric bug worth recording. `service_level` was originally
`1 - sum(backlog) / sum(demand)`, which double-counts: a unit unserved for six
ticks appears six times, so a modest outage drove the score to zero while a real
one was indistinguishable. The definition now counts *ticks with an outstanding
backlog*, and `fill_rate` is reported alongside it because the two answer
different questions — and one of them always reads 1.00.

## 7c. Comparison is a framework concern, not a UI one

A comparison has three ways to be wrong, and all three are silent:

1. **Different demand.** If each arm generates its own noise, the difference
   measures the noise. Fix: materialise the curve once, replay it into both.
2. **Different horizon.** A backlog that clears in week 12 and one that clears in
   week 40 look identical in a final total. Fix: report both the per-tick series
   and the aggregate.
3. **A delta that disagrees with the numbers beside it.** Rounding each field
   independently produces `0.53` and `0.90` next to a delta of `0.36`. Fix:
   round first, then subtract.

None of these are rendering problems, so none of them belong in the client. The
comparison lives in the domain package and is exposed over HTTP; the demo merely
draws what it returns.

## 7d. A report must be recomputable, not merely readable

The report exists because a demo and an artefact answer different questions. The
demo asks "does this make sense"; the report asks "can I check it, in six months,
without you".

That requirement drives three contents which a pretty summary would omit: the
full scenario document, the materialised demand, and the per-tick series. With
those, any figure can be re-derived; without them, the reader has to trust the
table.

The **scenario digest** — the first 16 hex characters of a SHA-256 over the
canonicalised document — exists so a report can be tied to its input. It is not a
security control; it is the difference between "a report from last month" and "a
report of *this* scenario".

CSV is tidy (one row per week per stage) rather than wide, because wide format
requires deciding what a column means and that decision belongs to the consumer.

## 7e. A ring buffer cannot hold a random lead time

The original in-transit queue was a `deque` of length `lead_time`: place an
order, append; tick, popleft. It is compact and it encodes the timing in the data
structure itself.

It also makes stochastic lead times impossible. A ring buffer's length *is* the
delay, so "arrives in 2 to 4 ticks" has nowhere to live. The fix was to stop
encoding time in the container: receipts are now `(due_tick, quantity)` entries
in a list, and the tick filters them by date.

The cost is that the node needs a clock. Under `Model.step` that is `model.t`;
a manually driven node must advance it, which is why two tests now do so
explicitly. That trade is acceptable: an implicit clock hidden inside a
container is exactly the kind of thing that makes a simulation's timing
impossible to reason about.

Yield is applied at the same point, on the receiving side of the order, because
that is where "what actually showed up" is decided. Truncating to `[0, 1]` is not
cosmetic — an untruncated normal draw occasionally delivers negative goods, and
the resulting inventory is worse than wrong, it is meaningless.

## 7f. A sweep must decide whether the knob *is* the signal

The first implementation materialised the demand curve once and replayed it into
every grid point. That is correct for a model knob and silently wrong for a
demand knob: sweeping `demand.base` replayed the same curve at every point and
produced a perfectly flat line.

A flat curve is the worst possible failure here, because it looks like a finding
— "demand has no effect on cost" — rather than a bug. The fix distinguishes the
two cases explicitly: `parameter.startswith("demand.")` recomputes the signal per
point, everything else holds it fixed.

The general lesson: any analysis that fixes the input has to state which
parameter is the input.

## 7g. Goods travel downstream, and that broke the model twice

Adding outages exposed a flaw that had been invisible in every earlier scenario:
**the downstream stage received whatever it ordered, regardless of whether the
upstream ever shipped it.** Each node replenished itself from its own pipeline.

The consequence was that a supplier could be completely stopped and the retailer
three tiers below would never notice. Every service-level number the framework
had produced was therefore optimistic, and the bullwhip curves were reproducing
correctly for the wrong reason.

Routing shipments downstream fixed it and immediately broke something else. With
arrivals now lagging by the supplier's reaction time, the inventory position no
longer counted goods that had been ordered but not yet shipped, so each stage
re-ordered the same requirement every tick. Inventory ran to five hundred units,
amplification to 192×.

The repair is the standard one and should have been there from the start:
`on_order` — ordered but not yet shipped — is part of the inventory position.
With it, the original amplification figures come back (1.375 → 6.25) and the
outage propagates.

Two lessons, in order of importance:

1. **A model that cannot fail in a plausible way is probably not modelling the
   thing you think it is.** The chain looked healthy because it could not starve.
2. **Fixing one accounting error usually reveals the next.** The second bug was
   invisible until the first was fixed, and both were hidden by the same
   convenience: a node that fed itself.

## 7h. Pairing is what makes a stochastic comparison mean anything

Once the model had noise, `compare()` became a lie by omission: it ran each arm
once, at the same seed, and printed a difference. With deterministic lead times
that difference was causal. With jitter it is a single draw from a distribution,
and a 0.05 gap between arms can be pure luck.

The fix has two parts, and the second is the one that matters.

**Replication** puts an interval around each mean. Necessary, but on its own it
still compares two independent samples, so the interval of the difference
includes both arms' noise.

**Pairing** gives both arms the same seed. The arms then see the same random
stream, and the per-seed difference is attributable to the model change alone.
This is why `compare_paired` reports a zero standard deviation when the two
specifications are identical — a property worth asserting in a test, because it
is the property that makes every other number trustworthy.

The display consequence is deliberate: an interval that straddles zero prints as
`–`, not as a small positive number. A framework that cannot say "no effect was
demonstrated" will say "small positive effect" forever.

## 8. What is deliberately absent

| Absent | Why |
|---|---|
| Parallel execution | A single tick is microseconds; the bottleneck is always the viewer or the metrics, and determinism is worth more than cores. |
| Persistence layer | Frames are dicts. Writing them is `json.dump`. A storage abstraction would be a second, weaker schema. |
| Built-in charts | Plotting is a rendering concern. Shipping one correct 3D client as a separate application proved more useful than a mediocre built-in one. |
| Auto-calibration | Fitting parameters to data is a research problem. Pretending to solve it with a `calibrate()` method would be dishonest. |

---

## 9. Known limitations

1. **Branching is supported, cyclic networks are not.** The reference node
   holds a list of suppliers and a list of customers, and the validator rejects
   cycles outright — a cyclic supply network has no valid activation order, so
   accepting one would mean producing results nobody can interpret.
2. **Deterministic lead times only.** Stochastic lead times would require a
   per-order arrival schedule rather than a fixed-length ring buffer.
3. **Capacity is per node, not shared.** A stage can have its own throughput
   ceiling; several stages cannot yet contend for one pool. Shared capacity
   means a resource object with its own `decide`/`commit`, and reproducing the
   failure mode of "everyone books the same slot" is the point of adding it.
4. **SSE, not WebSocket.** Sufficient for server-to-client frame push, which is
   all the protocol needs; commands travel over ordinary POST.

---

## 10. Invariants the test suite protects

If any of these regress, published results are wrong, not merely slower:

- An order placed in tick *t* arrives in tick *t + lead_time*, exactly.
- Under `sync`, every agent observes the pre-tick snapshot.
- Under `async`, a downstream commit is visible to upstream in the same tick.
- Backlog accumulates when stock is short and is served in arrival order.
- Amplification is monotonically non-decreasing along the chain.
- A scenario document survives a round trip through `to_dict`/`from_dict`.
