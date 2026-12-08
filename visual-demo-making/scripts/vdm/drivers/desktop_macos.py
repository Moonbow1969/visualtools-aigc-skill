"""Desktop (macOS) driver: records and drives native apps on this Mac or on another Mac over SSH.

Division of labour (reuse first — 2026-11-08 survey, see references/prior-art.md):
  Peekaboo (openclaw/Peekaboo, MIT, Developer-ID signed; CLI + Peekaboo.app Bridge on ~/Library/Application Support/
  Peekaboo/bridge.sock, which holds its own TCC grants and works over SSH):
      app launch/switch, Hide Others / Show All and other menu actions (`menu click --path`), element lookup
      (`see --app X --ocr`: AX elements + Vision text), window move, dialog detection.
  VDMAgent.app (ours, scripts/vdm/desktop/): only what Peekaboo does not do for a tutorial recorder —
      ScreenCaptureKit recording at 30–60 fps with system audio and no length cap (Peekaboo `capture live` is an
      evidence sampler: ≤15 fps, ≤180 s, no audio), and raw CGEvent pointer/keys with ~ms latency (each Peekaboo
      command is a process + bridge round trip, 0.2–0.4 s over SSH, which would desync clicks from the video).
      Also: menu-bar item bboxes (Peekaboo `see --app menubar` needs a healthy AX tree) and an OCR fallback
      (`vdmctl ocr` on the newest recorded frame) for apps whose AX tree is broken.

Config (demo.yaml):
  driver: desktop-macos
  desktop:
    host: mac-host          # ssh host alias, or "local"   (also set up: mac-host-2)
    input: auto               # auto | ssh (vdmctl over SSH; needs sshd Accessibility) | agent (VDMAgent; needs its AX)
    app: Calculator           # app to activate (launched if needed); targets resolve inside it
    region: window            # window (front window + pad) | display | [x, y, w, h] in points; include y=0 when the
                              # demo uses menus (menus drop from the menu bar, outside a window-only region)
    pad: 28                   # points around the window when region = window
    fps: 30
    audio: false              # system audio via ScreenCaptureKit (app sounds), excludes the agent itself
    only_apps: [Calculator]   # default [app]: record ONLY these apps + the menu bar strip; wallpaper, desktop icons,
                              # widgets, status items and other apps are never captured ([] = whole screen)
    (excluded areas are black; agent build 4b3c329fb4de crashes if a background colour is set — see _begin_capture)
    hide_others: true         # <App> menu → Hide Others before recording, Show All afterwards (Peekaboo menu click)
    move_to: [x, y]           # optional: put the front window's top-left here (Peekaboo window move, else title-bar drag)
    grab: [dx, dy]            # title-bar point for the drag fallback, relative to the window's top-left
    setup:                    # before recording (not filmed): Peekaboo menu clicks / label clicks / keys
    teardown:                 # after recording (not filmed): e.g. [{menu: "File > Close"}, {dialog: "Delete"}]
      - {menu: "View > Basic"}
      - {key: Escape}
    ocr_langs: [en-US, zh-Hans]
Targets: text:Foo (Peekaboo AX elements, then OCR; exact, then contains) · ocr:Foo[@n] (OCR only) · label:Foo ·
  menu:View>Scientific (menu-bar path; earlier levels must be open) · window · xy:x,y[,w,h] (region coords).
Coordinates the actor sees = region-local points (surface); this driver adds the region origin for input.

macOS 26.7 on the mac-host (2026-11-08): AX returns the *application* element for everything inside ordinary app
windows (Calculator, Chrome, Finder; hit-tests too) for every client — our agent, Peekaboo ("AX tree incomplete"),
System Events. Menus, the Dock and extension-hosted views still resolve. Hence OCR fallback + title-bar drag.
"""
import json, os, queue, re, shlex, subprocess, threading, time
from pathlib import Path

from .base import Driver

SOCK = "~/.vdm/agent.sock"
RISKY_KEYS = {"meta+s", "meta+shift+s", "meta+backspace", "meta+delete", "meta+shift+backspace", "meta+shift+delete",
              "meta+alt+shift+backspace", "meta+p", "meta+enter", "meta+return"}


class DesktopMacDriver(Driver):
    name = "desktop-macos"
    move_hz = 60

    def __init__(self, cfg, run_dir):
        super().__init__(cfg, run_dir)
        self.dc = cfg.get("desktop", {})
        self.host = self.dc.get("host", "local")
        self.app = self.dc.get("app")
        self.ox = self.oy = 0.0
        self.W = self.H = 0
        self.dpr = 1
        self.offset = 0.0           # remote_epoch - local_epoch
        self._id = 0
        self._replies = {}
        self._cv = threading.Condition()
        self._last_up = (0.0, 0, 0)
        self._clicks = 1
        self.remote_out = None
        self.login_source = f"user's macOS desktop session on {self.host}"
        self.hid_others = False
        self.input_route = "ssh"

    # ---------- transport ----------
    def _open(self):
        boot = (f"open -g ~/.vdm/VDMAgent.app; for i in $(seq 1 40); do [ -S {SOCK} ] && break; sleep 0.2; done; "
                f"exec nc -U {SOCK}")
        cmd = ["bash", "-c", boot] if self.host == "local" else ["ssh", "-T", "-o", "ServerAliveInterval=15", self.host, boot]
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1)
        threading.Thread(target=self._reader, daemon=True).start()

    def _reader(self):
        for line in self.p.stdout:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            with self._cv:
                self._replies[r.get("id")] = r
                self._cv.notify_all()

    def call(self, op, timeout=15, **kw):
        with self._cv:
            self._id += 1
            i = self._id
        self.p.stdin.write(json.dumps({"op": op, "id": i, **kw}) + "\n")
        self.p.stdin.flush()
        t_end = time.time() + timeout
        with self._cv:
            while i not in self._replies:
                left = t_end - time.time()
                if left <= 0 or self.p.poll() is not None:
                    err = self.p.stderr.read() if self.p.poll() is not None else ""
                    raise RuntimeError(f"VDMAgent: no reply to {op} ({err.strip()[:300]})")
                self._cv.wait(left)
            return self._replies.pop(i)

    def send(self, op, **kw):
        """Fire-and-forget input. Route `ssh` (default when the SSH session is trusted for Accessibility — mac-host:
        sshd-keygen-wrapper holds Accessibility + PostEvent): `vdmctl serve`, so VDMAgent needs ONLY Screen Recording.
        Route `agent` (mac-host-2: SSH not trusted): VDMAgent's own CGEvent ops, which needs its Accessibility grant."""
        if self.input_route == "agent":
            self.p.stdin.write(json.dumps({"op": op, "noreply": True, **kw}) + "\n")
            self.p.stdin.flush()
            return
        self.cli.stdin.write(json.dumps({"op": op, "noreply": True, **kw}) + "\n")
        self.cli.stdin.flush()

    def ui_call(self, op, **kw):
        """Synchronous input/AX query on the active input route."""
        return self.call(op, **kw) if self.input_route == "agent" else self.cli_call(op, **kw)

    def _open_cli(self):
        cmd = ["bash", "-c", "exec ~/.vdm/vdmctl serve"] if self.host == "local" else ["ssh", "-T", self.host, "exec ~/.vdm/vdmctl serve"]
        self.cli = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)

    def cli_call(self, op, **kw):
        self.cli.stdin.write(json.dumps({"op": op, **kw}) + "\n")
        self.cli.stdin.flush()
        line = self.cli.stdout.readline()
        if not line:
            raise RuntimeError("vdmctl serve died")
        return json.loads(line)

    def pk(self, args, timeout=30):
        """Run one Peekaboo CLI command on the target through the Peekaboo.app Bridge → parsed JSON."""
        env = 'PATH=$HOME/.vdm/bin:/opt/homebrew/bin:/usr/local/bin:$PATH PEEKABOO_BRIDGE_SOCKET="$HOME/Library/Application Support/Peekaboo/bridge.sock"'
        cmd = f"{env} peekaboo {args} --json"
        full = ["bash", "-c", cmd] if self.host == "local" else ["ssh", *self.CM, self.host, cmd]
        try:
            r = subprocess.run(full, capture_output=True, text=True, timeout=timeout)
            j = json.loads(r.stdout)
        except Exception as e:
            return {"success": False, "error": {"message": f"peekaboo call failed: {e}"}}
        return j

    CM = ["-o", "ControlMaster=auto", "-o", "ControlPath=/tmp/vdm-cm-%h", "-o", "ControlPersist=300"]

    def _ssh(self, cmd, check=True):
        full = ["bash", "-c", cmd] if self.host == "local" else ["ssh", self.host, cmd]
        return subprocess.run(full, capture_output=True, text=True, check=check)

    # ---------- lifecycle ----------
    def start(self, url):
        if not self.app:
            raise SystemExit("desktop.app is required (the app the demo drives)")
        self._open()
        self._open_cli()
        perm = self.call("perm", timeout=20)
        route = self.dc.get("input", "auto")
        if route == "auto":
            route = "ssh" if self.cli_call("ping").get("ax") else "agent"
        self.input_route = route
        if route == "agent" and not perm.get("ax"):
            self.call("request_perm")
            raise SystemExit(f"{self.host}: the SSH session is not trusted for Accessibility, so input goes through "
                             "VDMAgent — the USER enables VDMAgent under Privacy & Security → Accessibility.")
        if not perm.get("screen"):
            self.call("request_perm")
            raise SystemExit(f"VDMAgent on {self.host} lacks Screen Recording. The USER enables VDMAgent in System "
                             "Settings → Privacy & Security → Screen & System Audio Recording. After a VDMAgent rebuild "
                             "the old row is stale (TCC pins the ad-hoc cdhash; toggling does not update it): remove "
                             "the row with −, run request_perm so it reappears, switch it on.")
        # clock offset (frames are stamped with the remote clock): best of 7 pings
        best = None
        for _ in range(7):
            t0 = time.time(); r = self.call("ping"); t1 = time.time()
            if best is None or t1 - t0 < best[0]:
                best = (t1 - t0, r["t"] - (t0 + t1) / 2)
        self.offset = best[1]
        self.rtt = best[0]
        q = shlex.quote(self.app)
        r = self.pk(f"app launch {q} --foreground --wait-for-window")   # verifies a running app or cold-launches it
        if not r.get("success"):
            raise SystemExit(f"could not launch {self.app}: {(r.get('error') or {}).get('message', '')[:200]}")
        sw = self.pk(f"app switch --to {q} --foreground")
        if not sw.get("success"):   # never fall through to app-menu shortcuts aimed at whatever else is in front
            raise SystemExit(f"could not bring {self.app} to the front: {(sw.get('error') or {}).get('message', '')[:200]}")
        time.sleep(0.8)
        for st in self.dc.get("setup", []):   # reset app state before recording (not filmed)
            if "menu" in st:                   # Peekaboo semantic menu click, e.g. "View > Basic"; misses are fine
                r = self.pk(f"menu click --app {q} --path {shlex.quote(st['menu'])}")
                if not r.get("success") and not st.get("optional", True):
                    raise SystemExit(f"setup menu failed: {st['menu']}")
            elif "click" in st:                # Peekaboo semantic click by label (needs a healthy AX tree)
                r = self.pk(f"click {shlex.quote(st['click'])} --app {q} --foreground")
                if not r.get("success") and not st.get("optional", True):
                    raise SystemExit(f"setup click failed: {st['click']}")
            elif "key" in st:
                self.send("key", combo=st["key"])
            time.sleep(float(st.get("wait", 0.3)))
        if self.dc.get("move_to"):
            x, y = self.dc["move_to"]
            cur = self._front_window()
            if cur and abs(cur["x"] - x) <= 3 and abs(cur["y"] - y) <= 3:
                pass
            elif (mv := self.pk(f"window move --app {q} --x {x} --y {y}")) and not mv.get("success"):
                self._drag_window(x, y)   # AX can't move windows on a broken tree → drag the title bar like a person
        if self.dc.get("hide_others", True):
            h = self.pk(f"menu click --app {q} --path {shlex.quote(self.app + ' > Hide Others')}")
            if h.get("success"):
                self.hid_others = True
            else:
                self.warnings.append(f"Hide Others failed: {(h.get('error') or {}).get('message', '')[:100]}")
            time.sleep(0.6)
        self._set_region()
        self._begin_capture()

    def _drag_window(self, x, y):
        b = self._front_window()
        if not b:
            return
        dx, dy = self.dc.get("grab", [b["width"] / 2, 12])
        sx, sy = b["x"] + dx, b["y"] + dy
        ex, ey = x + dx, y + dy
        self.send("move", x=sx, y=sy); time.sleep(0.1)
        self.send("down", x=sx, y=sy, count=1); time.sleep(0.15)
        for i in range(1, 25):
            self.send("move", x=sx + (ex - sx) * i / 24, y=sy + (ey - sy) * i / 24); time.sleep(0.015)
        self.send("up", x=ex, y=ey, count=1)
        time.sleep(0.5)
        nb = self._front_window()
        if nb and (abs(nb["x"] - x) > 3 or abs(nb["y"] - y) > 3):
            self.warnings.append(f"window drag landed at {nb['x']},{nb['y']} (wanted {x},{y}; menu bar / screen edge clamps)")

    def _front_window(self):
        r = self.pk(f"window list --app {shlex.quote(self.app)}")
        wins = ((r.get("data") or {}).get("windows") or []) if r.get("success") else []
        bs = [w.get("bounds") for w in wins if isinstance(w.get("bounds"), dict) and w["bounds"].get("width", 0) > 50]
        if bs:
            b = bs[0]
            return {"x": b["x"], "y": b["y"], "width": b["width"], "height": b["height"]}
        ws = [w for w in self.call("windows", app=self.app).get("windows", []) if w.get("layer") == 0 and w["w"] > 50]
        if not ws:
            return None
        w = max(ws, key=lambda w: w["w"] * w["h"])
        return {"x": w["x"], "y": w["y"], "width": w["w"], "height": w["h"]}

    def _set_region(self):
        scr = self.call("screen")
        SW, SH = scr["w"], scr["h"]
        self.dpr = scr.get("dpr", 1)
        reg = self.dc.get("region", "window")
        if reg == "display":
            x, y, w, h = 0, 0, SW, SH
        elif isinstance(reg, (list, tuple)):
            x, y, w, h = reg
        else:
            b = self._front_window()
            if not b:
                raise SystemExit(f"{self.app}: no window found for region=window")
            pad = float(self.dc.get("pad", 28))
            x, y = max(0, b["x"] - pad), max(0, b["y"] - pad)
            w, h = min(SW, b["x"] + b["width"] + pad) - x, min(SH, b["y"] + b["height"] + pad) - y
        # even pixel sizes for the encoder
        w, h = int(w) // 2 * 2, int(h) // 2 * 2
        self.ox, self.oy, self.W, self.H = float(x), float(y), w, h

    def close(self):
        try:
            self.teardown()
            if self.hid_others and not getattr(self, "_restored", False) and self.dc.get("restore_others", True):
                self.show_all()
            if getattr(self, "remote_out", None) and not getattr(self, "cap_result", None):
                self.call("cap_stop", timeout=30)
                self._ssh(f"rm -rf {self.remote_out}", check=False)
            if getattr(self, "cli", None):
                self.cli.stdin.close()
            self.p.stdin.close()
            self.p.wait(timeout=5)
        except Exception:
            try:
                self.p.kill()
            except Exception:
                pass

    def teardown(self):
        """Not filmed: close the scratch document etc. (desktop.teardown: [{menu: "File > Close"},
        {dialog: "Delete"}, {key: ...}]). Discarding OUR scratch document is the point here, so the side-effect guard
        that protects filmed clicks does not apply; never use teardown on the user's own documents."""
        if getattr(self, "_torn", False):
            return
        self._torn = True
        q = shlex.quote(self.app)
        for st in self.dc.get("teardown", []):
            if "menu" in st:
                r = self.pk(f"menu click --app {q} --path {shlex.quote(st['menu'])}")
            elif "dialog" in st:
                btn = shlex.quote(st["dialog"])
                r = self.pk(f"dialog click --app {q} --button {btn}")
                hint = ((r.get("error") or {}).get("hint") or "")
                m = re.search(r"Candidate window IDs: ([\d, ]+)", hint)
                if not r.get("success") and m:      # several sheets → address each by window id
                    for wid in [x.strip() for x in m.group(1).split(",") if x.strip()]:
                        r = self.pk(f"dialog click --app {q} --window-id {wid} --button {btn}")
                        time.sleep(0.6)
                if not r.get("success") and "accepted" in ((r.get("error") or {}).get("message") or ""):
                    r = {"success": True}          # AXPress accepted, the sheet just closed before Peekaboo re-read it
            elif "key" in st:
                self.send("key", combo=st["key"]); r = {"success": True}
            else:
                continue
            if not r.get("success") and not st.get("optional", False):
                self.warnings.append(f"teardown {st}: {(r.get('error') or {}).get('message', '')[:100]}")
            time.sleep(float(st.get("wait", 0.8)))

    def show_all(self):
        """Undo Hide Others (called after capture / on close)."""
        self._restored = True
        r = self.pk(f"menu click --app {shlex.quote(self.app)} --path {shlex.quote(self.app + ' > Show All')}")
        if not r.get("success"):
            self.warnings.append(f"Show All failed: {(r.get('error') or {}).get('message', '')[:120]}")

    # ---------- capture ----------
    def _begin_capture(self):
        name = re.sub(r"[^A-Za-z0-9_.-]", "_", self.run.name) + f"-{int(time.time())}"
        self.remote_out = f"~/.vdm/runs/{name}"
        r = self.call("cap_start", timeout=20, out=self.remote_out, fps=int(self.dc.get("fps", 30)),
                      rect=[self.ox, self.oy, float(self.W), float(self.H)], audio=bool(self.dc.get("audio", False)),
                      quality=float(self.dc.get("quality", 0.9)),
                      only_apps=self.dc.get("only_apps", [self.app]))
        # NOT sending `background`: the deployed agent (build 4b3c329fb4de) crashes in SCStream init when
        # backgroundColor is set (CGColor assigned to an assign-property is released → CFRetain trap). Excluded areas
        # are black instead. Fix (keep a strong ref to the CGColor in Recorder) on the next unavoidable agent rebuild.
        if not r.get("ok"):
            raise SystemExit(f"capture failed to start: {r.get('error')}")
        self.cap_info = r
        self.t_mark = None

    def capture_start(self):
        self.t_mark = time.time()        # frames before this are setup/rehearsal and are dropped
        self._poll_stop = threading.Event()
        threading.Thread(target=self._poll_windows, daemon=True).start()

    def _poll_windows(self):
        """windows.jsonl: the app's window/menu rects (region coords) over time, 5 Hz, only when they change.
        compose --style desktop keys out black ONLY outside these rects, so black app content (a 3D canvas, a video,
        a terminal) stays opaque."""
        cmd = ["bash", "-c", "exec ~/.vdm/vdmctl serve"] if self.host == "local" else ["ssh", "-T", *self.CM, self.host, "exec ~/.vdm/vdmctl serve"]
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)
        last = None
        with open(self.run / "windows.jsonl", "w") as f:
            while not self._poll_stop.is_set():
                try:
                    p.stdin.write(json.dumps({"op": "windows", "app": self.app}) + "\n"); p.stdin.flush()
                    ws = json.loads(p.stdout.readline()).get("windows", [])
                except Exception:
                    break
                t = time.time()
                rects = sorted([[round(w["x"] - self.ox, 1), round(w["y"] - self.oy, 1), w["w"], w["h"]]
                                for w in ws if w["w"] > 4 and w["h"] > 4])
                if rects != last:
                    f.write(json.dumps({"t": round(t, 4), "rects": rects}) + "\n"); f.flush()
                    last = rects
                self._poll_stop.wait(0.2)
        try:
            p.stdin.close(); p.wait(timeout=3)
        except Exception:
            p.kill()

    def capture_stop(self):
        if not self.remote_out:
            return 0
        r = self.call("cap_stop", timeout=30)
        if getattr(self, "_poll_stop", None):
            self._poll_stop.set()
        self.teardown()
        if self.hid_others and self.dc.get("restore_others", True):
            self.show_all()
        src = self.remote_out if self.host == "local" else f"{self.host}:{self.remote_out}"
        tmp = self.run / "_remote"
        tmp.mkdir(exist_ok=True)
        if self.host == "local":
            subprocess.run(["rsync", "-a", os.path.expanduser(self.remote_out) + "/", str(tmp) + "/"], check=True)
        else:
            subprocess.run(["rsync", "-a", "-e", "ssh", src + "/", str(tmp) + "/"], check=True)
        # frames: remote clock → local clock
        n = 0
        recs = [json.loads(l) for l in open(tmp / "frames.jsonl") if l.strip()]
        for rec in recs:
            rec["t"] = rec["t"] - self.offset
        if self.t_mark is None:          # rehearsal: nothing to keep
            recs = []
        else:   # keep the last frame before the mark (the screen at t_mark) re-stamped to t_mark, then everything after
            before = [r for r in recs if r["t"] < self.t_mark]
            recs = ([{**before[-1], "t": self.t_mark}] if before else []) + [r for r in recs if r["t"] >= self.t_mark]
        with open(self.run / "frames.jsonl", "w") as fo:
            for rec in recs:
                if not (tmp / "frames" / rec["f"]).exists():
                    continue
                os.replace(tmp / "frames" / rec["f"], self.run / "frames" / rec["f"])
                rec["t"] = round(rec["t"], 4)
                fo.write(json.dumps(rec) + "\n")
                n += 1
        if (tmp / "audio.caf").exists() and (tmp / "audio.json").exists():
            a = json.loads((tmp / "audio.json").read_text())
            t0 = a["t0"] - self.offset
            if self.t_mark and t0 < self.t_mark:   # trim setup audio
                trimmed = tmp / "audio_trim.caf"
                subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{self.t_mark - t0:.3f}", "-i", str(tmp / "audio.caf"),
                                "-c:a", "pcm_f32le", str(trimmed)], check=True)
                os.replace(trimmed, tmp / "audio.caf")
                t0 = self.t_mark
            name = f"seg-{int(t0 * 1000)}.caf"
            os.replace(tmp / "audio.caf", self.run / "audio" / name)
            with open(self.run / "audio.jsonl", "w") as f:
                f.write(json.dumps({"file": name, "t0": t0, "report": {"source": "ScreenCaptureKit system audio"}}) + "\n")
        for p in sorted(tmp.rglob("*"), reverse=True):
            p.unlink() if p.is_file() else p.rmdir()
        tmp.rmdir()
        self._ssh(f"rm -rf {self.remote_out}", check=False)   # name is sanitised ([A-Za-z0-9_.-])
        self.cap_result = {**r, "clock_offset_s": round(self.offset, 4), "rtt_ms": round(self.rtt * 1000, 1)}
        if r.get("error"):
            self.warnings.append(f"capture error: {r['error']}")
        return n

    def write_meta(self, **kw):
        super().write_meta(**kw, host=self.host, app=self.app, region=[self.ox, self.oy, self.W, self.H],
                           capture=getattr(self, "cap_result", None))

    # ---------- surface / page semantics ----------
    def surface(self):
        return {"w": self.W, "h": self.H, "dpr": self.dpr}

    def state(self):
        return {"url": f"app://{self.app}", "sy": 0}

    def goto(self, url):
        raise RuntimeError("goto is not available on the desktop driver (use click/key/menu steps)")

    def js(self, expr):
        raise RuntimeError("js is not available on the desktop driver; use wait {target: ...} or AX targets")

    def ensure_helpers(self):
        pass

    def page_scrolls(self):
        return False

    def scroll_into_view(self, target):
        pass

    def park_point(self, x, y):
        return None

    def ready_state(self):
        return "complete"

    def active_box(self):
        f = self.ui_call("focused", app=self.app).get("hit")
        return self._to_local(f["bbox"]) if f and f.get("bbox") else None

    def enter_submits(self):
        # Return in a sheet/dialog presses its default button (Save / Delete / Replace...) → treat as a side effect.
        d = self.pk(f"dialog list --app {shlex.quote(self.app)}")
        if d.get("success") and ((d.get("data") or {}).get("buttons") or (d.get("data") or {}).get("elements")):
            return True
        ws = [w for w in self.call("windows", app=self.app).get("windows", []) if w.get("layer") == 0 and w["w"] > 50]
        return len(ws) > 1     # a second, smaller window of the app (sheet/alert) when AX can't tell

    # ---------- locate ----------
    def _to_local(self, b):
        return {"x": b["x"] - self.ox, "y": b["y"] - self.oy, "width": b["width"], "height": b["height"]}

    def locate(self, target):
        t = target.strip()
        if t.startswith("xy:"):
            v = [float(x) for x in t[3:].split(",")]
            b = {"x": v[0] - (v[2] / 2 if len(v) > 2 else 4), "y": v[1] - (v[3] / 2 if len(v) > 3 else 4),
                 "width": v[2] if len(v) > 2 else 8, "height": v[3] if len(v) > 3 else 8}
            return {"found": True, "inView": True, "bbox": b, "text": t, "aria": ""}
        if t in ("window", "window:"):
            b = self._front_window()
            return {"found": bool(b), "inView": True, "bbox": self._to_local(b) if b else None, "text": self.app, "aria": ""}
        if t.startswith("ocr:"):
            return self._ocr_locate(t[4:])
        if t.startswith("css:"):
            raise RuntimeError("css: targets are web-only; use text:/label:/menu:/ocr: on the desktop")
        if t.startswith("menu:"):        # menu-bar bboxes (AX menus resolve even on a broken window tree)
            r = self.ui_call("find", app=self.app, query=t, limit=1)
            h = r.get("hit")
            if not h or not h.get("bbox"):
                return {"found": False, "error": r.get("error") or r.get("missing")}
            return {"found": True, "inView": True, "bbox": self._to_local(h["bbox"]), "text": h.get("title", ""),
                    "aria": h.get("desc", ""), "role": h.get("role"), "isSubmit": False}
        q = t.split(":", 1)[1] if ":" in t else t
        hit = self._pk_find(q, label_only=t.startswith("label:"))
        if hit:
            return hit
        if t.startswith(("text:", "label:")):
            return self._ocr_locate(q)
        return {"found": False, "error": f"not found: {t}"}

    def _pk_find(self, q, label_only=False):
        idx = 1
        m = re.match(r"^(.*)@(\d+)$", q)
        if m:
            q, idx = m.group(1), int(m.group(2))
        if getattr(self, "_pk_broken", None):      # AX tree known-broken for this app this run → straight to OCR
            return None
        r = self.pk(f"see --app {shlex.quote(self.app)} --ocr")
        if not r.get("success"):
            msg = (r.get("error") or {}).get("message", "")
            if "incomplete" in msg or "not found" in msg:
                self._pk_broken = msg[:160]
                self.warnings.append(f"Peekaboo see unusable for {self.app} ({msg[:90]}) → OCR targets")
            return None
        want = q.strip().casefold()
        fields = ("label",) if label_only else ("label", "title", "value", "identifier", "description")
        els = [e for e in (r.get("data") or {}).get("ui_elements") or [] if e.get("bounds")]
        def txt(e):
            return [str(e.get(f) or "").strip().casefold() for f in fields]
        hits = [e for e in els if want in txt(e)] or [e for e in els if any(want and want in v for v in txt(e))]
        hits.sort(key=lambda e: (not e.get("is_actionable", True), round(e["bounds"]["y"] / 6), e["bounds"]["x"]))
        if len(hits) < idx:
            return None
        e = hits[idx - 1]
        b = self._to_local(e["bounds"])
        inview = b["x"] >= -2 and b["y"] >= -2 and b["x"] + b["width"] <= self.W + 2 and b["y"] + b["height"] <= self.H + 2
        return {"found": True, "inView": inview, "bbox": b, "text": e.get("label") or e.get("title") or "",
                "aria": e.get("description") or "", "role": e.get("role"), "via": "peekaboo", "isSubmit": False}

    def _ocr_locate(self, q):
        idx = 1
        m = re.match(r"^(.*)@(\d+)$", q)
        if m:
            q, idx = m.group(1), int(m.group(2))
        want = q.strip().casefold()
        scale = float(self.cap_info.get("pointPixelScale", 1)) * float(self.dc.get("scale", 1))
        crop = None
        ws = [w for w in self.call("windows", app=self.app).get("windows", []) if w.get("layer") == 0 and w["w"] > 50]
        if ws:   # restrict OCR to the app window (Vision finds nothing for a small window on a busy wallpaper)
            w = max(ws, key=lambda w: w["w"] * w["h"])
            crop = [w["x"] - self.ox, w["y"] - self.oy, w["w"], w["h"]]
        r = self.cli_call("ocr", dir=self.remote_out, scale=scale, crop=crop,
                          langs=self.dc.get("ocr_langs", ["en-US", "zh-Hans"]))
        if not r.get("ok"):
            return {"found": False, "error": r.get("error")}
        self._last_ocr = r["items"]
        cands = []
        for it in r["items"]:
            cands.append((it["text"], it["bbox"]))
            cands += [(w["text"], w["bbox"]) for w in it.get("words", [])]
        norm = lambda s: re.sub(r"\s+", " ", s.strip().casefold())
        # exact (case-sensitive) → case-insensitive → contains; single glyphs need case ("X" ≠ the ⌫ key read as "x")
        hits = ([c for c in cands if c[0].strip() == q.strip()] or [c for c in cands if norm(c[0]) == want]
                or [c for c in cands if want and len(want) > 1 and want in norm(c[0])])
        # same box can appear as line and word: dedupe, then order top→bottom, left→right
        seen, uniq = set(), []
        for txt, b in hits:
            k = (round(b["x"]), round(b["y"]))
            if k not in seen:
                seen.add(k); uniq.append((txt, b))
        uniq.sort(key=lambda c: (round(c[1]["y"] / 6), c[1]["x"]))
        if len(uniq) < idx:
            return {"found": False, "count": len(uniq), "error": f"OCR: {q!r} not on screen"}
        txt, b = uniq[idx - 1]
        pad = 6   # OCR boxes hug the glyphs; give the camera / highlight some air
        b = {"x": b["x"] - pad, "y": b["y"] - pad, "width": b["width"] + 2 * pad, "height": b["height"] + 2 * pad}
        return {"found": True, "inView": True, "bbox": b, "text": txt, "aria": "", "count": len(uniq), "via": "ocr", "isSubmit": False}

    def inspect_items(self):
        """Targets available now (for `demo_run.py inspect`): Peekaboo elements if the AX tree works, plus OCR text."""
        out = []
        r = self.pk(f"see --app {shlex.quote(self.app)} --ocr")
        for e in ((r.get("data") or {}).get("ui_elements") or []) if r.get("success") else []:
            b = e.get("bounds") or {}
            if b:
                lb = self._to_local(b)
                out.append({"x": round(lb["x"]), "y": round(lb["y"]), "w": round(lb["width"]), "h": round(lb["height"]),
                            "via": "peekaboo", "target": f"text:{e.get('label') or e.get('title') or ''}  [{e.get('role')}]"})
        if not r.get("success"):
            print("peekaboo see:", (r.get("error") or {}).get("message", "")[:120])
        loc = self._ocr_locate("\u0000__list__")   # populates self._last_ocr
        for it in getattr(self, "_last_ocr", []):
            b = it["bbox"]
            out.append({"x": round(b["x"]), "y": round(b["y"]), "w": round(b["width"]), "h": round(b["height"]),
                        "via": "ocr", "target": f"ocr:{it['text']}"})
        return sorted(out, key=lambda e: (e["y"], e["x"]))

    # ---------- input (region-local → global) ----------
    def _g(self, x, y):
        return self.ox + x, self.oy + y

    def mouse_move(self, x, y):
        gx, gy = self._g(x, y)
        self.send("move", x=gx, y=gy)

    def mouse_down(self, x, y):
        gx, gy = self._g(x, y)
        t, lx, ly = self._last_up
        self._clicks = self._clicks + 1 if (time.time() - t < 0.45 and abs(lx - gx) < 5 and abs(ly - gy) < 5) else 1
        self.send("down", x=gx, y=gy, count=self._clicks)

    def mouse_up(self, x, y):
        gx, gy = self._g(x, y)
        self.send("up", x=gx, y=gy, count=self._clicks)
        self._last_up = (time.time(), gx, gy)

    def wheel(self, x, y, dx, dy):
        gx, gy = self._g(x, y)
        self.send("scroll", x=gx, y=gy, dx=dx, dy=dy)

    def key(self, combo):
        if combo.lower().replace("cmd", "meta").replace("command", "meta") in RISKY_KEYS and not self.cfg.get("allow_side_effects"):
            from ..actor import SafetyStop
            raise SafetyStop(f"refused key {combo}: save/delete/print shortcut (side effect) — needs allow_side_effects")
        r = self.ui_call("key", combo=combo)
        if not r.get("ok"):
            raise RuntimeError(f"key {combo}: {r.get('error')}")

    def type_char(self, ch):
        self.send("type", text=ch)
