# State-machine verification (TLA+ and property tests)

Load this guide only when a GrillTrack lock introduces or changes a stateful
boundary where crashes, retries, concurrency, or hard platform limits can cause
data corruption, double execution, or wedged queues.

Do not load this guide for visual, CSS, copy, documentation, or plain CRUD
cycles.

## When to apply

Apply this guide when the focused grill touches any of:

- money, billing, refunds, or settlement transitions;
- scarce-resource holds or single-use claims (inventory locks, one-use coupons,
  leases);
- external side effects with uncertain outcomes (postage/label buys, payment
  captures, webhooks, third-party retries);
- async workers, durable cursors/bookmarks, or batch drain loops;
- hard per-request execution or call caps (such as serverless subrequest limits
  or sandbox bridge RPC caps).

## Design-time check (before implementation)

Between shared-understanding confirmation (Step 6) and implementation (Step 7),
model the locked state machine in a compact TLA+ specification (~30–80 lines)
and run TLC locally to check two classes of invariants:

1. **Safety ("nothing bad happens"):** No double-charge, double-send,
   double-purchase, oversell, or terminal marker persisted before its required
   side effect succeeds.
2. **Liveness ("progress cannot wedge forever"):** Chunking, durable cursors or
   bookmarks, and idempotent retries allow work to finish even if execution
   terminates at any call `1..CAP` or messages arrive duplicated or out of
   order.

When a hard call/subrequest cap applies, model it explicitly as a per-turn
counter (`calls <= CAP`) and allow a crash or budget termination on every
transition.

Store the curated `.tla`, `.cfg`, and TLC pass receipt under
`.grilltrack/proof/` and cite them from the ledger's `verification_ref`. If TLC
is unavailable locally, record the unrun gap honestly instead of claiming a
pass.

## Implementation-time property tests and CI efficiency

During verification (Step 8), mirror the TLA+ Safety and Liveness invariants as
property-based tests in the repository's native test runner (for example,
`fast-check` in TypeScript/JavaScript, `hypothesis` in Python, or `proptest` in
Rust) so future PRs cannot silently break the locked contract.

Keep verification aligned with CI efficiency (optimizing
`Agent Cycle Time x Compute Cost` jointly):

- **Keep TLA+ local at design-time:** Never add JVM setup or TLC model-checking
  jobs to default pull-request CI.
- **Delete test bloat before adding volume:** When one property test proves an
  invariant across generated sequences, remove redundant example-based unit
  tests that only repeat overlapping cases, while keeping required contract
  coverage intact.
- **Fast and adaptive on PRs, deep on schedule:**
  - Ride inside the existing unit test step with no extra CI job or duplicate
    build.
  - Run property suites on PRs via fail-closed affected-test selection (trigger
    when the state-machine module or shared helpers change; fall back to full
    on uncertainty).
  - Bound PR property runs for fast agent feedback (e.g., `50–100` runs with a
    deterministic seed targeting `<500ms` added wall time), and reserve deep
    fuzzing (`1,000+` runs) for scheduled full sweeps.
- **Record paired before/after delta:** When adding property tests or deleting
  redundant unit tests, capture same-command test counts and wall-time delta in
  proof.
