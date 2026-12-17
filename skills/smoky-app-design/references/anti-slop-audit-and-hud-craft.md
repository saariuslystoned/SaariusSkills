# Anti-Slop Audit, Telemetry HUD Craft & Unified Auth

Concrete taste filters, surgical component patterns, and the end-to-end design-to-code verification workflow for **Tactile Precision** apps.

## 1. Anti-Slop Audit Checklist

Reject these five failure modes during visual review, code review, and automated verification:

| Failure Mode | What Slop Looks Like | Tactile Precision Replacement |
| --- | --- | --- |
| **1. Muddy Navy-Slate + Neon-Cyan Outlines** | Deep blue-black backdrops (`#0B1220`, `#0F172A`) covered in `1.dp` `#00FFFF` / `#22D3EE` / `#38BDF8` glowing card borders and shadows | Obsidian Stone neutral dark ladder (`#0E0F12` -> `#1B1E24`) with `Edge.NONE` borderless tonal elevation and restrained Slate-Cobalt (`#7B9ED9`) focus rings only |
| **2. Rainbow Pill Soup** | Every chip/tag rendered in a different bright saturated hue (`pink`, `cyan`, `lime`, `purple`, `orange`) with colored outlines | Uniform borderless `surfaceContainerHigh` `8.dp` chips carrying a single `6.dp` Mineral Optical dot only when conveying live semantic status |
| **3. Raw Terminal Dumps Above Chips** | Unformatted stdout/JSON/log blocks pasted above summary chips that repeat the same status twice | Clean Tier-1 summary pill/card on the primary canvas; raw logs or engine specs live inside an intentional Tier-2 inspect sheet or side rail |
| **4. Promo Banners Hijacking Above-the-Fold** | Tall marketing cards, login nags, or upsell banners pushing the core task below the fold | Core offline-capable workflow opens immediately at `y = 0`; optional cloud/account actions sit calmly in top chrome or settings |
| **5. Colliding Row Text & Faux-Cyberpunk ALL-CAPS** | Unbounded `Arrangement.SpaceBetween` rows colliding on narrow/scaled screens, or `SYSTEM_DIAGNOSTICS_OK` with `2.sp` tracking | Weighted `Row` + `>= 8.dp` gap + `TextOverflow.Ellipsis` (Anti-Truncation Invariant) and sentence-case monospace with `0.sp` tracking + `tnum` |

---

## 2. Two-Tier Telemetry HUD Pattern

Hardware, runtime, or model telemetry must be glanceable without turning the main screen into a cluttered cockpit.

### Tier 1 — Glanceable Top-Chrome Pill

- Placement: trailing slot of the minimal top bar or scroll-away header.
- Surface: borderless `surfaceContainerHigh` capsule (`Edge.NONE`), `32.dp` height (`48.dp` minimum touch target wrapper).
- Anatomy: `[6.dp Optical Dot] + [6.dp gap] + [concise tabular monospace metric]`, e.g., `● 42.4 tok/s` or `● 38°C · Ready`.
- Dot color strictly maps to the Mineral Optical Triad (`readySageEmerald`, `thermalWarmQuartz`, `errorMutedCoral`).
- Tapping the pill toggles Tier 2 with a light tactile haptic tick.

### Tier 2 — Surgical Inspector (Sheet on `< 600.dp`, Split Rail on `>= 600.dp`)

- **Top Half — Clean 2x2 Hero Tile Grid:**
  - Four equal borderless `surfaceContainerLow` (or `surfaceContainer`) tiles (`16.dp` radius, `8.dp` gap).
  - Each tile shows at most two lines: primary tabular monospace readout (`20–22.sp`, `inkPrimary`) over a `11.sp` sentence-case `LabelType.meta` caption (`inkSecondary`).
  - Optional `1.5.dp` micro-indicator bar along the bottom edge for utilization/thermal headroom (never a noisy sparkline soup).
- **Bottom Half — Hairline Key/Value Engine Spec Table:**
  - Vertical stack of key/value rows separated by `0.5.dp` `hairlineDivider` lines (no outer box border).
  - Left column: `LabelType.meta` (`inkSecondary`, `Modifier.weight(1f)`, `maxLines = 1`, `TextOverflow.Ellipsis`).
  - Explicit `8.dp` gap.
  - Right column: tabular monospace value (`inkPrimary`, `softWrap = false`, right-aligned).

---

## 3. Unified Frictionless Account & OTP Sheet Pattern

Never place a mandatory login wall in front of offline-capable core modes. When the user intentionally triggers cloud sync, backup, or account sign-in, open a single borderless `24.dp` tonal sheet (`surfaceContainer`):

1. **Step 1 — Unified Single-Input Email-or-Phone Entry:**
   - One calm tonal input (`surfaceContainerHighest`, `12.dp` radius, `1.5.dp` Slate-Cobalt border *only while focused*).
   - Automatically detects email (`contains('@')`) vs. phone number (digits/`+`) without forcing a noisy "Email | Phone" tab switcher.
   - Single primary CTA (`focusSlateCobalt`, `button` label) + concise 1-line privacy note (`inkSecondary`).
2. **Step 2 — 6 Individual Monospace Tabular Digit Cells:**
   - Six evenly sized borderless `surfaceContainerHigh` cells (`12.dp` radius, `8.dp` gap), `FontFamily.Monospace`, `tnum`, centered digit.
   - Active cell displays the `1.5.dp` `focusSlateCobalt` ring; filled cells settle smoothly without color noise.
   - Support full 6-digit paste and platform SMS/OTP autofill, auto-advancing across cells and submitting cleanly on digit 6.
   - Validation error renders in `errorMutedCoral` inside a reserved `20.dp` status line below the cells so error states never cause vertical layout jump.

---

## 4. Design-to-Code Workflow & Verification Loop

Follow this deterministic loop for greenfield apps and redesigns:

1. **Author `DESIGN.md` First:**
   - Document Surface Architecture, Dark/Light Color Palette with explicit hex values, Mineral Optical Accents & CIELCh Harmonisation, Dual-Register Typography, Adaptive `600.dp` Layout / HUD / Auth Components, and Anti-Slop Guardrails.
2. **Visual Exploration & Lock (Google Stitch + GrillTrack):**
   - Generate or compare focused layout variants (holding locked tokens constant), inspect both compact (`< 600.dp` / `390px`) and expanded (`>= 600.dp`) framing, and lock the winning composition in `DESIGN.md` before coding screens.
3. **Translate to Platform Token Seams:**
   - Android: `ColorScheme` + `LocalOpticalSpectrum` + `UiModeManager` splash alignment.
   - Web: `@layer base` `light-dark()` tokens + `tabular-nums` utility.
   - CLI: restrained 16-color ANSI + `NO_COLOR` fallback.
4. **Run Automated & Live Proof:**
   - Static audit:
     ```bash
     python3 skills/smoky-app-design/scripts/verify_app_design.py \
       --design DESIGN.md \
       --compose-dir app/src/main/java \
       --pretty
     ```
   - Visual/device proof: capture real screenshots on phone + unfolded/expanded viewport (for example via `phone-proof` on Android or viewport emulation on Web) and visually inspect for truncation, contrast, and tonal cleanliness before closeout.
