"""Driver registry. A driver = one surface (browser via Playwright, browser via OpenCLI, desktop app...).
Every driver writes the SAME run-dir contract (see base.py), so actor / stills / compose never care which one ran."""


def get_driver(name, cfg, run_dir):
    if name == "playwright":
        from .playwright_drv import PlaywrightDriver as D
    elif name == "opencli":
        from .opencli_drv import OpenCLIDriver as D
    elif name in ("desktop", "desktop-macos"):
        from .desktop_macos import DesktopMacDriver as D
    else:
        raise SystemExit(f"unknown driver {name!r} (playwright | opencli | desktop-macos)")
    return D(cfg, run_dir)
