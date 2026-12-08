"""Driver-agnostic demo actor: executes demo steps with tutorial-grade motion and logs every event.

Event log (events.jsonl, epoch seconds; coordinates = surface CSS px at that moment):
  surface{w,h,dpr} · move{t0,dur,p0,p1,c} (analytic eased quadratic path — compose redraws the cursor from it)
  down/up{x,y} · click{x,y,bbox,label} · focus{bbox,zoom} · key{combo} · type{bbox,text,t_end}
  scroll{dy,t_end} · highlight{bbox,label,t_end,style} · zoom{bbox|null,scale,t_end} · caption{text} · caption_end
  chapter{title} · still{name,bbox?,full?} · wait{t_end} · nav{url} · ready{url} · error{step,msg}
"""
import base64, json, math, random, re, time
from pathlib import Path

ACTIONS = ("goto", "click", "dblclick", "type", "key", "scroll", "hover", "drag", "highlight", "zoom", "select",
           "wait", "hold", "still", "chapter", "say", "js", "park")
DANGER = re.compile(r"\b(submit|post|publish|send|delete|remove|discard|merge|pay|buy|purchase|order|checkout|confirm|"
                    r"accept|agree|subscribe|unsubscribe|follow|unfollow|star|unstar|fork|like|upvote|sign ?(up|out)|"
                    r"log ?out|create|save|archive|transfer|invite|share|report|block)\b|"
                    r"发布|发送|删除|提交|购买|支付|下单|确认|同意|合并|关注|点赞|收藏|订阅|转发|分享|举报|退出登录|保存|创建|邀请", re.I)
PACE = {"slow": 1.35, "normal": 1.0, "fast": 0.75}


class StepError(Exception):
    pass


class SafetyStop(StepError):
    pass


class Actor:
    def __init__(self, drv, cfg, run_dir):
        self.d, self.cfg, self.run = drv, cfg, Path(run_dir)
        self.pace = PACE.get(cfg.get("pace", "normal"), 1.0)
        s = drv.surface()
        self.W, self.H = s["w"], s["h"]
        self.cx, self.cy = self.W * 0.62, self.H * 0.55
        self.ev = open(self.run / "events.jsonl", "a")
        self.audio_on = cfg.get("audio") in ("tap", True)
        self.audio_files = {}
        self.allow_global = bool(cfg.get("allow_side_effects", False))
        self.rng = random.Random(cfg.get("seed", 7))
        self.log("surface", w=self.W, h=self.H, dpr=s["dpr"])

    # ---------- logging ----------
    def log(self, typ, t=None, **kw):
        rec = {"t": round(t if t is not None else time.time(), 4), "type": typ, **kw}
        self.ev.write(json.dumps(rec, ensure_ascii=False) + "\n")
        self.ev.flush()
        return rec

    def sleep(self, s):
        self.d.sleep(max(0.0, s))

    # ---------- motion primitives ----------
    def move_to(self, x, y, dur=None, straight=False):
        x0, y0 = self.cx, self.cy
        dist = math.hypot(x - x0, y - y0)
        if dist < 2:
            return
        dur = dur or min(1.15, 0.32 + dist / 1500) * self.pace
        bend = 0.0 if straight else self.rng.uniform(0.06, 0.14) * (1 if self.rng.random() < 0.5 else -1)
        c = ((x0 + x) / 2 + (y - y0) * bend, (y0 + y) / 2 - (x - x0) * bend)
        t0 = time.time()
        self.log("move", t=t0, t0=round(t0, 4), dur=round(dur, 4), p0=[x0, y0], p1=[x, y], c=list(c))
        dt = 1.0 / self.d.move_hz
        while True:
            u = min(1.0, (time.time() - t0) / dur)
            e = u * u * u * (u * (u * 6 - 15) + 10)  # smootherstep: slow-in, slow-out like a real hand
            bx = (1 - e) ** 2 * x0 + 2 * (1 - e) * e * c[0] + e * e * x
            by = (1 - e) ** 2 * y0 + 2 * (1 - e) * e * c[1] + e * e * y
            self.d.mouse_move(bx, by)
            if u >= 1:
                break
            self.sleep(dt)
        self.cx, self.cy = x, y

    def wheel_by(self, dy, dur=None):
        if abs(dy) < 1:
            return
        dur = dur or min(2.4, 0.55 + abs(dy) / 900) * self.pace
        t0 = time.time()
        done, dt = 0.0, 1.0 / self.d.move_hz
        while True:
            u = min(1.0, (time.time() - t0) / dur)
            want = dy * (0.5 - math.cos(math.pi * u) / 2)
            step = want - done
            if abs(step) >= 1 or u >= 1:
                self.d.wheel(self.cx, self.cy, 0, step)
                done = want
            if u >= 1:
                break
            self.sleep(dt)
        self.log("scroll", t=t0, dy=dy, t_end=round(time.time(), 4))
        self.sleep(0.25)

    # ---------- targets ----------
    def locate(self, target, timeout=8.0):
        t_end = time.time() + timeout
        last = None
        while time.time() < t_end:
            try:
                last = self.d.locate(target)
            except Exception as e:  # mid-navigation
                last = {"found": False, "error": str(e)}
                self._maybe_reinject()
            if last and last.get("found"):
                return last
            self.sleep(0.25)
        raise StepError(f"target not found: {target!r} ({last})")

    def resolve(self, target, timeout=8.0):
        loc = self.locate(target, timeout)
        if not loc["inView"]:
            b = loc["bbox"]
            if loc.get("adapter"):
                # canvas targets (ComfyUI graph...): the wheel ZOOMS the canvas there — never wheel to "scroll" to them
                self.d.warnings.append(f"{target}: outside the viewport (canvas target, not scrolled)")
                return loc
            vert_out = b["y"] < 0 or b["y"] + b["height"] > self.H
            page_scrolls = self.d.page_scrolls()
            if vert_out and page_scrolls:
                dy = (b["y"] + b["height"] / 2) - self.H * 0.45
                self.wheel_by(dy)
                loc = self.locate(target, 3)
            if not loc["inView"]:  # inner scroller / horizontal / sticky layout: let the page do it, smoothly
                self.d.scroll_into_view(target)
                self.sleep(0.8)
                loc = self.locate(target, 3)
        if loc.get("covered"):
            self.d.warnings.append(f"{target}: covered by another element (overlay/banner?)")
        return loc

    def guard(self, loc, step, what):
        text = " ".join(str(loc.get(k, "")) for k in ("text", "aria", "href"))
        if (DANGER.search(text) or loc.get("isSubmit")) and not (step.get("allow") and self.allow_global):
            raise SafetyStop(f"refused to {what} {text[:80]!r}: looks like a side effect. Needs step allow:true AND "
                             f"top-level allow_side_effects:true, which require the user's explicit OK.")

    def focus(self, loc, step, kind):
        b = loc["bbox"]
        z = step.get("zoom", "auto")
        self.log("focus", bbox=b, zoom=z, kind=kind)

    # ---------- navigation bookkeeping ----------
    def _maybe_reinject(self):
        try:
            self.d.ensure_helpers()
        except Exception:
            pass

    def _after_click(self, url_before):
        t_click = time.time()
        self.sleep(0.35)
        for _ in range(60):
            try:
                st = self.d.state()
                break
            except Exception:
                self.sleep(0.2)
                st = None
        if st is None or st.get("url") != url_before:
            # log the real navigation moment when the driver saw it (state() can hang for seconds mid-navigation)
            self.log("nav", t=self.d.nav_since(t_click - 0.05) or None, url=(st or {}).get("url"))
            self._wait_load()
            self.d.ensure_helpers()
            self.log("ready", url=self.d.state().get("url"))
            self._log_surface()
            self._audio_restart()

    def _wait_load(self, timeout=20):
        t_end = time.time() + timeout
        while time.time() < t_end:
            try:
                if self.d.ready_state() == "complete":
                    return
            except Exception:
                pass
            self.sleep(0.2)

    def _url(self):
        try:
            return self.d.state().get("url")
        except Exception:
            return None

    def _log_surface(self):
        s = self.d.surface()
        if (s["w"], s["h"]) != (self.W, self.H):
            self.d.warnings.append(f"surface changed to {s['w']}x{s['h']} (was {self.W}x{self.H})")
            self.W, self.H = s["w"], s["h"]
        self.log("surface", w=s["w"], h=s["h"], dpr=s["dpr"])

    # ---------- audio ----------
    def _audio_restart(self):
        if self.audio_on:
            try:
                self.d.audio_start()
            except Exception as e:
                self.d.warnings.append(f"audio start failed: {e}")

    def audio_pull(self, final=False):
        if not self.audio_on:
            return
        r = self.d.audio_pull(final)
        if r and r.get("b64") and r.get("t0"):
            name = f"seg-{int(r['t0'] * 1000)}.webm"
            (self.run / "audio" / name).write_bytes(base64.b64decode(r["b64"]))
            self.audio_files[name] = {"file": name, "t0": r["t0"], "report": r.get("report")}

    # ---------- steps ----------
    def run_steps(self, steps, continue_on_error=False):
        for i, step in enumerate(steps, 1):
            if isinstance(step, str):
                step = {step: True}
            acts = [k for k in step if k in ACTIONS]
            for mod in ("say", "still"):  # modifiers when combined with a real action
                if mod in acts and len(acts) > 1:
                    acts.remove(mod)
            if len(acts) != 1:
                raise StepError(f"step {i}: need exactly one action, got {acts or 'none'} in {step}")
            act = acts[0]
            try:
                self.do(act, step)
            except SafetyStop:
                raise
            except Exception as e:
                self.log("error", step=i, msg=str(e)[:300])
                if not continue_on_error:
                    raise StepError(f"step {i} ({act}): {e}") from e
                self.d.warnings.append(f"step {i} ({act}) failed: {e}")

    def do(self, act, step):
        v = step[act]
        arg = v if isinstance(v, dict) else {"target": v} if act not in ("goto", "key", "hold", "chapter", "say", "wait", "js", "still", "park") else {"value": v}
        say = step.get("say") if act != "say" else v
        if say:
            self.log("caption", text=say)
        if act in ("click", "goto", "dblclick"):
            self.audio_pull()
        # keyboard-only and scroll steps: get the cursor out of the way first (no stray hovercards/tooltips)
        if self.cfg.get("auto_park", True) and (act == "key" or (act == "type" and not arg.get("target")) or
                                                 (act == "scroll" and not arg.get("over"))) and not step.get("no_park"):
            self.a_park({}, step)
        getattr(self, "a_" + act)(arg, step)
        if act != "hold":
            self.sleep(float(step.get("hold", 0.45)) * self.pace)
        st = step.get("still")
        if st and act != "still":
            if isinstance(st, dict):
                self.a_still(st, step)
            else:
                self.a_still({"name": st if isinstance(st, str) else act, "crop": False,
                              "target": arg.get("target") if act in ("click", "type", "hover", "highlight", "select") else None}, step)
        if say:
            self.log("caption_end")

    def a_park(self, a, step):
        try:
            p = self.d.park_point(self.cx, self.cy)
        except Exception:
            return
        if not p:
            return
        if math.hypot(p["x"] - self.cx, p["y"] - self.cy) > 40:
            self.move_to(p["x"], p["y"], dur=0.45 * self.pace)
            self.sleep(0.15)

    def a_say(self, a, step):
        self.sleep(max(1.2, len(str(a["value"])) * 0.09) * self.pace)

    def a_chapter(self, a, step):
        self.log("chapter", title=a["value"])

    def a_goto(self, a, step):
        url = a["value"] if "value" in a else a["url"]
        self.log("nav", url=url)
        self.d.goto(url)
        self._wait_load()
        self.log("ready", url=url)
        self._log_surface()
        self._audio_restart()
        self.sleep(0.5)

    def _press(self, loc, step, what, count=1, menu_item=False):
        self.guard(loc, step, what)
        b = loc["bbox"]
        x, y = b["x"] + b["width"] / 2, b["y"] + b["height"] / 2
        self.focus(loc, step, what)
        if menu_item:
            # inside an open menu: drop straight down first, then straight across. A curved path can brush another
            # menu-bar title, which switches the open menu — a take once clicked Window ▸ Close instead of View ▸ Basic.
            self.move_to(self.cx, y, straight=True)
            self.move_to(x, y, straight=True)
        else:
            self.move_to(x, y)
        self.sleep(0.18 * self.pace)
        url = self._url()
        self.log("click", x=x, y=y, bbox=b, label=loc.get("text") or loc.get("aria"), count=count)
        for _ in range(count):
            self.log("down", x=x, y=y)
            self.d.mouse_down(x, y)
            self.sleep(0.07)
            self.d.mouse_up(x, y)
            self.log("up", x=x, y=y)
            if count > 1:
                self.sleep(0.09)
        self._after_click(url)

    def a_click(self, a, step):
        t = a["target"]
        menu_item = isinstance(t, str) and t.startswith("menu:") and ">" in t
        self._press(self.resolve(t, a.get("timeout", 8)), step, "click", menu_item=menu_item)

    def a_dblclick(self, a, step):
        self._press(self.resolve(a["target"], a.get("timeout", 8)), step, "double-click", count=2)

    def a_hover(self, a, step):
        loc = self.resolve(a["target"])
        b = loc["bbox"]
        self.focus(loc, step, "hover")
        self.move_to(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2)
        self.sleep(float(a.get("dwell", 1.2)) * self.pace)

    def a_type(self, a, step):
        target, text = a.get("target"), str(a.get("text", ""))
        if target:
            loc = self.resolve(target)
            self.guard({**loc, "isSubmit": False}, step, "type into")
            self._press({**loc, "isSubmit": False}, step, "focus")
        if a.get("clear"):
            self.d.key("Meta+A")
            self.d.key("Backspace")
        t0 = time.time()
        if target:
            bbox = self.locate(target)["bbox"]
        else:  # focused by keyboard (e.g. "t" opens a finder): frame whatever has focus
            bbox = self.d.active_box()
            if bbox:
                self.log("focus", bbox=bbox, zoom=step.get("zoom", "auto"), kind="type")
        for ch in text:
            self.d.type_char(ch)
            base = self.rng.uniform(0.055, 0.13) if ch != " " else self.rng.uniform(0.12, 0.2)
            self.sleep(base * float(a.get("speed", 1.0)) * self.pace)
        self.log("type", t=t0, bbox=bbox, text=text, t_end=round(time.time(), 4))
        if a.get("enter"):
            self.sleep(0.35 * self.pace)
            self._key("Enter", step)

    def _key(self, combo, step):
        if combo in ("Enter", "Return"):
            post = self.d.enter_submits()
            if post and not (step.get("allow") and self.allow_global):
                raise SafetyStop("refused Enter: the focused form submits with POST (side effect)")
        url = self._url()
        self.log("key", combo=combo)
        self.d.key(combo)
        self._after_click(url)

    def a_key(self, a, step):
        for combo in (a["value"] if isinstance(a["value"], list) else [a["value"]]):
            self._key(combo, step)
            self.sleep(0.25 * self.pace)

    def a_scroll(self, a, step):
        if a.get("over"):  # put the cursor over an inner scroller first
            loc = self.locate(a["over"])
            b = loc["bbox"]
            self.move_to(b["x"] + b["width"] / 2, b["y"] + min(b["height"] / 2, self.H * 0.5))
        if a.get("to"):
            loc = self.locate(a["to"])
            b = loc["bbox"]
            dy = b["y"] - self.H * float(a.get("align", 0.18))
        elif isinstance(a.get("target"), str) and not a.get("by"):
            loc = self.locate(a["target"])
            dy = loc["bbox"]["y"] - self.H * 0.18
        else:
            dy = float(a.get("by", a.get("target", 600)))
        if a.get("pages"):
            dy = float(a["pages"]) * self.H * 0.8
        if a.get("y") is not None:   # absolute page position (scroll-driven / sticky sections)
            dy = float(a["y"]) - float(self.d.state().get("sy", 0))
        self.wheel_by(dy, a.get("dur"))

    def a_drag(self, a, step):
        s, t = self.resolve(a["from"]), self.locate(a["to"])
        bs, bt = s["bbox"], t["bbox"]
        self.move_to(bs["x"] + bs["width"] / 2, bs["y"] + bs["height"] / 2)
        self.log("down", x=self.cx, y=self.cy)
        self.d.mouse_down(self.cx, self.cy)
        self.sleep(0.15)
        self.move_to(bt["x"] + bt["width"] / 2, bt["y"] + bt["height"] / 2, dur=1.0 * self.pace)
        self.d.mouse_up(self.cx, self.cy)
        self.log("up", x=self.cx, y=self.cy)

    def a_highlight(self, a, step):
        loc = self.resolve(a["target"])
        hold = float(a.get("hold", 2.2)) * self.pace
        t = time.time()
        self.log("highlight", bbox=loc["bbox"], label=a.get("label", ""), style=a.get("style", "box"), t_end=round(t + hold, 4))
        if a.get("zoom", True):   # keep the camera on it for the whole hold
            self.log("focus", bbox=loc["bbox"], zoom=a.get("zoom", "auto"), kind="highlight", t_end=round(t + hold, 4))
        if a.get("point", False):
            b = loc["bbox"]
            self.move_to(b["x"] + b["width"] / 2, b["y"] + b["height"] + 6)
        self.sleep(hold)

    def a_zoom(self, a, step):
        if a.get("target") in (None, False, "off", "out"):
            self.log("zoom", bbox=None)
            return
        loc = self.resolve(a["target"])
        hold = float(a.get("hold", 2.0)) * self.pace
        self.log("zoom", bbox=loc["bbox"], scale=a.get("scale"), t_end=round(time.time() + hold, 4))
        self.sleep(hold)

    def a_select(self, a, step):
        loc = self.resolve(a["target"])
        self.focus(loc, step, "select")
        b = loc["bbox"]
        self.move_to(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2)
        self.log("click", x=self.cx, y=self.cy, bbox=b, label=loc.get("text"), count=1)
        # native <select> popups are not part of page captures: set the value and show it changing
        ok = self.d.js(f"(()=>{{const el=__vdm._last;if(!el||el.tagName!=='SELECT')return false;const o=[...el.options].find(o=>o.text.trim()==={json.dumps(a['option'])}||o.value==={json.dumps(a['option'])});"
                       "if(!o)return false;el.value=o.value;el.dispatchEvent(new Event('input',{bubbles:true}));el.dispatchEvent(new Event('change',{bubbles:true}));return true})()")
        if not ok:
            raise StepError(f"select: option {a['option']!r} not found (custom dropdown? use click steps)")

    def a_wait(self, a, step):
        t0 = time.time()
        v = a.get("value", a)
        if isinstance(v, (int, float)):
            self.sleep(float(v))
        elif isinstance(v, dict) and v.get("js"):
            t_end = time.time() + float(v.get("timeout", 30))
            while time.time() < t_end and not self.d.js(v["js"]):
                self.sleep(0.25)
            if time.time() >= t_end:
                raise StepError(f"wait js timed out: {v['js'][:80]}")
        elif isinstance(v, dict) and (v.get("text") or v.get("selector") or v.get("target")):
            tgt = v.get("target") or (f"text:{v['text']}" if v.get("text") else v["selector"])
            self.locate(tgt, float(v.get("timeout", 20)))
        self.log("wait", t=t0, t_end=round(time.time(), 4), cut=a.get("cut", True) if isinstance(a, dict) else True)

    def a_hold(self, a, step):
        self.sleep(float(a["value"]) * self.pace)

    def a_still(self, a, step):
        if isinstance(a.get("value"), str):
            a = {"name": a["value"]}
        self.sleep(0.35)  # settle (hover states, transitions)
        bbox = None
        if a.get("target"):
            bbox = self.locate(a["target"])["bbox"]
        self.log("still", name=a.get("name", "still"), bbox=bbox, crop=a.get("crop", bool(a.get("target"))), label=a.get("label", ""))
        self.sleep(0.15)

    def a_js(self, a, step):
        # cosmetic only (remove a banner element, collapse a sidebar). Never click consent / submit via JS.
        self.d.js(a["value"])
        self.log("js", code=str(a["value"])[:200])

    def close(self):
        self.audio_pull(final=True)
        if self.audio_files:
            with open(self.run / "audio.jsonl", "w") as f:
                for v in self.audio_files.values():
                    f.write(json.dumps(v, ensure_ascii=False) + "\n")
        self.ev.close()
