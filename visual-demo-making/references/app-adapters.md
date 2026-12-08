# App adapters (canvas UIs) and app-specific recipes

Some apps draw their UI on a `<canvas>` (ComfyUI / LiteGraph, Google Sheets cells, Figma, maps, games): DOM targets
(`text:` / `label:` / `css:`) can't see those elements. An **adapter** maps an app-level query to a client-px bbox
using the app's own JS state. Target syntax: `<adapter>:<query>` → `__vdm.adapters.<adapter>(query)` in
`scripts/vdm/page_helpers.js`, returning `{bbox:{x,y,width,height}, text, count}` or `null`. The actor, guard, camera,
highlights and stills then work unchanged (`locate()` marks the result `adapter: <name>`).

Rules for adapter targets (enforced in actor.resolve):
- never wheel-scroll to bring them into view — on canvas apps the wheel **zooms** (a ComfyUI take was ruined: a
  sidebar target at x = −2 counted as off-screen, the actor wheeled, the graph zoomed ~10×, every later bbox was off);
- frame the canvas yourself instead (the app's own Fit View button, or a `setup` script that sets the view).

## comfy — ComfyUI (LiteGraph, frontend 1.x / ComfyUI 0.38, verified 2026-11-07 on Titanium)

| Query | Meaning |
|---|---|
| `comfy:#6` | node id 6 (most reliable; ids come from the loaded workflow JSON) |
| `comfy:KSampler`, `comfy:CLIP Text Encode (Prompt)@2` | by title or type; `@n` = n-th, ordered top→bottom, left→right |
| `comfy:#6/text` | a widget row inside the node (by widget name) — click it to focus a prompt textarea |

Math: `screen = (pos + ds.offset) * ds.scale + canvasRect.topLeft` (title bar height `LiteGraph.NODE_TITLE_HEIGHT`).

Recipe (see the case below): `ready: "!!(window.app && window.app.graph && window.app.canvas)"`; `setup:` loads a
known graph with `app.loadGraphData(<workflow json>)` (tab-local, nothing saved on the server), closes the properties
panel if it covers the graph (`[aria-label="Toggle properties panel"]`), **randomises the KSampler seed** (a fully
cached graph executes with `execution_cached` and the frontend shows no new image → a `wait` on the Save Image node
times out); then click `label:Fit View (.)` on camera (the `.` key needs canvas focus). Wait for the result with
`wait: {js: "(()=>{const n=app.graph.getNodeById(9);return !!(n&&n.imgs&&n.imgs.length)})()", timeout: 90}`.
Check the server first: `GET /queue` empty and enough VRAM (`/system_stats`); pick a small model (SD1.5) so the demo
doesn't evict a colleague's loaded models; route outputs to a demo subfolder (`filename_prefix: vdm-demo/ComfyUI`).
Don't use a saved workflow without reading its widgets first (one default workflow carried an NSFW LoRA name).

## Adding an adapter (Sheets, Figma, maps…)

1. Find the app's global state in the console (e.g. `window.app`, a canvas renderer, a map object with `project()`).
2. Write `V.adapters.<name> = (q) => ({bbox, text, count})` in client px; return `null` when not found.
3. Test with `demo_run.py inspect URL --find "<name>:<query>"` and a highlight in a rehearsal; check the box in the
   stills sheet (exact overlap is the acceptance test).
4. Document the query syntax and the recipe here.

## Website tours (marketing/corporate sites) — recipe from the AppLovin case

- `login: {none: "public corporate site; the user has no account"}` (cookies still reused) — only when the user truly
  has no account there.
- `load` may never fire (trackers): the driver waits 25 s then continues with the DOM ready (warning in run.json).
- Sticky headers that hide on scroll-down: before clicking the nav, `scroll: {y: 0}` (or a small upward scroll).
- Scroll-driven / sticky story sections (phone mockups that change per scroll position): map positions first with a
  scroll-shots probe (screenshots at several `scrollY`), then use `scroll: {y: <abs>}` per stage with a caption + hold.
- Captions restate what the page itself says (it is the first-scene source); keep the company's numbers as "官方数据".
- Dropdown navigation: `click` the menu, then `click` the item; the camera doesn't push in on clicks that navigate.

## Native desktop apps

Desktop apps are not adapters: they go through the desktop-macos driver (Peekaboo AX targets, OCR, menu paths).
Recipes (Calculator, Grapher) and the next candidates are in [desktop.md](desktop.md).
