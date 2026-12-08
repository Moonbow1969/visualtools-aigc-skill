# Drivers and the run-dir contract

## Contract (what every driver must produce)

```
RUN_DIR/
  demo.yaml            copy of the script that made this take
  frames/NNNNNN.jpg    clean captures (no drawn cursor), any resolution; scale = frame_px / surface_css_px
  frames.jsonl         {"t": epoch_s, "f": "000123.jpg"} time-ordered (frames may be sparse: only on change)
  events.jsonl         written by actor.py (vocabulary in its docstring): surface, move{t0,dur,p0,p1,c}, down/up,
                       click, focus, key, type, scroll, highlight, zoom, caption(_end), chapter, still, wait, nav, ready, error
  audio/seg-*.webm     page/app audio; audio.jsonl {"file","t0","report"} with t0 = epoch of the first sample
  run.json             driver, surface, start/end, status, warnings
```
Times are wall-clock epochs from the same machine, so frames, events and audio align without a sync step. Coordinates
are surface CSS px at the moment of the event. Anything that satisfies this contract — including a screen recording
ingested later with hand-written events — can go through `stills.py` and `compose.py`.

Driver primitives (`vdm/drivers/base.py`): `start(url) close() capture_start() capture_stop() sleep(s) goto(url) js(expr)
ensure_helpers() surface() locate(target) state() mouse_move/down/up(x,y) wheel(x,y,dx,dy) key(combo) type_char(ch)
audio_start() audio_pull(final)` and the class attribute `move_hz` (how many real mouse events per second it affords).

## Matrix

| | playwright | opencli | desktop-macos |
|---|---|---|---|
| Surface | its own Chromium (headless default; `headed: true`) | the user's real Chrome tab (Browser Bridge, explicit profile, named session) | a screen region on a Mac (local or SSH host), only the target app's pixels |
| Logins (mandatory) | the user's Chrome cookies for the demo's domains (start_url, gotos, `login.domains`) read via OpenCLI `getCookies` (extension chrome.cookies, httpOnly incl.) + the real Chrome UA, injected in memory; fallback for device-bound sessions: a demo profile the user signs into by hand (`demo_run.py login`) | the user's real Chrome tab | the user's desktop session |
| Capture | CDP screencast, frames on change, ~50 fps in motion; needs `--force-device-scale-factor` (set) | `Page.captureScreenshot` polling: ≈20 fps (1440×900@2x, light page), ≈10 fps heavy page | VDMAgent.app (ScreenCaptureKit, frames on change, 30 fps in motion, app-only filter, system audio) |
| Input | Playwright mouse/keyboard (real CDP input) | `Input.dispatchMouseEvent/KeyEvent/insertText` via bridge, ~25 moves/s | CGEvent via `vdmctl` over SSH (if sshd holds Accessibility) or via VDMAgent |
| Locate | `page_helpers.js` (`__vdm.locate`) | same helpers, injected after each load | Peekaboo `see --ocr` (AX) → Vision OCR on the newest frame (window-cropped) → `xy:`; menus via AX menu bar |
| Helper injection | document start (init script) | after load → frames between `nav` and `ready` are held by compose (privacy-safe) | n/a |
| Audio | page tap; or app audio if headed (future) | page tap | ScreenCaptureKit system audio |
| Theme/locale | set by config | user's own (e.g. GitHub dark) | user's own |

**Choose:** both drivers run as the logged-in user (anonymous recording is refused by the runner). Default
playwright + Chrome cookies (smooth capture). Use opencli when the site rejects a moved session (device-bound tokens,
re-auth prompts, "new device" walls), or the demo needs the user's actual browser (extensions, per-site settings).

**Login gate:** `demo_run.py run` calls `check_login` right after `start`: `login.check` must pass (a target only
present when signed in, or `js:<expr>`; GitHub: `meta[name=user-login]` has content) or the run stops with
"NOT LOGGED IN … refusing to record". Missing `opencli.profile` or `login.check` also stops it. Cookies are never
persisted; `run.json` records only the login source and the check that passed.

## OpenCLI specifics (measured 2026-11-07, OpenCLI 1.8.6 / extension 1.0.24)

- CDP passthrough exists (`Page.cdp(method, params)`), with an allowlist: allowed `Page.captureScreenshot`,
  `Emulation.setDeviceMetricsOverride/clear…`, `Input.*`; **not** allowed `Page.startScreencast`,
  `Page.addScriptToEvaluateOnNewDocument`, `Runtime.evaluate` (use the bridge `eval` op = `page.evaluate`, which runs
  in the page's main world).
- **Input/screenshot race:** an `Input.*` event processed during a screenshot used halved coordinates at dpr 2
  (mouseReleased 554,216 → 277,107; the click hit nothing and page audio never started). `oc_bridge.mjs` serialises
  `Input.*` and screenshots through one mutex — keep it if you touch the bridge.
- `Emulation.setDeviceMetricsOverride` gives a fixed 1440×900@2x surface even in a background window; it is cleared on
  close. The session is unbound on close (the user's tab/window stays).
- **Per-site browser zoom:** the user's Chrome kept github.com at 150%, so the CSS viewport was 960 wide while frames
  were 2880 — every bbox landed in the wrong place (clicks still worked: input uses the same CSS space). The driver now
  measures `innerWidth` after every load and re-emulates (`width·z, dsf/z`) so the CSS viewport is exactly the
  configured size; the actor logs a `surface` event after each `ready`, and compose/stills convert all coordinates with
  the surface in force at that moment. If a driver can't normalise, it must at least log the true surface.
- Capture rate depends on page weight: ≈20 fps on a light page, ≈10 fps on logged-in GitHub at 2880×1800. Lower
  `viewport.dpr` to 1.5 for scroll-heavy OpenCLI demos, or use a Playwright demo profile.
- The bridge imports OpenCLI's own `Page` class from the global npm install; after an OpenCLI upgrade re-run the audio
  test page and one capture probe (`demo_run.py probe`).

## Desktop (macOS)

Everything about the desktop-macos driver — hosts, permissions, targets, recipes, measured pitfalls — lives in
[desktop.md](desktop.md).

## Adding a driver (desktop next)

1. Subclass `Driver`; implement the primitives; set `move_hz`.
2. Capture: either write frames yourself, or record a video and convert with an ingest step
   (`ffmpeg -i rec.mov -vf fps=30 frames/%06d.jpg` + `frames.jsonl` with `t = t0 + i/30`; `t0` from the recorder's start
   epoch or a sync flash logged as an event).
3. `locate(target)` must return `{"found", "inView", "bbox":{x,y,width,height}, "text", "aria"}` in surface coordinates
   so the shared guard, zoom and stills work unchanged.
4. Register it in `drivers/__init__.py`; add a row to the matrix above with measured numbers.
Worked example of a non-browser driver: `scripts/vdm/drivers/desktop_macos.py` + [desktop.md](desktop.md).
