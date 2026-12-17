# SaariusSkills

Public, experimental Agent Skills maintained by
[Saariusly Stoned](https://github.com/saariuslystoned).

The same skillpack ships as a [Codex plugin](.codex-plugin/plugin.json), a
[Cursor plugin](.cursor-plugin/plugin.json), and a
[Claude Code plugin](.claude-plugin/plugin.json). Pick the install path for your
harness in [Install](#install).
The plugin ships skills and instructions only. The ACP delegation MCP servers
(`cursor-acp`, `antigravity-acp`, `grok-acp`, `muse-acp`, `jev-decision`) ship
in the separate [`ai-shed`](https://github.com/saari-co/ai-shed) plugin; install
both to delegate over ACP to Cursor, Antigravity, Grok, or Muse. This plugin
must not also bundle those servers.

## Portable maintenance and proof

The stable portable skill IDs cover skill audits, observable behavior proof, CLI
design, worktree setup, portfolio
maintenance and bounded issue/PR sweeps. They work without a private repository
or service. [Portable skill boundaries](docs/portable-skills.md) explain optional
repo-owned bindings and the local-only Python helpers.

- [smoky-deslop](skills/smoky-deslop/SKILL.md): behavior-preserving cleanup of
  staged, branch or user-scoped code diffs before final exact-head review.
- [smoky-technical-documentation](skills/smoky-technical-documentation/SKILL.md):
  build, review, audit or rewrite human/agent docs against current source truth,
  preserving literal commands, policy gates and release status.
- [smoky-pr-simplify](skills/smoky-pr-simplify/SKILL.md): reconsider a selected
  implementation's responsibilities, state and tests before review, then verify
  its smallest complete form.
- [smoky-performance](skills/smoky-performance/SKILL.md): measure application,
  service, test-suite and CI workloads, remove unnecessary work and compare
  results against a stated acceptance rule. This consolidates the former
  `smoky-ci-performance` skill and preserves its capture helper and receipt
  compatibility.
- [smoky-app-design](skills/smoky-app-design/SKILL.md): design, build, audit,
  and verify Tactile Precision applications across Android Jetpack Compose
  (including foldables and Material You), Web CSS (`light-dark()`), and CLI
  surfaces with borderless tonal ladders (Obsidian Stone / Warm Alabaster),
  Mineral Optical Triad accents with CIELCh harmonisation, dual-register
  typography, `600.dp` adaptive layouts, two-tier Hardware HUDs, frictionless
  OTP sheets, and stdlib design/Compose verification.
- [smoky-character-studio](skills/smoky-character-studio/SKILL.md): bring a
  character, robot mascot, or agent persona to life through a 5-candidate
  GrillTrack funnel, a 3-sheet Master Identity Pack, `2x2` `#FF00FF` chroma-key
  pose sheets, and deterministic `sprite_version: 2` extended pet rig
  compilation (`1536x2288` RGBA PNG, `73` frames).
- [smoky-github-design](skills/smoky-github-design/SKILL.md): style any GitHub
  repository, GitHub App, or `.github/profile/README.md` organization front door
  with dual-theme `<picture>` hero banners, `1280x640` OpenGraph social previews,
  `512x512` character-marks/logos and seamless badges, top-starred README
  above-the-fold layout, and stdlib asset/visibility verification.
- [smoky-label-dieline](skills/smoky-label-dieline/SKILL.md): generate press-ready
  CMYK packaging and label dielines (PDF + PNG proofs) with Illustrator/RIP OCG
  layers, non-printing spot separations (`Die Line`, `Safety Line`, `Bleed Line`,
  `Fold Line`), stroke overprint, Modulo-10 `100% K` vector UPC-A/QR codes, and
  container-to-dieline geometry across circles, wraps, ovals, tapered cones,
  pouches, and folding cartons.
- [smoky-video-studio](skills/smoky-video-studio/SKILL.md): produce, edit,
  score, voice, redact, and verify short-form videos — social clips (X,
  Reels/Shorts, YouTube), website hero loops, AI launch films, and computer-use
  or hardware product demos with Gemini media tools, frame-accurate FFmpeg/DSP
  editing, privacy redaction, contact-sheet frame QA, and mono phone-speaker
  mastering.
- [agy-sidebar-session](skills/agy-sidebar-session/SKILL.md): start, hand off,
  message, inspect, fork, wait on, stop, and export top-level Antigravity 2.0
  sidebar sessions locally or across SSH hosts (`--host`, `--wait`, `fleet`,
  `quota --fleet`) via `agentapi` and the 365 `LanguageServerService` ConnectRPC
  endpoints.

For the performance migration, update prompts and configured skill references
from `smoky-ci-performance` to `smoky-performance`. Update scripts from
`skills/smoky-ci-performance/scripts/capture.py` to
`skills/smoky-performance/scripts/capture.py`. Use `smoky-performance` as the
canonical entrypoint. Existing capture receipts retain the
`smoky-ci-performance.capture.v1` schema.

The cleanup and documentation cores adapt pinned MIT-licensed dotskills guidance; see the
[third-party notices](THIRD_PARTY_NOTICES.md#dotskills-portable-adaptations).
The simplification and application-performance cores adapt OpenClaw guidance
with source and license notices in their skill directories.
They do not replace packaging audits (`smoky-skill-cleaner`) or writing-style
cleanup (`vendor/pstack/skills/unslop`). Existing plugin/path discovery applies;
this source update does not install, activate or roll out skills.

## PStack engineering skills

The ten selected upstream PStack skills live only in
[`vendor/pstack/skills/`](vendor/pstack/skills/). Codex, Claude Code and Cursor
manifests discover them there directly; no generated copies or root skill
symlinks are needed. The authored `ryan-mode` and `pstack-playbooks` skills
live in root `skills/` and remain part of Saarius Skills.

The optional Codex `pstack-saarius` marketplace entry now points to
`vendor/pstack/` and contains only the ten upstream skills. The main plugin
already includes them, so install the standalone entry only when you want
PStack without the rest of Saarius Skills. Existing installs need a plugin
refresh to pick up the new layout; this change does not modify installed caches.
For an AGY path install, add `/path/to/SaariusSkills/vendor/pstack` separately
for the upstream skills. Any other integration configured with the old root
`pstack/` path must switch to `vendor/pstack/`.

See [PStack source ownership and refresh](vendor/pstack/README.md).

## EmDash sites and plugins

[EmDash Sites](skills/emdash-sites/SKILL.md) adds implementation and verification
judgment for editable sites, native and sandboxed plugins, CMS content, hosting
and commerce. Four bundled upstream skills cover site building, plugin creation,
CLI operations and upgrades. [EmDash Commerce](skills/emdash-commerce/SKILL.md)
compares relevant ecommerce platforms before major Commerce or companion-plugin
decisions in GrillTrack, preserving existing locks and skipping routine fixes.
[EmDash CI Deploy](skills/emdash-ci-deploy/SKILL.md) covers deployment pipelines,
isolated targets and verification of the deployed commit while preserving owner
approval gates. [EmDash Motion Studio](skills/emdash-motion-studio/SKILL.md)
runs a progressive GrillTrack animation workflow (starting with 5 start-to-finish
stage frameworks before building and grilling one core piece at a time) across
Mode A1 illustrated 3D isometric cutaways (Colorfigures), Mode A2 Studio WebGL
3D PBR stages ([external Three.js and project models](skills/emdash-motion-studio/references/threejs-studio-pbr.md)), Mode B 3-layer multiplane occlusion stages with
Pigment Drift watercolor washes, Mode C choreographed timeline stages, and
optional Mode D tactile foil/tear-off & Ephemera receipt/stamp passes that bind
one-way to `tokens.css` and compile to `.astro` components or standalone HTML.
[EmDash Surface FX](skills/emdash-surface-fx/SKILL.md) adds
page-level Bayer/halftone shaders (`dithercn` port), viewport GPU pooling,
Pretext obstacle text layout, Ephemera receipts/rubber stamps, NumberFlow
counters, RoughNotation ink callouts, and Tier 1/2/3 DinkusKit storefront
guardrails. [EmDash Stitch Design](skills/emdash-stitch-design/SKILL.md)
redesigns a site with Google Stitch and GrillTrack, one locked variable or
surface at a time, then carries the locked design into the site's upstream token
and theme layers without breaking its `FEATURE_MAP.md` hooks. All use the same
plugin installation paths below; see
[EmDash packaging](docs/emdash-skills.md) for the upstream pin, standalone
installation and version-specific corrections.

[DinkusKit Live Test](skills/dinkuskit-live-test/SKILL.md) points agents at
[dinkuskit/live-journeys](https://github.com/dinkuskit/live-journeys), which holds
the saved Playwright journeys that prove the DinkusKit plugins on a live test
store, their runner and the Live journeys workflow.

[Dinkus Sweep](skills/dinkus-sweep/SKILL.md) is the DinkusKit profile of
`smoky-portfolio-sweep`: it qualifies every open issue and pull request across
the DinkusKit repositories, compares each feature with Shopify, WooCommerce and
BigCommerce, and brings the owner one numbered batch card to answer once.

## Archived: Puppet and Herdr-Puppet

The `puppet` and `herdr-puppet` skills are archived. The local Cursor ACP and
Antigravity ACP delegation lanes below replace them, and no plugin manifest
installs them any more. Their final source, tests, and fixtures are preserved at
the [`puppet-archive-20260925`](https://github.com/saariuslystoned/SaariusSkills/tree/puppet-archive-20260925)
tag. The historical [Puppet design packet](plans/puppet/README.md) and dated
proof and run records remain in `plans/`, `proof/`, and `runs/`.

## ACP delegation

Start with the [ACP entry skill](skills/acp-delegation/SKILL.md) for requests
such as “use the SaariusSkills ACP plugin for this implementation.” It discovers
all native harnesses, honors explicit route choices, and loads only the selected
lane contract. Preferences do not exclude alternatives. See the
[permission setup guide](skills/acp-delegation/references/permissions.md) for
supported versus active modes, host configuration and reload steps, and receipt
verification. Permission modes are server-scoped; per-job overrides are not
currently supported.

SaariusSkills is the host policy for one local ACP contract. ACpx is the
local client. ACP is the wire. Host the plugins in **Codex**, **Cursor**, or
**Claude Code**, then delegate one bounded slice to a **Cursor**,
**Antigravity**, **Grok**, or **Muse** worker. The MCP servers come from the
[`ai-shed`](https://github.com/saari-co/ai-shed) plugin, not from this one: its
Cursor package starts `antigravity-acp`, `grok-acp`, and `muse-acp`; its Codex
and Claude Code packages also start `cursor-acp`. In Claude Code the tools are
named `mcp__plugin_ai-shed_<server>__<tool>`. Install and prepare steps are in
[the ai-shed plugin reference](skills/acp-delegation/references/ai-shed-plugin.md).

The same six tools (`readiness`, `delegate`, `status`, `result`, `steer`,
`cancel`) run in three proven placements. A separate host that owns phone
or browser chat (for example Swarm Intercom; earlier docs called this
Gateway, was A2) may start the bridges as their parent. That host is not
part of this plugin and is not proven here.

Former aliases: Local was L; Always-on was A1; Hop was B.

| Product | Parent | Worker | Proven |
| --- | --- | --- | --- |
| **Local** | Same machine | Same machine | MacBook desktop Agent chat: [proof/l-live-dogfood/RECEIPT.md](proof/l-live-dogfood/RECEIPT.md) ([hello.mjs](proof/l-live-dogfood/hello.mjs) + [#80](https://github.com/saariuslystoned/SaariusSkills/pull/80) fail-closed receipt). |
| **Always-on** | Always-on box | Same box | CP-1: [proof/a1-live-dogfood/RECEIPT.md](proof/a1-live-dogfood/RECEIPT.md) ([hello.mjs](proof/a1-live-dogfood/hello.mjs); `approve-reads` fail-closed job in same receipt). |
| **Hop** | Carry laptop | Another machine | MacBook → CP-1: [proof/b-live-dogfood/RECEIPT.md](proof/b-live-dogfood/RECEIPT.md) ([hello.mjs](proof/b-live-dogfood/hello.mjs); hop wrapper [#83](https://github.com/saariuslystoned/SaariusSkills/pull/83)). |

Those hello.mjs jobs used the Antigravity worker. The Cursor, Grok, and Muse
worker lanes are source-landed and are not those jobs. There is no committed
`proof/*/RECEIPT.md` for Grok or Muse Local / Always-on / Hop until one lands.

Host policy on `main` ([#80](https://github.com/saariuslystoned/SaariusSkills/pull/80),
[#82](https://github.com/saariuslystoned/SaariusSkills/pull/82)): readiness
gates `delegate`; everyday permission is `approve-reads` plus fail on
write/exec that would prompt; `SAARIUS_ACP_PERMISSION_MODE=approve-all` is
break-glass on the attach, not a tool argument; one parent conversation
owns one worker (cwd is not exclusive).

This plugin does not claim Google AI Ultra, a proven chat-host parent,
Parallels, `acpx --agent ssh`, or that a cloud Cursor Project chat can call
`antigravity_acp_*`. Hop argv is parent-attach config, not a hostname in
the published manifests. Bare `ssh` as the laptop login user is not the
proven hop identity.

### Cursor worker (`cursor-acp`)

The [Cursor ACP delegation skill](skills/cursor-acp-delegation/SKILL.md)
and stdio MCP bridge route one bounded slice through pinned `acpx@0.19.4`
to Bobby's explicit local `/Users/bobbybones/.local/bin/cursor-agent acp`
executable. The worker default is the plugin alias `gpt-5.6-luna-medium`
(base `gpt-5.6-luna` plus effort `medium`), which is not a live model id.
Live ACP on 2026-09-30 advertised Luna as
`gpt-5.6-luna[context=272k,reasoning=medium,fast=false]`, matching the Medium
default. Explicit per-job `model` and `effort` override it (an explicit High
request fails closed on the live-like Medium-only catalog). The integration
supports switching between `grok-4.6`, `grok-4.7`, and `gpt-5.6-luna` as needed
(effort is optional advanced; unique advertised bases resolve without choosing effort).
Because one conversation owns one active worker, wait for canonical completion
(`taskComplete: true`) and `cleanupReady: true` before delegating the next task or
switching models. The bridge exposes the six tools. Job state and compact proof
live outside the mutating workspace.

Concise native `cursor_acp_delegate` examples with model base only:

```json
// Grok 4.6 (model only, effort omitted)
{
  "workspace": "/Users/bobbybones/Developer/worktrees/saariusskills-cursor-luna-model-selection-20260930",
  "model": "grok-4.6",
  "prompt": "Run the Python test suite and verify zero failures."
}

// Grok 4.7 (model only, effort omitted)
{
  "workspace": "/Users/bobbybones/Developer/worktrees/saariusskills-cursor-luna-model-selection-20260930",
  "model": "grok-4.7",
  "prompt": "Inspect packaging tests and verify zero failures."
}

// GPT-5.6 Luna (model only, effort omitted; resolves to live Medium shape)
{
  "workspace": "/Users/bobbybones/Developer/worktrees/saariusskills-cursor-luna-model-selection-20260930",
  "model": "gpt-5.6-luna",
  "prompt": "Verify model resolution contracts and proof artifacts."
}
```

This lane does not claim Puppet's transport-neutral controller, an
OpenClaw gateway, or issues #35/#37 complete. Shared hop is documented
with the Antigravity lane. See the
[Cursor setup and rollback guide](docs/cursor-acp-delegation.md).

### Antigravity worker (`antigravity-acp`)

The `antigravity-acp` bridge routes one bounded slice through pinned
`acpx@0.19.4` to Google's official `antigravity-acp` 1.1.1 runtime. It
stays separate from the Cursor worker lane and from native `agy --print`
/ Puppet qualification. Omitting `model` uses the plugin default exact id
`gemini-3.8-flash-high` when advertised; otherwise an exact advertised
model ID is required. Personal OAuth lives under an explicit `GEMINI_HOME`
profile; fixed-choice questions fail closed. See the
[Antigravity setup and hop guide](docs/antigravity-acp-delegation.md).

### Grok worker (`grok-acp`)

The `grok-acp` bridge routes one bounded slice through pinned `acpx@0.19.4`
to ACpx's built-in `grok-build` agent (`grok agent stdio`). It exposes the
same six tools, stays separate from Cursor ACP (`cursor-agent acp`), from
Puppet's grok tmux harness, and from any Grok Bot computer. Omitting `model`
prefers the advertised id `grok-4.7`, then `grok-4.6`, then `grok-4.5`.
An explicit model stays exact. Optional `fallbackModels` (at most two exact
ids) replaces those alternatives; an empty list is strict `grok-4.7`. Native
Grok does not run Luna. The child is `GROK_EXECUTABLE` or
`grok` on `PATH`; manifests do not ship a machine path. See the
[Grok setup and reload guide](docs/grok-acp-delegation.md).

### Muse worker (`muse-acp`)

The `muse-acp` bridge routes one bounded slice through pinned `acpx@0.19.4`
to `muse-agent-acp`, a small adapter (ai-shed's `muse-acp/adapter/`) that
translates ACP to Muse Session Protocol (MSP) over `muse serve`
stdio; Muse ships no ACP server of its own. It exposes the same six
tools and the same remote-shed HTTP mode (`shed_task_*` only) as the
Antigravity lane. Muse model ids come from the host's provider-dependent
MSP catalog, so the lane hard-codes no default id: omitting `model` means
host default, `fallbackModels` is an ordered preference list, and an
explicit model stays exact. The adapter spawns `MUSE_EXECUTABLE` or `muse`
on `PATH`; manifests do not ship a machine path. See the
[Muse setup guide](docs/muse-acp-delegation.md).

All bridges use a shared per-user persistent dependency store outside
the plugin caches. After installing or updating the `ai-shed` plugin, prepare
each broker from the installed ai-shed plugin root (`$AI_SHED_ROOT`):

```bash
npm run setup-runtime --prefix "$AI_SHED_ROOT/cursor-acp"
npm run setup-runtime --prefix "$AI_SHED_ROOT/antigravity-acp"
npm run setup-runtime --prefix "$AI_SHED_ROOT/grok-acp"
npm run setup-runtime --prefix "$AI_SHED_ROOT/muse-acp"
```

The launchers reuse compatible prepared trees and keep MCP stdout reserved
for protocol frames. They never perform a network install during MCP
initialization. Unset `SAARIUS_ACP_HOP_ARGV` is Local or Always-on. Set
hop is Hop.

## PhoneProof

PhoneProof closes the gap between a green mobile build and the UI a human
actually sees. It runs a build-install-capture-inspect-fix-capture loop,
distinguishes physical screenshot IDs from logical input display IDs, rejects
warning-corrupted PNG streams, flags suspiciously small black-screen captures,
keeps Vysor or scrcpy aligned with headless ADB proof, and extracts
accessibility-tree text with a delimiter-safe parser instead of a hand-rolled
regex that silently misses quote-containing values. It is intentionally
bounded to registered test devices and reversible, route-approved actions.
The [initial Pixel 10 Pro XL proof](plans/phone-proof/PROOF.md) exercises the
capture and human-mirror alignment slice.

## GrillTrack

GrillTrack helps a user and an agent build a complicated thing without
pretending every important decision is visible at the beginning. It runs one
focused decision cycle at a time:

```text
grill -> confirm -> implement -> verify -> exact-source review -> inspect -> repeat or close
```

Accepted choices stay present while later choices are judged, so the product
converges as a whole rather than becoming a pile of disconnected preferences.
Each phase now crosses a typed artifact edge in the durable ledger. Large or
foggy destinations route through a source-linked decision map instead of being
flattened into one oversized grill, and context switches carry explicit
artifact refs plus a next safe action instead of relying on chat memory.

Project-changing cycles review two axes separately: repository standards and
confirmed source intent. Review is bound to a full commit SHA or content hash;
accepted fixes return to implementation and re-verification. Human-only setup
steps use resumable, secret-safe guided gates without turning attended work into
delivery authority.

The first domain pack supports frontend work with exactly five live variants
inside the accepted layout. For greenfield whole-product frontend builds,
verified design choices also accumulate in a canonical `design.md` contract so
future cycles inherit the real design language rather than reconstructing it
from screenshots or chat history.

The frontend pack includes a complete font-system grill: compare five role-based
systems on the accepted product canvas, then verify the winner's real weights,
delivery path, responsive fit, and motion behavior before promoting it into
`design.md`.

> **Experimental:** the portable skill, durable ledger tools, frontend
> reference pack, packaging checks, and unit tests are available. Real-project
> rehearsals and public case-study proof remain planned. The repository does
> not claim stable cross-host support or a completed production proof ladder.

## Origins

GrillTrack began when an ordinary grilling session worked exactly as intended:
it clarified a website well enough to build. The implemented site then exposed
decisions the initial interview could not usefully settle—imagery, icons,
mobile usability, copy, and motion. Each became a focused new grill using five
live variants inside the previously accepted layout. Locked choices stayed
visible, implementation made them real, and that new reality revealed the next
grill.

Matt Pocock’s grilling skill supplied the interview foundation. Will Ness’s
frontend-prototyping variant introduced five live visual alternatives.
GrillTrack adds the durable, cumulative loop across focused grills: grill,
implement, verify, review, inspect, and repeat.

The original foundation pins are:

- [Matt Pocock’s grilling skill](https://github.com/mattpocock/skills/blob/9603c1cc8118d08bc1b3bf34cf714f62178dea3b/skills/productivity/grilling/SKILL.md)
- [Matt Pocock’s batch-grill-me skill](https://github.com/mattpocock/skills/blob/9603c1cc8118d08bc1b3bf34cf714f62178dea3b/skills/in-progress/batch-grill-me/SKILL.md)
- [Matt Pocock’s grill-with-docs skill](https://github.com/mattpocock/skills/blob/9603c1cc8118d08bc1b3bf34cf714f62178dea3b/skills/engineering/grill-with-docs/SKILL.md)
- [Matt Pocock’s domain-modeling skill](https://github.com/mattpocock/skills/blob/9603c1cc8118d08bc1b3bf34cf714f62178dea3b/skills/engineering/domain-modeling/SKILL.md)
- [Will Ness’s grilling-frontend-prototyping skill](https://github.com/will-ness-ai/skills/blob/131c397a7731b6b0ce398a5b3bb8db8768136bc5/skills/engineering/grilling-frontend-prototyping/SKILL.md)
- [Agent Skills specification](https://agentskills.io/specification)

The 2026 workflow refresh also compared GrillTrack against Matt's current
engineering graph at commit
[`5b15a47f2d7150f545fbcacbfe381787fc0230dc`](https://github.com/mattpocock/skills/tree/5b15a47f2d7150f545fbcacbfe381787fc0230dc/skills/engineering),
especially `grill-with-docs`, `implement`, `tdd`, `code-review`, `to-spec`,
`to-tickets`, `wayfinder`, and `wizard`. GrillTrack remains a clean-room,
domain-neutral implementation rather than a bundled copy of that suite.

These projects and their authors do not endorse GrillTrack. See
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for provenance and license
details.

## Install

Use **Codex**, **Cursor**, or **Claude Code** when you want the packaged skills.
This plugin ships skills and instructions only. For the ACP delegation and
`jev-decision` MCP servers, also install the separate
[`ai-shed`](https://github.com/saari-co/ai-shed) plugin (see its README, "Install
as a plugin", or [the ai-shed plugin reference](skills/acp-delegation/references/ai-shed-plugin.md)); do not
treat a hand-written `~/.cursor/mcp.json` as the product install. Use **Google
Antigravity (AGY)** when you want a path-based install from a checkout.

Upgrading from `saarius-skills` 0.5.x or earlier: those versions bundled the
same MCP servers. Update this plugin so only `ai-shed` starts them; otherwise
the old copies fail with "Connection closed" or start duplicate brokers.

### Codex

Add this repository as a Codex plugin marketplace, then install its plugin:

```bash
codex plugin marketplace add saariuslystoned/SaariusSkills
codex plugin add saarius-skills@saarius-skills
```

Restart Codex if the newly installed skill does not appear. The commands follow
the current [Codex plugin marketplace documentation](https://learn.chatgpt.com/docs/build-plugins#add-a-marketplace-from-the-cli).

### Cursor

SaariusSkills is not listed in the [official Cursor Marketplace](https://cursor.com/marketplace)
yet. Install it as a **local Cursor plugin** from a real directory under
`~/.cursor/plugins/local` (Cursor skips symlinks whose target lives outside that
folder):

```bash
mkdir -p ~/.cursor/plugins/local
git clone https://github.com/saariuslystoned/SaariusSkills.git \
  ~/.cursor/plugins/local/saarius-skills
```

Run **Developer: Reload Window**, then open **Customize** and confirm the
`saarius-skills` skills appear. This follows
[Cursor's local plugin development flow](https://cursor.com/docs/plugins#test-plugins-locally).

To update an existing local install:

```bash
git -C ~/.cursor/plugins/local/saarius-skills pull --ff-only
```

Hop, when used, is `SAARIUS_ACP_HOP_ARGV` on the parent attach. For the
optional Cursor, Antigravity, Grok, and Muse worker lanes (servers from
`ai-shed`), see
[docs/cursor-acp-delegation.md](docs/cursor-acp-delegation.md),
[docs/antigravity-acp-delegation.md](docs/antigravity-acp-delegation.md),
[docs/grok-acp-delegation.md](docs/grok-acp-delegation.md), and
[docs/muse-acp-delegation.md](docs/muse-acp-delegation.md).

### Claude Code

Add this repository as a Claude Code plugin marketplace, then install its
plugin:

```bash
claude plugin marketplace add saariuslystoned/SaariusSkills
claude plugin install saarius-skills@saarius-skills
```

Inside a session, `/plugin marketplace add saariuslystoned/SaariusSkills` and
`/plugin install saarius-skills@saarius-skills` do the same. The plugin ships
skills only. For the `cursor-acp`, `antigravity-acp`, `grok-acp`, `muse-acp`,
and `jev-decision` servers, install the `ai-shed` plugin
(`claude plugin marketplace add saari-co/ai-shed`, then
`claude plugin install ai-shed@ai-shed`) and prepare its brokers as described
in [the ai-shed plugin reference](skills/acp-delegation/references/ai-shed-plugin.md). Its tools appear as
`mcp__plugin_ai-shed_<server>__<tool>`; permission mode and runtime
troubleshooting are in the
[permission setup guide](skills/acp-delegation/references/permissions.md) and
[Runtime troubleshooting](docs/cursor-acp-delegation.md#runtime-troubleshooting).
Then start a fresh session and confirm with `/mcp`. Puppet and Herdr-Puppet are archived and
not installed.

For a checkout-based trial without installing:

```bash
claude --plugin-dir /path/to/SaariusSkills
```

### Google Antigravity (AGY)

Install this skillpack with the AGY CLI:

```bash
agy plugin install /path/to/SaariusSkills
```

AGY loads the pack from the provided path and reads the root `plugin.json`
manifest.

Then start a track naturally:

```text
Help me decide and implement the next high-leverage product slice with GrillTrack.
```

Natural requests such as “continue to the next grill” or “reopen the layout
decision” work too. `$grilltrack` remains available as a concise explicit
invocation, but it is never required when the user's intent is already clear.

## What ships

- [`skills/grilltrack/SKILL.md`](skills/grilltrack/SKILL.md): the portable,
  intent-aware core workflow.
- `skills/grilltrack/scripts/grilltrack_ledger.py`: a standard-library CLI for
  validated, resumable, non-destructive project ledgers, exact-source review
  adjudication, and context-boundary pause records.
- `skills/grilltrack/scripts/validate_picker.py`: a validator for the
  exactly-five frontend picker contract.
- `skills/grilltrack/references/`: progressively loaded workflow authority,
  artifact-graph, human-gate, protocol, ledger, proof, closeout, and frontend
  guidance.
- `fixtures/`: small public evaluation inputs.
- `tests/`: protocol, state, packaging, and safety regression tests.
- [`skills/phone-proof/SKILL.md`](skills/phone-proof/SKILL.md): the
  build-install-look-fix-look mobile UI workflow.
- `skills/phone-proof/scripts/phone_proof.py`: a standard-library Android
  display inventory and structurally validated screenshot helper.
- `skills/phone-proof/references/`: display-ID and visual-proof contracts.
- [`skills/antigravity-acp-delegation/SKILL.md`](skills/antigravity-acp-delegation/SKILL.md):
  the official Antigravity ACP MCP lane (proven Local / Always-on / Hop), separate from
  Cursor ACP and native AGY.
- [`skills/grok-acp-delegation/SKILL.md`](skills/grok-acp-delegation/SKILL.md):
  the local Grok CLI ACP MCP lane (`grok agent stdio`), same six-tool contract,
  separate from Cursor ACP and from Puppet grok; no committed Local / Always-on /
  Hop receipt yet.
- [`skills/muse-acp-delegation/SKILL.md`](skills/muse-acp-delegation/SKILL.md):
  the Muse ACP MCP lane (`muse serve` MSP via the `muse-agent-acp`
  adapter), same six-tool contract plus remote-shed HTTP mode, separate from
  the other ACP lanes; no committed Local / Always-on / Hop receipt yet.
- [`skills/jevsweeper/SKILL.md`](skills/jevsweeper/SKILL.md): after a published
  ClawSweeper review, Jev labels leftover boxes `repair`, `owner-gate`, or
  `do-not-patch`. It is not merge authority. Outside OpenClaw it asks Jev
  through the `jev-decision` MCP server from the
  [`ai-shed`](https://github.com/saari-co/ai-shed) plugin, and falls back to the rubric by hand when Jev is not available.

GrillTrack never treats a decision lock as permission to commit, push, open or
merge a pull request, deploy, spend, or change an account. Those actions require
their own explicit authorization and remain subject to the active repository’s
rules.

## Development

Run the complete local verification:

```bash
python3 -m unittest discover -s tests -v
python3 skills/grilltrack/scripts/grilltrack_ledger.py --help
python3 skills/grilltrack/scripts/validate_picker.py fixtures/frontend-picker/manifest.json
python3 skills/phone-proof/scripts/phone_proof.py --help
```

See [CONTRIBUTING.md](CONTRIBUTING.md) before proposing changes.
