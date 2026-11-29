---
name: smoky-app-design
description: Design, build, audit, and verify Tactile Precision applications across Android Jetpack Compose (including foldables and Material You), Web CSS (`light-dark()`), and CLI surfaces. Codifies borderless tonal surface architecture (Obsidian Stone dark / Warm Alabaster light), the Mineral Optical Triad with CIELCh harmonisation, zero-bundled-font dual-register typography, `600.dp` adaptive layouts, two-tier Hardware HUDs, frictionless OTP/account sheets, anti-slop audits, and deterministic verification. Use when creating a `DESIGN.md`, theming or redesigning an app, fixing mobile/foldable layout or contrast defects, or auditing Compose UI against AI-slop patterns.
---

# Smoky App Design (`smoky-app-design`)

Build cohesive, hardware-inspired apps with **Tactile Precision**: restrained tonal depth, surgical optical accents, legible dual-register typography, and adaptive ergonomics — recognizable across Android, Web, and CLI without neon glows or generic dark-dashboard slop.

```text
DESIGN.md Tokens -> Visual Exploration (Stitch / GrillTrack) -> Platform Token Seam -> Adaptive Surfaces & HUD -> Anti-Slop & Verifier Proof
```

Load references as needed:
- [references/ecosystem-design-tokens.md](references/ecosystem-design-tokens.md) — Obsidian Stone dark and Warm Alabaster light surface ladders, Mineral Optical Triad, CIELCh harmonisation math, dual-register typography scale, and Compose / Web CSS / CLI token seams.
- [references/android-compose-and-foldable-patterns.md](references/android-compose-and-foldable-patterns.md) — Material You dynamic theming, API 34+ zero-flash launch (`UiModeManager`), scroll-away chrome + sticky capsule switcher, `600.dp` compact vs. 65/35 expanded split rail, Anti-Truncation Invariant, reduced-motion checks, and tactile springs.
- [references/anti-slop-audit-and-hud-craft.md](references/anti-slop-audit-and-hud-craft.md) — named anti-slop rejection rules, Two-Tier Telemetry HUD architecture, Unified Frictionless Account/OTP Sheet, and `DESIGN.md` -> Stitch -> GrillTrack -> code verification workflow.

---

## 1. Borderless Tonal Surface Architecture & Color Palettes

Separate hierarchy through **tonal luminance steps**, never heavy outlines or drop shadows. Set `Edge.NONE` (zero borders) on cards, chips, pills, banners, and secondary buttons.

| Surface Role | Obsidian Stone (Dark) | Warm Alabaster (Light) | Primary Use |
| --- | --- | --- | --- |
| `background` | `#0E0F12` | `#F7F7F5` | Canvas backdrop, window splash background |
| `surfaceContainerLow` | `#14161A` | `#F1F1EE` | Recessed inset panels, secondary rails |
| `surfaceContainer` | `#1B1E24` | `#EAEAE6` | `24.dp` flat tonal cards, `ModalBottomSheet`s |
| `surfaceContainerHigh` | `#23272F` | `#E0E0DA` | `8.dp` borderless chips, sticky switcher tracks, Tier-1 HUD pills |
| `surfaceContainerHighest` | `#2D323C` | `#D6D6CE` | Active capsule segments, focused input fills |
| Ink Primary / Secondary | `#F2F3F5` / `#9BA1AE` | `#14161A` / `#5A606D` | High-contrast body (`>= 11.5:1`) and calm metadata (`>= 4.7:1`) |

- **Android 12+ (Material You):** Prefer `dynamicDarkColorScheme` / `dynamicLightColorScheme` when wallpaper theming is enabled, falling back cleanly to Obsidian Stone / Warm Alabaster. On API 34+, persist per-app night mode via `UiModeManager` and align the splash `windowBackground` to `background` for zero-flash launch.
- **Web CSS:** Declare tokens inside `@layer base` using `color-scheme: light dark` and `light-dark(<light>, <dark>)`.
- **CLI:** Map the same hierarchy to restrained 16-color ANSI (bold/default/dim ink, tabular monospace columns, subtle dot glyphs) with clean `NO_COLOR` degradation.

---

## 2. Mineral Optical Triad & CIELCh Harmonisation

Keep accents surgical and optical — never loud neon or multi-stop rainbow gradients:

| Semantic Role | Dark Hex | Light Hex | Authorized Placement |
| --- | --- | --- | --- |
| **Primary Focus (Slate-Cobalt)** | `#7B9ED9` | `#335C99` | Primary CTA fill, active focus rings (`1.5.dp`), active caret |
| **Optical Ready (Sage Emerald)** | `#5BB98C` | `#228B5B` | `6.dp` ready/connected status dots, verified telemetry ticks |
| **Hardware / Thermal (Warm Quartz)** | `#D99B52` | `#B46924` | Thermal/load micro-indicators, caution deltas |
| **Signal Error (Muted Coral)** | `#E06C75` | `#C93B47` | Inline validation errors, disconnected/fault indicators |

- **CIELCh Hue Harmonisation:** Under dynamic color schemes where `scheme.primary` chroma `C >= 5.0`, rotate semantic accent hues by **`<= 15 deg`** toward `scheme.primary` hue so status indicators feel native without losing semantic identity. Derive tonal containers at calibrated targets (`L=92, C=24` light / `L=30, C=30` dark) and on-container ink at (`L=30, C=45` light / `L=90, C=20` dark). Reserve `tertiary` strictly for non-status structural markers.
- **Accent Restraint Rule:** Accents live on `6.dp` status dots, `1.5.dp` micro-indicators, active focus rings, and primary CTAs — **never** flooding entire cards, top banners, or multi-chip border outlines.

---

## 3. Dual-Register Typography & Anti-Truncation Invariant

Ship **zero bundled fonts** by default; pair native system fonts in two disciplined registers:

- **Prose Register:** Native system sans-serif, generous `1.45x` line height, and comfortable reading measure (`<= 680.dp` on Android / `<= 65ch` on Web).
- **Instrument Register:** Sentence-case `FontFamily.Monospace` with **`0.sp` letter spacing** (never shouty ALL-CAPS faux-cyberpunk labels) and tabular numerals (`tnum` / `tabular-nums`) so live metrics never jitter horizontally:
  - `section`: `12.sp` `SemiBold` | `chip`: `12.5.sp` `Normal` | `meta`: `11.sp` `Normal` | `button`: `14.sp` `Medium`.
- **Anti-Truncation Invariant:** Never place two unbounded `Text` elements in an `Arrangement.SpaceBetween` `Row`. Always give the primary text `Modifier.weight(1f)` + an explicit gap (`>= 8.dp`) + `maxLines = 1, overflow = TextOverflow.Ellipsis`, or stack vertically when both strings can wrap.

---

## 4. Foldable Adaptive Architecture, Telemetry HUD & Frictionless Auth

- **Scroll-Away Chrome & Sticky Switcher:** Let secondary header controls scroll away, anchoring a single borderless sticky capsule segmented switcher (with a `firstVisibleItemIndex > 0` overlay fallback so foldables never clip or lose mode navigation).
- **`600.dp` Adaptive Breakpoint:**
  - **Compact (`< 600.dp`):** Single spacious column (`16–20.dp` gutters) + `24.dp` tonal `ModalBottomSheet`s for deep inspection, account auth, and settings.
  - **Expanded (`>= 600.dp`, unfolded foldables/tablets):** Centered `680.dp` measure when solo, transitioning smoothly into a **65 / 35 dual-pane split rail** whenever an inspector (such as a Hardware HUD) is open.
- **Reduced Motion & Haptics:** Check `Settings.Global.ANIMATOR_DURATION_SCALE == 0f` before running animated optical brand marks; use critically damped tactile springs (`DampingRatioNoBouncy`) and subtle segment haptics.
- **Two-Tier Telemetry HUD:** Tier 1 is a single glanceable pill (`[6.dp dot + key metric]`) in top chrome. Tapping opens Tier 2 (sheet on `< 600.dp`, side rail on `>= 600.dp`) with a clean **2x2 hero tile grid** over a **hairline key/value engine spec table**.
- **Unified Frictionless Account / OTP Sheet:** Never gate offline-capable core modes behind a login wall. When account auth is requested, open a tonal sheet with one unified **Email-or-Phone input** leading directly to **6 individual monospace tabular digit cells** with auto-advance and paste support.

---

## 5. Anti-Slop Gate & Deterministic Verification

Reject on sight: muddy navy-slate dashboards (`#0B1220`/`#0F172A`) covered in neon-cyan borders (`#00FFFF`/`#22D3EE`/`#38BDF8`), rainbow pill soup, raw terminal dumps duplicated above summary chips, promo banners hijacking above-the-fold space, and colliding footer/row text.

Workflow: write `DESIGN.md` -> explore and lock layout visually (Google Stitch + GrillTrack) -> translate to Compose/Web/CLI token seams -> run the bundled standard-library verifier and live viewport/device proof:

```bash
python3 skills/smoky-app-design/scripts/verify_app_design.py \
  --design <path/to/DESIGN.md> \
  --compose-dir <path/to/ui/kotlin/src> \
  --pretty
```

It validates required `DESIGN.md` sections, WCAG AA contrast on declared dark/light surface+ink pairs, banned neon-cyan/slop patterns, unguarded `Arrangement.SpaceBetween` multi-`Text` truncation hazards, and heavy border overuse warnings with deterministic JSON output and exit codes. Run `--spec --pretty` to dump the canonical Tactile Precision token reference.

This skill covers design specification, implementation patterns, and deterministic verification; commits, pushes, releases, and store submissions follow the active repository's authorization gates.
