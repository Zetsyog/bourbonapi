# SPDX-License-Identifier: AGPL-3.0-or-later
# /// script
# requires-python = ">=3.12"
# dependencies = ["selenium>=4.20"]
# ///
"""Take the screenshots of the README (docs/screenshots/).

Needs a running instance with data (bourbonapi serve), Firefox and geckodriver:

    uv run scripts/screenshots.py

Options: --base-url (default http://127.0.0.1:8000), --scrutin and --deputy (the
pages shown), --firefox and --geckodriver (paths, when they are not found on their
own). On NixOS: --geckodriver $(nix build --no-link --print-out-paths
nixpkgs#geckodriver)/bin/geckodriver.

The shots are 1280 pixels wide. The script waits for the maps and the hemicycle
to be drawn before each shot.
"""

import argparse
import time
from pathlib import Path

from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.firefox.options import Options
from selenium.webdriver.firefox.service import Service
from selenium.webdriver.support.ui import WebDriverWait

OUT = Path(__file__).resolve().parent.parent / "docs/screenshots"
WIDTH, HEIGHT = 1280, 900
# A vote with pour, contre and abstentions, so every colour shows.
SCRUTIN = "VTANR5L17V10102"
# A deputy who votes often (the president of the Assemblée almost never votes).
DEPUTY = "PA795900"


def wait_for(driver: webdriver.Firefox, selector: str, count: int = 1) -> None:
    """Wait until the page holds at least count elements matching selector."""
    WebDriverWait(driver, 30).until(
        lambda d: len(d.find_elements(By.CSS_SELECTOR, selector)) >= count
    )
    time.sleep(0.5)  # let the last tiles and transitions settle


def shot(driver: webdriver.Firefox, url: str, path: Path, ready: str | None = None) -> None:
    driver.set_window_size(WIDTH, HEIGHT)
    driver.get(url)
    if ready:
        wait_for(driver, ready, 500)
    else:
        time.sleep(0.5)
    driver.save_screenshot(str(path))
    print(path)


def hemicycle_shot(driver: webdriver.Firefox, url: str, path: Path) -> None:
    """The hemicycle section of a scrutin page, coloured by vote, cropped to it."""
    driver.set_window_size(WIDTH, HEIGHT)
    driver.get(url)
    wait_for(driver, ".hemicycle circle", 500)
    driver.find_element(By.CSS_SELECTOR, "input[name=hemicycle-mode][value=vote]").click()
    # From 16 px above the heading to 24 px below the legend.
    top, height = driver.execute_script(
        """
        const h = [...document.querySelectorAll('h2')].find(e => e.textContent === 'Hémicycle');
        const wrap = document.querySelector('.hemicycle-wrap');
        const top = h.getBoundingClientRect().top + window.scrollY - 16;
        const bottom = wrap.getBoundingClientRect().bottom + window.scrollY + 24;
        return [top, bottom - top];
        """
    )
    # Size the viewport to the section: the window is larger than its viewport.
    chrome = driver.execute_script("return window.outerHeight - window.innerHeight")
    driver.set_window_size(WIDTH, int(height) + chrome)
    driver.execute_script("window.scrollTo(0, arguments[0])", top)
    time.sleep(0.5)
    driver.save_screenshot(str(path))
    print(path)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--scrutin", default=SCRUTIN)
    parser.add_argument("--deputy", default=DEPUTY)
    parser.add_argument("--firefox", help="path to the Firefox binary")
    parser.add_argument("--geckodriver", help="path to geckodriver")
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()

    options = Options()
    options.add_argument("--headless")
    if args.firefox:
        options.binary_location = args.firefox
    service = Service(args.geckodriver) if args.geckodriver else Service()
    args.out.mkdir(parents=True, exist_ok=True)
    base = args.base_url.rstrip("/")
    scrutin = f"{base}/scrutins/{args.scrutin}"

    driver = webdriver.Firefox(options=options, service=service)
    try:
        shot(
            driver,
            f"{base}/carte?scrutin={args.scrutin}",
            args.out / "carte.png",
            ready=".vote-map path",
        )
        shot(driver, scrutin, args.out / "scrutin.png")
        hemicycle_shot(driver, scrutin, args.out / "hemicycle.png")
        shot(driver, f"{base}/deputes/{args.deputy}", args.out / "depute.png")
    finally:
        driver.quit()


if __name__ == "__main__":
    main()
