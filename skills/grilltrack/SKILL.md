---
name: grilltrack
description: Progressive product development through focused decision, implementation, verification, exact-source review, and inspection cycles with durable state. Use when a user naturally asks to grill, decide and build a product slice, continue to the next grill, resume or reopen a prior decision, or explicitly invokes $grilltrack. Do not require a canned invocation when the user's intent is already clear.
---

# GrillTrack

Build the next knowable slice of a complicated product. Do not pretend every
important decision is visible at the beginning.

## Activate naturally

Activate when the user naturally asks to start, continue, resume, reopen, or
close a GrillTrack product cycle. Also accept an explicit `$grilltrack`
invocation. Do not make the user repeat a canned prompt when intent is already
clear.

Do not activate for a casual mention, a request to explain GrillTrack, or
feedback about the skill that does not also request product-cycle work.

Activation does not override repository instructions, approval gates, or limits
on external actions.

## Load only the needed guidance

Read:

- [references/workflow-contract.md](references/workflow-contract.md) for every
  activated cycle.
- [references/protocol.md](references/protocol.md) for every activated cycle.
- [references/ledger.md](references/ledger.md) before creating or changing
  durable track state.
- [references/proof-and-closeout.md](references/proof-and-closeout.md) before
  verification, pause, delivery handoff, or closeout.
- [references/human-gates.md](references/human-gates.md) when a decision depends
  on credentials, accounts, an attended UI, a physical action, or another step
  only a human may perform.
- [references/grill-frontend/README.md](references/grill-frontend/README.md)
  only when the focused grill is visual or frontend-specific.
- [references/state-machine-verification.md](references/state-machine-verification.md)
  only when the focused grill introduces or changes a state machine (money,
  holds, retries, webhooks, async cursors, or hard per-request call caps).

Load only the frontend module named by its router. Do not load the frontend pack
for CLI, API, document, device, or other non-frontend cycles. Do not load the
state-machine verification guide for visual, copy, document, or plain CRUD
cycles.

## Run one complete cycle

1. Inspect discoverable project facts and applicable repository instructions.
   Own fact-finding; leave product and preference decisions to the user.
2. Inspect the durable ledger when `.grilltrack/ledger.json` exists. Never treat
   chat history as the canonical state.
3. Select one high-leverage focused grill. Do not invent a grill merely to keep
   the track alive.
4. Choose sequential questioning for dependent or ambiguous decisions, or one
   numbered frontier batch for currently independent questions. Explain a
   non-obvious cadence choice briefly and let the user override it.
5. Record answers and scoped locks (`--scope durable | slice | deferral`, with
   `--revisit-when` required for `deferral`). Pass `--user-reply "<verbatim user reply>"`
   when locking so the live gatekeeper (Jev `jev-1.13.0` primary -> OpenAI
   Decision API `gpt-6.1-sol` fallback) catches situational measurements,
   temporal deferrals masquerading as permanent prohibitions, or bundled
   compound overlocks. Preserve dependencies and cumulative context.
6. Summarize the focused grill and wait for explicit shared-understanding
   confirmation before implementation. When the lock introduces or changes a
   state machine or hard call-budget boundary, run the local design-time check
   in [references/state-machine-verification.md](references/state-machine-verification.md)
   before coding.
7. Implement only the confirmed, bounded domain in the real project.
8. Verify behavior and fit beside earlier accepted decisions. Disclose a
   fidelity gap and improve the renderer or stop; do not present a misleading
   mock as proof. Mirror any locked state-machine invariants as CI-efficient
   property tests per [references/state-machine-verification.md](references/state-machine-verification.md).
9. When the cycle changed the project, review the verified result separately
   against repository standards and the confirmed source intent. Bind the
   review to an immutable source identity, classify its findings, and route
   required fixes back through implementation and verification.
10. Inspect the new state. Recommend one next grill and up to two real
   alternatives, or recommend closeout when no meaningful grill remains.
11. Ask the user to confirm closure before closing the ledger.

If the cycle exposes a reproducible handoff loss, repeated avoidable question,
or recurring workflow repair with measurable acceptance, route one bounded
Harness² refinement experiment through `../harness2/SKILL.md` while continuing
the product cycle. Check existing experiment identity, capacity, authorization,
and runtime qualification first. This does not apply to ordinary product
bugs, unresolved preferences, provider outages, or authority gates.

Treat the complete cycle—not an answer—as the atomic unit of progress.

## Preserve cumulative context

Judge every new decision beside previously accepted decisions whenever the
domain can represent them faithfully. Keep unaffected locks intact.

When reopening a decision:

1. Preserve its prior value and history.
2. Mark dependent decisions `needs_reverification`.
3. Replace or supersede the decision without deletion.
4. Reimplement and verify the replacement in cumulative context.
5. Do not cleanly close while affected decisions remain unresolved.

## Use the ledger tools

Run the standard-library ledger CLI from this skill directory:

```bash
python3 scripts/grilltrack_ledger.py --project <project-root> init \
  --title "<track title>" --target-file <src/file.ts> --output summary
python3 scripts/grilltrack_ledger.py --project <project-root> new \
  --title "<next track title>" --output summary
python3 scripts/grilltrack_ledger.py --project <project-root> show
python3 scripts/grilltrack_ledger.py --project <project-root> status
python3 scripts/grilltrack_ledger.py --project <project-root> validate
```

Declare owned files with repeatable `--target-file` on `init`, `new`, and
`focus`. `status` shows the current track plus sibling worktree tracks and
flags same-file overlaps. Pause records worktree/branch/PR/base metadata for
bounce-back; `resume --output summary` reports the recorded track, worktree,
branch, PR ref, next safe action, and whether the caller is in the recorded
worktree/branch.

Prefer `--output summary` for ordinary agent lifecycle transitions: it emits a bounded
JSON receipt containing current track/decision status, update time, and the
durable ledger/event paths. Full ledger output remains the default; use
`show` when a deliberate full-state read is needed. The existing `--summary`
inputs are unchanged, and `show`, `validate`, and reconciliation do not accept
the selector.

Use `new` after a closed track. It preserves the prior ledger and event log
under `.grilltrack/archive/<track-id>/`, links the successor, and starts clean
active state. Never overwrite or delete a closed track to continue. `new`
fails closed when the current worktree already has an `active` or `paused`
track: resume the paused track, close only when done, or create a separate
isolated worktree for a concurrent track. It never archives or overwrites a
paused predecessor.

## Run concurrent tracks across isolated worktrees

- **Unit of isolation:** one `active`/`paused` track per checkout/worktree.
  Concurrent cycles run only in separate isolated Git worktrees/branches
  created from the intended base (`origin/main`, or an explicitly named
  stacked PR branch passed as `--base-ref`). Never commit directly to
  `main` as the concurrency model and never use a global ledger; the ledger
  stays project-local at `.grilltrack/ledger.json`.
- **Pause is the bounce-back primitive.** `pause` records the reason, next
  safe action, plus worktree path, branch, PR ref, and base ref in the ledger
  (never chat-only) and leaves the track `paused`. `close` remains immutable
  and is never used for bounce-back. `resume` restores the same track and
  reports the recorded track ID, worktree, branch, PR ref, and next safe
  action, flagging when the caller is in a different worktree/branch.
- **Same-file overlap guard:** declare `--target-file` claims on `init`,
  `new`, and `focus`. `status` discovers sibling worktrees via
  `git worktree list --porcelain` and reads each sibling
  `.grilltrack/ledger.json` read-only. Claiming a file owned by an
  `active`/`paused` sibling fails closed; `status` reports the overlap with
  file, sibling track, worktree, branch, and status.
- **Hygiene:** keep `.grilltrack/ledger.json`, `events.jsonl`, `archive/`,
  and curated `proof/` committed on the track's own branch/PR; only
  `.grilltrack/work/` is ignored. Never set `assume-unchanged` or
  `skip-worktree` on the ledger: it would hide pause/close from `git status`
  and leave other sessions reading a stale track. Review proof is bound to
  an immutable source identity, never a mutable branch name.

For divergent tracks in the same Git repository, use the explicit plan/apply
workflow in [references/reconciliation.md](references/reconciliation.md). It
supports both shared-ledger continuations and independent histories created
from a Git base with no canonical ledger/event pair. It retains each fork's
original history and requires fresh composition proof.

Use the narrow subcommand that matches the real transition. Let the tool reject
invalid lifecycle changes; do not hand-edit around validation. The ledger is the
single current projection and `events.jsonl` is its append-only history.

Record an adjudicated review after verification:

```bash
python3 scripts/grilltrack_ledger.py --project <project-root> review \
  --id <decision-id> --source-identity git:<full-commit-sha> \
  --ref <review-proof-ref> --result clean --output summary
```

For a non-Git artifact, use another immutable identity such as a content hash.
Never record a mutable branch name as clean review identity.

Working candidates belong under `.grilltrack/work/`, which the initializer
ignores locally. Keep curated proof under `.grilltrack/proof/`. Never
auto-delete working artifacts.

## Apply the frontend contract conditionally

For a visual decision, present exactly five materially distinct candidates in
one active unresolved slot. Present them neutrally and preserve prior locks on
the same faithful canvas.

For a greenfield website, app, or other whole-product frontend build, establish
and maintain the canonical design contract described by the frontend support
pack. Default to root `design.md`; preserve a repository's declared canonical
path when one already exists. Record only confirmed constraints and verified
design decisions as locks. Keep unresolved directions explicit instead of
turning an exploratory scaffold into the design system.

Never propose a hybrid. When the user explicitly requests a precise hybrid,
preview it for confirmation as a replacement for the active five—not as a
sixth option. A vague hybrid may start a new round of exactly five.

Validate a picker manifest before treating it as usable:

```bash
python3 scripts/validate_picker.py <path-to-picker-manifest.json>
```

The live variant picker is development tooling and must not ship in production.

## Keep decisions separate from delivery

A lock or shared-understanding confirmation authorizes only the bounded local
implementation contained in the activated cycle. It never authorizes a commit,
push, pull request, merge, deployment, purchase, send, account change, or
security-affecting action.

A clean review is advisory evidence, not delivery or promotion authority.

Perform delivery only when the user separately requests it and the active
repository permits it. Record generic `implementation_ref`, `verification_ref`,
`review_ref`, and `delivery_ref` values without making GitHub a core dependency.

## Stop honestly

Pause or block when implementation drifts from the lock, proof is incomplete,
the baseline changed materially, fidelity is misleading, or a repository or
safety gate requires user action.

At closeout, record verified results, superseded choices, deferrals, unresolved
risk, proof references, delivery references if any, and the reason the track
stopped. Never claim a proof run that did not happen.
