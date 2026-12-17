# GrillTrack Visual Cycle & EmDash Translation

Use this playbook when running a visual design cycle on any EmDash Astro site. Every visual value comes from the site's own grill locks; examples here show method, not a look to reuse.

## 1. Uploading the Real Verified Page (`stitch capture` + `stitch upload`)

Rather than prompting Stitch in a vacuum, start from the real verified EmDash route so Stitch sees the exact content sections, product cards, availability summaries, and disclosures:

1. **Authenticate (macOS Keychain service `google-stitch`):**
   - If the API key is stored in the macOS Keychain (service `google-stitch`), `stitch` (`@google/stitch@0.12.0`, for example managed via `mise`) and `stitch-mcp` (`ai-shed`) resolve `STITCH_API_KEY` from it (`security find-generic-password -s google-stitch -w`) without persisting plaintext keys on disk.
   - In non-interactive subshells, prefix CLI invocations with:
     ```bash
     STITCH_API_KEY="$(security find-generic-password -s google-stitch -w)" stitch status --json
     ```
2. **Capture Self-Contained Route HTML (`stitch capture`):**
   - Discover routes with `stitch capture routes`. On pure SSR EmDash sites (`output: "server"` without pre-rendered static routes), `stitch capture routes` can report only companion-plugin endpoints (`src/lib/plugin.ts`) and omit `src/pages/*.astro` routes; always cross-check `src/pages/` and crawl the live seeded dev server so every public page enters the surface checklist.
   - When the local Astro config points at a non-default SQLite file (for example `file:./catalog.db`), pass `-d <db-path>` to `npx emdash init` and `npx emdash seed` before capturing so dynamic collection routes render real seeded entries rather than empty states.
   - Capture a live rendered route, waiting for a selector that appears once dynamic DOM / islands settle:
     ```bash
     stitch capture http://localhost:4321/cart --wait-for="<ready-selector>" -o .stitch/captures/cart.html --json
     ```
   - Or capture an open `chrome-devtools` tab after driving interactive UI state (without reloading the page):
     ```bash
     stitch capture --tab -o .stitch/captures/checkout-stage.html --json
     ```
3. **Upload `DESIGN.md` & Route Screen (`stitch upload` or `stitch_upload_file`):**
   - Find or create the project: `stitch find projects --json` or `stitch create project --title "<title>" --json` (MCP `list_projects` / `create_project`).
   - Upload and apply `.stitch/DESIGN.md` as a Stitch Design System:
     ```bash
     stitch upload design .stitch/DESIGN.md --project <PROJECT_ID> --apply --json
     ```
   - Upload the captured route screen and bind it to its route in the manifest:
     ```bash
     stitch upload screen .stitch/captures/cart.html --route /cart --title "Guest Cart (/cart)" --project <PROJECT_ID> --json
     ```
   - (Or call `stitch_upload_file` via `stitch-mcp` in `ai-shed`.)

## 1a. Owner Brand Assets (Site Already Has Supplied Assets)

When the site's owner has already supplied brand assets (logos, a hero, a favicon, plugin marks), those exact assets are the only brand images any screen may show. Never generate, redraw, or substitute a stand-in for a slot the owner supplied. This section is the one home for that rule; SKILL.md steps 1–3 and 6 point here.

1. **Intake — record every supplied asset in `.stitch/assets.json` before the first capture or generation:**
   ```json
   {
     "schema_version": "emdash-stitch-brand-assets/v1",
     "assets": [
       {
         "id": "site-logo",
         "role": "plugin_logo",
         "slot": "site-logo",
         "path": "public/brand/logo.svg",
         "data_uri": "data:image/svg+xml;base64,...",
         "sha256": "<sha256 of the supplied file bytes>"
       },
       {
         "id": "hero",
         "role": "hero",
         "slot": "hero",
         "url": "https://example.com/brand/hero.png",
         "light": { "data_uri": "data:image/png;base64,..." },
         "dark": { "data_uri": "data:image/png;base64,..." }
       }
     ]
   }
   ```
   - Fields: `id` (unique, required), `role` (`hero`, `trio`, `plugin_logo`, `favicon`, `logo`, `brand_image`, or `other`), `path` (repo-relative source file), optional `slot` (the `data-brand-slot` value; defaults to `id`), optional `light`/`dark` variants (a data URI / URL string, or an object with `data_uri`, `url`, `path`, and/or `sha256`), a `data_uri` or an owner-approved public `url`, and optional `sha256` and `required` (defaults to `true`). Every asset must declare at least one verifiable form (`data_uri`, `url`, `sha256`, inline `svg`, or a readable `path`).
   - Mark each brand position in captured and hand-authored HTML with `data-brand-slot="<slot>"` on the `<img>`, `<svg>`, or its wrapping element, so the slot stays identifiable after generation.
2. **Make each asset loadable by Stitch before upload:** embed it in the captured HTML as a data URI or inline SVG, or serve it from an owner-approved public URL recorded as that asset's `url`. Never reference a private repository raw URL (`raw.githubusercontent.com/...` or a private `github.com/.../blob/...` URL): Stitch cannot fetch it, so the slot renders blank or gets replaced. The only exception is a URL the owner has approved as public and that is recorded verbatim as an asset `url` in the manifest.
3. **Show each key asset on the canvas as its own reference screen**, so both the owner and Stitch can see the real marks. Upload one small reference HTML (or image) screen per key asset:
   ```bash
   stitch upload screen .stitch/assets/site-logo.html --project <PROJECT_ID> --title "Asset · Site Logo" --json
   ```
   (Or call `stitch_upload_file` via `stitch-mcp` with the same title.) Title every asset screen `Asset · <Role>` and keep them in their own canvas row (§2).
4. **Variant calls — the `aspects` guard:** always set `aspects` explicitly; never leave it empty. While `.stitch/assets.json` declares supplied assets, never include `IMAGES` — generation may not touch imagery the owner supplied:
   ```bash
   stitch generate variant --project <PROJECT_ID> --screen <BASELINE_SCREEN_ID> --count 5 \
     --aspects LAYOUT,COLOR_SCHEME,TEXT_FONT \
     --prompt "Keep every supplied logo and brand image intact; do not redraw, substitute, or invent brand marks. ..." --json
   ```
   The MCP path is identical: call `generate_variants` with an explicit `aspects` list without `IMAGES`, and the same keep-intact prompt sentence verbatim.
5. **Post-generation verification — check every variant before the owner sees it:** download each variant's HTML, then run the deterministic offline checker from this skill. It exits non-zero with the exact slot and reason when a required slot is missing, swapped for a generated image, or points at a forbidden private-repository URL:
   ```bash
   stitch download screen <SCREEN_ID> --project <PROJECT_ID> --html --output .stitch/downloads/<SCREEN_ID>
   python3 <skill-dir>/scripts/verify_brand_assets.py --manifest .stitch/assets.json .stitch/downloads/*/index.html
   ```
   (MCP: `stitch_download_screen`, then the same script; add `--json` for a machine-readable report.) A variant that fails is repaired with the real supplied asset or dropped before presentation — never shown to the owner as-is.
6. **Carry the assets forward:** in controlled rounds where the agent uploads its own HTML (§2 item 2), embed the exact same supplied assets — the same data URIs, inline SVGs, and `data-brand-slot` markers from the manifest — in every candidate, and re-run the checker on the downloads before judging the round.

## 2. Generating 5 GrillTrack Candidates & Tiebreaker Hybrids

1. **Initial Exploration (`stitch generate variant` or MCP `generate_variants`):**
   ```bash
   stitch generate variant \
     --project <PROJECT_ID> \
     --screen <BASELINE_SCREEN_ID> \
     --count 5 \
     --creative-range EXPLORE \
     --aspects LAYOUT,COLOR_SCHEME,TEXT_FONT \
     --prompt "Explore 5 materially distinct visual directions for <the site and its audience in one line>..." \
     --json
   ```
   - Always set `--aspects` explicitly. When the site has supplied brand assets, apply the §1a guard: no `IMAGES` aspect, the keep-intact prompt sentence, and the §1a post-generation checker on every downloaded variant before it is shown or judged.
2. **Controlled Single-Variable & Per-Surface Rounds (Deterministic HTML Upload + Asset Download):**
   - Once the core layout is chosen, use `stitch upload screen <file> --route <route> --title "<title>" --project <PROJECT_ID> --json` (or `stitch_upload_file`) and `stitch download screen <SCREEN_ID> --project <PROJECT_ID> --html --image --output <DIR>` (or `stitch_download_screen` with `width: 2560` for full-resolution FIFE PNGs) to make the candidates for each later single-variable round (palette, type) and for any candidate that changes only already-locked values. Surface rounds explore composition, so generate their candidates from the captured route (variants, or a prompt built from its anatomy per [taste-and-prompts.md](taste-and-prompts.md) §2). Hand-authoring surface candidates is slow, and in capped runs it left surfaces unjudged.
   - In these agent-uploaded rounds, embed the exact supplied brand assets in every candidate and re-run the §1a checker on the downloads (§1a item 6).
   - Use `stitch url project <PROJECT_ID> --json` / `stitch url screen <SCREEN_ID> --project <PROJECT_ID> --json` for canonical Stitch Canvas links, or `stitch serve -p <PROJECT_ID> --port 3000` to launch a local preview server.
   - **Canvas Layout: A Named Group per Round or Surface (Re-flow After Each Round):**
     - Stitch appends every new frame to a single horizontal row at `+1380px` steps. Once `max(x)` passes `~60,000px` (~44 screens), new `screenInstances` stop attaching. Variants of an uploaded screen with no device type also get 390 px placeholders that are later resized without moving their neighbours, so frames overlap ([stitch-sdk#383](https://github.com/google-labs-code/stitch-sdk/issues/383)). Placeholders can also stay labelled "Generating Screen..." after the screen is done.
     - Keep one row per round or surface from the start, rows top to bottom in round order, at most ~10 frames per row (wrap long rounds within their surface).
     - After each round, once **no generation is running**, re-flow with one `PATCH /v1/projects/{id}?updateMask=screenInstances`. Use an x step of `1380`, and set each row's y to the previous row's y plus its tallest frame plus `400`. The API key is enough.
     - The mask replaces the whole list: GET the project first, keep a backup of `screenInstances`, and send **every** instance back, including non-screen ones. In the same PATCH, give stuck "Generating Screen..." frames their screen title, and give 390 px frames over DESKTOP screens their desktop size (half the screen's pixel width and height). Generated screens can have no frame at all until a canvas tab loads; give each screen without one a frame in the same PATCH (`id` and `sourceScreen` from the screen, half its pixel width and height). The API accepts these.
     - Wrap each row in a named group in the same PATCH. Add one instance with `type: "GROUP_INSTANCE"`, a new 32-character hex `id`, `label` and `groupName` set to the row's name, and `x`/`y`/`width`/`height` enclosing the row's frames plus about `120px` of padding. Leave the member frames without `groupId` or `groupName`: the canvas counts every frame inside the box as a member, and draws a frame that carries either field as an empty "0 screens" group instead of its screen.
     - Name rows by round or surface and their variable: `R1 · Layout`, `R2 · Palette`, `R3 · Type`, `S1 · Product page`, `S3 · Cart`. When a round locks, add the winner to its name (`R2 · Palette, locked P3`).
     - Record the group IDs you create (for example in `.stitch/canvas-groups.json`). On each re-flow, move their boxes with their rows, strip any `groupId`/`groupName` an older layout left on frames, and send back unchanged every group you did not create, together with the frames inside it. Start your rows below such a group, so none of your frames lands inside its box and joins it.
     - Checked 2026-10-23: the canvas draws a named box around the frames inside it, and the screens render. Frames carrying `groupId` or `groupName` render as empty groups.
     - Then ask the user to refresh the canvas tab. An open tab keeps its stale layout until reloaded and can save that layout back over a re-flow, so re-flow with no stale canvas tab open, and GET the project afterwards to confirm the layout stuck.
     - `uploadFileToStitch` in `ai-shed` still performs only atomic `screens:batchCreate`. Layout PATCHes are a separate, explicit step between rounds.

## 2a. Light + Dark on Desktop + Phone and the Mobile Pass

1. **Four-frame matrix in rounds 1 to 3:** Layout, palette, and type shape a site's look most, so in those rounds show every candidate as a light and dark pair on desktop and phone — four frames per candidate: desktop light, desktop dark, phone light, phone dark. Each frame re-renders the same candidate HTML and costs no extra Stitch generation: the dark frame is `prefers-color-scheme: dark` emulated (Playwright `colorScheme: 'dark'`).
   - Download the candidate's HTML with `stitch download screen <SCREEN_ID> --project <PROJECT_ID> --html --output <DIR>`.
   - Render the light frames at `colorScheme: 'light'` and the dark frames at `colorScheme: 'dark'`; compose desktop `=w2560` / `=w1440` PNGs and phone renders at `390×844` using Playwright (`page.setViewportSize({ width: 390, height: 844 })`) or Chrome DevTools Protocol `Emulation.setDeviceMetricsOverride({ width: 390, height: 844, deviceScaleFactor: 2, mobile: true })`, and assert `window.innerWidth === 390`. **Never use bare macOS Chrome CLI `--headless=new --window-size=390,844 --screenshot=...`:** macOS `NSWindow` clamps headless browser windows to a `500px` minimum width (`window.innerWidth === 500`) and crops `x = 0..390`, slicing `110px` off the right edge and producing false "clipped mobile" screenshots.
   - This costs no Stitch credits. Stitch can pin a desktop export to 1280 px with both an injected `<style id="stitch-desktop-normalization">` on `html, body` and `<meta name="viewport" content="width=1280, initial-scale=1.0">`; strip `#stitch-desktop-normalization` and replace `width=1280` with `width=device-width` before rendering, or the narrow render shows the desktop layout cropped or keeps desktop media-query breakpoints active. Raw Stitch `DESKTOP` exports also frequently emit fixed multi-column grids without mobile `@media` rules (`scrollWidth > 390`); note those layout collapses for responsive Astro translation rather than mistaking them for viewport-capture bugs. Use the renders to judge hierarchy, content, the nav collapse, hero type scale, grid density and cart and checkout controls at phone width, and contrast in each appearance mode. Check tap targets of at least 44 px and horizontal overflow (`scrollWidth <= clientWidth`) on the implemented page (SKILL.md step 6), not on the export, and never present a Stitch render as a capture of the real site.
2. **Mobile pass after the desktop lock (optional):** When a surface's desktop direction locks, offer one mobile-specific round for what reflow can't fix: the nav pattern, a sticky add-to-cart, tap targets, and dense tables or ledgers.
   - Use `stitch generate variant --device MOBILE` (or `edit_screen` with `device: MOBILE`) on the locked desktop screen, or targeted CSS for the breakpoint.
   - Show it as a desktop + mobile pair, lock mobile separately, and record both locks in the GrillTrack ledger.

### Palette lock: `light-dark(...)` in `tokens.css` and the hybrid lock

- **One token set per palette candidate:** For a palette candidate, define both modes together as `light-dark(<light>, <dark>)` in `src/styles/tokens.css` (inside `@layer base`, with `color-scheme: light dark`). The lock records both halves as one unit, so a later reader sees the full palette from a single declaration.
- **Hybrid lock (light from one, dark from another):** When the person picks a light candidate from one palette and a dark one from another (e.g., P5 light + P2 dark), treat that as a valid hybrid lock. Render it as a tiebreaker pair (desktop + phone, light + dark) for confirmation before locking. Record both modes in the GrillTrack lock and in `.stitch/DESIGN.md` — the hybrid is one `light-dark(<lightfrom_P5>, <darkfrom_P2>)` token set, not two separate picks. Compute contrast in each appearance mode that ships and record each ratio in `design.md`.

## 3. Handling Unbuilt Code or Plugin Features Discovered During Design

Follow SKILL.md step 4. Each issue names the exact component path, the current limitation and the requested behaviour.

## 4. Upstream EmDash Theming & Composition Architecture

When translating locked Stitch designs into an EmDash starter or storefront:

- **Token Layering (`src/styles/tokens.css` + `src/styles/theme.css`):**
  - Place all design tokens inside `@layer base` in `src/styles/tokens.css` using CSS `light-dark(<light>, <dark>)` with `color-scheme: light dark` controlled by `:root[data-theme="light"|"dark"|"system"]`.
  - Ship a blank unlayered `src/styles/theme.css` (`:root {}`) imported immediately after `tokens.css` so DevToolbar live previews and adopter overrides win without `!important`.
  - **Production Storefront vs. Starter / Playground Showcase:**
    - A real live store chooses **one** locked palette in `src/styles/tokens.css` (and may expose a `Light`/`Dark`/`System` appearance toggle).
    - **Circumstantial (Starter Templates / Demo Playgrounds / Prospect Staging Sites only):** When a template or staging site shows prospects several colorways, retain **2–3 curated Stitch presets** in `@layer base` (`:root, :root[data-preset="<default>"]` plus a `:root[data-preset="<name>"]` block per alternate, named for this site's palettes). Persist the visitor's theme and preset choice (for example in a cookie) and restore it inline before first paint so the page does not flash. The switcher's look and placement are grill decisions for that site; never duplicate it in both header and footer.
- **EmDash Composition Primitives (`blocks`, `sections`, `widgetAreas`):**
  1. Use the site's existing page-layout blocks, reusable sections, and widget areas. Keep their names and seeded content, including legacy sections that migrations or tests still read.
  2. Add a primitive only where owners need to edit that content in the CMS: a `pages.layout` block for an owner-arranged page, a Portable Text section (`getSection("<slug>")` + `<PortableText />`) for copy reused across pages, or a widget area (`<WidgetArea name="<area>" />`) for an owner-managed region.
  3. Render shared chrome (header, footer) on every public route, and read its links and settings through EmDash (the site's own menus, `getSiteSettingsWithCacheHint()`) rather than hard-coding them. In `_emdash_menu_items`, custom links use the `custom_url` column.
  4. EmDash search needs `"search"` in the collection's `supports`, `"searchable": true` fields, and `<LiveSearch>` from `"emdash/ui/search"`.

## 5. Repository Invariants Before Verification

Before running the repo's verification (DinkusKit storefronts: `bin/verify-web quick` / `bin/verify-web full`), read the repo's own contracts and keep what they pin:

- **Where invariants live:** the repo's `AGENTS.md`, `FEATURE_MAP.md`, and `design.md`, its lint and feature-check scripts, and its unit and browser tests.
- **What to preserve:** `data-*` hooks and selectors that tests and `FEATURE_MAP.md` rely on; values tests assert exactly (colors, text, accessible names); copy rules that checks enforce; and words or tokens that source scans ban.
- **What a redesign commonly breaks:** accessible names that unscoped test locators now match twice, and wide header elements that overflow narrow mobile viewports (`document.documentElement.scrollWidth <= document.documentElement.clientWidth`). Also elements the code shows and hides with the `hidden` attribute: any author `display` value overrides the browser's own `[hidden] { display: none }`, and a generic `[hidden]` rule earlier in the file loses to a later rule of equal specificity. Wherever you give such an element a `display` value, follow it with the same selector plus `[hidden]`, set to `display: none`.
- When the locked design conflicts with a pinned value, keep the pinned value and record the conflict for the owner; never edit the test to make the design pass.

## 6. Archiving Locked Reference Bundles

When a round or surface locks, copy its selected screen's self-contained `.html` and `=w2560` `.png` into the run's archive folder and add one row per file to the SHA-256 manifest table in its `README.md`: file · round or surface · full screen ID · sha256. At closeout, add `.stitch/DESIGN.md`, `design.md`, `src/styles/tokens.css` and `src/styles/theme.css` (screen ID `-`), confirm every locked screen has its rows, and copy the folder into the project's design-asset archive (DinkusKit: `dinkuskit/dinkus-pr-assets`, `<repo>-stitch-<pr>/`) so coding and review agents can reference both the renders and the exact Stitch HTML/CSS.
