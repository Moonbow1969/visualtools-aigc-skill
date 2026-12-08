# Prior art: what other demo/recording tools do (surveyed 2026-11-08)

Use this when improving compose.py's look or adding pipeline features. We borrow **ideas and parameters**, not code
(licences: Recordly / Cap = NOASSERTION on GitHub, check before copying any file; most small tools are MIT).

## The quality bar: Screen Studio-style editors

| Project | Status | What to learn |
|---|---|---|
| [webadderallorg/Recordly](https://github.com/webadderallorg/Recordly) | 36k★, active (fork of OpenScreen) | camera + cursor maths below; cursor presets; macOS cursor assets; auto-zoom suggestions from cursor activity |
| [siddharthvaddem/openscreen](https://github.com/siddharthvaddem/openscreen) | 40k★, archived 2026-10-17 | ancestor of Recordly |
| [CapSoftware/Cap](https://github.com/CapSoftware/Cap) | 24.6k★, active (Rust) | backgrounds, rounded/shadowed frame, recording UX |
| [syi0808/screenize](https://github.com/syi0808/screenize) | paused 2026-05 | camera mode that plans zoom per activity type (typing / clicking / scrolling / dragging) |
| [connerkward/screenstudio-alt-skill](https://github.com/connerkward/screenstudio-alternative-skill) | small, MIT, Claude skill | **idle speed-up (8×) instead of cuts, never during on-screen animation**; click sound; callouts that auto-flip light/dark and sit off content; 9:16 that follows the action; FCPXML export |

### Recordly numbers (src/components/video-editor/videoPlayback/*, types.ts)

- Zoom levels are **discrete**: 1.25 / 1.5 / **1.8 (default)** / 2.2 / 3.5 / 5.0 — consistent depths read as deliberate.
- Zoom-in ≈ 1.52 s, zoom-out ≈ 1.0 s, ease-out (expo / custom bezier); animation **leads the action by 200 ms**;
  zoom-out starts 500 ms before the region ends. (Ours: critically damped spring ω=6.5 ≈ 0.6 s — snappier, less "filmic".)
- **Chained zooms**: regions < 1.35 s apart pan directly (1.0 s, cubic-bezier(0.1, 0, 0.2, 1)) without zooming out.
- **Safe-zone follow** while zoomed: the camera re-centres only when the cursor leaves the inner area (25% inset);
  the focus is frozen during zoom-out.
- **Camera motion blur**: directional blur ∝ smoothed pan speed (threshold 24 px/s, peak 1800 px/s, max 7.5 px) and
  radial zoom blur ∝ |d log(scale)/dt| (threshold 0.05/s, peak 1.45/s, max strength 0.14); both eased (square) and
  exponentially smoothed (11/s pan, 9/s zoom).
- **Cursor**: size 2.5× system, spring with mass/stiffness/damping multipliers (presets "focused" / "smooth"),
  motion blur 0.4, **sway** = tilt up to ~10° × speed/1400 px/s (horizontal-biased), **click bounce** 3.5 over 350 ms.
- Content scaled to **80%** of the canvas (padding for background + shadow).

## Script-driven browser demos (our category)

| Project | Notes |
|---|---|
| [vijaykumargowdakk/showpilot](https://github.com/vijaykumargowdakk/showpilot) | stages: voice → record (screenshots + event log, like ours) → per-frame plan → Remotion render; 1080p60; macOS window on animated background; keycaps, callouts; local Kokoro voices or line-by-line alignment of your own read; chapters, YouTube chapter list, thumbnails |
| [shreyaskarnik/argo](https://github.com/shreyaskarnik/argo) | **narration-first**: TTS per scene, then `narration.durationFor(scene)` drives the waits → audio is in sync by construction; scene marks → aligned wav → ffmpeg |
| [ashrafchowdury/programatic-demo](https://github.com/ashrafchowdury/programatic-demo) | Playwright flow + Remotion camera (zoom on click, easing, motion blur, vector cursor, studio frame) |
| [mcpware/pagecast](https://github.com/mcpware/pagecast) | MCP; "zoom chains" (nearby interactions zoom in, pan, zoom out) |
| [ThePatriczek/playwright-recast](https://github.com/ThePatriczek/playwright-recast) | Playwright traces → video; TTS, subtitles, speed control, auto-zoom on fill/type |
| [pyrofolium/browser-director](https://github.com/pyrofolium/browser-director) · [snomiao/demowright](https://github.com/snomiao/demowright) · [dxdleady/playwright-demo-video](https://github.com/dxdleady/playwright-demo-video) | JSON-plan / plugin variants; DOM-zoom (scale the page, not the video) for crisp text |
| [digitalsamba/claude-code-video-toolkit](https://github.com/digitalsamba/claude-code-video-toolkit) | 2.5k★ agent toolkit; Playwright recording skill feeding Remotion compositions |

Where we are already ahead: logged-in recording as the user (Chrome cookies / OpenCLI), canvas app adapters,
side-effect guard, page-audio tap, stills + 图文教程 output, desktop-ready run-dir contract.

## Backlog distilled from this survey (ranked by visible effect) — items 1–5 shipped in compose v2 (2026-11-08)

1. Filmic camera: Recordly-like zoom timings + discrete depths + 200 ms lead + chained pans + safe-zone follow.
2. Camera and cursor motion blur (sub-frame averaging during fast moves only).
3. Cursor: macOS-style asset, ~2× size, sway tilt, click bounce.
4. Idle speed-up (6–8×, visible "fast-forward" chip) instead of hard cuts; never while the page animates.
5. Window chrome (traffic lights + URL bar with the domain) on a gradient/wallpaper background, 80% scale, 60 fps.
6. Narration-first option (moonbow `pi` voice): TTS per caption first, holds = narration length, mixed under page audio.
7. Click / keystroke SFX from the moonbow SFX library (moonbow-sound-design), subtle.
8. Exports: SRT + YouTube chapter list from timeline.json; 9:16 follow-the-action; optional FCPXML.

## Computer-use / desktop-control (surveyed 2026-11-08, for the desktop driver)

| Project | Use here |
|---|---|
| [openclaw/Peekaboo](https://github.com/openclaw/Peekaboo) (MIT, 5.5k★) | **adopted**: Bridge host app with stable Developer-ID grants, menus, app/window control, `see --ocr` |
| [trycua/cua](https://github.com/trycua/cua) cua-driver (MIT, 32k★) | background driver (no focus steal) + Lume macOS VMs — alternative if Peekaboo stalls; tutorials want the real cursor |
| [xlang-ai/OpenCUA](https://github.com/xlang-ai/OpenCUA) AgentNetTool | records screen video + input + AX trees for RL datasets — closest to our run-dir contract, annotation-oriented |
| [xlang-ai/OSWorld](https://github.com/xlang-ai/OSWorld), UI-TARS-desktop, Agent-S, microsoft/UFO, OmniParser | agent/RL environments and vision parsers; model-driven, not scripted demos |
Not reused: Peekaboo `capture live` (≤15 fps, ≤180 s, no audio) — VDMAgent records instead.
