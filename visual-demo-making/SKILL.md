---
name: visual-demo-making
description: "Visual Demo Making · 软件演示录制。Record software demos like tutorial makers (Photoshop / Excel / Sheets / ComfyUI / GitHub walkthroughs): plan the features, script the interaction (demo.yaml), drive a real browser with human-like eased cursor, typing and smooth scrolling, capture clean frames plus an event log (and page audio), then compose a tutorial video with drawn cursor, click ripples, auto zoom-to-target, highlight boxes, keystroke chips, step captions and chapters, plus step screenshots (full, cropped, numbered callouts), a step-by-step 图文教程 page, GIF loops and a QA sheet. Always logged in as the user (Chrome cookies reused; anonymous recording refused). Drivers: Playwright (own Chromium + the user's Chrome cookies, smooth capture) and OpenCLI (the user's real Chrome tab); desktop-macos (native Mac apps over SSH: Peekaboo control + app-only recorder). Use for product/feature demos, UI walkthroughs, how-to clips, 录教程, 功能演示, 屏幕录制演示. Not for evidence research (visual-research-methodology)."
---

# Visual Demo Making · 软件演示录制

**Purpose = demonstration.** Show what a piece of software can do and how to do it: features, UI, interaction details,
page by page, like someone recording a Photoshop / Excel / ComfyUI tutorial. This is NOT evidence research
(`visual-research-methodology`: ethnography, sources, provenance). Here the product is the subject and clarity is the standard.

## What you deliver (pick per request)

| Deliverable | From | Notes |
|---|---|---|
| Tutorial video (full) | `compose.py` | 60 fps; browser-window chrome (web) or the app floating on a dark backdrop (desktop, app-only capture); filmic camera (discrete zoom depths, chained pans, safe-zone follow) with motion blur; large tilting cursor with click bounce; ripples, highlights, key chips, captions, chapter chips; dead time fast-forwarded |
| Chapter clips + GIF loops | `compose.py --chapters --gif` | one feature per chapter; GIFs for READMEs/docs |
| Step screenshots | `stills.py` | clean full frame · element crop (局部截图) · numbered annotated callout |
| 图文教程 page | `stills.py` → `steps.md` | chapters, numbered steps, captions, images; edit wording before delivery |
| QA sheet | `review_sheet.py` | one frame per caption; look before delivering |
| Narrated film | hand to `moonbow-video` | TTS/voice, music and SFX live there (`moonbow-sound-design` for UI sounds) |

## Architecture (extensible by design)

```
demo.yaml ──► driver ──────────────► RUN_DIR (contract) ──► stills.py / compose.py / review_sheet.py
              playwright  (own Chromium + user's Chrome cookies via OpenCLI)       frames/ + frames.jsonl
              opencli     (user's logged-in Chrome via Browser Bridge, explicit --profile)   events.jsonl
              desktop-macos (Peekaboo control + VDMAgent recorder; hosts mac-host, mac-host-2)  audio/ + audio.jsonl
                                                                                     windows.jsonl (desktop)
```
Drivers only **drive and capture clean frames**; the shared `actor.py` does the human-like motion, safety guard and
event log; everything visible that is "tutorial" (cursor, ripples, zoom, boxes, captions) is **drawn in post from the
event log**, so a new surface (Android, iOS simulator, Windows) only needs a driver that honours the contract.
Contract: [references/drivers.md](references/drivers.md). Desktop: [references/desktop.md](references/desktop.md).
For interactive Mac or Windows work through an existing Jump Desktop connection, see
[references/jump-desktop.md](references/jump-desktop.md). This workflow uses screenshots and coordinate input.
For scripted Mac tutorial capture, use the SSH-based `desktop-macos` driver.

## Hard rules

1. **OpenCLI = explicit logged-in profile on every call** (`opencli.profile` in demo.yaml, e.g. the Gmail-verified
   `j9ggj9af`) and a named session; never an implicit/default profile.
2. **Read-only by default.** The actor refuses clicks/Enter that look like side effects (submit-POST, delete, send,
   publish, buy, follow, star, save, create, 发布/删除/提交/购买/关注…). A step may pass only with `allow: true` on the
   step **and** `allow_side_effects: true` at top level, and both need the user's explicit OK for that action. Prefer a
   sandbox/test account or a local copy of the app for demos that must create things.
3. **Login is mandatory — always the user's own Chrome identity, never anonymous.** Every demo.yaml sets
   `opencli.profile` and `login.check`; the runner refuses to record without them or when the check fails. The
   Playwright driver gets the user's Chrome cookies (httpOnly included) + real UA through the OpenCLI extension, **in
   memory only** (never written to disk, logs, run dirs or messages). Local test pages (localhost/file) are exempt.
   Never type passwords, solve CAPTCHAs or accept consent banners: if the check fails, the user signs in in Chrome.
4. **Privacy:** blur the account's own avatar/name/email (`privacy.blur` selectors), avoid other people's personal data
   (hovercards, DMs, emails). Check stills and the QA sheet before anything leaves the machine; publishing follows
   `illustrations-publish` / `auto-post` rules.
5. **Runs are immutable takes** (`--out` must be a new dir). Re-record instead of patching frames.
6. **Look before you deliver**: QA sheet + one full playback + stills sheet; audio report must not say `silent` when the
   demo has sound.
7. **Desktop: the user's machine, the user's grants.** Accessibility / Screen Recording / "Allow" prompts are system
   security settings: open the pane, show where, let the user switch them (never click them). Record app-only
   (`only_apps`) so wallpaper, desktop files, widgets and other apps never enter a frame; work only in new, never-saved
   documents and discard them in `teardown`; restore Hide Others; never activate, license or sign in to an app for the
   user (Office on mac-host-2 is View Only until they do). Reuse Peekaboo for control; touch VDMAgent only when unavoidable
   (every ad-hoc rebuild invalidates its grants).

## Workflow

1. **Plan the demo** — feature inventory → one chapter per feature, the order a learner needs, the "aha" state to land
   on each time; captions ≤ ~20 汉字 telling what and why. Tutorial grammar: [references/demo-craft.md](references/demo-craft.md).
2. **Pick the driver** (both are logged in as the user) — default `playwright` (own Chromium + the user's Chrome
   cookies, ~40–50 fps in motion: smooth scrolls); `opencli` drives the user's real Chrome tab itself (10–20 fps) —
   use it when the session doesn't survive the cookie move (device-bound logins) or the demo needs that exact browser
   (extensions, saved site settings). Write `login.check` once per site. Native Mac app → `desktop-macos`
   (`demo_run.py doctor HOST` first); the user's own macOS session, `login.none` for apps without accounts, a
   `login.check` target (e.g. the account initials) for apps with one — see [references/desktop.md](references/desktop.md).
3. **Find targets** — `demo_run.py inspect SPEC|URL [--click T …] [--shot f.jpg]` lists visible controls with
   ready-made targets (`text:` / `label:` / `css:`, `@2` nth match, `^1` parent) after opening menus/panels;
   `--find "text:Blame"` tests one. Canvas UIs (ComfyUI…) use app adapters: [references/app-adapters.md](references/app-adapters.md).
   Desktop: the same command runs `setup` and lists Peekaboo (AX) and OCR targets (`text:` `ocr:` `menu:` `xy:`).
4. **Write `demo.yaml`** — schema: [references/demo-script.md](references/demo-script.md).
5. **Rehearse** — `demo_run.py run demo.yaml --out runs/rehearse-1 --rehearse` until `status: ok`.
6. **Record** — `demo_run.py run demo.yaml --out runs/take-1` (prints fps, gaps, warnings).
7. **Produce** — `stills.py RUN --auto clicks`; `compose.py RUN [--chapters --gif] [--style plain] [--audio-offset 0.2]`
   (style/backdrop auto-switch to `desktop`/`night` for desktop runs; output = `RUN/out/demo.mp4`, `--out` is a file).
8. **Review** — `review_sheet.py RUN/out/demo.mp4`, open the stills sheet, watch it once; fix the script, re-take.
   Checklist: [references/outputs-and-qa.md](references/outputs-and-qa.md).
9. **Deliver** — files in `RUN/out/`, `RUN/stills|annotated/`, `RUN/steps.md`; webpage via `illustrations-publish`.

```bash
S=~/agent-skills/visual-demo-making/scripts
python3 $S/demo_run.py inspect https://github.com/astral-sh/uv
python3 $S/demo_run.py doctor mac-host                      # desktop host: tools, grants, input route
python3 $S/demo_run.py run demo.yaml --out runs/take-1 [--rehearse] [--driver opencli] [--pace slow]
python3 $S/stills.py runs/take-1 --auto clicks
python3 $S/compose.py runs/take-1 --chapters --gif
python3 $S/review_sheet.py runs/take-1/out/demo.mp4
```

## Measured facts (2026-11-07 / 08)

| Fact | Value |
|---|---|
| Playwright screencast | needs `--force-device-scale-factor` for 2x frames (else 1440 wide); frames only on change, ~50 fps while moving |
| OpenCLI capture | `Page.captureScreenshot` polling: 1440×900@2x ≈ 20 fps idle page, ≈ 10 fps on heavy pages; `startScreencast` / `addScriptToEvaluateOnNewDocument` / `Runtime.evaluate` not allowed; `Input.*`, `Emulation.*` allowed |
| OpenCLI input race | an `Input.*` event during a screenshot got halved coordinates at dpr 2 → bridge serialises input and screenshots (mutex) |
| Chrome cookies → Playwright | logged-in GitHub via 17 cookies (8 httpOnly) + real UA; median frame gap 24 ms vs 90 ms on OpenCLI capture |
| OpenCLI per-site zoom | user's Chrome had github.com at 150% → CSS viewport 960 wide; driver re-emulates to the configured size, compose converts coords per `surface` event |
| Page audio tap | WebAudio + `<audio>/<video>` captured on both drivers; onset lag vs click ≈ 0.18 s (Playwright) / 0.25 s (real Chrome) → `--audio-offset` |
| Canvas apps | the wheel zooms the canvas: actor never wheel-scrolls to adapter targets (a ComfyUI take zoomed ~10× and lost every bbox) |
| Navigation timing | Playwright logs `nav` from `framenavigated` (+0.28 s after the click); polling `state()` saw it 12 s late |
| Compose speed | v2 parallel renderer: 41.7 s @ 60 fps in 19 s, 114 s @ 60 fps in 54 s (8 workers) |
| Desktop capture | VDMAgent ScreenCaptureKit: frames on change, median gap 33 ms in motion; Peekaboo call 0.2–0.4 s over SSH; OCR 0.2–0.45 s per frame |
| macOS 26 AX | window contents unreadable via AX on mac-host (all clients); Peekaboo reads Excel/Grapher on mac-host-2 → Peekaboo first, OCR fallback |

## Files

| File | Read when |
|---|---|
| [references/demo-craft.md](references/demo-craft.md) | planning what to show; pacing, cursor, zoom, captions, stills, GIF; anti-patterns |
| [references/demo-script.md](references/demo-script.md) | writing demo.yaml: actions, modifiers, target syntax, config keys |
| [references/drivers.md](references/drivers.md) | choosing/debugging a browser driver, run-dir contract, OpenCLI limits, adding a driver |
| [references/desktop.md](references/desktop.md) | native Mac apps: host setup + grants, targets, setup/teardown, measured pitfalls, Calculator/Grapher recipes |
| [references/jump-desktop.md](references/jump-desktop.md) | interactive remote Mac and Windows control, verified mouse and keyboard behavior, and when to use a host-side driver |
| [references/audio.md](references/audio.md) | the demo has sound: tap coverage, limits, system-audio upgrade, audio QA |
| [references/outputs-and-qa.md](references/outputs-and-qa.md) | compose options, styles, stills, review checklist, delivery |
| [references/prior-art.md](references/prior-art.md) | improving the look: Recordly/Screen Studio camera + cursor numbers, other script-driven demo tools, ranked backlog |
| [references/app-adapters.md](references/app-adapters.md) | canvas apps (ComfyUI adapter + recipe), adding adapters, website-tour recipe (AppLovin case) |
| `scripts/demo_run.py` | run / rehearse / inspect / probe / login / doctor |
| `scripts/vdm/actor.py` | motion, guard, event vocabulary (shared by all drivers) |
| `scripts/vdm/drivers/*` | playwright_drv · opencli_drv + oc_bridge.mjs · desktop_macos (Peekaboo + VDMAgent) |
| `scripts/vdm/desktop/*` | VDMAgent.app (recorder, Swift), vdmctl (input/menus/OCR CLI), build_macos.sh [host] |
| `scripts/vdm/page_helpers.js` | in-page locate / parkPoint / privacy / audio tap |
| `scripts/compose.py` · `stills.py` · `review_sheet.py` | post-production and QA |
