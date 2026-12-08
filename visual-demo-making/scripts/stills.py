#!/usr/bin/env python3
"""Step screenshots for a run: clean full frames, element crops, numbered annotated callouts, and a
step-by-step tutorial page (steps.md) + contact sheet — the 图文教程 half of a demo.

  python3 stills.py RUN_DIR [--auto clicks] [--pad 28] [--accent "#FF7A00"] [--scale 1.0]

Sources: every `still` event (explicit), plus with --auto clicks a frame just before each click (target visible,
nothing pressed yet). Frames are the CLEAN capture (no drawn cursor) — the annotated copy adds a box, a number
badge and the label instead. Output: RUN_DIR/stills/NN-name.png, NN-name.crop.png, annotated/NN-name.png,
steps.md, stills_sheet.jpg, stills.json.
"""
import argparse, bisect, json, re
from pathlib import Path
from PIL import Image, ImageDraw
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from compose import font, fit, hex2rgb, to_frame_space


def slug(s):
    return re.sub(r"[^\w一-鿿-]+", "-", s).strip("-")[:48] or "still"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run", type=Path)
    ap.add_argument("--auto", choices=["none", "clicks"], default="none")
    ap.add_argument("--pad", type=int, default=28, help="crop padding in CSS px")
    ap.add_argument("--accent", default="#FF7A00")
    ap.add_argument("--scale", type=float, default=1.0, help="downscale saved PNGs (1.0 = capture resolution)")
    a = ap.parse_args()
    run = a.run
    frames = [json.loads(l) for l in open(run / "frames.jsonl") if l.strip()]
    ts = [f["t"] for f in frames]
    events = sorted((json.loads(l) for l in open(run / "events.jsonl") if l.strip()), key=lambda e: e["t"])
    fw, fh = Image.open(run / "frames" / frames[0]["f"]).size
    css = to_frame_space(events, fw, fh)   # all coordinates now in frame pixels
    s = css   # used only for sizes (badge, padding, strokes) below
    acc = hex2rgb(a.accent)
    out, ann = run / "stills", run / "annotated"
    out.mkdir(exist_ok=True); ann.mkdir(exist_ok=True)

    shots, caption, chapter = [], None, None
    for e in events:
        if e["type"] == "caption":
            caption = e["text"]
        elif e["type"] == "chapter":
            chapter = e["title"]
        elif e["type"] == "still":
            shots.append({"t": e["t"] + 0.05, "name": e["name"], "bbox": e.get("bbox"), "crop": e.get("crop"),
                          "label": e.get("label") or "", "caption": caption, "chapter": chapter})
        elif e["type"] == "click" and a.auto == "clicks":
            shots.append({"t": e["t"] - 0.12, "name": f"click-{e.get('label') or 'target'}", "bbox": e.get("bbox"),
                          "crop": False, "label": (e.get("label") or "")[:30], "caption": caption, "chapter": chapter})
    shots.sort(key=lambda x: x["t"])
    f_badge, f_lbl = font(int(30 * s)), font(int(18 * s))
    rows = []
    for n, sh in enumerate(shots, 1):
        i = max(0, bisect.bisect_right(ts, sh["t"]) - 1)
        im = Image.open(run / "frames" / frames[i]["f"]).convert("RGB")
        base = f"{n:02d}-{slug(sh['name'])}"
        full = im if a.scale == 1 else im.resize((int(im.width * a.scale), int(im.height * a.scale)), Image.LANCZOS)
        full.save(out / f"{base}.png")
        row = {"n": n, "name": sh["name"], "file": f"stills/{base}.png", "chapter": sh["chapter"], "caption": sh["caption"],
               "frame_t": frames[i]["t"]}
        if sh["bbox"]:
            b = sh["bbox"]
            P = a.pad * s
            box = [max(0, b["x"] - P), max(0, b["y"] - P), min(im.width, b["x"] + b["width"] + P), min(im.height, b["y"] + b["height"] + P)]
            if sh["crop"]:
                im.crop(box).save(out / f"{base}.crop.png")
                row["crop"] = f"stills/{base}.crop.png"
            A = im.copy()
            d = ImageDraw.Draw(A, "RGBA")
            bx = [b["x"] - 6 * s, b["y"] - 6 * s, b["x"] + b["width"] + 6 * s, b["y"] + b["height"] + 6 * s]
            d.rounded_rectangle(bx, radius=int(8 * s), outline=acc + (255,), width=int(3 * s))
            r = int(17 * s)
            cx, cy = bx[0] - r * 0.4, bx[1] - r * 0.4
            cx, cy = max(r + 2, cx), max(r + 2, cy)
            d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=acc + (255,), outline=(255, 255, 255, 255), width=int(2 * s))
            d.text((cx, cy), str(n), font=f_badge, fill="white", anchor="mm")
            if sh["label"]:
                tw = d.textlength(sh["label"], font=fit(f_lbl, sh["label"]))
                lx, ly = bx[0] + r * 1.2, bx[1] - 34 * s if bx[1] > 40 * s else bx[3] + 6 * s
                d.rounded_rectangle((lx, ly, lx + tw + 20 * s, ly + 28 * s), radius=int(6 * s), fill=(20, 22, 28, 230))
                d.text((lx + 10 * s, ly + 14 * s), sh["label"], font=fit(f_lbl, sh["label"]), fill="white", anchor="lm")
            A.save(ann / f"{base}.png")
            row["annotated"] = f"annotated/{base}.png"
        rows.append(row)
    (run / "stills.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1))
    # steps.md — tutorial page skeleton (edit the wording; images are relative to RUN_DIR)
    title = "Demo"
    if (run / "demo.yaml").exists():
        import yaml
        title = (yaml.safe_load((run / "demo.yaml").read_text()) or {}).get("title", title)
    md, last_ch = [f"# {title}\n"], None
    for r_ in rows:
        if r_["chapter"] and r_["chapter"] != last_ch:
            md.append(f"\n## {r_['chapter']}\n")
            last_ch = r_["chapter"]
        md.append(f"{r_['n']}. {r_['caption'] or r_['name']}\n\n   ![{r_['name']}]({r_.get('annotated') or r_['file']})\n")
        if r_.get("crop"):
            md.append(f"   局部：![{r_['name']} 局部]({r_['crop']})\n")
    (run / "steps.md").write_text("\n".join(md))
    # contact sheet
    if rows:
        th = [Image.open(run / (r_.get("annotated") or r_["file"])).convert("RGB") for r_ in rows]
        tw_ = 640
        th = [t.resize((tw_, int(t.height * tw_ / t.width))) for t in th]
        cols = 3
        hh = max(t.height for t in th) + 34
        S = Image.new("RGB", (tw_ * cols, hh * ((len(th) + cols - 1) // cols)), "white")
        d = ImageDraw.Draw(S)
        f = font(18)
        for k, (t, r_) in enumerate(zip(th, rows)):
            x, y = (k % cols) * tw_, (k // cols) * hh
            S.paste(t, (x, y + 34))
            d.text((x + 6, y + 7), f"{r_['n']:02d} {r_['name']}  {(r_['caption'] or '')[:24]}", fill="black", font=f)
        S.save(run / "stills_sheet.jpg", quality=86)
    print(json.dumps({"stills": len(rows), "dir": str(out), "steps_md": str(run / "steps.md")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
