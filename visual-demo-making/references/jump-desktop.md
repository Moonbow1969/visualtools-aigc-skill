# Interactive remote control with Jump Desktop

Use the local Jump Desktop app and an existing authorized connection to inspect or operate a remote GUI. This is an
interactive Computer Use workflow. For repeatable Mac tutorial capture, the [desktop-macos driver](desktop.md) sends
actions over SSH and captures the target app directly on the remote Mac.

## What was tested on 2026-11-20

| Surface | Action and visible result | Limits |
|---|---|---|
| Local TextEdit | Computer Use read the native accessibility (AX) tree, clicked New Document by its element number and read back the new document and pasted rich text. | This established the local AX path. |
| Mac mini via Jump Desktop | The initial connection and window-read attempts timed out. The session window was available on a later inspection. A coordinate click opened the remote Apple menu, and a second click closed it. | Esc and Down did not visibly change that menu in this test. The connection was usable for screenshot and mouse work. |
| Windows host `gamer` via Jump Desktop | The saved connection showed a live Windows desktop. Right-clicking an empty desktop area opened the Windows context menu. Sending Esc with a 120 ms hold dismissed it, as verified in the next screenshot. | An earlier Start-button attempt did not visibly open Start. Text entry and clipboard transfer were outside this test. |

In both remote sessions, the local AX tree exposed the Jump Desktop window and scroll area. Opening and closing the
remote menus changed the screenshot while the AX tree stayed the same. Mac and Windows targets within the remote
desktop therefore used screenshots for observation and window-relative coordinates for pointer input.

## How to operate and verify

1. Open Jump Desktop with the native Computer Use interface and select the saved target computer. If a remote
   window is already open, use **Window → Computers** to reach the connection list. Check the session window title
   and wait for a live desktop before sending input.
2. Read a fresh screenshot of the remote window. Locate the target in the screenshot as shown, accounting for
   the window title bar, letterboxing and any resize. Coordinates from a previous window or screenshot can miss.
   When Computer Use reports that the window changed, observe it again before acting.
3. Use a reversible input to verify the connection. On Windows, right-click empty desktop space and look for the
   expected Windows context menu. With the session focused, send `Escape` and check that the menu disappeared.
   In the Codex native Computer Use API, the successful key call was
   `app.pressKey("Escape", {durationMs: 120})`. Treat mouse response, key response and text entry as separate checks.
4. If the desktop is visible but input appears ineffective, check window focus and whether **Remote → Observe**
   is enabled. Observe mode suppresses both mouse and keyboard input. It was inspected as a possible cause during
   this test. The state of the toggle was not established. [Jump Desktop Observe mode](https://support.jumpdesktop.com/hc/en-us/articles/16004332867597-Mac-Observe-mode)

## Choose a path for tutorials

- **Explore or operate a Windows app interactively** through Jump Desktop. Read each new screenshot and choose
  the next action from the visible state.
- **Replay and film a known Mac workflow** with `desktop-macos`. On 2026-11-20, `demo_run.py doctor mac-host`
  verified SSH connectivity, the `vdmctl` input route, and the recorder and Peekaboo grants. That was a readiness
  check. The earlier Calculator take verified the recording pipeline end to end. The
  [driver contract](drivers.md) explains how frames, input events and timestamps reach the shared compositor.
- **Add repeatable Windows capture** with a future Windows-side driver. Use UI Automation to resolve controls,
  window capture for footage and the same frame and event contract for post-production. For either platform,
  check the expected UI state after critical actions before advancing a scripted take.
