#!/usr/bin/env python3
"""Download NYT crossword puzzles and solutions from the Seattle Times.

The Seattle Times runs the NYT crossword 5 weeks behind and keeps the last
7 days online. Each run downloads every puzzle from those 7 days that falls on
one of your chosen weekdays and isn't saved yet, so a computer that slept
through its scheduled run catches up next time.
"""

import argparse
import logging
import os
import sys
import time
from datetime import date, datetime
from typing import List, Optional
from urllib.parse import urljoin, urlparse

import requests
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

import crosswords_config as cfg

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
    handlers=[logging.StreamHandler()],
)
logger = logging.getLogger("nyt_crosswords")

# Print-dialog radio values on the site
PUZZLE, SOLUTION = "Puzzle", "Solution"
PRINT_OPTION = {PUZZLE: "1", SOLUTION: "4"}  # 4 = "Solution without clues"


def file_name(puzzle_date: date, kind: str) -> str:
    """e.g. '12-17-26-THU Puzzle.pdf' (crosswords_sync.py relies on this format)."""
    day = cfg.DAYS[puzzle_date.weekday()]
    return f"{puzzle_date.strftime('%m-%d-%y')}-{day} {kind}.pdf"


class NYTCrosswords:
    """Drives the Seattle Times crossword page in Chrome to fetch PDFs."""

    URL = "https://nytsyn.pzzl.com/cwd_seattle/"
    ALLOWED_PDF_HOSTS = {"nytsyn.pzzl.com"}
    MAX_PDF_BYTES = 20 * 1024 * 1024
    MAX_RETRIES = 3

    def __init__(self, headless: bool = True, wait_time: float = 15):
        options = Options()
        if headless:
            options.add_argument("--headless")
        options.add_argument("--window-size=1920,1080")
        if os.getenv("CHROME_BIN"):
            options.binary_location = os.environ["CHROME_BIN"]
        # The Chrome sandbox can't start inside an unprivileged container; only
        # disable it there, never on a normal desktop.
        if os.getenv("RUNNING_IN_CONTAINER") == "1":
            options.add_argument("--no-sandbox")
            options.add_argument("--disable-dev-shm-usage")
        self.options = options
        self.wait_time = wait_time
        # Selenium >= 4.6 finds or downloads a matching chromedriver itself.
        # In the container, CHROMEDRIVER points at the distro driver.
        driver_path = os.getenv("CHROMEDRIVER")
        self.service = Service(executable_path=driver_path) if driver_path else Service()
        self.driver = None

    def __enter__(self):
        self.driver = webdriver.Chrome(service=self.service, options=self.options)
        return self

    def __exit__(self, *exc):
        if self.driver:
            self.driver.quit()

    def _wait(self) -> WebDriverWait:
        return WebDriverWait(self.driver, self.wait_time, poll_frequency=0.1)

    def available_dates(self) -> List[date]:
        """Dates listed in the page's puzzle picker (newest and ~6 days back)."""
        self.driver.get(self.URL)
        toggle = self._wait().until(
            EC.element_to_be_clickable((By.CSS_SELECTOR, ".xwordjs-puzzle-list"))
        )
        toggle.click()
        items = self._wait().until(
            lambda d: toggle.find_elements(
                By.XPATH, "../*[contains(@class,'dropdown-menu')]//a"
            )
        )
        dates = {self._parse_date(i.get_attribute("textContent")) for i in items}
        dates.discard(None)
        if not dates:
            raise RuntimeError("Could not read any dates from the puzzle picker")
        return sorted(dates)

    @staticmethod
    def _parse_date(text: str) -> Optional[date]:
        try:
            return datetime.strptime(text.strip(), "%m/%d/%y").date()
        except (ValueError, AttributeError):
            return None

    def fetch(self, puzzle_date: date, kind: str) -> bytes:
        """Download one PDF, retrying a few times."""
        name = file_name(puzzle_date, kind)
        for attempt in range(1, self.MAX_RETRIES + 1):
            try:
                return self._fetch_once(puzzle_date, kind)
            except Exception as e:
                detail = str(e).strip().splitlines()[0] if str(e).strip() else ""
                logger.warning(
                    f"{name}: attempt {attempt}/{self.MAX_RETRIES} failed: "
                    f"{type(e).__name__} {detail}"
                )
                time.sleep(2 * attempt)
        raise RuntimeError(f"Gave up on {name}")

    def _fetch_once(self, puzzle_date: date, kind: str) -> bytes:
        driver = self.driver
        main_window = driver.current_window_handle
        # Load the puzzle for this date directly (the site routes on #/s/YYMMDD)
        driver.get("about:blank")
        driver.get(f"{self.URL}#/s/{puzzle_date.strftime('%y%m%d')}")
        wait = self._wait()
        wait.until(
            lambda d: self._parse_date(
                d.find_element(By.CSS_SELECTOR, ".xwordjs-puzzle-list").text
            )
            == puzzle_date
        )

        # Capture the PDF URL instead of letting Chrome open it in a new tab
        driver.execute_script(
            "window.__pdfUrl = null;"
            "window.open = function(u) { window.__pdfUrl = String(u); return null; };"
        )
        wait.until(
            EC.element_to_be_clickable((By.CSS_SELECTOR, ".xwordjs-print-button"))
        ).click()
        option = wait.until(
            EC.element_to_be_clickable((
                By.CSS_SELECTOR,
                ".xwordjs-print-menu input[name='print']"
                f"[value='{PRINT_OPTION[kind]}']",
            ))
        )
        if not option.is_selected():
            option.click()
        wait.until(
            EC.element_to_be_clickable((By.CSS_SELECTOR, ".modal-footer .btn"))
        ).click()

        def pdf_url(d):
            url = d.execute_script("return window.__pdfUrl;")
            if url:
                return url
            # Fallback if the site ever opens the PDF in a real new tab
            others = [h for h in d.window_handles if h != main_window]
            if others:
                d.switch_to.window(others[-1])
                url = d.current_url
                d.close()
                d.switch_to.window(main_window)
                return url if url not in ("", "about:blank") else None
            return None

        url = urljoin(self.URL, wait.until(pdf_url))
        return self.download_pdf(url)

    @classmethod
    def download_pdf(cls, url: str) -> bytes:
        """Fetch a PDF from the puzzle host only, with a size cap and type check."""
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.hostname not in cls.ALLOWED_PDF_HOSTS:
            raise ValueError(f"Refusing to fetch unexpected URL: {url}")
        with requests.get(
            url, timeout=30, stream=True, allow_redirects=False
        ) as response:
            response.raise_for_status()
            chunks, size = [], 0
            for chunk in response.iter_content(64 * 1024):
                size += len(chunk)
                if size > cls.MAX_PDF_BYTES:
                    raise ValueError(f"Response from {url} exceeds size limit")
                chunks.append(chunk)
        data = b"".join(chunks)
        if not data.startswith(b"%PDF"):
            raise ValueError(f"Response from {url} is not a PDF")
        return data


class LocalFolder:
    def __init__(self, path: str):
        self.path = os.path.abspath(os.path.expanduser(path))

    def __str__(self):
        return self.path

    def has(self, name: str) -> bool:
        return os.path.isfile(os.path.join(self.path, name))

    def save(self, name: str, data: bytes) -> None:
        os.makedirs(self.path, exist_ok=True)
        final = os.path.join(self.path, name)
        tmp = final + ".part"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, final)  # never leave a half-written PDF behind
        logger.info(f"Saved {final}")


class DriveFolder:
    def __init__(self, service_account_file: str, folder_id: str):
        from google.oauth2 import service_account
        from googleapiclient.discovery import build

        credentials = service_account.Credentials.from_service_account_file(
            os.path.expanduser(service_account_file),
            # drive.file: only files this service account creates
            scopes=["https://www.googleapis.com/auth/drive.file"],
        )
        self.service = build(
            "drive", "v3", credentials=credentials, cache_discovery=False
        )
        self.folder_id = folder_id
        self._existing: Optional[set] = None

    def __str__(self):
        return f"Google Drive folder {self.folder_id}"

    @staticmethod
    def _quote(value: str) -> str:
        return value.replace("\\", "\\\\").replace("'", "\\'")

    def has(self, name: str) -> bool:
        if self._existing is None:
            self._existing, token = set(), None
            query = f"'{self._quote(self.folder_id)}' in parents and trashed=false"
            while True:
                result = (
                    self.service.files()
                    .list(
                        q=query,
                        fields="nextPageToken, files(name)",
                        pageSize=1000,
                        pageToken=token,
                    )
                    .execute()
                )
                self._existing.update(f["name"] for f in result.get("files", []))
                token = result.get("nextPageToken")
                if not token:
                    break
        return name in self._existing

    def save(self, name: str, data: bytes) -> None:
        from googleapiclient.http import MediaInMemoryUpload

        media = MediaInMemoryUpload(data, mimetype="application/pdf", resumable=True)
        created = (
            self.service.files()
            .create(
                body={"name": name, "parents": [self.folder_id]},
                media_body=media,
                fields="id",
            )
            .execute()
        )
        self._existing.add(name)
        logger.info(f"Uploaded {name} to Google Drive (id {created.get('id')})")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Download NYT crossword puzzles and solutions from the Seattle Times.",
        epilog="Settings saved with --choose-days or the scheduler live in "
        f"{cfg.config_path()}; command-line options override them.",
    )
    parser.add_argument("--save_dir", help="Folder to save PDFs in (default: ./download)")
    parser.add_argument(
        "--days",
        help="Days to download, e.g. 'mon,wed,sun', 'weekdays', 'weekend' or 'all' "
        "(default: your saved choice, else all)",
    )
    parser.add_argument(
        "--choose-days",
        action="store_true",
        help="Open a Monday-Sunday checklist, save your choice and exit",
    )
    parser.add_argument(
        "--latest-only",
        action="store_true",
        help="Only look at the newest puzzle instead of the last 7 days",
    )
    parser.add_argument(
        "--google_service_account_file", help="Service account JSON for Drive upload"
    )
    parser.add_argument("--google_folder_id", help="Google Drive folder ID to upload to")
    parser.add_argument(
        "--headless",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Run Chrome without a window (default: on; --no-headless to watch)",
    )
    parser.add_argument(
        "--log_level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"],
    )
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    logger.setLevel(getattr(logging, args.log_level))
    config = cfg.load_config()

    if args.choose_days:
        days = cfg.choose_days(config.get("days"))
        if days is None:
            print("Cancelled; nothing changed.")
            return 1
        path = cfg.save_config({"days": days})
        print(f"Saved: {cfg.describe_days(days)} -> {path}")
        return 0

    # Resolve settings: command line > environment > config file > defaults
    try:
        days_text = args.days or os.getenv("NYT_CROSSWORDS_DAYS")
        days = (
            cfg.parse_days(days_text)
            if days_text
            else cfg.sort_days(config.get("days") or cfg.DAYS)
        )
    except ValueError as e:
        logger.error(str(e))
        return 2
    save_dir = args.save_dir or config.get("save_dir") or "./download"
    sa_file = args.google_service_account_file or config.get("google_service_account_file")
    folder_id = args.google_folder_id or config.get("google_folder_id")
    if bool(sa_file) != bool(folder_id):
        logger.error(
            "Drive upload needs both --google_service_account_file and --google_folder_id"
        )
        return 2

    destinations = [LocalFolder(save_dir)]
    if sa_file:
        try:
            destinations.append(DriveFolder(sa_file, folder_id))
        except Exception as e:
            logger.error(f"Could not set up Google Drive: {e}")
            return 1

    logger.info(
        f"Downloading {cfg.describe_days(days)} -> {', '.join(map(str, destinations))}"
    )

    failures = 0
    with NYTCrosswords(headless=args.headless) as site:
        try:
            dates = site.available_dates()
        except Exception as e:
            logger.error(f"Could not load the puzzle list (has the site changed?): {e}")
            return 1
        if args.latest_only:
            dates = dates[-1:]
        wanted = [d for d in dates if cfg.DAYS[d.weekday()] in days]
        logger.info(
            "On the site: "
            + ", ".join(f"{d:%a %m/%d}" for d in dates)
            + f" | matching your days: {len(wanted)}"
        )

        for puzzle_date in wanted:
            for kind in (PUZZLE, SOLUTION):
                name = file_name(puzzle_date, kind)
                try:
                    missing = [dest for dest in destinations if not dest.has(name)]
                except Exception as e:
                    logger.error(f"{name}: could not check destinations: {e}")
                    failures += 1
                    continue
                if not missing:
                    logger.info(f"{name}: already saved")
                    continue
                try:
                    data = site.fetch(puzzle_date, kind)
                except Exception as e:
                    logger.error(str(e))
                    failures += 1
                    continue
                for dest in missing:
                    try:
                        dest.save(name, data)
                    except Exception as e:
                        logger.error(f"{name}: could not save to {dest}: {e}")
                        failures += 1

    logger.info("Done" + (f" with {failures} error(s)" if failures else ""))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
