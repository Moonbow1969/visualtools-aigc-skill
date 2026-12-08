"""Playwright driver: its own Chromium (headless by default), CDP screencast at full device-pixel resolution.

Login is mandatory: by default the context gets the user's own Chrome cookies (read through the explicit OpenCLI
profile, httpOnly included) and the real Chrome user agent — in memory only. Fallback for sites whose sessions don't
survive the move: a *demo profile* (persistent user-data-dir under ~/.visual-demo/profiles/<name>) the USER signed
into by hand (`demo_run.py login`). The agent never types passwords.
"""
import base64, json, time
from pathlib import Path
from .base import Driver, HELPERS_JS

PROFILES = Path.home() / ".visual-demo" / "profiles"


class PlaywrightDriver(Driver):
    name = "playwright"
    move_hz = 60

    def start(self, url):
        from playwright.sync_api import sync_playwright
        vp = self.cfg.get("viewport", {})
        self.W, self.H, self.DSF = int(vp.get("width", 1440)), int(vp.get("height", 900)), float(vp.get("dpr", 2))
        args = [f"--force-device-scale-factor={self.DSF}",  # without this, headless screencast ignores DSF (measured)
                "--autoplay-policy=no-user-gesture-required", "--hide-scrollbars"]
        pw_cfg = self.cfg.get("playwright", {})
        self.pw = sync_playwright().start()
        ctx_kw = dict(viewport={"width": self.W, "height": self.H}, device_scale_factor=self.DSF,
                      locale=self.cfg.get("locale", "en-US"), color_scheme=self.cfg.get("color_scheme", "light"))
        headless = not pw_cfg.get("headed", False)
        if pw_cfg.get("profile"):
            ud = PROFILES / pw_cfg["profile"]
            if not ud.exists():
                raise SystemExit(f"demo profile {ud} missing — run `demo_run.py login --profile {pw_cfg['profile']} --url ...` and let the user sign in")
            self.ctx = self.pw.chromium.launch_persistent_context(str(ud), headless=headless, args=args,
                                                                 channel=pw_cfg.get("channel"), **ctx_kw)
            self.browser = None
        else:
            # login is mandatory: the user's own Chrome cookies + UA, in memory only (never a stored state file)
            from ..chrome_login import cookies_from_chrome
            cookies, ua = cookies_from_chrome(self.cfg)
            if ua:
                ctx_kw["user_agent"] = ua
            self.browser = self.pw.chromium.launch(headless=headless, args=args, channel=pw_cfg.get("channel"))
            self.ctx = self.browser.new_context(**ctx_kw)
            if cookies:
                self.ctx.add_cookies(cookies)
            self.login_source = f"user Chrome cookies via OpenCLI ({len(cookies)} cookies, values not stored)"
            del cookies
        priv = json.dumps(self.cfg.get("privacy", {}).get("blur", []))
        # document-start injection: helpers (audio hook early) + privacy CSS as soon as the DOM exists
        self.ctx.add_init_script(HELPERS_JS + f"\n;(()=>{{const s={priv};const ap=()=>window.__vdm.privacy(s);"
                                 "if(document.documentElement)ap();document.addEventListener('DOMContentLoaded',ap);}})();")
        self.page = self.ctx.pages[0] if self.ctx.pages else self.ctx.new_page()
        import time as _t
        self._navs = []
        self.page.on("framenavigated", lambda fr: self._navs.append((_t.time(), fr.url)) if fr == self.page.main_frame else None)
        self.cdp = self.ctx.new_cdp_session(self.page)
        self.frames, self._cap = [], False
        self.cdp.on("Page.screencastFrame", self._on_frame)
        if url:
            self.goto(url)

    def _on_frame(self, ev):
        if self._cap:
            n = len(self.frames)
            name = f"{n:06d}.jpg"
            (self.run / "frames" / name).write_bytes(base64.b64decode(ev["data"]))
            self.frames.append({"t": ev["metadata"]["timestamp"], "f": name})
        try:
            self.cdp.send("Page.screencastFrameAck", {"sessionId": ev["sessionId"]})
        except Exception:
            pass

    def capture_start(self):
        self._cap = True
        self.cdp.send("Page.startScreencast", {"format": "jpeg", "quality": int(self.cfg.get("jpeg_quality", 90)),
                                               "maxWidth": int(self.W * self.DSF), "maxHeight": int(self.H * self.DSF)})

    def capture_stop(self):
        self.sleep(0.3)
        self.cdp.send("Page.stopScreencast")
        self._cap = False
        with open(self.run / "frames.jsonl", "w") as f:
            for fr in self.frames:
                f.write(json.dumps(fr) + "\n")
        return len(self.frames)

    def sleep(self, sec):
        if sec > 0:
            self.page.wait_for_timeout(sec * 1000)  # pumps screencast events (time.sleep would starve them)

    def goto(self, url):
        try:
            self.page.goto(url, wait_until=self.cfg.get("wait_until", "load"), timeout=25000)
        except Exception as e:   # marketing sites often never fire `load` (trackers, long-polls): go on if the DOM is up
            if "Timeout" not in str(e) or self.page.evaluate("document.readyState") == "loading":
                raise
            self.warnings.append(f"load event timed out on {url}; continued with DOM ready")
        self.ensure_helpers()

    def js(self, expr):
        return self.page.evaluate(f"(async()=>{{return await ({expr});}})()")

    def ensure_helpers(self):
        if not self.page.evaluate("!!(window.__vdm && window.__vdm.v===3)"):
            self.page.evaluate(HELPERS_JS)
        self.page.evaluate(f"window.__vdm.privacy({json.dumps(self.cfg.get('privacy', {}).get('blur', []))})")

    def surface(self):
        return {"w": self.W, "h": self.H, "dpr": self.DSF}

    def nav_since(self, t):
        hits = [ts for ts, _ in self._navs if ts > t]
        return min(hits) if hits else None

    def mouse_move(self, x, y): self.page.mouse.move(x, y)
    def mouse_down(self, x, y): self.page.mouse.down()
    def mouse_up(self, x, y): self.page.mouse.up()
    def wheel(self, x, y, dx, dy): self.page.mouse.wheel(dx, dy)
    def key(self, combo): self.page.keyboard.press(combo.replace("Cmd", "Meta").replace("Ctrl", "Control"))
    def type_char(self, ch): self.page.keyboard.type(ch)

    def audio_start(self):
        return self.js("__vdm.audio.start()")

    def audio_pull(self, final=False):
        try:
            r = self.js(f"__vdm.audio.pull({'true' if final else 'false'})")
        except Exception as e:  # page navigated away mid-pull
            self.warnings.append(f"audio pull failed: {e}")
            return None
        return r

    def close(self):
        try:
            self.ctx.close()
            if self.browser:
                self.browser.close()
        finally:
            self.pw.stop()


def login(profile, url, channel=None):
    """Open a HEADED persistent profile so the user signs in by hand; closes when the user closes the window."""
    from playwright.sync_api import sync_playwright
    ud = PROFILES / profile
    ud.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(str(ud), headless=False, channel=channel,
                                                   viewport={"width": 1440, "height": 900})
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(url)
        print(f"Sign in by hand in the opened window, then close it. Profile: {ud}")
        try:
            page.wait_for_event("close", timeout=0)
        except Exception:
            pass
        ctx.close()
