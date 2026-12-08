"""Login is mandatory: every demo runs as the user's real Chrome identity.

- cookies_from_chrome(): reads the user's Chrome cookies for the demo's domains through the explicit OpenCLI profile
  (extension chrome.cookies, httpOnly included) and returns them IN MEMORY (Playwright format) + the real UA.
  Never write them to disk, logs, run dirs or messages.
- check_login(): the demo must prove it is logged in (login.check target or JS) before capture starts.
"""
import json, subprocess
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
LOCAL_HOSTS = ("localhost", "127.0.0.1", "[::1]", "")


def is_local(url):
    u = urlsplit(url or "")
    return u.scheme == "file" or (u.hostname or "") in LOCAL_HOSTS or (u.hostname or "").endswith((".localhost", ".test"))


def site_domain(url):
    host = urlsplit(url).hostname or ""
    parts = host.split(".")
    if len(parts) >= 3 and len(parts[-1]) == 2 and parts[-2] in ("co", "com", "org", "net", "ac", "gov", "edu"):
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def login_domains(cfg):
    doms = set(cfg.get("login", {}).get("domains", []))
    if cfg.get("start_url") and not is_local(cfg["start_url"]):
        doms.add(site_domain(cfg["start_url"]))
    for st in cfg.get("steps", []):
        if isinstance(st, dict) and isinstance(st.get("goto"), str) and not is_local(st["goto"]):
            doms.add(site_domain(st["goto"]))
    return sorted(doms)


def cookies_from_chrome(cfg):
    oc = cfg.get("opencli", {})
    if not oc.get("profile"):
        raise SystemExit("login is mandatory: set opencli.profile (the user's logged-in Chrome profile) in demo.yaml")
    doms = login_domains(cfg)
    if not doms:
        return [], None
    r = subprocess.run(["node", str(HERE / "drivers" / "oc_cookies.mjs"), "--profile", oc["profile"],
                        "--session", oc.get("session", "vdm-cookies") + "-ck", "--domains", ",".join(doms)],
                       capture_output=True, text=True, timeout=90)
    subprocess.run(["opencli", "--profile", oc["profile"], "browser", oc.get("session", "vdm-cookies") + "-ck", "unbind"],
                   capture_output=True)
    if r.returncode:
        raise SystemExit(f"could not read Chrome cookies via OpenCLI ({r.stderr.strip()[-300:]})")
    data = json.loads(r.stdout)
    out = []
    for c in data["cookies"]:
        pc = {"name": c["name"], "value": c["value"], "domain": c["domain"], "path": c.get("path", "/"),
              "secure": bool(c.get("secure")), "httpOnly": bool(c.get("httpOnly")),
              "sameSite": {"no_restriction": "None", "lax": "Lax", "strict": "Strict"}.get(c.get("sameSite", ""), "Lax")}
        if c.get("expirationDate"):
            pc["expires"] = float(c["expirationDate"])
        if pc["sameSite"] == "None" and not pc["secure"]:
            pc["sameSite"] = "Lax"
        out.append(pc)
    return out, data.get("userAgent")


def check_login(drv, cfg, actor=None):
    """Raise unless the page proves a logged-in state. Local test pages are exempt."""
    url = drv.state().get("url", "")
    if is_local(url):
        return "local page (no login needed)"
    lg = cfg.get("login", {})
    if lg.get("none"):
        # explicit declaration: this site has NO account system for the user (internal tool without auth, public
        # marketing site). Cookies were still imported from the user's Chrome. Never use this for a site where the
        # user has an account — that is a logged-out recording, which is forbidden.
        return f"no account system declared: {lg['none']}"
    chk = lg.get("check")
    if not chk:
        raise SystemExit("login is mandatory: add login.check (a target only visible when signed in, e.g. "
                         "GitHub 'js:!!(document.querySelector(\"meta[name=user-login]\")||{}).content', or a target) to demo.yaml")
    if isinstance(chk, str) and chk.startswith("js:"):
        ok = bool(drv.js(chk[3:]))
    else:
        import time
        ok, t_end = False, time.time() + 12
        while time.time() < t_end and not ok:
            try:
                ok = bool(drv.locate(chk).get("found"))
            except Exception:
                pass
            if not ok:
                drv.sleep(0.4)
    if not ok:
        raise SystemExit(f"NOT LOGGED IN at {url} (login.check {chk!r} failed) — refusing to record. "
                         "Sign in in your Chrome (OpenCLI profile), then re-run.")
    return f"logged in ({chk})"
