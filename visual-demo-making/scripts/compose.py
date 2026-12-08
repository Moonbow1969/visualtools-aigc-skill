#!/usr/bin/env python3
"""Compose a tutorial video from a run dir (frames + events [+ audio]) — driver-agnostic.

  python3 compose.py RUN_DIR [--out RUN_DIR/out/demo.mp4] [--fps 60] [--size 1920x1080]
                     [--style window|framed|plain] [--bg aurora|slate|dusk|mint] [--url-label TEXT]
                     [--zoom auto|off] [--max-zoom 2.2] [--motion-blur 1.0] [--cursor 1.0]
                     [--dead ff|cut|keep] [--no-captions] [--no-keys] [--no-audio] [--audio-offset 0.2]
                     [--chapters] [--gif] [--from SEC --to SEC] [--workers N]

Two stages (ideas and numbers from Recordly / Screen Studio, see references/prior-art.md):
  plan    per output frame: source time (with fast-forwarded dead time), a filmic camera (discrete zoom depths,
          eased zoom-in/out that leads the action, chained pans, safe-zone cursor follow), cursor position, tilt
          (sway) and click bounce, motion-blur sub-frames when the camera or cursor moves fast;
  render  in parallel worker processes: animated background + browser-window chrome (traffic lights + URL),
          crop/resize of the clean capture, motion blur, drawn cursor, ripples, highlights, key chips, captions,
          chapter and fast-forward chips; chunks are encoded separately and concatenated.
Outputs: out/demo.mp4, out/timeline.json (chapters/captions/stills in output time), out/compose_report.json.
"""
import argparse, bisect, json, math, multiprocessing as mp, os, subprocess, sys, tempfile
from pathlib import Path
from urllib.parse import urlsplit

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

sys.path.insert(0, str(Path(__file__).resolve().parent))
from vdm.compose_base import font, fit, hex2rgb, to_frame_space, load_run, camera_targets  # noqa: F401  (re-exported)

DEPTHS = [1.25, 1.5, 1.8, 2.2, 2.8]          # discrete zoom levels (Recordly: 1.25/1.5/1.8/2.2/3.5/5)
LEAD, T_IN, T_OUT, OUT_EARLY = 0.20, 1.10, 0.90, 0.25
CHAIN_GAP, T_PAN = 1.35, 0.90
SAFE_INSET, FOLLOW_RATE = 0.22, 3.0
BG_PALETTES = {
    "aurora": ["#DCE3F2", "#C9D6F0", "#E6DDF3", "#9DB4E8", "#C8B6EA", "#A9D8E6"],
    "slate": ["#E4E7EC", "#D2D7DF", "#E9ECF1", "#AEB8C8", "#C4CBD8", "#B9C5D6"],
    "dusk": ["#F1E2DC", "#EBD3D0", "#F2E6DA", "#E9AFA0", "#D9B4D6", "#F0C89E"],
    "mint": ["#DDEFE9", "#CFE7E0", "#E5F1EC", "#9FD3C2", "#B7DCCB", "#A8CFE0"],
    # dark: default for desktop app-only captures — the macOS menu bar is a dark translucent gradient there and its
    # shadow band reads as a black smear on a light backdrop (tried keying it out: titles washed out)
    "night": ["#1B1F2A", "#11141C", "#1E2230", "#2B3550", "#33294A", "#1F3A44"],
}


# ---------------------------------------------------------------- easing
def cubic_bezier(x1, y1, x2, y2):
    def bez(a1, a2, t):
        m = 1 - t
        return 3 * a1 * m * m * t + 3 * a2 * m * t * t + t * t * t

    def dbez(a1, a2, t):
        m = 1 - t
        return 3 * a1 * m * m + 6 * (a2 - a1) * m * t + 3 * (1 - a2) * t * t

    def f(x):
        x = min(1.0, max(0.0, x))
        t = x
        for _ in range(8):
            d = dbez(x1, x2, t)
            if abs(d) < 1e-6:
                break
            t2 = t - (bez(x1, x2, t) - x) / d
            if not 0 <= t2 <= 1:
                break
            t = t2
        return bez(y1, y2, t)
    return f


EASE_IN = cubic_bezier(0.16, 1.0, 0.3, 1.0)     # zoom in: quick start, long settle
EASE_OUT = cubic_bezier(0.45, 0.0, 0.2, 1.0)    # zoom out: gentle
EASE_PAN = cubic_bezier(0.10, 0.0, 0.2, 1.0)    # chained pan (Recordly)


# ---------------------------------------------------------------- time map with fast-forward
def dead_windows(events):
    out, nav = [], None
    for e in events:
        if e["type"] == "wait" and e.get("cut", True) and e["t_end"] - e["t"] > 0.9:
            out.append([e["t"] + 0.3, e["t_end"] - 0.3])
        if e["type"] == "nav":
            nav = e["t"]
        if e["type"] == "ready" and nav is not None:
            if e["t"] - nav > 1.2:
                out.append([nav + 0.4, e["t"] - 0.3])
            nav = None
    out.sort()
    merged = []
    for a, b in out:
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return [(a, b) for a, b in merged if b - a > 0.2]


class TimeMap:
    """Piecewise map output time <-> source time; segments (a, b, speed), speed 0 = cut."""
    def __init__(self, T0, T1, dead, mode):
        segs, cur = [], T0
        for a, b in dead:
            a, b = max(a, cur), min(b, T1)
            if b - a < 0.2:
                continue
            segs.append((cur, a, 1.0))
            if mode == "ff":
                L = b - a
                sp = max(8.0, L / 1.2)
                segs.append((a, b, min(sp, 60.0)) if L / sp >= 0.05 else (a, b, 0.0))
            elif mode == "cut":
                segs.append((a, b, 0.0))
            else:
                segs.append((a, b, 1.0))
            cur = b
        segs.append((cur, T1, 1.0))
        self.segs = [s for s in segs if s[1] - s[0] > 0.02]
        self.starts, acc = [], 0.0
        for a, b, sp in self.segs:
            self.starts.append(acc)
            acc += (b - a) / sp if sp else 0.0
        self.duration = acc

    def src(self, out_t):
        i = max(0, bisect.bisect_right(self.starts, out_t) - 1)
        while i < len(self.segs) - 1 and self.segs[i][2] == 0:
            i += 1
        a, b, sp = self.segs[i]
        return min(b, a + (out_t - self.starts[i]) * (sp or 1))

    def speed_at(self, out_t):
        i = max(0, bisect.bisect_right(self.starts, out_t) - 1)
        return self.segs[i][2] or 1.0

    def out(self, src_t):
        for (a, b, sp), s in zip(self.segs, self.starts):
            if src_t < a:
                return s
            if src_t <= b:
                return s + ((src_t - a) / sp if sp else 0.0)
        return self.duration


# ---------------------------------------------------------------- cursor
def cursor_track(events, W, H):
    moves = [e for e in events if e["type"] == "move"]
    starts = [m["t0"] for m in moves]
    start = tuple(moves[0]["p0"]) if moves else (W * 0.62, H * 0.55)

    def pos(t):
        i = bisect.bisect_right(starts, t) - 1
        if i < 0:
            return start
        m = moves[i]
        u = min(1.0, max(0.0, (t - m["t0"]) / m["dur"]))
        e = u * u * u * (u * (u * 6 - 15) + 10)
        (x0, y0), (x1, y1), (cx, cy) = m["p0"], m["p1"], m["c"]
        return ((1 - e) ** 2 * x0 + 2 * (1 - e) * e * cx + e * e * x1, (1 - e) ** 2 * y0 + 2 * (1 - e) * e * cy + e * e * y1)
    downs = sorted(e["t"] for e in events if e["type"] == "down")

    def bounce(t):   # damped click bounce (Recordly: 3.5 over 350 ms)
        i = bisect.bisect_right(downs, t) - 1
        if i < 0:
            return 1.0
        dt = t - downs[i]
        if dt > 0.5:
            return 1.0
        return 1 - 0.2 * math.exp(-12 * dt) * math.cos(28 * dt)
    return pos, bounce


def cursor_sprite(px):
    """macOS-like arrow (black, white outline, soft shadow) on a square canvas with the HOTSPOT AT THE CENTRE,
    so rotation (sway) happens about the tip."""
    S = 4
    n = int(px * S)
    size = 2 * n + 16 * S
    c = size // 2
    pts = [(0, 0), (0, 0.80), (0.21, 0.62), (0.36, 0.95), (0.50, 0.89), (0.36, 0.57), (0.62, 0.57)]
    poly = [(c + x * n * 0.72, c + y * n) for x, y in pts]
    im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    sh = Image.new("RGBA", im.size, (0, 0, 0, 0))
    ImageDraw.Draw(sh).polygon([(x + 1.2 * S, y + 2.2 * S) for x, y in poly], fill=(0, 0, 0, 120))
    im = Image.alpha_composite(im, sh.filter(ImageFilter.GaussianBlur(2.4 * S)))
    ImageDraw.Draw(im).polygon(poly, fill=(18, 18, 20, 255), outline=(255, 255, 255, 255), width=int(1.8 * S))
    return im.resize((size // S, size // S), Image.LANCZOS)


# ---------------------------------------------------------------- camera plan
def snap_depth(s):
    cands = [d for d in DEPTHS if d <= s + 1e-6]
    return cands[-1] if cands else None


def content_home(run, frames, W, H, css, max_zoom, top_keep=True):
    """Home shot that frames only the recorded app (desktop app-only captures: everything else is black).
    Anchored at the top-left so the menu bar titles stay in view; grows at once when the window grows (mode switch,
    open menu), shrinks only after the smaller layout has held for 2.5 s; eased 0.9 s between layouts."""
    from PIL import Image
    pts = []
    top = int(32 * css)                                   # menu-bar strip: translucent full-width gradient → ignore
    for f in frames:
        try:
            im = Image.open(run / "frames" / f["f"]).convert("L")
        except Exception:
            continue
        k = 4
        sm = im.resize((max(1, im.width // k), max(1, im.height // k)))
        m = sm.point(lambda v: 255 if v > 14 else 0)
        m.paste(0, (0, 0, m.width, max(1, top // k)))
        b = m.getbbox()
        if b:
            pts.append((f["t"], b[2] * k * W / im.width, b[3] * k * H / im.height))
    if not pts:
        return None
    pad = 28 * css
    segs, cur = [], None          # [(t, x1, y1)]
    for i, (t, x1, y1) in enumerate(pts):
        x1, y1 = max(x1 + pad, 360 * css), y1 + pad
        if cur is None:
            cur = (t, x1, y1); segs.append(cur); continue
        grow = x1 > cur[1] + 8 or y1 > cur[2] + 8
        shrink = x1 < cur[1] - 24 or y1 < cur[2] - 24
        if grow:
            cur = (t, max(x1, cur[1]), max(y1, cur[2])); segs.append(cur)
        elif shrink:
            later = [p for p in pts[i:] if p[0] <= t + 2.5]
            if later and later[-1][0] >= t + 2.4 and all(max(p[1] + pad, 360 * css) < cur[1] - 24 or p[2] + pad < cur[2] - 24 for p in later):
                cur = (t, x1, y1); segs.append(cur)
    def rect(x1, y1):
        w = max(x1, (y1) * W / H)
        w = min(W, max(w, W / max_zoom))
        h = w * H / W
        return (w / 2, h / 2, W / w)
    shots = [(t, rect(x1, y1)) for t, x1, y1 in segs]
    ts = [t for t, _ in shots]
    def home(t):
        i = bisect.bisect_right(ts, t) - 1
        if i <= 0:
            return shots[0][1]
        u = (t - ts[i]) / 0.9
        if u >= 1:
            return shots[i][1]
        return CameraPlan.mix(shots[i - 1][1], shots[i][1], EASE_PAN(max(0.0, u)))
    return home


class CameraPlan:
    """Deterministic filmic camera from zoom regions: f(t) -> (cx, cy, scale) in frame px."""
    def __init__(self, regions, W, H, explicit=None, home=None):
        self.W, self.H = W, H
        self.home_fn = home          # t -> (cx, cy, s): the un-zoomed shot (default: the whole surface)
        R = []
        for (a, b, r, kind) in regions:
            s_fit = W / r[2]
            s = snap_depth(s_fit)
            if not s:
                continue
            # only shots about a cursor action follow the cursor (a highlight must not chase a parked cursor)
            R.append({"a": a, "b": b, "cx": r[0] + r[2] / 2, "cy": r[1] + r[3] / 2, "s": s,
                      "follow": kind not in ("highlight", "zoom")})
        R.sort(key=lambda x: x["a"])
        for i, g in enumerate(R):
            g["chain_out"] = i + 1 < len(R) and R[i + 1]["a"] - g["b"] < CHAIN_GAP
            g["chain_in"] = i > 0 and R[i - 1]["chain_out"]
        self.R = R
        self.starts = [g["a"] - LEAD for g in R]

    def clamp(self, cx, cy, s):
        w, h = self.W / s, self.H / s
        return min(max(cx, w / 2), self.W - w / 2), min(max(cy, h / 2), self.H - h / 2), s

    @staticmethod
    def mix(p, q, u):
        ls = math.log(p[2]) + (math.log(q[2]) - math.log(p[2])) * u
        return (p[0] + (q[0] - p[0]) * u, p[1] + (q[1] - p[1]) * u, math.exp(ls))

    def region(self, t):
        i = bisect.bisect_right(self.starts, t) - 1
        return (i, self.R[i]["follow"]) if i >= 0 else (-1, False)

    def home(self, t):
        return self.home_fn(t) if self.home_fn else (self.W / 2, self.H / 2, 1.0)

    def at(self, t):
        """returns (cx, cy, s, zoomed_strength)"""
        full = self.home(t)
        i = bisect.bisect_right(self.starts, t) - 1
        if i < 0:
            return (*full, 0.0)
        g = self.R[i]
        P = self.clamp(g["cx"], g["cy"], max(g["s"], full[2]))   # a zoom shot never zooms out past home
        t_in0 = g["a"] - LEAD
        if g["chain_in"]:
            prev = self.R[i - 1]
            pan0 = prev["b"]
            u = (t - pan0) / T_PAN
            if u < 1:
                Q = self.clamp(prev["cx"], prev["cy"], max(prev["s"], full[2]))
                return (*self.mix(Q, P, EASE_PAN(max(0.0, u))), 1.0)
        elif t < t_in0 + T_IN:
            u = EASE_IN((t - t_in0) / T_IN)
            return (*self.mix(full, P, u), u)
        if g["chain_out"]:
            if t <= g["b"]:
                return (*P, 1.0)
            nxt = self.R[i + 1]   # between regions: pan already handled when next region starts; hold/pan here
            u = (t - g["b"]) / T_PAN
            Q = self.clamp(nxt["cx"], nxt["cy"], max(nxt["s"], full[2]))
            return (*self.mix(P, Q, EASE_PAN(min(1.0, max(0.0, u)))), 1.0)
        t_out0 = g["b"] - OUT_EARLY
        if t <= t_out0:
            return (*P, 1.0)
        u = (t - t_out0) / T_OUT
        if u >= 1:
            return (*full, 0.0)
        e = EASE_OUT(u)
        return (*self.mix(P, full, e), 1 - e)


# ---------------------------------------------------------------- overlays helpers
KEY_GLYPH = {"Meta": "⌘", "Cmd": "⌘", "Command": "⌘", "Shift": "⇧", "Alt": "⌥", "Option": "⌥", "Control": "⌃", "Ctrl": "⌃",
             "Enter": "↵ Enter", "Return": "↵ Return", "Escape": "Esc", "Backspace": "⌫", "Tab": "⇥ Tab",
             "ArrowUp": "↑", "ArrowDown": "↓", "ArrowLeft": "←", "ArrowRight": "→", "Space": "Space", " ": "Space"}


def key_label(combo):
    parts = combo.split("+") if combo != "+" else ["+"]
    return " ".join(KEY_GLYPH.get(p, p.upper() if len(p) == 1 else p) for p in parts)


def fade(t, a, b, fin=0.18, fout=0.25):
    if t < a or t > b:
        return 0.0
    return max(0.0, min(1.0, (t - a) / fin, (b - t) / fout))


def display_url(url, label=None):
    if label:
        return label
    try:
        u = urlsplit(url or "")
    except Exception:
        return ""
    host = u.hostname or ""
    if u.scheme == "file":
        return "local file"
    if not host:
        return ""
    private = host in ("localhost", "127.0.0.1") or host.startswith(("10.", "192.168.", "172.16.", "100.")) or host.endswith(".local")
    if private:
        return "local app"
    path = u.path if u.path not in ("", "/") else ""
    host = host[4:] if host.startswith("www.") else host
    return (host + path)[:60]          # query strings (tracking ids) never shown


# ---------------------------------------------------------------- render (worker side)
G = {}   # populated in the parent before forking workers


def make_background(OW, OH, palette, seed=3):
    """Large soft gradient + blurred colour blobs; panned slowly per frame (cheap 'animated' background)."""
    cols = [hex2rgb(c) for c in BG_PALETTES.get(palette, BG_PALETTES["aurora"])]
    BW, BH = int(OW * 1.25), int(OH * 1.25)
    small = Image.new("RGB", (BW // 8, BH // 8))
    d = ImageDraw.Draw(small)
    top, bot = cols[0], cols[1]
    for y in range(small.height):
        u = y / small.height
        d.line([(0, y), (small.width, y)], fill=tuple(int(top[k] * (1 - u) + bot[k] * u) for k in range(3)))
    rng = np.random.default_rng(seed)
    for c in cols[3:]:
        x, y = rng.uniform(0.1, 0.9) * small.width, rng.uniform(0.1, 0.9) * small.height
        r = rng.uniform(0.18, 0.32) * small.width
        d.ellipse((x - r, y - r * 0.8, x + r, y + r * 0.8), fill=c)
    small = small.filter(ImageFilter.GaussianBlur(small.width * 0.08))
    return small.resize((BW, BH), Image.BICUBIC)


def layout(a, OW, OH, W, H):
    if a.style == "plain":
        cw, ch = OW, int(OW * H / W)
        if ch > OH:
            ch, cw = OH, int(OH * W / H)
        return dict(cw=cw, ch=ch, ox=(OW - cw) // 2, oy=(OH - ch) // 2, bar=0, wx=(OW - cw) // 2, wy=(OH - ch) // 2)
    bar = int(round(OH * 0.036)) if a.style == "window" else 0
    scale = 0.94 if a.style == "desktop" else 0.86
    ch = int(min(OW * scale * H / W, OH * scale - bar))
    cw = int(ch * W / H)
    wx, wy = (OW - cw) // 2, (OH - ch - bar) // 2
    return dict(cw=cw, ch=ch, ox=wx, oy=wy + bar, bar=bar, wx=wx, wy=wy)


def build_static(a, OW, OH, L):
    """shadow mask, window mask, chrome bar (without URL text) — computed once."""
    radius = int(OH * 0.014)
    wx, wy, cw, ch, bar = L["wx"], L["wy"], L["cw"], L["ch"], L["bar"]
    shadow = Image.new("L", (OW, OH), 0)
    ImageDraw.Draw(shadow).rounded_rectangle((wx, wy + 14, wx + cw, wy + bar + ch + 14), radius=radius, fill=150)
    shadow = shadow.filter(ImageFilter.GaussianBlur(30))
    win_mask = Image.new("L", (cw, bar + ch), 0)
    ImageDraw.Draw(win_mask).rounded_rectangle((0, 0, cw - 1, bar + ch - 1), radius=radius, fill=255)
    chrome = None
    if bar:
        chrome = Image.new("RGB", (cw, bar), (236, 238, 242))
        d = ImageDraw.Draw(chrome)
        d.line([(0, bar - 1), (cw, bar - 1)], fill=(214, 217, 223))
        r = bar * 0.17
        for k, col in enumerate([(255, 95, 87), (254, 188, 46), (40, 200, 64)]):
            cx = bar * 0.55 + k * bar * 0.55
            d.ellipse((cx - r, bar / 2 - r, cx + r, bar / 2 + r), fill=col)
    return dict(shadow=shadow, win_mask=win_mask, chrome=chrome, radius=radius)


def chrome_with_url(text):
    cache = G["chrome_cache"]
    if text in cache:
        return cache[text]
    L = G["L"]
    img = G["static"]["chrome"].copy()
    d = ImageDraw.Draw(img)
    bar, cw = L["bar"], L["cw"]
    pw = int(cw * 0.42)
    px0 = (cw - pw) // 2
    d.rounded_rectangle((px0, bar * 0.2, px0 + pw, bar * 0.8), radius=int(bar * 0.3), fill=(255, 255, 255))
    if text:
        f = G["fonts"]["url"]
        # tiny padlock
        lx, ly = px0 + bar * 0.45, bar / 2
        d.rounded_rectangle((lx - bar * 0.09, ly - bar * 0.02, lx + bar * 0.09, ly + bar * 0.13), radius=2, fill=(120, 126, 136))
        d.arc((lx - bar * 0.065, ly - bar * 0.14, lx + bar * 0.065, ly + bar * 0.04), 180, 360, fill=(120, 126, 136), width=2)
        d.text((px0 + pw / 2, bar / 2), text, font=fit(f, text), fill=(70, 76, 86), anchor="mm")
    cache[text] = img
    return img


def frame_image(t):
    fs = G["fs"]
    for a_, b_ in fs["bad"]:
        if a_ <= t < b_:
            t = a_
            break
    i = max(0, bisect.bisect_right(fs["ts"], t) - 1)
    c = G["img_cache"]
    if c.get("i") != i:
        c["i"] = i
        img = Image.open(G["run"] / "frames" / fs["names"][i]).convert("RGB")
        c["img"] = desktop_key(img, fs["ts"][i]) if G["a"].style == "desktop" else img
    return c["img"]


def desktop_key(img, t=None):
    """App-only desktop capture → RGBA: pure black outside the app's windows (= excluded desktop, wallpaper, other
    apps) becomes transparent. Inside the app's window/menu rects (windows.jsonl, recorded by the driver) everything
    stays opaque, so black app content — a 3D canvas, video, terminal — is not keyed out."""
    lum = np.asarray(img.convert("L"), dtype=np.int16)
    a = np.clip((lum - 5) * 40, 0, 255).astype(np.uint8)
    wt = G.get("win_track")
    if wt and t is not None:
        i = max(0, bisect.bisect_right(wt["ts"], t) - 1)
        k = G.get("css", 1.0)
        for x, y, w, h in wt["rects"][i]:
            x0, y0 = max(0, int(x * k)), max(0, int(y * k))
            x1, y1 = min(img.width, int((x + w) * k)), min(img.height, int((y + h) * k))
            if x1 > x0 and y1 > y0:
                # keep the rounded window corners transparent: only fill the inner rect, inset by the corner radius
                r = int(12 * k)
                a[y0 + r:y1 - r, x0:x1] = 255
                a[y0:y1, x0 + r:x1 - r] = 255
    rgba = img.convert("RGBA")
    rgba.putalpha(Image.fromarray(a))
    return rgba


def content_for(st, cam):
    L = G["L"]
    cx, cy, s = cam
    W, H = G["W"], G["H"]
    w, h = W / s, H / s
    box = (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)
    return frame_image(st).resize((L["cw"], L["ch"]), Image.BICUBIC, box=box, reducing_gap=2.0)


def to_out(px, py, cam):
    L = G["L"]
    cx, cy, s = cam
    W, H = G["W"], G["H"]
    w, h = W / s, H / s
    return L["ox"] + (px - (cx - w / 2)) / w * L["cw"], L["oy"] + (py - (cy - h / 2)) / h * L["ch"]


def render_frame(p):
    a, L, S, OW, OH = G["a"], G["L"], G["static"], G["OW"], G["OH"]
    st, cam = p["st"], p["cam"]
    # background (slow drift)
    bg = G["bg"]
    dx = (bg.width - OW) / 2 * (1 + math.sin(p["ot"] * 2 * math.pi / 24))
    dy = (bg.height - OH) / 2 * (1 + math.cos(p["ot"] * 2 * math.pi / 31))
    frame = bg.crop((int(dx), int(dy), int(dx) + OW, int(dy) + OH)) if a.style != "plain" else Image.new("RGB", (OW, OH))
    if a.style not in ("plain", "desktop"):
        frame.paste((34, 40, 56), mask=S["shadow"])
    # content (motion blur = average of sub-frames)
    if len(p["subcams"]) > 1:
        acc = None
        for sst, scam in p["subcams"]:
            arr = np.asarray(content_for(sst, scam), dtype=np.uint16)
            acc = arr if acc is None else acc + arr
        content = Image.fromarray((acc // len(p["subcams"])).astype(np.uint8))
    else:
        content = content_for(st, cam)
    if a.style == "plain":
        frame.paste(content, (L["ox"], L["oy"]))
    elif a.style == "desktop":
        # app-only desktop capture: everything that is not the app is pure black → treat it as transparent so the app
        # window(s) and menus float on the background with their own soft shadow (no fake browser frame)
        alpha = content.split()[3].filter(ImageFilter.GaussianBlur(0.6))
        sh = alpha.filter(ImageFilter.GaussianBlur(18)).point(lambda v: int(v * 0.5))
        frame.paste((10, 12, 20), (L["ox"], L["oy"] + 10), sh)
        frame.paste(content.convert("RGB"), (L["ox"], L["oy"]), alpha)
    else:
        win = Image.new("RGB", (L["cw"], L["bar"] + L["ch"]))
        if L["bar"]:
            win.paste(chrome_with_url(p["url"]), (0, 0))
        win.paste(content, (0, L["bar"]))
        frame.paste(win, (L["wx"], L["wy"]), S["win_mask"])
    ov = Image.new("RGBA", (OW, OH), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    accent = G["accent"]
    css, zoom = G["css"], cam[2]
    fnt = G["fonts"]
    # highlights
    for e in G["hls"]:
        al = fade(st, e["t"], e["t_end"])
        if al <= 0:
            continue
        b = e["bbox"]
        x0, y0 = to_out(b["x"] - 6 * css, b["y"] - 6 * css, cam)
        x1, y1 = to_out(b["x"] + b["width"] + 6 * css, b["y"] + b["height"] + 6 * css, cam)
        x0, y0 = max(x0, L["ox"] + 2), max(y0, L["oy"] + 2)
        x1, y1 = min(x1, L["ox"] + L["cw"] - 2), min(y1, L["oy"] + L["ch"] - 2)
        if x1 - x0 < 4 or y1 - y0 < 4:
            continue
        if e.get("style") == "spotlight":
            dim = Image.new("RGBA", (OW, OH), (0, 0, 0, 0))
            dd = ImageDraw.Draw(dim)
            dd.rectangle((L["ox"], L["oy"], L["ox"] + L["cw"], L["oy"] + L["ch"]), fill=(10, 12, 20, int(110 * al)))
            dd.rounded_rectangle((x0, y0, x1, y1), radius=10, fill=(0, 0, 0, 0))
            ov = Image.alpha_composite(ov, dim)
            d = ImageDraw.Draw(ov)
        d.rounded_rectangle((x0, y0, x1, y1), radius=10, outline=accent + (int(255 * al),), width=max(3, int(OH * 0.0035)))
        if e.get("label"):
            tw = d.textlength(e["label"], font=fit(fnt["lbl"], e["label"]))
            lx, ly = x0, max(L["oy"] + 4, y0 - OH * 0.038)
            d.rounded_rectangle((lx, ly, lx + tw + 22, ly + OH * 0.032), radius=7, fill=accent + (int(235 * al),))
            d.text((lx + 11, ly + OH * 0.016), e["label"], font=fit(fnt["lbl"], e["label"]), fill=(255, 255, 255, int(255 * al)), anchor="mm" if False else "lm")
    # click ripples
    for e in G["clicks"]:
        u = (st - e["t"]) / 0.5
        if 0 <= u <= 1:
            cx, cy = to_out(e["x"], e["y"], cam)
            rad = (10 + 30 * (1 - (1 - u) ** 2)) * css * (L["cw"] / G["W"]) * zoom ** 0.5
            al = int(200 * (1 - u))
            d.ellipse((cx - rad, cy - rad, cx + rad, cy + rad), fill=accent + (int(al * 0.35),), outline=accent + (al,), width=3)
    # cursor (+ motion blur trail)
    cur = p["cursor"]
    if cur:
        key = round(cur["size"], 1)
        sp = G["sprites"].get(key)
        if sp is None:
            sp = G["sprites"][key] = cursor_sprite(key)
        spr = sp.rotate(cur["angle"], resample=Image.BICUBIC) if abs(cur["angle"]) > 0.3 else sp
        pts = cur["pts"]
        if len(pts) == 1:
            ov.alpha_composite(spr, (int(pts[0][0] - spr.width / 2), int(pts[0][1] - spr.height / 2)))
        else:
            xs, ys = [q[0] for q in pts], [q[1] for q in pts]
            bx0, by0 = int(min(xs) - spr.width / 2), int(min(ys) - spr.height / 2)
            pw, ph = int(max(xs) - min(xs)) + spr.width + 2, int(max(ys) - min(ys)) + spr.height + 2
            acc = np.zeros((ph, pw, 4), dtype=np.float32)
            for (qx, qy) in pts:
                patch = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
                patch.alpha_composite(spr, (int(qx - spr.width / 2 - bx0), int(qy - spr.height / 2 - by0)))
                arr = np.asarray(patch, dtype=np.float32)
                arr[..., :3] *= arr[..., 3:4] / 255.0   # premultiply
                acc += arr
            acc /= len(pts)
            alpha = acc[..., 3:4]
            rgb = np.where(alpha > 0, acc[..., :3] * 255.0 / np.maximum(alpha, 1e-3), 0)
            patch = Image.fromarray(np.concatenate([rgb, alpha], axis=2).clip(0, 255).astype(np.uint8), "RGBA")
            if 0 <= bx0 and 0 <= by0 and bx0 + pw <= OW and by0 + ph <= OH:
                ov.alpha_composite(patch, (bx0, by0))
            else:
                tmp = Image.new("RGBA", (OW, OH), (0, 0, 0, 0))
                tmp.paste(patch, (bx0, by0))
                ov = Image.alpha_composite(ov, tmp)
        d = ImageDraw.Draw(ov)
    bottom_pad = OH * 0.03
    # key chips
    if not a.no_keys:
        for e in G["keys"]:
            al = fade(st, e["t"], e["t"] + 1.3)
            if al > 0:
                lab = key_label(e["combo"])
                tw = d.textlength(lab, font=fit(fnt["key"], lab))
                w_, h_ = tw + 44, OH * 0.06
                x_, y_ = OW / 2 - w_ / 2, L["oy"] + L["ch"] - h_ - OH * (0.12 if not a.no_captions else 0.03)
                d.rounded_rectangle((x_, y_, x_ + w_, y_ + h_), radius=12, fill=(24, 26, 32, int(225 * al)), outline=(255, 255, 255, int(70 * al)), width=2)
                d.text((OW / 2, y_ + h_ / 2), lab, font=fit(fnt["key"], lab), fill=(255, 255, 255, int(255 * al)), anchor="mm")
    # chapter chip
    for i, e in enumerate(G["chapters"]):
        al = fade(st, e["t"], e["t"] + 2.4)
        if al > 0:
            lab = f"{i + 1} · {e['title']}"
            tw = d.textlength(lab, font=fit(fnt["chap"], lab))
            if a.style == "plain":
                x_, y_ = L["ox"] + OH * 0.02, L["oy"] + OH * 0.02
            else:   # in the margin above the window, off the app's own UI
                x_, y_ = L["wx"], max(4, L["wy"] - OH * 0.05 - OH * 0.008)
            d.rounded_rectangle((x_, y_, x_ + tw + 36, y_ + OH * 0.05), radius=10, fill=(20, 22, 28, int(215 * al)))
            d.text((x_ + 18, y_ + OH * 0.025), lab, font=fit(fnt["chap"], lab), fill=(255, 255, 255, int(255 * al)), anchor="lm")
    # fast-forward chip
    if p["ff"] > 1:
        lab = f"{int(round(p['ff']))}×"
        tw = d.textlength(lab, font=fit(fnt["chap"], lab)) + OH * 0.03   # room for the drawn fast-forward icon
        if a.style == "plain":
            x_, y_ = L["ox"] + L["cw"] - tw - 36 - OH * 0.02, L["oy"] + OH * 0.02
        else:
            x_, y_ = L["wx"] + L["cw"] - tw - 36, max(4, L["wy"] - OH * 0.05 - OH * 0.008)
        d.rounded_rectangle((x_, y_, x_ + tw + 36, y_ + OH * 0.05), radius=10, fill=(20, 22, 28, 200))
        ih, ix, iy = OH * 0.016, x_ + 18, y_ + OH * 0.025          # ⏩ drawn (fonts often lack the glyph)
        for k in (0, 1):
            d.polygon([(ix + k * ih * 0.8, iy - ih / 2), (ix + k * ih * 0.8 + ih * 0.8, iy), (ix + k * ih * 0.8, iy + ih / 2)], fill=(255, 255, 255, 255))
        d.text((ix + ih * 1.9, iy), lab, font=fit(fnt["chap"], lab), fill=(255, 255, 255, 255), anchor="lm")
    # captions
    if not a.no_captions:
        for st_, en_, tx in G["caps"]:
            al = fade(st, st_, en_, 0.2, 0.2)
            if al > 0:
                tw = d.textlength(tx, font=fit(fnt["cap"], tx))
                w_, h_ = min(tw + 56, L["cw"] * 0.92), OH * 0.068
                x_, y_ = OW / 2 - w_ / 2, L["oy"] + L["ch"] - h_ - bottom_pad
                d.rounded_rectangle((x_, y_, x_ + w_, y_ + h_), radius=12, fill=(16, 18, 24, int(205 * al)))
                d.text((OW / 2, y_ + h_ / 2), tx, font=fit(fnt["cap"], tx), fill=(255, 255, 255, int(255 * al)), anchor="mm")
    return Image.alpha_composite(frame.convert("RGBA"), ov).convert("RGB")


def render_chunk(args):
    k0, k1, path = args
    G["img_cache"], G["chrome_cache"], G["sprites"] = {}, {}, {}
    OH = G["OH"]
    G["fonts"] = {"cap": font(int(OH * 0.030)), "key": font(int(OH * 0.026)), "chap": font(int(OH * 0.022)),
                  "lbl": font(int(OH * 0.020)), "url": font(int(max(11, G["L"]["bar"] * 0.36)))}
    ff = subprocess.Popen(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                           "-s", f"{G['OW']}x{G['OH']}", "-r", str(G["a"].fps), "-i", "-", "-c:v", "libx264", "-preset", "medium",
                           "-crf", "18", "-pix_fmt", "yuv420p", path], stdin=subprocess.PIPE)
    for k in range(k0, k1):
        ff.stdin.write(render_frame(G["plan"][k]).tobytes())
    ff.stdin.close()
    ff.wait()
    return path


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--fps", type=int, default=60)
    ap.add_argument("--size", default="1920x1080")
    ap.add_argument("--style", choices=["window", "framed", "plain", "desktop", "auto"], default="auto",
                    help="auto: desktop for desktop-macos app-only captures, else window")
    ap.add_argument("--bg", default=None, help="aurora | slate | dusk | mint | night (default: night for desktop style, else aurora)")
    ap.add_argument("--url-label", help="text for the address bar (default: domain + path, private hosts hidden)")
    ap.add_argument("--zoom", choices=["auto", "off"], default="auto")
    ap.add_argument("--max-zoom", type=float, default=2.2)
    ap.add_argument("--motion-blur", type=float, default=1.0, help="0 disables camera/cursor motion blur")
    ap.add_argument("--accent", default="#FF7A00")
    ap.add_argument("--cursor", type=float, default=1.0, help="cursor size multiplier (base ≈ 36 CSS px)")
    ap.add_argument("--dead", choices=["ff", "cut", "keep"], default="ff", help="waits/page loads: fast-forward (default), cut, keep")
    ap.add_argument("--no-cut", action="store_true", help="alias of --dead keep")
    ap.add_argument("--no-captions", action="store_true")
    ap.add_argument("--fit-content", choices=["auto", "on", "off"], default="auto",
                    help="home shot frames only non-black content (auto: on for desktop-macos app-only captures)")
    ap.add_argument("--no-keys", action="store_true")
    ap.add_argument("--no-audio", action="store_true")
    ap.add_argument("--audio-offset", type=float, default=0.0)
    ap.add_argument("--chapters", action="store_true")
    ap.add_argument("--gif", action="store_true")
    ap.add_argument("--from", dest="t_from", type=float)
    ap.add_argument("--to", dest="t_to", type=float)
    ap.add_argument("--workers", type=int, default=max(1, min(8, (os.cpu_count() or 4) - 2)))
    a = ap.parse_args()
    if a.no_cut:
        a.dead = "keep"

    run = a.run
    if a.style == "auto":
        _rj = json.loads((run / "run.json").read_text()) if (run / "run.json").exists() else {}
        a.style = "desktop" if _rj.get("driver") == "desktop-macos" else "window"
    if a.bg is None:
        a.bg = "night" if a.style == "desktop" else "aurora"
    outp = a.out or run / "out" / "demo.mp4"
    outp.parent.mkdir(parents=True, exist_ok=True)
    frames, events, surf, audio = load_run(run)
    W, H, css = surf["w"], surf["h"], surf["css_scale"]
    T0 = frames[0]["t"]
    T1 = max(frames[-1]["t"], max(e.get("t_end", e["t"]) for e in events)) + 0.6
    tm = TimeMap(T0, T1, dead_windows(events), a.dead)
    OW, OH = map(int, a.size.split("x"))
    L = layout(a, OW, OH, W, H)

    # ---------- plan
    regions = camera_targets(events, W, H, W / H, a.zoom, a.max_zoom, T1, css)
    rj = json.loads((run / "run.json").read_text()) if (run / "run.json").exists() else {}
    fit_on = a.fit_content == "on" or (a.fit_content == "auto" and rj.get("driver") == "desktop-macos")
    home = content_home(run, frames, W, H, css, a.max_zoom) if fit_on else None
    cam = CameraPlan(regions, W, H, home=home)
    pos, bounce = cursor_track(events, W, H)
    cfg = {}
    if (run / "demo.yaml").exists():
        import yaml
        cfg = yaml.safe_load((run / "demo.yaml").read_text()) or {}
    urls = [(T0 - 1, cfg.get("start_url", ""))] + [(e["t"], e.get("url") or "") for e in events if e["type"] in ("nav", "ready") and e.get("url")]
    url_ts = [u[0] for u in urls]

    o_from = a.t_from or 0.0
    o_to = min(a.t_to or tm.duration, tm.duration)
    n = int((o_to - o_from) * a.fps)
    dt = 1.0 / a.fps
    base_cursor = 36 * css * a.cursor * L["cw"] / W
    G.update(W=W, H=H, L=L)
    follow, last_region = [0.0, 0.0], -1
    prev_cur, ang = None, 0.0
    plan = []
    for k in range(n):
        ot = o_from + k * dt
        st = tm.src(ot)
        sp = tm.speed_at(ot)
        cx, cy, s, strength = cam.at(st)
        # safe-zone follow (only while fully zoomed; frozen while zooming out)
        p = pos(st)
        ri, can_follow = cam.region(st)
        if ri != last_region:
            follow, last_region = [0.0, 0.0], ri
        if strength > 0.99 and can_follow:
            w, h = W / s, H / s
            fx, fy = cx + follow[0], cy + follow[1]
            ix, iy = w * SAFE_INSET, h * SAFE_INSET
            tx = p[0] - (fx + w / 2 - ix) if p[0] > fx + w / 2 - ix else (p[0] - (fx - w / 2 + ix) if p[0] < fx - w / 2 + ix else 0)
            ty = p[1] - (fy + h / 2 - iy) if p[1] > fy + h / 2 - iy else (p[1] - (fy - h / 2 + iy) if p[1] < fy - h / 2 + iy else 0)
            blend = 1 - math.exp(-FOLLOW_RATE * dt)
            follow[0] += tx * blend
            follow[1] += ty * blend
        elif strength < 0.01:
            follow = [0.0, 0.0]
        main = cam.clamp(cx + follow[0] * strength, cy + follow[1] * strength, s)
        # motion blur sub-frames (camera)
        subcams = [(st, main)]
        if a.motion_blur > 0 and sp == 1.0:
            c1, c2 = cam.at(st - dt * 0.25), cam.at(st + dt * 0.25)
            pan = math.hypot(c2[0] - c1[0], c2[1] - c1[1]) * (L["cw"] / (W / main[2])) / (dt * 0.5)
            zsp = abs(math.log(c2[2]) - math.log(c1[2])) / (dt * 0.5)
            if pan > 350 / a.motion_blur or zsp > 0.3 / a.motion_blur:
                # sub-frame count from on-screen displacement during the shutter (2.5 px per sample, 4..16)
                disp = (pan + zsp * L["cw"] / 2) * dt * 0.5 * a.motion_blur
                nsub = int(min(16, max(4, math.ceil(disp / 2.5))))
                subcams = []
                for j in range(nsub):
                    ts_ = st + (j / (nsub - 1) - 0.5) * dt * 0.5 * a.motion_blur
                    c = cam.at(ts_)
                    subcams.append((ts_, cam.clamp(c[0] + follow[0] * c[3], c[1] + follow[1] * c[3], c[2])))
        # cursor: position in output px, sway, bounce, trail
        cur = None
        if main[0] - W / main[2] / 2 - 40 * css <= p[0] <= main[0] + W / main[2] / 2 + 40 * css:
            op = to_out(p[0], p[1], main)
            if prev_cur is not None and sp == 1.0:
                vx, vy = (op[0] - prev_cur[0]) / dt, (op[1] - prev_cur[1]) / dt
                spd = math.hypot(vx, vy)
                bias = max(-1, min(1, (vx + 0.65 * vy) / spd)) if spd > 1 else 0
                target = -bias * min(1.0, spd / 1400) * 12.0
            else:
                target = 0.0
            ang += (target - ang) * (1 - math.exp(-14 * dt))
            pts = [op]
            if a.motion_blur > 0 and prev_cur is not None and sp == 1.0 and math.hypot(op[0] - prev_cur[0], op[1] - prev_cur[1]) > 7:
                pts = [(prev_cur[0] + (op[0] - prev_cur[0]) * (0.5 + 0.5 * j / 4), prev_cur[1] + (op[1] - prev_cur[1]) * (0.5 + 0.5 * j / 4)) for j in range(5)]
            prev_cur = op
            cur = {"pts": pts, "angle": ang, "size": base_cursor * main[2] ** 0.5 * bounce(st)}
        else:
            prev_cur = None
        ui = bisect.bisect_right(url_ts, st) - 1
        plan.append({"ot": ot, "st": st, "cam": main, "subcams": subcams, "cursor": cur, "ff": sp,
                     "url": display_url(urls[max(0, ui)][1], a.url_label)})

    # ---------- shared state for workers
    caps, open_cap = [], None
    for e in events:
        if e["type"] == "caption":
            if open_cap:
                caps.append((open_cap[0], e["t"], open_cap[1]))
            open_cap = (e["t"], e["text"])
        elif e["type"] == "caption_end" and open_cap:
            caps.append((open_cap[0], e["t"] + 0.6, open_cap[1]))
            open_cap = None
    if open_cap:
        caps.append((open_cap[0], T1, open_cap[1]))
    caps = [(st_, (caps[i + 1][0] if i + 1 < len(caps) and caps[i + 1][0] - en < 0.9 else en), tx) for i, (st_, en, tx) in enumerate(caps)]
    bad, nav = [], None
    for e in events:
        if e["type"] == "nav":
            nav = e["t"]
        elif e["type"] == "ready" and nav is not None:
            bad.append((nav, e["t"] + 0.15))
            nav = None
    win_track = None
    if (run / "windows.jsonl").exists():
        wl = [json.loads(l) for l in open(run / "windows.jsonl") if l.strip()]
        if wl:
            win_track = {"ts": [w["t"] for w in wl], "rects": [w["rects"] for w in wl]}
    G.update(win_track=win_track)
    G.update(a=a, run=run, W=W, H=H, css=css, OW=OW, OH=OH, L=L, plan=plan, accent=hex2rgb(a.accent),
             fs={"ts": [f["t"] for f in frames], "names": [f["f"] for f in frames], "bad": bad},
             bg=make_background(OW, OH, a.bg) if a.style != "plain" else None, static=build_static(a, OW, OH, L),
             hls=[e for e in events if e["type"] == "highlight"], clicks=[e for e in events if e["type"] == "click"],
             keys=[e for e in events if e["type"] == "key"], chapters=[e for e in events if e["type"] == "chapter"], caps=caps)

    # ---------- render in parallel chunks
    tmpd = Path(tempfile.mkdtemp(prefix="vdm-compose-", dir=outp.parent))
    nw = max(1, min(a.workers, n // (a.fps * 2) or 1))
    bounds = [round(n * i / nw) for i in range(nw + 1)]
    jobs = [(bounds[i], bounds[i + 1], str(tmpd / f"part{i:03d}.mp4")) for i in range(nw)]
    print(f"plan: {n} frames @ {a.fps} fps, {sum(len(p['subcams']) > 1 for p in plan)} motion-blurred, "
          f"{sum(p['ff'] > 1 for p in plan)} fast-forward; rendering with {nw} workers", file=sys.stderr, flush=True)
    ctx = mp.get_context("fork")
    with ctx.Pool(nw) as pool:
        parts = pool.map(render_chunk, jobs)
    lst = tmpd / "list.txt"
    lst.write_text("".join(f"file '{p}'\n" for p in parts))
    video = outp.with_suffix(".video.mp4")
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(lst),
                    "-c", "copy", "-movflags", "+faststart", str(video)], check=True)
    for p in parts:
        Path(p).unlink()
    lst.unlink()
    tmpd.rmdir()

    # ---------- audio (fast-forwarded spans are silent)
    report = {"duration_out": round(o_to - o_from, 2), "fps": a.fps, "source_span": round(T1 - T0, 2),
              "dead_mode": a.dead, "fast_forward_spans": sum(1 for s_ in tm.segs if s_[2] > 1),
              "zoom_regions": len(cam.R), "motion_blurred_frames": sum(len(p["subcams"]) > 1 for p in plan), "audio": None}
    clicks = G["clicks"]
    if audio and not a.no_audio:
        mixed = outp.with_suffix(".audio.wav")
        ins, flt = [], []
        for i, seg in enumerate(audio):
            ins += ["-i", str(run / "audio" / seg["file"])]
            off = max(0, int((seg["t0"] - T0 - a.audio_offset) * 1000))
            flt.append(f"[{i}:a]aresample=48000,aformat=channel_layouts=stereo,adelay={off}|{off}[a{i}]")
        mix = "".join(f"[a{i}]" for i in range(len(audio))) + f"amix=inputs={len(audio)}:normalize=0,apad,atrim=0:{T1 - T0:.3f}[full]"
        n_s = len(tm.segs)
        parts_f = [f"[full]asplit={n_s}" + "".join(f"[f{j}]" for j in range(n_s))]
        for j, (sa, sb, spd) in enumerate(tm.segs):
            if spd == 1.0:
                parts_f.append(f"[f{j}]atrim={sa - T0:.3f}:{sb - T0:.3f},asetpts=PTS-STARTPTS[p{j}]")
            elif spd > 1:
                dur = (sb - sa) / spd
                parts_f.append(f"[f{j}]anullsink;aevalsrc=0|0:d={dur:.3f}:s=48000,aformat=channel_layouts=stereo[p{j}]")
            else:
                parts_f.append(f"[f{j}]anullsink;aevalsrc=0|0:d=0.001:s=48000,aformat=channel_layouts=stereo[p{j}]")
        concat = "".join(f"[p{j}]" for j in range(n_s)) + f"concat=n={n_s}:v=0:a=1[cut]"
        tail = f"[cut]atrim={o_from:.3f}:{o_to:.3f},asetpts=PTS-STARTPTS[out]"
        fc = ";".join(flt + [mix] + parts_f + [concat, tail])
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *ins, "-filter_complex", fc, "-map", "[out]",
                        "-ac", "2", str(mixed)], check=True)
        vol = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(mixed), "-af", "volumedetect", "-f", "null", "-"],
                             capture_output=True, text=True).stderr
        mean = next((l.split(":")[1].strip() for l in vol.splitlines() if "mean_volume" in l), "?")
        peak = next((l.split(":")[1].strip() for l in vol.splitlines() if "max_volume" in l), "?")
        sd = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(mixed), "-af", "silencedetect=noise=-45dB:d=0.12", "-f", "null", "-"],
                            capture_output=True, text=True).stderr
        onsets = [0.0] if "silence_start: 0" not in sd else []
        onsets += [round(float(l.split("silence_end:")[1].split("|")[0]), 2) for l in sd.splitlines() if "silence_end:" in l]
        report["audio"] = {"segments": len(audio), "mean": mean, "peak": peak, "onsets_out": onsets[:60],
                           "clicks_out": [round(tm.out(e["t"]) - o_from, 2) for e in clicks if o_from <= tm.out(e["t"]) <= o_to][:60],
                           "silent": peak.startswith("-91") or peak.startswith("-inf"), "tap_reports": [s_.get("report") for s_ in audio]}
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(video), "-i", str(mixed), "-map", "0:v",
                        "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart",
                        str(outp)], check=True)
        video.unlink()
        mixed.unlink()
    else:
        video.rename(outp)

    # ---------- timeline + chapters
    tl = {"duration": round(tm.duration, 3), "chapters": [], "captions": [], "stills": []}
    chapters = G["chapters"]
    for i, e in enumerate(chapters):
        nxt = chapters[i + 1]["t"] if i + 1 < len(chapters) else T1
        tl["chapters"].append({"n": i + 1, "title": e["title"], "start": round(tm.out(e["t"]), 3), "end": round(tm.out(nxt), 3)})
    for st_, en_, tx in caps:
        tl["captions"].append({"start": round(tm.out(st_), 3), "end": round(tm.out(en_), 3), "text": tx})
    for e in events:
        if e["type"] == "still":
            tl["stills"].append({"name": e["name"], "at": round(tm.out(e["t"]), 3)})
    (outp.parent / "timeline.json").write_text(json.dumps(tl, ensure_ascii=False, indent=1))
    if a.chapters or a.gif:
        cd = outp.parent / "chapters"
        cd.mkdir(exist_ok=True)
        for c in tl["chapters"]:
            if c["end"] - c["start"] < 0.5:
                continue
            slug = f"{c['n']:02d}-" + "".join(ch_ if ch_.isalnum() else "-" for ch_ in c["title"])[:40]
            clip = cd / f"{slug}.mp4"
            subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", str(c["start"]), "-to", str(c["end"]),
                            "-i", str(outp), "-c:v", "libx264", "-crf", "20", "-pix_fmt", "yuv420p", "-c:a", "aac",
                            "-movflags", "+faststart", str(clip)], check=True)
            if a.gif:
                subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(clip), "-vf",
                                "fps=15,scale=960:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=192[p];[b][p]paletteuse=dither=bayer:bayer_scale=4",
                                str(clip.with_suffix(".gif"))], check=True)
    report["outputs"] = str(outp)
    (outp.parent / "compose_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1))
    print(json.dumps({k: v for k, v in report.items() if k != "audio"} | {"audio": report["audio"] and {k: v for k, v in report["audio"].items() if k != "tap_reports"}}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
