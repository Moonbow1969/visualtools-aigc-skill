#!/usr/bin/env python3
"""QA contact sheet for a composed demo: one frame per caption (mid-point) plus every chapter start, or --every N s.

  python3 review_sheet.py RUN_DIR/out/demo.mp4 [--timeline RUN_DIR/out/timeline.json] [--every 2.5] [--cols 3]
Writes <video>.review.jpg next to the video. Look at it (and at least one full playback) before delivering.
"""
import argparse, json, subprocess, tempfile
from pathlib import Path
from PIL import Image, ImageDraw
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from compose import font, fit


def grab(video, t, w):
    with tempfile.NamedTemporaryFile(suffix=".jpg") as f:
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{t:.3f}", "-i", str(video),
                        "-frames:v", "1", "-vf", f"scale={w}:-1", f.name], check=True)
        return Image.open(f.name).convert("RGB")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("video", type=Path); ap.add_argument("--timeline", type=Path); ap.add_argument("--every", type=float)
    ap.add_argument("--cols", type=int, default=3); ap.add_argument("--width", type=int, default=640)
    a = ap.parse_args()
    tl = json.loads((a.timeline or a.video.parent / "timeline.json").read_text())
    pts = []
    if a.every:
        t = 0.3
        while t < tl["duration"]:
            pts.append((t, "")); t += a.every
    else:
        for c in tl["chapters"]:
            pts.append((c["start"] + 0.8, f"§{c['n']} {c['title']}"))
        for c in tl["captions"]:
            pts.append(((c["start"] + c["end"]) / 2, c["text"]))
        pts.sort()
    ims = [grab(a.video, t, a.width) for t, _ in pts]
    w, h = ims[0].size
    fnt = font(18)
    rows = (len(ims) + a.cols - 1) // a.cols
    S = Image.new("RGB", (w * a.cols, (h + 30) * rows), "white")
    d = ImageDraw.Draw(S)
    for i, (im, (t, lab)) in enumerate(zip(ims, pts)):
        x, y = (i % a.cols) * w, (i // a.cols) * (h + 30)
        S.paste(im, (x, y + 30))
        d.text((x + 6, y + 5), f"{t:5.1f}s  {lab[:34]}", fill="black", font=fit(fnt, f"{t:5.1f}s  {lab[:34]}"))
    out = a.video.with_suffix(".review.jpg")
    S.save(out, quality=86)
    print(out)


if __name__ == "__main__":
    main()
