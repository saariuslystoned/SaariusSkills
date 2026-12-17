# Android Compose & Foldable Adaptive Patterns

Production patterns for Jetpack Compose screens that scale effortlessly across standard phones, folded cover displays, unfolded foldables, and tablets while preserving **Tactile Precision**.

## 1. Zero-Flash Theme Startup & Material You Dynamic Color

Avoid white-to-dark launch flashes and jarring theme switches:

1. **Dynamic vs. Standalone Color Selection (Android 12+ / API 31+):**
   - When dynamic color is enabled on API 31+, initialize from `dynamicDarkColorScheme(context)` or `dynamicLightColorScheme(context)` and overlay the CIELCh-harmonised `OpticalSpectrum` via `CompositionLocalProvider(LocalOpticalSpectrum provides spectrum)`.
   - On API < 31 or when the user chooses the standalone theme, apply the exact Obsidian Stone (Dark) or Warm Alabaster (Light) `ColorScheme`.
2. **Per-App Night Mode (API 34+ `UiModeManager`):**
   - Persist dark/light/system preference via `UiModeManager.setApplicationNightMode(...)` on API 34+ (falling back to `AppCompatDelegate.setDefaultNightMode(...)` on earlier releases) so Android matches the window theme *before* the first Compose frame draws.
3. **Splash & Edge-to-Edge Window Alignment:**
   - Set `windowSplashScreenBackground` and `android:windowBackground` in `values/themes.xml` (`#F7F7F5`) and `values-night/themes.xml` (`#0E0F12`) so process cold start matches `background` pixel-for-pixel.
   - Pair `enableEdgeToEdge()` with transparent system bars and `WindowInsets.safeDrawing` / `navigationBarsPadding()` so tonal sheets and bottom controls never collide with gesture pills.

---

## 2. Scroll-Away Chrome & Sticky Capsule Mode Switcher

Keep primary content above the fold by letting top titles and secondary chrome scroll away cleanly while preserving instant mode switching:

- **Borderless Sticky Capsule:** Render the mode switcher as a single `surfaceContainerHigh` pill (`CircleShape` / `28.dp`, `Edge.NONE`) with `4.dp` inner padding and an active capsule in `surfaceContainerHighest` (or `primaryContainer` for high-emphasis selection). Never draw a stroke around the track or segments.
- **Foldable / `LazyColumn` Overlay Fallback:**
  - Standard `stickyHeader` can jitter or clip during rapid fold/unfold configuration changes or nested scroll passes.
  - Pair the inline switcher item in the `LazyColumn` with a derived state check (`val showOverlaySwitcher by remember { derivedStateOf { listState.firstVisibleItemIndex > 0 } }`): once the header scrolls off-screen, reveal a pinned top overlay copy of the capsule switcher backed by a subtle top-scrim fade from `background` to transparent.
  - Keep active mode state in `rememberSaveable` so folding/unfolding never resets the active tab.

---

## 3. Adaptive `600.dp` Breakpoint & Dual-Pane Split Rail

Use `WindowWidthSizeClass` (or `BoxWithConstraints` comparing `maxWidth >= 600.dp`) to adapt geometry cleanly without duplicating screen logic:

| Width Class | Geometry | Deep Inspector / HUD / Auth Host |
| --- | --- | --- |
| **Compact (`< 600.dp`)** — phones & folded cover screens | Single spacious column (`16–20.dp` horizontal padding, `12–16.dp` card cadence) | Borderless `24.dp` top-radius `ModalBottomSheet` (`containerColor = surfaceContainer`, subtle drag handle, `scrimColor = Color.Black.copy(alpha = 0.32f)`) |
| **Expanded (`>= 600.dp`)** — unfolded foldables & tablets | Centered `680.dp` prose/content measure when inspector is closed; smooth **65% / 35% dual-pane split rail** when inspector is open | Docked `surfaceContainerLow` side rail (`24.dp` rounded inset card or hairline-separated pane) keeping the primary canvas interactive |

### State Continuity Across Fold / Unfold

- Drive both the Compact `ModalBottomSheet` and the Expanded side rail from the **same boolean state** (`var inspectorOpen by rememberSaveable { mutableStateOf(false) }`).
- If the user opens the Hardware HUD sheet on the folded cover screen and unfolds the device, the sheet automatically dismisses and re-hosts identically in the 35% right rail without losing scroll position or state.
- Animate the pane width transition with `animateFloatAsState` using a critically damped spring so the primary column glides smoothly from centered `680.dp` to 65% width.

---

## 4. Anti-Truncation Invariant (Zero Colliding Rows)

Two dynamic strings placed in `Row(horizontalArrangement = Arrangement.SpaceBetween)` will collide or silently truncate on narrow cover screens, large font-scale accessibility settings (`1.3x–2.0x`), or localized builds.

### Forbidden Pattern

```kotlin
// REJECT: two unbounded Text composables in SpaceBetween can collide or crush
Row(
    modifier = Modifier.fillMaxWidth(),
    horizontalArrangement = Arrangement.SpaceBetween,
) {
    Text(title)
    Text(subtitle)
}
```

### Required Pattern

```kotlin
// PASS: explicit spacing + weight(1f) + ellipsis on primary label, non-wrapping metric
Row(
    modifier = Modifier.fillMaxWidth(),
    horizontalArrangement = Arrangement.spacedBy(8.dp),
    verticalAlignment = Alignment.CenterVertically,
) {
    Text(
        text = title,
        modifier = Modifier.weight(1f),
        maxLines = 1,
        overflow = TextOverflow.Ellipsis,
    )
    Text(
        text = metric,
        softWrap = false,
        maxLines = 1,
        overflow = TextOverflow.Ellipsis,
    )
}
```

When **both** strings are user-generated or long localized phrases (e.g., footer attribution + legal notice), stack them in a `Column(verticalArrangement = Arrangement.spacedBy(4.dp))` or wrap via `FlowRow` instead of forcing one horizontal row.

---

## 5. Reduced Motion, Optical Brand Marks & Tactile Haptics

1. **Reduced-Motion Guard (`ANIMATOR_DURATION_SCALE`):**
   - Before running continuous optical animations (aperture rings, pulse dots, waveform ticks), read `Settings.Global.getFloat(context.contentResolver, Settings.Global.ANIMATOR_DURATION_SCALE, 1f) == 0f` (and `LocalInspectionMode.current`).
   - When reduced motion is active, render crisp static vector geometry immediately with zero idle animation loops.
2. **Tactile Spring Curves:**
   - Prefer `spring(dampingRatio = Spring.DampingRatioNoBouncy, stiffness = Spring.StiffnessMediumLow)` (or `0.82f` damping for physical slide-in panels) — fast, settled, never rubbery or floaty.
3. **Restrained Haptics:**
   - Trigger light ticks (`HapticFeedbackType.TextHandleMove` or API 34+ `HapticFeedbackConstants.SEGMENT_TICK`) on segmented mode switches, HUD expand/collapse, and OTP completion. Never vibrate on passive scrolls or background telemetry refreshes.
