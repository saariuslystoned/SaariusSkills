# Ecosystem Design Tokens (`smoky-app-design`)

Canonical token architecture for **Tactile Precision** across Android (Jetpack Compose), Web (CSS `@layer base` + `light-dark()`), and CLI surfaces.

## 1. Borderless Tonal Surface Architecture (`Edge.NONE`)

Depth comes strictly from calibrated tonal luminance steps rather than outlines, glowing strokes, or drop shadows. Cards (`24.dp`), chips (`8.dp`), pills, banners, and secondary buttons render with `Edge.NONE` (zero border).

### Surface & Ink Ladders

| Role | Obsidian Stone (Dark) | Warm Alabaster (Light) | Corner Radius / Elevation Role |
| --- | --- | --- | --- |
| `background` | `#0E0F12` | `#F7F7F5` | Base canvas & splash `windowBackground` |
| `surfaceContainerLow` | `#14161A` | `#F1F1EE` | Recessed sub-panels, side rails, secondary wells |
| `surfaceContainer` | `#1B1E24` | `#EAEAE6` | Primary flat tonal cards (`24.dp`), `ModalBottomSheet`s |
| `surfaceContainerHigh` | `#23272F` | `#E0E0DA` | Borderless chips (`8.dp`), sticky switcher track, Tier-1 HUD pills |
| `surfaceContainerHighest` | `#2D323C` | `#D6D6CE` | Active segmented capsule, focused text/OTP cells |
| `inkPrimary` (`onSurface`) | `#F2F3F5` | `#14161A` | Primary headings, prose, primary telemetry values |
| `inkSecondary` (`onSurfaceVariant`) | `#9BA1AE` | `#5A606D` | Supporting labels, timestamps, spec-table keys |
| `hairlineDivider` | `#2D323C` (`0.5.dp`) | `#D6D6CE` (`0.5.dp`) | Spec-table row separators only (never outer card strokes) |

### Verified WCAG 2.1 AA Contrast Matrix

Every primary and secondary ink pair clears WCAG AA (`>= 4.5:1`) across the entire surface ladder:

| Surface Step | Dark vs `#F2F3F5` | Dark vs `#9BA1AE` | Light vs `#14161A` | Light vs `#5A606D` |
| --- | --- | --- | --- | --- |
| `background` | `17.26:1` | `7.39:1` | `16.89:1` | `5.88:1` |
| `surfaceContainerLow` | `16.31:1` | `6.99:1` | `16.01:1` | `5.57:1` |
| `surfaceContainer` | `15.04:1` | `6.44:1` | `15.02:1` | `5.23:1` |
| `surfaceContainerHigh` | `13.48:1` | `5.78:1` | `13.67:1` | `4.76:1` |
| `surfaceContainerHighest` | `11.58:1` | `4.96:1` | `12.39:1` | `4.32:1` (use `inkPrimary` for body text) |

---

## 2. Mineral Optical Triad & CIELCh Hue Harmonisation

Accents behave like optical calibration markers on precision camera or audio hardware — never neon cyber-glow.

| Semantic Token | Dark Hex | Light Hex | Purpose |
| --- | --- | --- | --- |
| `focusSlateCobalt` | `#7B9ED9` | `#335C99` | Primary CTA, focused cell ring (`1.5.dp`), active caret |
| `readySageEmerald` | `#5BB98C` | `#228B5B` | Ready/connected `6.dp` status dot, live inference/link tick |
| `thermalWarmQuartz` | `#D99B52` | `#B46924` | Hardware/thermal caution indicator, warm delta metric |
| `errorMutedCoral` | `#E06C75` | `#C93B47` | Inline validation errors, fault/disconnect marker |

### CIELCh Harmonisation Rule (Dynamic Color / Material You)

When dynamic wallpaper theming supplies `scheme.primary`, keep semantic markers harmonious without muddying their meaning:

1. Convert `scheme.primary` and each base Mineral Optical accent to CIELCh `(L, C, h)`.
2. Check neutral guard: if `primary.C < 5.0` (monochrome/neutral wallpaper), skip rotation and keep base mineral hues untouched.
3. Otherwise compute shortest signed angular delta `delta = wrap180(primary.h - accent.h)` and rotate `accent.h` toward `primary.h` by at most **`15.0 deg`** (`shift = clamp(delta * 0.35, -15.0, 15.0)`).
4. Derive calibrated tonal container and on-container tokens in CIELCh:
   - **Light container:** `L = 92`, `C = 24` | **Light on-container:** `L = 30`, `C = 45`
   - **Dark container:** `L = 30`, `C = 30` | **Dark on-container:** `L = 90`, `C = 20`
5. **Strict `tertiary` boundary:** Reserve `MaterialTheme.colorScheme.tertiary` strictly for non-status editorial/structural markers (for example, bookmark ribbons or chart series C). Never bind warning, thermal, ready, or error state to `tertiary`.

### Accent Restraint Rule

- **Allowed:** `6.dp` status dots, `1.5.dp` micro-indicators (progress bars, active underline/focus rings), and the single primary CTA per viewport/sheet.
- **Forbidden:** Full-card tinted fills for normal content, multi-color borders around every chip, rainbow badge arrays, or decorative glow shadows behind buttons.

---

## 3. Dual-Register Typography (Zero Bundled Fonts)

Rely on the platform's native sans-serif and monospace fonts so cold startup stays instant and bundle size stays minimal.

| Register / Role | Font Family | Size / Weight | Line Height / Tracking | Numeric & Case Rules |
| --- | --- | --- | --- | --- |
| **Prose Body** | System Sans (`FontFamily.Default`) | `15–16.sp` `Normal` | `1.45x` line height, `0.sp` tracking | Measure `<= 680.dp` (`<= 65ch` on Web) |
| **Display / Screen Title** | System Sans | `22–26.sp` `SemiBold` | `1.2x` line height, `-0.2.sp` tracking | Sentence case |
| `LabelType.section` | `FontFamily.Monospace` | `12.sp` `SemiBold` | `16.sp` line height, **`0.sp` tracking** | Sentence case, `tnum` |
| `LabelType.chip` | `FontFamily.Monospace` | `12.5.sp` `Normal` | `16.sp` line height, **`0.sp` tracking** | Sentence case, `tnum` |
| `LabelType.meta` | `FontFamily.Monospace` | `11.sp` `Normal` | `15.sp` line height, **`0.sp` tracking** | Sentence case, `tnum` |
| `LabelType.button` | System Sans / Mono | `14.sp` `Medium` | `18.sp` line height, `0.sp` tracking | Sentence case, single line |

Never transform instrument labels into wide-tracked ALL-CAPS (`"SYSTEM_STATUS"` with `2.sp` letter spacing). Calm sentence case (`"Thermal headroom"`, `"Engine runtime"`) with `0.sp` tracking and `fontFeatureSettings = "tnum"` reads like a precision instrument instead of faux-cyberpunk UI.

---

## 4. Cross-Surface Token Seams

### Jetpack Compose (`ColorScheme` + `CompositionLocal`)

Keep Material 3's `ColorScheme` for standard surfaces and expose Mineral Optical tokens through a dedicated `CompositionLocal` so components never reach for raw hex literals:

```kotlin
@Immutable
data class OpticalSpectrum(
    val focus: Color,
    val ready: Color,
    val thermal: Color,
    val error: Color,
    val readyContainer: Color,
    val onReadyContainer: Color,
    val thermalContainer: Color,
    val onThermalContainer: Color,
    val errorContainer: Color,
    val onErrorContainer: Color,
)

val LocalOpticalSpectrum = staticCompositionLocalOf<OpticalSpectrum> {
    error("LocalOpticalSpectrum must be provided inside TactilePrecisionTheme")
}
```

### Web CSS (`@layer base` + `light-dark()`)

```css
@layer base {
  :root {
    color-scheme: light dark;

    --surface-bg: light-dark(#F7F7F5, #0E0F12);
    --surface-low: light-dark(#F1F1EE, #14161A);
    --surface-card: light-dark(#EAEAE6, #1B1E24);
    --surface-high: light-dark(#E0E0DA, #23272F);
    --surface-highest: light-dark(#D6D6CE, #2D323C);

    --ink-primary: light-dark(#14161A, #F2F3F5);
    --ink-secondary: light-dark(#5A606D, #9BA1AE);

    --optical-focus: light-dark(#335C99, #7B9ED9);
    --optical-ready: light-dark(#228B5B, #5BB98C);
    --optical-thermal: light-dark(#B46924, #D99B52);
    --optical-error: light-dark(#C93B47, #E06C75);

    --radius-card: 24px;
    --radius-chip: 8px;
    --measure-prose: 65ch;
  }

  .instrument-label {
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    font-variant-numeric: tabular-nums;
    letter-spacing: 0;
  }
}
```

### CLI Surface Mapping (Restrained ANSI / 16-Color)

Translate the same calm hierarchy to terminal UIs without 24-bit neon banner walls:

- **Ink hierarchy:** Default foreground for primary values, ANSI dim (`\033[2m`) for metadata/keys, bold (`\033[1m`) sparingly for section titles.
- **Mineral Optical dots:** Single-character status prefix (`●` green = ready, `●` yellow = thermal/caution, `●` red = error, `●` blue/cyan-muted = focus) followed by plain default-ink text — never full-line colored backgrounds.
- **Tabular layout:** Fixed-width padded columns with right-aligned numbers, single-space or hairline (`─`) section breaks, and strict `NO_COLOR` / non-TTY plain-text fallback (`[ok]`, `[warn]`, `[err]`).
