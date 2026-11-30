"""Render desktop/frontend into desktop/dist.

CDN scripts in the templates are replaced with the pinned copies in
desktop/vendor so the app works offline. Run from the repository root:

    .venv/Scripts/python.exe desktop/scripts/build_frontend.py [--platform android]

The Android pages (`--platform android`) use a top bar instead of the sidebar, the
spelling keyboard, and `/api` over IPC (see frontend/src/mobile.js). Tauri's build hook
(scripts/prepare.mjs) passes it when building the APK.
"""

from __future__ import annotations

import argparse
import re
import shutil
from pathlib import Path

from jinja2 import Environment, FileSystemLoader

ROOT = Path(__file__).resolve().parents[2]
DESKTOP = ROOT / "desktop"
FRONTEND = DESKTOP / "frontend"
DIST = DESKTOP / "dist"
PAGES = {"index.html": "词间 · 练习", "stats.html": "词间 · 统计"}
CDN = re.compile(r"https://cdn\.jsdelivr\.net/npm/[^/\"]+/dist/([^\"]+)")


def render(platform: str = "desktop") -> dict[str, str]:
    # Jinja uses [[ ]] so Vue keeps {{ }}.
    env = Environment(loader=FileSystemLoader(FRONTEND / "templates"),
                      variable_start_string="[[", variable_end_string="]]", autoescape=True)
    pages = {}
    for name, title in PAGES.items():
        html = CDN.sub(lambda m: f"/vendor/{m.group(1)}", env.get_template(name).render(page_title=title, platform=platform))
        missing = [path for path in re.findall(r"/vendor/([^\"?]+)", html) if not (DESKTOP / "vendor" / path).is_file()]
        external = re.findall(r"(?:src|href)=\"(https?://[^\"]+)\"", html)
        if missing or external:
            raise SystemExit(f"{name}: missing vendor {missing}, external {external}")
        pages[name] = html
    return pages


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--platform", choices=("desktop", "android"), default="desktop")
    platform = parser.parse_args().platform
    pages = render(platform)
    if DIST.exists():
        shutil.rmtree(DIST)
    shutil.copytree(FRONTEND / "assets", DIST / "assets")
    shutil.copytree(FRONTEND / "src", DIST / "src", ignore=shutil.ignore_patterns("*.test.*"))
    shutil.copytree(DESKTOP / "vendor", DIST / "vendor", ignore=shutil.ignore_patterns("LICENSE-*"))
    for name, html in pages.items():
        (DIST / name).write_text(html, encoding="utf-8")
    print(f"wrote {DIST.relative_to(ROOT)} ({platform}): {', '.join(PAGES)}")


if __name__ == "__main__":
    main()
