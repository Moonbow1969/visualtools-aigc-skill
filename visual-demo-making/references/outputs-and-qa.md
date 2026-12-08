# Outputs, compose options and QA

## compose.py (v2: plan → parallel render)

Plan stage (sequential, cheap) decides every output frame; render stage runs in `--workers` processes (default
min(8, cores−2)) that each encode a chunk, then chunks are concatenated. Measured 2026-11-08 on the Mac Studio:
41.7 s @ 60 fps in 19 s, 114 s @ 60 fps in 54 s (faster than real time).

| Option | Default | Use |
|---|---|---|
| `--style auto|window|framed|plain|desktop` | auto | window = browser chrome (traffic lights + address bar) on an animated gradient, 86% of the canvas, soft shadow; framed = no chrome; plain = full-bleed; desktop (auto for desktop-macos runs) = app-only capture keyed onto the backdrop with a soft shadow |
| `--bg aurora|slate|dusk|mint|night` | aurora (night for desktop) | background palette (slow drift); night hides the macOS menu-bar shadow band |
| `--fit-content auto|on|off` | auto | desktop: home shot frames the app (top-left anchored, keeps menu titles), grows at once, shrinks after 2.5 s |
| `--url-label TEXT` | domain + path | address-bar text; query strings are never shown; private hosts show "local app" — pass a label (e.g. "ComfyUI · 自部署") |
| `--fps` | 60 | camera and cursor are synthetic, so 60 is smooth even when capture is 10–30 fps |
| `--zoom auto|off`, `--max-zoom` | auto, 2.2 | zoom depths snap to 1.25 / 1.5 / 1.8 / 2.2 / 2.8 |
| `--motion-blur` | 1.0 | 0 disables; camera blur = sub-frame average (4–16 samples by on-screen displacement, 2.5 px each) only when pan > 350 px/s or zoom > 0.3 log/s; cursor trail when it moves > 7 px/frame |
| `--cursor` | 1.0 | base ≈ 36 CSS px × √zoom; sway tilt up to 12° (speed/1400 px/s); damped click bounce |
| `--dead ff|cut|keep` | ff | waits / page loads: fast-forward (≥8×, ≤1.2 s on screen, silent, drawn ⏩ chip) · hard cut · keep; `wait: {cut: false}` keeps a span at 1× |
| `--accent` | #FF7A00 | ripple / highlight colour |
| `--no-captions`, `--no-keys` | | when a voice-over carries the explanation |
| `--audio-offset` | 0 | 0.25 aligned real-Chrome tap audio to the clicks exactly (2026-11-08) |
| `--chapters`, `--gif` | | per-chapter MP4 (+ 960 px 15 fps GIF) in `out/chapters/` |
| `--from/--to` | | render a window only (drafts) |

Camera (Recordly-derived, see prior-art.md): zoom-in 1.1 s ease-out bezier(0.16,1,0.3,1) starting 0.2 s before the
action; zoom-out 0.9 s bezier(0.45,0,0.2,1) starting 0.25 s before the region ends; regions < 1.35 s apart pan
directly (0.9 s, bezier(0.1,0,0.2,1)); while fully zoomed on a **cursor action** (click/type/hover) the camera follows
the cursor when it leaves the inner 22% safe zone; highlight/zoom shots never follow (a parked cursor dragged a
ComfyUI shot to the corner before this rule); follow resets on every region change. Chips (chapter, ⏩) sit in the
margin above the window so they never cover the app's own UI.

Text: any caption/chip/label with a glyph the CJK font lacks (² ³ ⌘ ⇧ ⌥ ⏎ ⌫ in Hiragino) is drawn with Arial Unicode (`compose_base.fit`).

Outputs: `out/demo.mp4`, `out/timeline.json` (chapters, captions, stills in output time — use it for subtitles,
YouTube chapters, or syncing a voice-over), `out/compose_report.json` (fast-forward spans, zoom regions,
motion-blurred frames, audio report).

Disk: capture frames ≈ 400 KB each (jpeg q90, 2x), so a 60 s Playwright take ≈ 300–500 MB — keep runs out of git,
delete failed takes after the good one is delivered (ask before deleting anything the user may want).

## stills.py

`stills/NN-name.png` (full, capture resolution) · `stills/NN-name.crop.png` (element + padding) ·
`annotated/NN-name.png` (box + number badge + label) · `steps.md` (chapters → numbered steps with captions and images)
· `stills_sheet.jpg` · `stills.json`. `--auto clicks` adds a still just before every click. `--scale 0.5` for lighter
docs images.

## Review checklist (before delivering)

1. `review_sheet.py out/demo.mp4` — every caption frame: the thing the caption talks about is visible and readable.
2. Watch it once end-to-end at 1×: no stray hover cards/tooltips, no jumps from missing frames, camera never zooms during
   a scroll, cursor never sits on top of the thing being read, key chips don't cover the result.
3. Stills sheet: states (not motion blur), crops tight, annotations point at the right control.
4. Privacy: own avatar/name/email blurred; no other people's personal info; no notifications/DMs.
5. Audio (if any): report not silent, onsets after clicks, both channels.
6. `run.json` status ok, warnings read (e.g. "covered by another element" = a banner overlay was on top).
7. Text targets that silently matched the wrong element → the zoom/highlight lands somewhere odd: fix the target, re-take.
8. Desktop: no wallpaper/desktop files/widgets/other apps in any frame; dark app content (canvases, video) not keyed out;
   per-click contact sheet (frame just before / 0.35 s after each click) when anything looks off — it found the
   Window ▸ Close misclick; after the take `doctor`-level state is clean: scratch document gone, other apps unhidden.

## Delivery

- Files: `out/demo.mp4`, `out/chapters/*.mp4|gif`, `annotated/`, `stills/`, `steps.md` (edit wording; it is a skeleton).
- Web page: `illustrations-publish` (H.264 crf 23 + faststart for anything published; no account UI in stills). Live
  case page: https://illustrations.frederickpi.com/pages/visual-demo-making-cases/ (ComfyUI, AppLovin, Calculator,
  Grapher) — update it with `publish.py update --id visual-demo-making-cases`.
- Narrated film or social cut: `moonbow-video` (voice, music, stickers), `auto-post` for publishing.
