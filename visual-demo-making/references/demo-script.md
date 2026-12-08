# demo.yaml reference

```yaml
title: GitHub 仓库页能做什么            # used in steps.md
driver: playwright                     # playwright | opencli | desktop-macos (planned)
start_url: https://github.com/astral-sh/uv
viewport: {width: 1440, height: 900, dpr: 2}   # CSS size of the captured surface; dpr 2 = crisp zooms
locale: en-US                          # playwright only
color_scheme: light                    # playwright only (opencli shows the user's own theme)
pace: normal                           # slow | normal | fast
audio: false                           # tap = record page audio (references/audio.md)
auto_park: true                        # park cursor before key/scroll/target-less type
allow_side_effects: false              # true only after the user explicitly approved specific side-effect steps
ready: "!!(window.app && window.app.graph)"   # optional: JS predicate polled before setup/capture (SPA booted)
setup:                                 # optional: tab-local JS run BEFORE capture (load a sample graph/doc, close a panel)
  - "(async()=>{await window.app.loadGraphData({...}); return true})()"
login:                                 # MANDATORY (except localhost/file test pages)
  check: 'js:!!(document.querySelector("meta[name=user-login]")||{}).content'   # or a target visible only when signed in
  domains: [githubusercontent.com]     # extra cookie domains (start_url / goto domains are added automatically)
  # or, ONLY for sites where the user has no account (internal tool without auth, public corporate site):
  # none: "public corporate site; the user has no account"      # recorded in run.json; cookies still reused
privacy: {blur: ["img.avatar-user", ".AppHeader-user"]}   # CSS blurred in-page before capture
opencli: {profile: j9ggj9af, session: vdm-gh, window: background}   # REQUIRED for every driver (login source)
playwright: {profile: demo-github, headed: false, channel: null}     # optional demo profile (see drivers.md)
jpeg_quality: 90
preroll: 0.8
postroll: 1.0
steps: [...]
```

## Targets

| Form | Meaning |
|---|---|
| `text:Blame` | visible element whose text equals/contains "Blame" (exact first, then shortest); lifted to its clickable wrapper (≤4 levels) |
| `label:Go to file` | aria-label / placeholder / title / alt match |
| `css:#repo-content a.btn` or bare selector | CSS |
| `comfy:#6`, `comfy:KSampler`, `comfy:#6/text` | app adapter for canvas UIs (references/app-adapters.md) |
| `…@2` | 2nd visible match (`text:Edit@2`) |
| `…^1` | n-th ancestor of the match (`text:About^1` = the About card) |

Find them with `demo_run.py inspect URL` (lists visible controls with suggested targets) and test with `--find`.
Text targets depend on UI language: pin `locale` (Playwright) or write targets in the account's UI language (OpenCLI).

### Desktop targets (driver desktop-macos)

| Target | Meaning |
|---|---|
| `text:Foo` / `label:Foo` | Peekaboo AX element (exact, then contains), else OCR |
| `ocr:Foo`, `ocr:Foo@2` | OCR on the newest frame inside the app window; case-sensitive exact first (`ocr:X` ≠ ⌫) |
| `menu:View`, `menu:View>Scientific` | menu-bar title / item (open the menu with a click on `menu:View` first) |
| `window` | the app's front window · `xy:x,y[,w,h]` region coordinates (last resort) |

## Actions (exactly one per step)

| Action | Shorthand | Dict keys |
|---|---|---|
| `goto` | `goto: URL` | — |
| `click` / `dblclick` | `click: TARGET` | `target, timeout` |
| `hover` | `hover: TARGET` | `target, dwell` |
| `type` | — | `target?` (none = focused field), `text, clear, enter, speed` |
| `key` | `key: "Meta+K"` / list | combos: `Meta Cmd Ctrl Control Alt Shift` + key (`Enter Escape Tab ArrowDown t /`) |
| `scroll` | `scroll: 600` (px) | `by, to: TARGET, align (0.18), pages, y: ABS_PAGE_Y, over: TARGET, dur` |
| `drag` | — | `from, to` |
| `highlight` | — | `target, label, hold (2.2), style: box|spotlight, zoom (true), point` |
| `zoom` | `zoom: off` | `target, scale, hold` |
| `select` | — | `target, option` (native `<select>`; custom dropdowns = click steps) |
| `wait` | `wait: 1.5` | `text | selector | target | js: "<predicate>", timeout, cut (true)` |
| `hold` | `hold: 2` | — |
| `still` | `still: name` | `name, target, crop, label` |
| `chapter` | `chapter: 标题` | — |
| `say` | `say: 字幕` | caption-only step |
| `park` | `park: true` | move cursor to a no-hover spot |
| `js` | `js: "document.querySelector('#banner')?.remove()"` | cosmetic only, logged |

## Modifiers (on any step)

- `say: 字幕` — caption shown during this step (and becomes the step text in steps.md)
- `still: name` or `still: {name, target, crop, label}` — screenshot after the action settles
- `hold: SEC` — pause after the action (default 0.45 × pace)
- `zoom: auto|false|2.0` — camera behaviour for this step's focus
- `allow: true` — this step may do a side effect (also needs top-level `allow_side_effects: true` + user OK)
- `no_park: true` — keep the cursor where it is for key/scroll steps

## Example (GitHub, read-only)

```yaml
steps:
  - chapter: 仓库首页
  - say: 右侧 About 是一句话简介、主页和标签
    highlight: {target: "text:About^1", label: About, hold: 2.2}
  - say: 分支选择器：点开能切换分支或标签
    click: "label:main branch"
    still: branch-picker
  - key: Escape
  - scroll: {to: "css:article.markdown-body", align: 0.08}
  - chapter: 按 t 找文件
  - key: t
  - type: {text: pyproject}
    still: finder-results
  - key: Enter
  - wait: {text: Raw}
  - click: "text:Blame"
```

## Desktop config (driver: desktop-macos) — details in desktop.md

```yaml
driver: desktop-macos
desktop:
  host: mac-host            # ssh alias or "local"; check with `demo_run.py doctor HOST`
  app: Calculator             # launched / brought to front through Peekaboo
  input: auto                 # auto | ssh | agent
  only_apps: [Calculator]     # default [app]: record only these apps + the menu bar
  region: [0, 0, 976, 512]    # window (default, + pad) | display | [x, y, w, h]; include y=0 if menus are used
  move_to: [40, 70]           # put the window there (Peekaboo window move, else title-bar drag at `grab`)
  grab: [162, 12]
  fps: 30
  audio: false                # ScreenCaptureKit system audio
  hide_others: true           # <App> ▸ Hide Others before, Show All after
  setup: [{menu: "View > Basic"}, {click: "3D Graph"}, {key: Escape}]        # not filmed
  teardown: [{menu: "File > Close"}, {dialog: "Delete", optional: true}]      # not filmed; scratch docs only
login:
  none: local macOS app without an account   # or check: ocr:PF (account initials) for apps with accounts
```
Desktop step notes: menu items are reached by a straight down-then-across path (a curve can switch menus); `drag`
with `xy:` targets rotates canvases; `type` without a target types into the focused field.
