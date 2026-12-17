# Mode A1: illustrated isometric cutaways

Start with `assets/examples/toaster.html`, `lamp.html` or `claw.html`. For a longer sequence compare `dinkuskit-macbook-commerce.html` and `dinkuskit-macbook-illustrated.html` in the same directory.

## Trace the mechanism first

Write the material path in a script comment before drawing: tank → pump → boiler → group → cup. Tie every button to a physical step. Group the parts list by case, structure, mechanism, power and controls. A detailed cutaway might show 30–60 actual internal parts. Give every component a support, connect wires and tubes port to port, and show what each gear or actuator drives.

## Sort without a depth buffer

- `x` is depth (front face at `x = W`), `y` is width (`+y` goes viewer-left at default view), `z` is up (`z = 0` ground). Use about one unit per cm (`size: [W, D, H]`).
- Pass separate parts through `byDepth([{ at:[x,y,z], box:[[x0,y0,z0],[x1,y1,z1]], svg }])`. Give each a bounding box, not a fixed drawing order.
- Use `vis(n)` / `facing(n)` for faces. Draw front-mounted parts after the body when facing the viewer and before it when facing away.
- Use `openShell(A, B, colour, contents)` and `nearHalf()` / `farHalf()` for open containers. Split tall poles by height alongside adjacent parts to avoid sorting cycles.
- Model service panels, vents, cords and ratings plates on the back (`x = 0`). Test with `verify_motion.py --full-angles` before enabling `turn: 'full'`.

## Ink, ghosting and labels

1. Use `tone(normal, m)` outside and `toneI(normal, m)` inside with a palette `{l, m, d}` such as `METAL`, `CLEAR`, `CERAMIC`, `DARK` or `matOf('#hex')`. Wrap silhouettes in `hullInk(points, 2.8)`. Draw `castShadow(points, z0, clip)` before the body, clipped to `boardTop(...)` on a board.
2. In `scene(st, m)`, compute `const k = ease(st.xr || 0);`. When `k > 0`, wrap the shell with `xrGhost(body, '', k, OUT, 0, W, m)` (or `xrGhostRings` / `xrUnder`) and draw the mechanism above it inside `<g opacity="${f(k)}">`.
3. When `k > 0.6`, append `xrCallouts([{ at:[x,y,z], text:'PART NAME', on: isWorking }], bounds)`. Call `xrMount(() => ui, captionFn)` after `mountFigure`.

`assets/core.js` and the scene share scope in generated components. Don't redeclare engine globals (including `P`, `C`, `S`, `L`, `f`, `box`, `vis`, `ease`, `act` and palette names). Use a scene-specific namespace or wrap the scene in an IIFE.
