"""OpenCLI driver: the user's real Chrome through the logged-in Browser Bridge profile (explicit --profile, named
session). Capture = Page.captureScreenshot polling (startScreencast and addScriptToEvaluateOnNewDocument are NOT in
the extension's CDP allowlist; measured 2026-11-07: 1440x900@2x ≈ 20 fps, @1x ≈ 28 fps). Input = Input.dispatch*.
Helpers are injected after each load, so frames between a navigation and injection are marked not-ready and the
compositor holds the previous frame (privacy blur can't leak)."""
import json, subprocess, threading, time, queue
from pathlib import Path
from .base import Driver, HELPERS_JS, cdp_key_events

BRIDGE = Path(__file__).resolve().parent / "oc_bridge.mjs"


class OpenCLIDriver(Driver):
    name = "opencli"
    move_hz = 25   # each CDP call round-trips through the daemon (~30-40 ms)

    def start(self, url):
        oc = self.cfg.get("opencli", {})
        self.profile, self.session = oc.get("profile"), oc.get("session")
        if not self.profile or not self.session:
            raise SystemExit("opencli driver needs opencli.profile (explicit, logged-in) and opencli.session")
        vp = self.cfg.get("viewport", {})
        self.W, self.H, self.DSF = int(vp.get("width", 1440)), int(vp.get("height", 900)), float(vp.get("dpr", 2))
        # open/bind the session tab via the CLI (explicit profile on every call)
        subprocess.run(["opencli", "--profile", self.profile, "browser", self.session, "--window",
                        oc.get("window", "background"), "open", url or "about:blank"], check=True, capture_output=True)
        self.proc = subprocess.Popen(["node", str(BRIDGE), "--profile", self.profile, "--session", self.session,
                                      "--frames", str(self.run / "frames"), "--window", oc.get("window", "background"),
                                      "--quality", str(self.cfg.get("jpeg_quality", 88))],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
        self._id, self._lock, self._waiters = 0, threading.Lock(), {}
        self._ready = queue.Queue()
        threading.Thread(target=self._reader, daemon=True).start()
        if self._ready.get(timeout=30) != "ready":
            raise SystemExit("oc_bridge failed to start")
        self.zoom = 1.0
        self._emulate()
        self.ensure_helpers()

    def _reader(self):
        for line in self.proc.stdout:
            try:
                m = json.loads(line)
            except Exception:
                continue
            if m.get("id") == 0:
                self._ready.put(m.get("result"))
                continue
            q = self._waiters.pop(m["id"], None)
            if q:
                q.put(m)

    def _call(self, op, timeout=90, **kw):
        with self._lock:
            self._id += 1
            i = self._id
            q = self._waiters[i] = queue.Queue()
            self.proc.stdin.write(json.dumps({"id": i, "op": op, **kw}) + "\n")
            self.proc.stdin.flush()
        m = q.get(timeout=timeout)
        if not m["ok"]:
            raise RuntimeError(f"{op}: {m['error']}")
        return m.get("result")

    def cdp(self, method, params=None):
        return self._call("cdp", method=method, params=params or {})

    def capture_start(self): self._call("capture_start")
    def capture_stop(self): return self._call("capture_stop", timeout=120)

    def goto(self, url):
        self._call("goto", url=url, timeout=120)
        self.ensure_helpers()

    def js(self, expr):
        r = self._call("eval", js=f"(async()=>{{const __r = await ({expr}); return JSON.stringify(__r === undefined ? null : __r);}})()")
        return json.loads(r) if isinstance(r, str) else r

    def ensure_helpers(self):
        for _ in range(40):  # wait for a document to exist after navigation
            try:
                if self._call("eval", js="document.readyState") in ("interactive", "complete"):
                    break
            except Exception:
                pass
            time.sleep(0.15)
        if not self.js("!!(window.__vdm && window.__vdm.v===3)"):
            self._call("eval", js=HELPERS_JS + "\n;true")
        self._fix_zoom()
        self.js(f"window.__vdm.privacy({json.dumps(self.cfg.get('privacy', {}).get('blur', []))})")

    def _emulate(self):
        z = self.zoom
        self.cdp("Emulation.setDeviceMetricsOverride", {"width": round(self.W * z), "height": round(self.H * z),
                                                        "deviceScaleFactor": self.DSF / z, "mobile": False})

    def _fix_zoom(self):
        """The user's Chrome may keep a per-site zoom (github.com at 150% measured 2026-11-07): CSS viewport shrinks
        and every bbox is in a different space. Re-emulate so the CSS viewport is exactly W x H again."""
        for _ in range(3):
            st = self.js("({w: innerWidth, h: innerHeight})")
            if not st or abs(st["w"] - self.W) <= 2:
                return
            self.zoom = self.zoom * self.W / st["w"]
            self._emulate()
            time.sleep(0.25)
        self.warnings.append(f"could not normalise page zoom (innerWidth {st['w']} != {self.W})")

    def surface(self):
        try:
            st = self.js("({w: innerWidth, h: innerHeight, dpr: devicePixelRatio})")
            return {"w": st["w"], "h": st["h"], "dpr": st["dpr"], "zoom": round(self.zoom, 3)}
        except Exception:
            return {"w": self.W, "h": self.H, "dpr": self.DSF}

    def _mouse(self, typ, x, y, **kw):
        self.cdp("Input.dispatchMouseEvent", {"type": typ, "x": x, "y": y, **kw})

    def mouse_move(self, x, y): self._mouse("mouseMoved", x, y)
    def mouse_down(self, x, y): self._mouse("mousePressed", x, y, button="left", clickCount=1)
    def mouse_up(self, x, y): self._mouse("mouseReleased", x, y, button="left", clickCount=1)
    def wheel(self, x, y, dx, dy): self._mouse("mouseWheel", x, y, deltaX=dx, deltaY=dy)

    def key(self, combo):
        for ev in cdp_key_events(combo):
            self.cdp("Input.dispatchKeyEvent", ev)

    def type_char(self, ch):
        if ch.isascii() and ch.isprintable():
            for ev in cdp_key_events(ch if ch != " " else "Space"):
                self.cdp("Input.dispatchKeyEvent", ev)
        else:
            self.cdp("Input.insertText", {"text": ch})

    def audio_start(self):
        return self.js("__vdm.audio.start()")

    def audio_pull(self, final=False):
        try:
            return self.js(f"__vdm.audio.pull({'true' if final else 'false'})")
        except Exception as e:
            self.warnings.append(f"audio pull failed: {e}")
            return None

    def close(self):
        try:
            self.cdp("Emulation.clearDeviceMetricsOverride", {})
        except Exception:
            pass
        try:
            self._call("quit", timeout=5)
        except Exception:
            pass
        self.proc.terminate()
        subprocess.run(["opencli", "--profile", self.profile, "browser", self.session, "unbind"], capture_output=True)
