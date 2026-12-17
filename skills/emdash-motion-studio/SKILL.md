---
name: emdash-motion-studio
description: Build and verify interactive SVG cutaways, Three.js PBR stages, multiplane scenes, timeline or scroll animations, and tactile foil or paper effects for EmDash Astro or standalone HTML using progressive GrillTrack reviews.
---

# EmDash Motion Studio

## Progressive GrillTrack Animation Workflow

Follow the [picker and review contract](references/grilltrack-progressive-workflow.md) for multi-piece work. Read the site's `design.md`, `.stitch/DESIGN.md` and `src/styles/tokens.css` as inputs. Do not send motion back through Stitch.

### Round 0 — 5 Materially Distinct End-to-End Build Frameworks

1. Align on Website Placement + Single User Trigger (`chrome: 'stage-only'` Default). For 3D, ask whether the user wants illustrated cutaways or realistic WebGL.
2. Show five different spatial layouts, not palette swaps. Render each at `?t=0`, `0.5` and `1` in context. See `assets/examples/dinkuskit-macbook-frameworks.html` for `?candidate=1..5`.
3. Validate the neutral, non-production picker with `skills/grilltrack/scripts/validate_picker.py`. Show the captures and wait for the user to lock one framework.

### Rounds 1..N — Piece-by-Piece Build, Render & Grill Loop

Keep approved pieces on the same canvas. Build one mechanism, verify it, show stills and motion, and ask for approval before adding the next. For example, finish the lid and checkout before packing the order or printing the label.

## High-Leverage Website Placement Guide (Strong Defaults + Open Experimentation)

- **Mode A1 — Illustrated SVG cutaway:** For a product explainer, trace the real mechanism and mount `assets/core.js` with `mountFigure`. Use [depth sorting, shell and label rules](references/illustrated-cutaway.md). Start from `assets/examples/toaster.html`.
- **Mode A2 — Studio WebGL 3D PBR:** For hardware heroes, follow the [model and screen contract](references/threejs-studio-pbr.md). Only A2 requires external scripts. Both PBR examples use Three.js r128 and GLTFLoader via pinned CDN URLs. Supply project models under `public/models/`; override with `--three-url`, `--loader-url` and `--model-url`. Never hand-draw a fake website UI with `ctx.fillRect`; use approved screen captures.
  - **Paired `.glb` 3D Stage + CMS `.webp` Poster (`onModelLoaded` Progressive Reveal):** Keep geometry code-owned and the poster editable in the Media Library. Reveal only after rendering; keep the poster on failure, reduced motion or unavailable WebGL.
- **Mode B — Multiplane and pigment drift:** For a tracker or chapter opener, mount `assets/multiplane.js` with `mountMultiplane`. Separate background washes, articulated actors and healed foreground masks. Drive stops with `smooth7` and suspended loads with `preintegratePeriodicPendulum`. Check [occlusion and despill](references/multiplane-and-pigment-drift.md) with `?explode=1`.
- **Mode C — Timeline or scroll:** For a technical diagram, use `mountChoreo` from `assets/choreo.js`. Define `cues` with named ranges in `0..1`. Derive frames from `t` with `subRange` and `lerpCam` so `?t=` overrides autoplay, scroll or scrub. See `assets/examples/argon-orbital-choreo.html`.
- **Mode D — Tactile Paper, Holographic Foil & Tear-Off Pass:** Use `assets/tactile-audio.js` for tickets, stamps and receipts. By default tearing a coupon purely reveals the coupon code + copies it to clipboard; it does not redeem it.

Use [EmDash Surface FX](../emdash-surface-fx/SKILL.md) for page-level shaders, counters, card tilt and text wrapping around illustrations on editorial lookbooks / magazine-style story pages.

### Hard Asset-Fidelity Rule

Use [character sheets](../smoky-character-studio/SKILL.md) or despilled RGBA plates for organic subjects, not primitive cylinders or hand-coded Bézier silhouettes. Reserve procedural geometry for rigs, structures and light.

### Optional Add-On: Procedural Web Audio Micro-Foley

Only add sound on request. Unlock `AudioContext` on user interaction. See [tactile and audio recipes](references/tactile-foil-and-web-audio.md).

## Build and verify

Run from the skill directory. Use a scoped `target`, never replace the page body. Follow [Astro integration](references/astro-integration.md) for token binding and block registration. Keep debug controls off production stages.

```sh
python3 scripts/build.py scene.html OUT.html
python3 scripts/build.py scene.html HeroMotion.astro --astro --strict-no-any
python3 scripts/verify_motion.py OUT.html --out-dir .grilltrack/proof/motion --record-mp4 --record-gif
```

Chrome is required; recording also needs `ffmpeg`. For A2 use absolute HTTP(S) proof URLs as described in the model contract. For B add `--record-explode`. Inspect the PNGs and 24 fps loops at every checkpoint. Check the 390×844 viewport, clipping, depth order, action timing, loop seam and `proof-report.json`. Fix failures before presenting work.
