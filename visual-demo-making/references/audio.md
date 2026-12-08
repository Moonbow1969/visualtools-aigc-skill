# Audio: recording what the page plays

Some demos are about sound (music/video players, TTS buttons, notification sounds, audio editors, games). Set
`audio: tap` in demo.yaml. The composed video then carries the page audio aligned to the picture.

## How the tap works (both browser drivers, no OS permission)

`page_helpers.js` → `__vdm.audio`:
- hooks `AudioNode.prototype.connect`: anything connected to a page `AudioContext.destination` is also routed to a
  `MediaStreamDestination` of that context (WebAudio apps, games, synths);
- `captureStream()` on every `<video>/<audio>` (rescanned every 0.7 s and on `play`);
- mixes both into our own AudioContext → `MediaRecorder` (Opus 160 kbps, 0.5 s chunks); `t0` = epoch of record start.
- The actor pulls the recording before clicks/navigations and at the end (a page navigation ends that page's
  recording; each page = one `audio/seg-<t0ms>.webm`). Our context starts suspended under autoplay rules and resumes on
  the first trusted pointer/key event; recording starts then.

## Limits (check the tap report in audio.jsonl)

| Case | Result | What to do |
|---|---|---|
| Cross-origin media without CORS (`<video src=https://cdn…>`) | `captureStream` SecurityError → that element silent (`report.errors`) | system audio (below); MSE/blob players (YouTube etc.) are same-origin and work |
| `file://` pages | every media element counts as cross-origin | serve locally over http |
| OpenCLI: WebAudio graph connected **before** helper injection (game engines that wire up on load) | not hooked | reload after injection is impossible without init scripts → system audio, or Playwright (init script hooks at document start) |
| DRM (EME) media | silent | can't be captured by design; don't try |
| Sound outside the page (OS notifications, other tabs) | not captured | by design |

## Alignment (measured 2026-11-07, test page with WebAudio beep + `<audio>` clip)

Sound onsets vs logged clicks: +0.18–0.20 s (Playwright headless), +0.25 s (OpenCLI real Chrome). About 0.07 s of
that is the press (click fires on mouseup); the rest is output/recorder latency. Compose with `--audio-offset 0.2`
(Playwright) / `0.25` (OpenCLI) when sound must hit the ripple exactly; the default 0 still reads as natural.

## QA (compose_report.json → `audio`)

- `silent: true` while the demo should have sound = failure (the first OpenCLI take was silent because of the
  input/screenshot race — clicks never reached the button).
- `onsets_out` vs `clicks_out`: every sound-producing click should have an onset 0.1–0.35 s after it.
- Listen once with headphones; check both channels (Moonbow rule for any deliverable with audio).

## System-audio upgrade path (not set up yet)

For cross-origin media, pre-wired WebAudio, or desktop apps: capture the **app's** audio with ScreenCaptureKit —
ScreenRecorder.app `App Audio` asset by bundle id (`obs-screen-recording` skill; app not installed on this Mac as of
2026-11-07) or a small SCK helper; needs the Screen Recording permission granted by the user. Align with a sync event:
play a 50 ms tone in-page at a logged time and detect its onset. Headless Chromium has no audio device; use
`playwright.headed: true` (bundle id of Playwright's Chromium) or OpenCLI's Chrome (`com.google.Chrome`, captures all
its tabs — keep other tabs quiet).

Music, voice-over and UI SFX are not this skill: hand the clean demo to `moonbow-video` / `moonbow-sound-design`.
