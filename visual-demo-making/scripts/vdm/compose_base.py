"""Shared compose helpers (kept stable: stills.py / review_sheet.py import font, hex2rgb, to_frame_space)."""
import json
from pathlib import Path
from PIL import Image, ImageFont

FONT_CANDIDATES = ["/System/Library/Fonts/PingFang.ttc", "/System/Library/Fonts/Hiragino Sans GB.ttc",
                   "/System/Library/Fonts/STHeiti Medium.ttc", "/Library/Fonts/Arial Unicode.ttf",
                   "/System/Library/Fonts/Supplemental/Arial Unicode.ttf"]


def font(size):
    for f in FONT_CANDIDATES:
        if Path(f).exists():
            try:
                return ImageFont.truetype(f, size)
            except Exception:
                pass
    return ImageFont.load_default()


FALLBACK_FONT = "/System/Library/Fonts/Supplemental/Arial Unicode.ttf"
_fit_cache = {}


def fit(f, text):
    """f, or a same-size fallback font when f lacks a glyph in text. Hiragino Sans GB has no ² ³ ⌘ ⇧ ⌥ ⏎ ⌫ (drawn as
    tofu boxes: a desktop demo caption 'x²' and every macOS key chip hit this); Arial Unicode covers them and CJK."""
    key = (id(f), text)
    if key in _fit_cache:
        return _fit_cache[key]
    nd = f.getmask("\uffff").getbbox()
    ok = all(ch.isspace() or f.getmask(ch).getbbox() != nd for ch in set(str(text)))
    out = f
    if not ok and Path(FALLBACK_FONT).exists():
        out = ImageFont.truetype(FALLBACK_FONT, int(getattr(f, "size", 20)))
    _fit_cache[key] = out
    return out


def hex2rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


# ---------------------------------------------------------------- loading
def to_frame_space(events, frame_w, frame_h):
    """Rewrite every coordinate into frame-pixel space using the `surface` event in force at that time
    (the CSS viewport can change mid-run, e.g. per-site browser zoom). Returns the mean CSS->px scale."""
    scale, scales = None, []
    for e in events:
        if e["type"] == "surface":
            scale = frame_w / e["w"]
            scales.append(scale)
            e["w"], e["h"] = frame_w, frame_h
            continue
        k = scale or 1.0
        for key in ("x", "y"):
            if isinstance(e.get(key), (int, float)):
                e[key] *= k
        for key in ("p0", "p1", "c"):
            if isinstance(e.get(key), list):
                e[key] = [v * k for v in e[key]]
        if isinstance(e.get("bbox"), dict):
            e["bbox"] = {kk: vv * k for kk, vv in e["bbox"].items()}
    return sum(scales) / len(scales) if scales else 1.0


def load_run(run):
    frames = [json.loads(l) for l in open(run / "frames.jsonl") if l.strip()]
    events = [json.loads(l) for l in open(run / "events.jsonl") if l.strip()]
    events.sort(key=lambda e: e["t"])
    fw, fh = Image.open(run / "frames" / frames[0]["f"]).size
    css_scale = to_frame_space(events, fw, fh)
    surf = {"w": fw, "h": fh, "css_scale": css_scale}
    audio = [json.loads(l) for l in open(run / "audio.jsonl")] if (run / "audio.jsonl").exists() else []
    return frames, events, surf, audio



def camera_targets(events, W, H, aspect, mode, max_zoom, T1, css=1.0):
    """Intervals [(start, end, rect)] where the camera should frame rect (x,y,w,h) in surface CSS px."""
    if mode == "off":
        return []
    out = []
    breaking = {"scroll", "nav", "chapter"}
    evs = events

    def rect_for(b, scale=None, kind=""):
        bw, bh = max(b["width"], 20 * css), max(b["height"], 16 * css)
        area = bw * bh / (W * H)
        if scale is None:
            if kind == "highlight":
                pad_w, pad_h = bw * 1.35 + 120 * css, bh * 1.35 + 90 * css
            else:
                if area > 0.10 or bw > W * 0.5:
                    return None   # big target: no zoom, the whole page is the context
                pad_w, pad_h = max(bw * 3.2, 520 * css), max(bh * 6, 300 * css)
            w = max(pad_w, pad_h * aspect, W / max_zoom)
        else:
            w = W / float(scale)
        h = w / aspect
        if w > W * 0.87:   # less than ~1.15x: not worth moving the camera
            return None
        cx, cy = b["x"] + bw / 2, b["y"] + bh / 2
        x = min(max(cx - w / 2, 0), W - w)
        y = min(max(cy - h / 2, 0), H - h)
        return (x, y, w, h)

    for i, e in enumerate(evs):
        if e["type"] not in ("focus", "zoom"):
            continue
        if e["type"] == "zoom" and not e.get("bbox"):
            continue
        z = e.get("zoom", "auto") if e["type"] == "focus" else (e.get("scale") or "auto")
        if z is False or z == "off":
            continue
        scale = None if z in ("auto", True, None) else float(z)
        r = rect_for(e["bbox"], scale, e.get("kind", "") if e["type"] == "focus" else "highlight")
        if not r:
            continue
        # a click that leaves the page: don't push in on the link (the new page would open cropped)
        if e["type"] == "focus" and any(f["type"] == "nav" and e["t"] < f["t"] < e["t"] + 4.0 and
                                        not any(g["type"] in ("focus", "zoom") and e["t"] < g["t"] < f["t"] for g in evs)
                                        for f in evs[i + 1:i + 40]):
            continue
        start = e["t"] - 0.05
        last_act = e.get("t_end", e["t"])
        end = None
        for f in evs[i + 1:]:
            if f["type"] in breaking or f["type"] in ("focus", "zoom"):
                end = f["t"] - (0.15 if f["type"] in breaking else 0)
                break
            if f["type"] == "move":
                x, y = f["p1"]
                if not (r[0] <= x <= r[0] + r[2] and r[1] <= y <= r[1] + r[3]):
                    end = f["t"]
                    break
            if f["type"] == "highlight":   # pointing at something else ends this shot; inside it extends it
                hb = f["bbox"]
                hx, hy = hb["x"] + hb["width"] / 2, hb["y"] + hb["height"] / 2
                if not (r[0] <= hx <= r[0] + r[2] and r[1] <= hy <= r[1] + r[3]):
                    end = f["t"]
                    break
            if f["type"] in ("click", "key", "type", "highlight", "down", "up"):   # captions are not activity
                last_act = max(last_act, f.get("t_end", f["t"]))
            if f["t"] - last_act > 1.8:
                end = last_act + 1.4
                break
        end = min(end or last_act + 1.4, T1)
        if e["type"] == "zoom" and e.get("t_end"):
            end = max(end, e["t_end"])
        if end - start > 0.4:
            out.append((start, end, r, e.get("kind", "") if e["type"] == "focus" else "zoom"))
    return out


