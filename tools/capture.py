"""Screenshots + a short screen recording of the triage UI, for the README.

  pip install playwright && playwright install chromium
  python tools/capture.py --triage http://localhost:8095 --prometheus http://localhost:9090 --out docs/img
Run it after tools/incident.py has finished, so the incident is closed and the postmortem has final numbers.
"""
import argparse
import glob
import subprocess
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

ap = argparse.ArgumentParser()
ap.add_argument("--triage", default="http://localhost:8095")
ap.add_argument("--prometheus", default="http://localhost:9090")
ap.add_argument("--out", default="docs/img")
args = ap.parse_args()
out = Path(args.out)
out.mkdir(parents=True, exist_ok=True)
vid = Path(tempfile.mkdtemp())

with sync_playwright() as p:
    browser = p.chromium.launch()
    ctx = browser.new_context(viewport={"width": 1440, "height": 900}, record_video_dir=str(vid),
                              record_video_size={"width": 1440, "height": 900})
    page = ctx.new_page()
    page.goto(args.triage)
    page.wait_for_selector(".item", timeout=60_000)
    page.wait_for_timeout(3000)
    page.screenshot(path=str(out / "incident.png"))
    page.mouse.wheel(0, 600)
    page.wait_for_timeout(1500)
    page.screenshot(path=str(out / "alerts-timeline.png"))
    page.locator("pre").scroll_into_view_if_needed()
    page.wait_for_timeout(1500)
    page.screenshot(path=str(out / "postmortem.png"))
    page.locator("pre").evaluate("e => e.scrollBy(0, 400)")
    page.wait_for_timeout(1500)
    page.evaluate("window.scrollTo(0, 0)")
    page.wait_for_timeout(1500)
    if page.locator(".item").count() > 1:
        page.locator(".item").nth(1).click()
        page.wait_for_timeout(2500)
        page.locator(".item").first.click()
        page.wait_for_timeout(2000)
    page.goto(f"{args.prometheus}/alerts")
    page.wait_for_timeout(3000)
    page.screenshot(path=str(out / "prometheus-alerts.png"))
    ctx.close()
    browser.close()

webm = glob.glob(str(vid / "*.webm"))[0]
subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", webm, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-an",
                "-vf", "scale=1280:-2", str(out / "demo.mp4")], check=True)
subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", "1", "-i", webm, "-vf",
                "fps=4,scale=960:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=64:stats_mode=diff[p];"
                "[b][p]paletteuse=dither=none:diff_mode=rectangle", str(out / "demo.gif")], check=True)
print("captured", sorted(x.name for x in out.iterdir()))
