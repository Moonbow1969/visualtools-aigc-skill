"""Driver contract (all coordinates in CSS px of the captured surface; for desktop = window points).

Run-dir contract written by every driver (consumed by stills.py / compose.py, never driver-specific):
  frames/NNNNNN.jpg      captured frames, any resolution (scale = frame_px / surface_css_px)
  frames.jsonl           {"t": epoch_seconds, "f": "000001.jpg"} per frame, time-ordered
  events.jsonl           written by the actor (cursor samples, clicks, keys, focus, highlights, chapters, stills...)
  audio/seg-*.webm|wav   + audio.jsonl {"file","t0"} — page/app audio segments, t0 = epoch of first sample
  run.json               driver name, surface size, dpr, start/end epochs, warnings

A driver must implement the primitives below. Everything human-looking (eased paths, typing cadence,
smooth scroll, safety guard, logging) lives in actor.py and is shared.
"""
import json, time
from pathlib import Path


class Driver:
    name = "base"
    move_hz = 60          # how many real mouseMoved events per second the driver can afford
    def __init__(self, cfg, run_dir):
        self.cfg, self.run = cfg, Path(run_dir)
        (self.run / "frames").mkdir(parents=True, exist_ok=True)
        (self.run / "audio").mkdir(exist_ok=True)
        self.warnings = []
    # lifecycle
    def start(self, url): raise NotImplementedError          # open surface (and url), install helpers
    def close(self): raise NotImplementedError
    def capture_start(self): raise NotImplementedError
    def capture_stop(self): raise NotImplementedError
    # time
    def sleep(self, sec): time.sleep(sec)                     # Playwright overrides to pump events
    # page / surface
    def goto(self, url): raise NotImplementedError
    def js(self, expr): raise NotImplementedError              # evaluate expression (helpers available as __vdm)
    def ensure_helpers(self): raise NotImplementedError        # (re)inject page_helpers.js + privacy css
    def surface(self): raise NotImplementedError               # {"w","h","dpr"}
    def locate(self, target): return self.js(f"__vdm.locate({json.dumps(target)})")
    def state(self): return self.js("__vdm.state()")
    # input
    def mouse_move(self, x, y): raise NotImplementedError
    def mouse_down(self, x, y): raise NotImplementedError
    def mouse_up(self, x, y): raise NotImplementedError
    def wheel(self, x, y, dx, dy): raise NotImplementedError
    def key(self, combo): raise NotImplementedError            # "Meta+K", "Enter", "t"
    def type_char(self, ch): raise NotImplementedError
    # page-semantics hooks used by the actor (web defaults via the injected helpers; desktop drivers override)
    def page_scrolls(self): return bool(self.js("document.scrollingElement.scrollHeight > innerHeight + 4"))
    def scroll_into_view(self, target): self.js(f"__vdm.scrollIntoView({json.dumps(target)})")
    def park_point(self, x, y): return self.js(f"__vdm.parkPoint({x},{y})")
    def ready_state(self): return self.js("document.readyState")
    def active_box(self): return self.js("__vdm.activeBox()")
    def enter_submits(self):
        return bool(self.js("(()=>{const f=document.activeElement&&document.activeElement.form;"
                            "return !!f && (f.method||'').toLowerCase()==='post'})()"))
    def nav_since(self, t):
        """Epoch of the first main-frame navigation after t, if the driver can observe it (else None)."""
        return None
    # audio (optional)
    def audio_start(self): return None
    def audio_pull(self, final=False): return None              # saves a segment file, returns path or None

    def write_meta(self, **kw):
        meta = {"driver": self.name, "warnings": self.warnings, **kw}
        (self.run / "run.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1))


HELPERS_JS = (Path(__file__).resolve().parent.parent / "page_helpers.js").read_text()

# CDP key table (shared by drivers that speak raw CDP)
KEYS = {
    "Enter": ("Enter", 13, "\r"), "Tab": ("Tab", 9, ""), "Escape": ("Escape", 27, ""), "Backspace": ("Backspace", 8, ""),
    "Delete": ("Delete", 46, ""), "ArrowUp": ("ArrowUp", 38, ""), "ArrowDown": ("ArrowDown", 40, ""),
    "ArrowLeft": ("ArrowLeft", 37, ""), "ArrowRight": ("ArrowRight", 39, ""), "Home": ("Home", 36, ""), "End": ("End", 35, ""),
    "PageUp": ("PageUp", 33, ""), "PageDown": ("PageDown", 34, ""), "Space": (" ", 32, " "), " ": (" ", 32, " "),
    "/": ("/", 191, "/"), ".": (".", 190, "."), ",": (",", 188, ","), "?": ("?", 191, "?"),
}
MODS = {"Alt": 1, "Control": 2, "Ctrl": 2, "Meta": 4, "Cmd": 4, "Command": 4, "Shift": 8}


def cdp_key_events(combo):
    """'Meta+Shift+P' -> list of Input.dispatchKeyEvent param dicts (down/up)."""
    parts = combo.split("+") if combo != "+" else ["+"]
    mods = sum(MODS.get(p, 0) for p in parts[:-1])
    k = parts[-1]
    if k in KEYS:
        key, vk, text = KEYS[k]
    elif len(k) == 1:
        key, vk, text = k, ord(k.upper()) if k.isalnum() else 0, k
    else:
        key, vk, text = k, 0, ""
    code = f"Key{k.upper()}" if len(k) == 1 and k.isalpha() else (f"Digit{k}" if k.isdigit() else key)
    if mods & ~8:  # with Ctrl/Meta/Alt no text is inserted
        text = ""
    down = {"type": "keyDown" if text else "rawKeyDown", "modifiers": mods, "key": key, "code": code,
            "windowsVirtualKeyCode": vk, "nativeVirtualKeyCode": vk}
    if text:
        down["text"] = text if not (mods & 8 and len(text) == 1) else text.upper()
    up = {"type": "keyUp", "modifiers": mods, "key": key, "code": code, "windowsVirtualKeyCode": vk, "nativeVirtualKeyCode": vk}
    return [down, up]
