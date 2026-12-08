#!/usr/bin/env python3
"""Run a demo script (YAML) and record it: clean frames + event log (+ page audio).

  python3 demo_run.py run DEMO.yaml --out RUN_DIR [--driver playwright|opencli] [--headed] [--pace slow]
                                    [--rehearse] [--continue-on-error]
  python3 demo_run.py login --profile NAME --url https://app.example.com     (user signs in by hand, headed)
  python3 demo_run.py inspect DEMO.yaml|URL [--profile P] [--url U] [--click T ...] [--shot f.jpg] [--find "text:Issues"]  (author targets: list or test)
  python3 demo_run.py probe DEMO.yaml                                          (open start_url, report surface/fps, no steps)

Then: stills.py RUN_DIR  ·  compose.py RUN_DIR   (see SKILL.md)
"""
import argparse, json, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import yaml
from vdm.drivers import get_driver
from vdm.actor import Actor, SafetyStop, StepError
from vdm.chrome_login import check_login


def load(spec):
    cfg = yaml.safe_load(Path(spec).read_text())
    if not isinstance(cfg.get("steps"), list):
        sys.exit("demo spec needs a steps: list")
    return cfg


def summarize(run):
    fr = [json.loads(l) for l in open(run / "frames.jsonl") if l.strip()]
    if len(fr) < 2:
        return {"frames": len(fr)}
    ts = [f["t"] for f in fr]
    gaps = sorted(b - a for a, b in zip(ts, ts[1:]))
    return {"frames": len(fr), "span_s": round(ts[-1] - ts[0], 2), "avg_fps": round(len(fr) / (ts[-1] - ts[0]), 1),
            "median_gap_ms": round(gaps[len(gaps) // 2] * 1000), "max_gap_ms": round(gaps[-1] * 1000)}


def cmd_run(a):
    cfg = load(a.spec)
    if a.driver:
        cfg["driver"] = a.driver
    if a.pace:
        cfg["pace"] = a.pace
    if a.headed:
        cfg.setdefault("playwright", {})["headed"] = True
    run = Path(a.out)
    if run.exists() and any(run.iterdir()):
        sys.exit(f"{run} exists and is not empty — use a new run dir (runs are immutable evidence of the take)")
    run.mkdir(parents=True, exist_ok=True)
    (run / "demo.yaml").write_text(Path(a.spec).read_text())
    drv = get_driver(cfg.get("driver", "playwright"), cfg, run)
    t_start = time.time()
    drv.start(cfg.get("start_url"))
    try:
        login_state = check_login(drv, cfg)     # mandatory: never record a logged-out session
    except SystemExit:
        drv.close()
        raise
    print("login:", login_state, flush=True)
    if cfg.get("ready"):   # app-level readiness (SPA booted), e.g. "!!(window.app && window.app.graph)"
        t_end = time.time() + 60
        while time.time() < t_end and not drv.js(cfg["ready"]):
            drv.sleep(0.3)
        if time.time() >= t_end:
            drv.close()
            sys.exit(f"page never became ready: {cfg['ready']}")
    for js in cfg.get("setup", []):   # before capture: load a sample document/graph, close a tour (tab-local, cosmetic)
        drv.js(js)
        drv.sleep(0.6)
    actor = Actor(drv, cfg, run)
    status = "ok"
    try:
        if cfg.get("audio") in ("tap", True):
            actor._audio_restart()
        if not a.rehearse:
            drv.capture_start()
        drv.sleep(float(cfg.get("preroll", 0.8)))
        actor.run_steps(cfg["steps"], a.continue_on_error)
        drv.sleep(float(cfg.get("postroll", 1.0)))
    except SafetyStop as e:
        status = f"safety-stop: {e}"
    except StepError as e:
        status = f"error: {e}"
    finally:
        try:
            actor.close()
        finally:
            n = drv.capture_stop() if not a.rehearse else 0
            drv.write_meta(status=status, surface=drv.surface(), t_start=t_start, t_end=time.time(), frames=n,
                           login=login_state, login_source=getattr(drv, "login_source", "user Chrome (OpenCLI)"))
            drv.close()
    summ = summarize(run) if not a.rehearse else {}
    print(json.dumps({"run": str(run), "status": status, **summ, "warnings": drv.warnings}, ensure_ascii=False, indent=1))
    if status != "ok":
        sys.exit(1)


def cmd_login(a):
    from vdm.drivers.playwright_drv import login
    login(a.profile, a.url, a.channel)


def cmd_probe(a):
    cfg = load(a.spec)
    run = Path(a.out or f"/tmp/vdm-probe-{int(time.time())}")
    drv = get_driver(a.driver or cfg.get("driver", "playwright"), cfg, run)
    drv.start(cfg.get("start_url"))
    drv.capture_start()
    drv.sleep(3)
    n = drv.capture_stop()
    print(json.dumps({"surface": drv.surface(), "state": drv.state(), "frames_3s": n, "run": str(run)}, ensure_ascii=False, indent=1))
    drv.close()


INSPECT_JS = r"""(() => {
  const out = [], seen = new Set();
  const q = 'a,button,input,textarea,select,summary,[role=button],[role=tab],[role=link],[role=menuitem],[aria-label],h1,h2,h3,[contenteditable=true]';
  for (const el of document.querySelectorAll(q)) {
    const r = el.getBoundingClientRect();
    if (r.width < 4 || r.height < 4 || r.bottom < 0 || r.top > innerHeight * 3) continue;
    const text = (el.innerText || el.value || '').trim().replace(/\s+/g, ' ').slice(0, 50);
    const aria = el.getAttribute('aria-label') || el.getAttribute('placeholder') || el.getAttribute('title') || '';
    const id = el.id ? '#' + CSS.escape(el.id) : '';
    const sug = aria ? 'label:' + aria.slice(0, 50) : text ? 'text:' + text : id ? 'css:' + id : '';
    if (!sug || seen.has(sug)) continue; seen.add(sug);
    out.push({ y: Math.round(r.top), x: Math.round(r.left), w: Math.round(r.width), h: Math.round(r.height), tag: el.tagName.toLowerCase(), target: sug, id });
  }
  return out.sort((a, b) => a.y - b.y || a.x - b.x).slice(0, 220);
})()"""


def cmd_inspect(a):
    cfg = load(a.spec) if a.spec.endswith((".yaml", ".yml")) else {"start_url": a.spec, "steps": []}
    if a.profile:
        cfg.setdefault("opencli", {}).update({"profile": a.profile, "session": cfg.get("opencli", {}).get("session", "vdm-inspect")})
    run = Path(f"/tmp/vdm-inspect-{int(time.time())}")
    drv = get_driver(a.driver or cfg.get("driver", "playwright"), cfg, run)
    drv.start(a.url or cfg.get("start_url"))
    drv.sleep(1.5)
    for t in a.click or []:   # open menus/panels first (authoring multi-level UIs); same guard as the actor
        if t.startswith("key:"):
            drv.key(t[4:])
        else:
            loc = drv.locate(t)
            if not loc.get("found"):
                print("click target not found:", t); continue
            from vdm.actor import DANGER
            if DANGER.search(" ".join(str(loc.get(k, "")) for k in ("text", "aria", "href"))):
                print("refusing side-effect click in inspect:", t); continue
            b = loc["bbox"]; x, y = b["x"] + b["width"] / 2, b["y"] + b["height"] / 2
            drv.mouse_move(x, y); drv.mouse_down(x, y); drv.mouse_up(x, y)
        drv.sleep(1.2)
    for t in a.find or []:
        print(t, "->", json.dumps(drv.locate(t), ensure_ascii=False))
    if not a.find:
        if hasattr(drv, "inspect_items"):      # desktop: what OCR / Peekaboo can target right now
            for e in drv.inspect_items():
                print(f"{e['y']:>5} {e['x']:>5} {e['w']:>4}x{e['h']:<4} {e['via']:<9} {e['target']}")
        else:
            for e in drv.js(INSPECT_JS):
                print(f"{e['y']:>5} {e['x']:>5} {e['w']:>4}x{e['h']:<4} {e['tag']:<8} {e['target']}  {e['id']}")
    if a.shot:
        drv.capture_start(); drv.sleep(0.6); drv.capture_stop()
        import shutil
        fr = [json.loads(l) for l in open(run / "frames.jsonl") if l.strip()]
        if fr:
            shutil.copy(run / "frames" / fr[-1]["f"], a.shot); print("screenshot ->", a.shot)
    drv.close()


def cmd_doctor(a):
    """Desktop host readiness: tools installed, grants per component, which input route the driver will take."""
    import subprocess
    host = a.host
    pk_env = ('PATH=$HOME/.vdm/bin:/opt/homebrew/bin:/usr/local/bin:$PATH '
              'PEEKABOO_BRIDGE_SOCKET="$HOME/Library/Application Support/Peekaboo/bridge.sock"')
    def sh(cmd):
        full = ["bash", "-c", cmd] if host == "local" else ["ssh", "-o", "ConnectTimeout=8", host, cmd]
        r = subprocess.run(full, capture_output=True, text=True, timeout=60)
        return ((r.stdout or "") + (r.stderr or "")).strip()
    ver = sh("sw_vers -productVersion; whoami").splitlines()
    have = {k: sh(f"test -e {v} && echo yes || echo no") == "yes" for k, v in
            {"vdmctl": "~/.vdm/vdmctl", "VDMAgent": "~/.vdm/VDMAgent.app/Contents/MacOS/VDMAgent",
             "Peekaboo.app": "/Applications/Peekaboo.app"}.items()}
    have["peekaboo CLI"] = bool(sh(pk_env + " command -v peekaboo"))
    vd = {}
    if have["vdmctl"]:
        try:
            vd = json.loads(sh("~/.vdm/vdmctl ping"))
        except ValueError:
            pass
    agent = {}
    if have["VDMAgent"]:
        try:
            agent = json.loads(sh("open -g ~/.vdm/VDMAgent.app; sleep 1.5; "
                                  "echo '{\"op\":\"perm\",\"id\":1}' | nc -U -w 3 ~/.vdm/agent.sock"))
        except ValueError:
            pass
    pk = sh(pk_env + " peekaboo permissions status") if have["peekaboo CLI"] else ""
    route = "ssh" if vd.get("ax") else "agent"
    need = {"VDMAgent · Screen Recording": agent.get("screen"),
            "VDMAgent · Accessibility" + ("" if route == "agent" else " (not needed: input via SSH)"):
                agent.get("ax") if route == "agent" else True,
            "Peekaboo.app · Screen Recording": "Screen Recording (Required): Granted" in pk,
            "Peekaboo.app · Accessibility": "Accessibility (Required): Granted" in pk}
    print(f"host {host}: macOS {ver[0] if ver else '?'}, user {ver[1] if len(ver) > 1 else '?'}")
    for k, v in have.items():
        print(f"  {'✓' if v else '✗'} installed: {k}")
    print(f"  sshd Accessibility: {bool(vd.get('ax'))} → input route: {route}")
    for k, v in need.items():
        print(f"  {'✓' if v else '✗'} {k}")
    if not all(have.values()):
        print("Install: scripts/vdm/desktop/build_macos.sh HOST; Peekaboo per references/desktop.md §Set up a host.")
    if not all(need.values()):
        print("Grants are the USER's action (System Settings → Privacy & Security). After a VDMAgent rebuild the old row "
              "is stale: remove it (−) and re-add ~/.vdm/VDMAgent.app (+, ⌘⇧G).")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    r = sp.add_parser("run"); r.add_argument("spec"); r.add_argument("--out", required=True)
    r.add_argument("--driver"); r.add_argument("--headed", action="store_true"); r.add_argument("--pace")
    r.add_argument("--rehearse", action="store_true", help="run steps without capturing (script check)")
    r.add_argument("--continue-on-error", action="store_true")
    l = sp.add_parser("login"); l.add_argument("--profile", required=True); l.add_argument("--url", required=True); l.add_argument("--channel")
    p = sp.add_parser("probe"); p.add_argument("spec"); p.add_argument("--driver"); p.add_argument("--out")
    dd = sp.add_parser("doctor", help="desktop host readiness: tools, grants, input route"); dd.add_argument("host")
    i = sp.add_parser("inspect", help="list visible targets (or test --find targets) on a page; spec or URL")
    i.add_argument("spec"); i.add_argument("--url"); i.add_argument("--driver"); i.add_argument("--find", action="append")
    i.add_argument("--profile", help="OpenCLI profile (required when spec is a bare URL; login is mandatory)")
    i.add_argument("--click", action="append", help="click these targets first (or key:Escape); repeatable")
    i.add_argument("--shot", help="also save a screenshot of the state after the clicks")
    a = ap.parse_args()
    {"run": cmd_run, "login": cmd_login, "probe": cmd_probe, "inspect": cmd_inspect, "doctor": cmd_doctor}[a.cmd](a)


if __name__ == "__main__":
    main()
