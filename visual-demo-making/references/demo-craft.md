# Demo craft · 怎么把演示录得像教程

What good tutorial makers (Photoshop, Excel / Google Sheets, ComfyUI, Figma, GitHub walkthroughs) do, turned into
rules for `demo.yaml` and `compose.py`. The viewer must be able to **see where to look, what changed, and why**.

## 1. Plan before scripting

1. **Feature inventory.** List what the product can do for the viewer's goal (not every button). For each: the entry
   point (where it lives in the UI), the one action that triggers it, and the visible result ("aha state").
2. **One feature per chapter.** Chapter = entry point → action → result → (optional) variation. 15–45 s each.
   Chapters become standalone clips/GIFs, so each must make sense alone.
3. **Learner order.** Orientation (where things are) → the core task → power features (shortcuts, filters, history).
4. **Choose a realistic example.** A real repo / a real spreadsheet / a real graph, small enough that results are
   legible. For apps that need data, prepare a sandbox document first (never demo on the user's real private data).
5. **Write captions first.** One line per step, ≤ ~20 汉字 / 60 chars: *what you do* + *why it matters*
   ("按 t 直接按文件名搜", "Blame：每一行最后是谁改的"). Captions double as the 图文教程 text.

## 2. Shot grammar (what the actor and compositor already do — and how to steer it)

| Situation | Do | Steer with |
|---|---|---|
| Orientation of a page | full view, slow scroll by sections, pause 0.8–1.5 s on each | `scroll: {to: …}` / `{pages: 1}` + `hold` |
| Small control (button, tab, menu item) | camera pushes in (auto zoom ~1.6–2×) as the cursor travels, click, ripple, hold | default `zoom: auto`; `zoom: false` to stay wide |
| Region worth reading (sidebar card, toolbar, formula bar, a node) | box highlight with a short label, slight zoom | `highlight: {target, label, hold}` (`style: spotlight` dims the rest) |
| Keyboard shortcut | park the cursor, show key chip, show the result | `key: t` (auto park); chip drawn bottom-center |
| Typing | zoom on the field, human cadence, then the result list | `type: {target?, text}`; no target = focused field |
| Menu / dropdown | click open, hover the option you mean (dwell), then click or Esc | `click` → `hover` → `click` / `key: Escape` |
| Before/after (Photoshop style) | still of before, action, still of after (stills become a pair) | `still:` on both steps |
| Long canvas (ComfyUI graph, Figma, maps) | drag to pan, wheel-zoom over the region, highlight the node | `drag`, `scroll: {over: canvas}`, `highlight` |
| Loading / waiting | cut it (compose keeps 0.3 s each side) | `wait: {text: …}` (cut by default) |

## 3. Pacing numbers (defaults in actor.py; `pace: slow|normal|fast` scales them)

- Cursor travel 0.35–1.1 s, eased (smootherstep), slight arc; dwell ~0.2 s on target before clicking.
- After every action hold ~0.45 s; after a result the viewer must read, `hold: 1.5–2.5`.
- Typing 55–130 ms per character, spaces slower. Don't paste long text unless the point is "paste".
- Scroll 0.55–2.4 s per move; never fling. Prefer `to:` a section heading over raw pixels.
- Caption on screen ≥ 1.2 s + 0.09 s per character.

## 4. Cursor discipline

- The cursor is the narrator's finger: it moves only with intent. No idle wandering, no circling.
- **Park** it in empty space before keyboard work and scrolls (automatic; `park` step; `no_park: true` to keep it).
  Without parking, GitHub showed a stranger's profile hovercard in two stills (2026-11-07).
- Hover deliberately when the hover state teaches something (tooltips, previews): `hover: {target, dwell: 1.2}`.

## 5. Zoom and highlight rules

- Zoom for **small** targets only (auto skips targets > 10% of the screen or wider than half). Never zoom during a scroll
  or a page change (the camera returns to full view automatically).
- One focus at a time; consecutive targets near each other → the camera pans instead of zooming out and in.
- Highlight = "read this region"; ripple = "I clicked here"; zoom = "look closely". Don't stack all three on one step
  unless it is the key moment of the chapter.

## 6. Screenshots (局部截图 / 演示图)

- Take stills of **states**, not of motion: menu open, results listed, setting changed, final output.
- `still: {name, target}` gives a full frame + an element crop + a numbered annotated callout; `stills.py --auto clicks`
  adds one just before every click (shows the target in context).
- Stills are clean captures (no drawn cursor); the annotated copy adds the box/number/label instead.
- For docs, the annotated full frame + the crop is usually the right pair.

## 7. GIF loops

- One feature, 3–8 s, starts and ends on a still-ish frame; `compose.py --gif` makes one per chapter (960 px, 12 fps).
- Keep text large in GIFs: zoomed shots read better than full-page ones.

## 8. Anti-patterns (seen or likely)

- Clicking things that change state on a real account (star, follow, save, send) — the guard blocks them; don't
  "work around" with JS.
- Recording logged out. Never: the runner refuses; the product the user lives in is the logged-in one.
- Demoing while a cookie banner covers the UI — dismiss cosmetically (`js:` removing the element); never click Accept.
- Long raw waits, spinners, page loads left in the cut (use `wait` steps so they are cut).
- Captions that narrate the obvious ("click the button") instead of the purpose.
- Personal data on screen (own avatar, emails, other users' cards): `privacy.blur` + review the stills.
- Scroll-heavy demos at low capture fps (OpenCLI ~10 fps on heavy pages) — use the Playwright driver (same login via
  Chrome cookies) there.

## 9. Cases (2026-11-07 / 08) — what the first takes taught

| Case | Take that failed | Fix now in the skill / script |
|---|---|---|
| GitHub repo tour | stranger's hovercard in stills (cursor resting on an avatar) | auto park before key/scroll |
| GitHub, user's Chrome | every highlight offset (site zoom 150%) | driver re-emulates; per-time `surface` events |
| ComfyUI on Titanium | default workflow carried an NSFW LoRA name; another needed absent models | load a known SD1.5 graph in `setup` |
| ComfyUI | wheel-to-view zoomed the canvas ~10× | no wheel for adapter targets |
| ComfyUI | `wait` timed out: graph fully cached, no new image | randomise the seed in `setup` |
| ComfyUI | properties panel covered the result node | close it in `setup`; Fit View button on camera |
| AppLovin site tour | nav item "not found" (header hides on scroll-down) | `scroll: {y: 0}` before nav clicks |
| AppLovin | push-in on a nav link, new page opened cropped | no push-in on clicks that navigate; real nav time |
| Calculator (mac-host, desktop) | app quit on the last step: curved path from "View" brushed "Window", clicked Close | menu items: straight down, then across |
| Calculator | menu interaction off-camera; desktop clutter + weather location in frame | region from y=0; app-only capture |
| Calculator | OCR found nothing (small window on a busy wallpaper); `ocr:X` hit ⌫ | OCR inside the app window; case-sensitive match |
| Grapher (mac-host-2, desktop) | 3D canvas keyed out as background | key only outside recorded window rects |
| Grapher | saddle became a cloud of spheres: ⌘A removed `z=`, `^` opened a superscript | type `z=x^2`, ArrowRight, `-y^2` |
| Excel (mac-host-2) | not recorded: Office is View Only (365 not activated) | check the app can edit before scripting; never activate for the user |
