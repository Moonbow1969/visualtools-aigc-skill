# Desktop (macOS) demos — the desktop-macos driver

Native Mac apps on this Mac or another one over SSH. Measured 2026-11-08 on mac-host (macOS 26.7) and mac-host-2
(macOS 26.6). Same run-dir contract as the browser drivers, so actor / compose / stills / review are unchanged.

## Pieces (reuse first)

| Piece | Does | Why ours / theirs |
|---|---|---|
| **Peekaboo** ([openclaw/Peekaboo](https://github.com/openclaw/Peekaboo), MIT, Developer-ID signed) — `/Applications/Peekaboo.app` (Bridge socket `~/Library/Application Support/Peekaboo/bridge.sock`) + CLI | app launch/switch, menu clicks (`menu click --path "View > Basic"`), Hide Others / Show All, `see --ocr` element lookup, window move, dialogs (`dialog click`) | stable signature → grants survive updates; works over SSH through its app's grants |
| **VDMAgent.app** (`scripts/vdm/desktop/agent_main.swift` + `core.swift`) at `~/.vdm/VDMAgent.app`, socket `~/.vdm/agent.sock` | ScreenCaptureKit recording (frames on change, 30 fps in motion, app-only filter, system audio); CGEvent input when SSH is not trusted | Peekaboo `capture live` is an evidence sampler (≤15 fps, ≤180 s, no audio); each Peekaboo call is 0.2–0.4 s, too slow for click-synced input |
| **vdmctl** (`core.swift` + `vdmctl_main.swift`) at `~/.vdm/vdmctl` | over SSH: CGEvent input + AX menu-bar bboxes (when sshd holds Accessibility), CG window list, Vision OCR on the newest recorded frame | no grants of its own needed for OCR / window list |

Driver: `scripts/vdm/drivers/desktop_macos.py` (config keys in its docstring and in demo-script.md §Desktop).

## Set up a host (once)

1. `scripts/vdm/desktop/build_macos.sh HOST` — builds vdmctl + VDMAgent on HOST (pins a macOS 26 SDK: the newest CLT
   SDK can be ahead of the CLT Swift compiler). VDMAgent is rebuilt only when its sources change.
2. Peekaboo: `brew install openclaw/tap/peekaboo` + the app from the GitHub release (verify `checksums.txt`, then
   `codesign -dv` → TeamIdentifier FWJYW4S8P8, `spctl -a` → Notarized). If GitHub 504s, copy the verified app/CLI from
   another Mac with `ditto -c -k --keepParent` (keeps the signature); CLI may live at `~/.vdm/bin/peekaboo`.
3. `python3 scripts/demo_run.py doctor HOST` — shows every grant that matters and what is missing.
4. **Grants are the user's action** (system security settings — never toggle them for the user). Open the pane for them
   (`open "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"` / `…?Privacy_ScreenCapture`),
   screenshot it (Peekaboo `see --mode screen --no-elements`), and name the exact row. Needed:

| Host trait | VDMAgent | Peekaboo.app | input route |
|---|---|---|---|
| sshd-keygen-wrapper already has Accessibility + PostEvent (mac-host) | Screen Recording | Screen Recording + Accessibility | `ssh` (vdmctl) |
| sshd not trusted (mac-host-2) | Screen Recording + Accessibility | Screen Recording + Accessibility | `agent` |

5. macOS 26 also shows "*X* is requesting to bypass the system private window picker…" for each recorder: the user
   clicks **Allow** (it also overlays the app until dismissed).

**Ad-hoc signature trap:** TCC pins VDMAgent's cdhash. After a rebuild the Settings toggle still shows "on" but no longer
applies, and toggling does NOT refresh it: the user removes the row (−) and re-adds `~/.vdm/VDMAgent.app` (+, ⌘⇧G).
Hence: change VDMAgent only when unavoidable; put logic in the driver / vdmctl instead. (A local self-signed signing
identity would end this — needs the user's OK, it changes the keychain.)

## Targets

| Target | Resolves via |
|---|---|
| `text:Foo` | Peekaboo `see --app X --ocr` (AX elements; exact, then contains), then OCR fallback |
| `label:Foo` | Peekaboo AX label only, then OCR |
| `ocr:Foo` / `ocr:Foo@2` | Vision OCR on the newest frame, restricted to the app window; exact case-sensitive → case-insensitive → contains; `@n` = n-th top→bottom |
| `menu:View` / `menu:View>Scientific` | AX menu bar (resolves even where window AX is broken); earlier levels must be open |
| `window` | the app's front window |
| `xy:x,y[,w,h]` | region coordinates — last resort (fields whose OCR is unreliable, canvas drags) |

`demo_run.py inspect demo.yaml [--click T …] [--shot f.jpg]` runs setup and lists every Peekaboo and OCR target.

## Measured facts and the rules they produced

| Fact | Consequence |
|---|---|
| Over SSH `screencapture` is refused; AX shows menus/Dock, not window contents | recorder lives in a GUI-session app |
| AX inside app windows returns the *application* element on mac-host (every client, incl. Peekaboo "AX tree incomplete"); on mac-host-2 Peekaboo reads Excel/Grapher fine but our agent's AX sees nothing | Peekaboo first, OCR fallback; windows moved by title-bar drag when `window move` fails |
| Vision returns **nothing** for a small window on a busy wallpaper | OCR `regionOfInterest` = app window; union of revisions 3 + 2 |
| OCR reads ⌫ as lowercase "x"; italic "z=" as "y="/"J=" | case-sensitive exact match first; `xy:` for such fields |
| Curved path from a menu title to its item brushed "Window" → menus switched → **Close** clicked → app quit | menu items: straight down, then straight across |
| Region starting below the menu bar hides menu interaction | include y=0 in `region` when the demo uses menus |
| `only_apps` (default `[app]`) excludes wallpaper, desktop icons, widgets, status items, other apps at capture time | privacy by construction; compose `--style desktop` keys black → transparent on the `night` backdrop |
| Black app content (Grapher's 3D canvas) got keyed out | driver logs the app's window/menu rects (`windows.jsonl`, 5 Hz); compose keys black only outside them |
| Agent build 4b3c329fb4de crashes when a `background` colour is set (CGColor lifetime) | driver never sends it; fix with the next unavoidable rebuild |
| Peekaboo `app launch`/`switch` need `--foreground`; a blind ⌘⌥H fallback hid the user's apps | driver aborts instead of guessing |
| `dialog click` with two sheets → "ambiguous" | teardown retries per candidate `--window-id`; "AXPress accepted, disappearance unreadable" = success |
| Office on mac-host-2 is **View Only** (Microsoft 365 not activated) | no editing demos until the user activates; never activate / sign in for them |

## Setup / teardown (not filmed)

```yaml
desktop:
  setup:      # runs before move_to, so the new document window is the one moved
    - {click: "3D Graph"}            # Peekaboo semantic click by label
    - {menu: "View > Basic"}          # Peekaboo menu click (misses are fine unless optional: false)
    - {key: Escape}
  teardown:   # closes OUR scratch document; never use it on the user's own documents
    - {menu: "File > Close", wait: 1.2}
    - {dialog: "Delete", optional: true}
    - {dialog: "Don't Save", optional: true}
```
Discarding the scratch document is the point of teardown, so the filmed-click side-effect guard does not apply there.
Work only in new, never-saved documents; leave every other app as it was (Show All after Hide Others).

## Recipes

- **Calculator** (mac-host, `~/Documents/visual-demo/calculator/demo.yaml`): setup = Hide History, Basic, Esc×2; window
  dragged under the menu bar; `region: [0, 0, 976, 512]` (room for Scientific + History, 902 pt wide); targets
  `ocr:7`, `ocr:X`, `ocr:=`, `menu:View>Scientific`; macOS 26 shows `12²` after x² — press `=` for 144.
- **Grapher** (mac-host-2, `~/Documents/visual-demo/grapher/demo.yaml`): setup clicks "3D Graph" + "Choose"; equation bar
  by `xy:`; `^` opens a superscript — type `z=x^2`, ArrowRight, `-y^2`; ⌘A in the bar also deletes the leading `z=`;
  rotate with `drag: {from: "xy:…", to: "xy:…"}`; teardown File > Close + Delete.
- **Good next candidates:** Chess (3D board vs the computer, nothing saved), Maps (hide sidebar recents first — location
  privacy), Font Book, Excel/Word/PowerPoint once activated, Image Playground (writes to the user's library → ask).
