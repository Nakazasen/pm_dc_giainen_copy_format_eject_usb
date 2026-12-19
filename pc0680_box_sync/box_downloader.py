"""PC0680 persistent-profile Box downloader (lazy-imports Selenium so desktop EXE stays lean)."""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Callable, List, Optional
from urllib.parse import quote_plus

from core.config import BOX_MAIN_URL, BOX_SSO_URL


def get_default_profile_dir() -> str:
    local_app = os.getenv("LOCALAPPDATA") or str(Path.home())
    return os.path.join(local_app, "PC0680_BoxSync", "chrome_profile")


class PersistentBoxDownloader:
    """Download software .zip archives from Box reusing a persistent PC0680 Chrome profile."""

    def __init__(
        self,
        *,
        download_dir: str,
        profile_dir: Optional[str] = None,
        sso_url: str = BOX_SSO_URL,
        main_url: str = BOX_MAIN_URL,
        logger: Callable[[str], None] = print,
    ) -> None:
        self.download_dir = download_dir
        self.profile_dir = profile_dir or get_default_profile_dir()
        self.sso_url = sso_url
        self.main_url = main_url
        self.logger = logger
        self.driver = None

    def start(self) -> None:
        from selenium import webdriver
        from selenium.webdriver.chrome.options import Options as ChromeOptions
        from selenium.webdriver.chrome.service import Service as ChromeService
        from webdriver_manager.chrome import ChromeDriverManager

        os.makedirs(self.download_dir, exist_ok=True)
        os.makedirs(self.profile_dir, exist_ok=True)

        options = ChromeOptions()
        options.add_argument(f"--user-data-dir={self.profile_dir}")
        options.add_argument("--disable-blink-features=AutomationControlled")
        options.add_argument("--start-maximized")
        options.add_experimental_option(
            "prefs",
            {
                "download.default_directory": os.path.abspath(self.download_dir),
                "download.prompt_for_download": False,
                "download.directory_upgrade": True,
                "safebrowsing.enabled": True,
            },
        )
        driver_path = ChromeDriverManager().install()
        self.driver = webdriver.Chrome(service=ChromeService(executable_path=driver_path), options=options)

    def stop(self) -> None:
        if self.driver is not None:
            try:
                self.driver.quit()
            except Exception:
                pass
            self.driver = None

    def ensure_logged_in(self, timeout_sec: int = 180) -> bool:
        """Open Box; if session expired, wait for authorized operator to sign in once on PC0680."""
        from selenium.webdriver.common.by import By
        from selenium.webdriver.support import expected_conditions as EC
        from selenium.webdriver.support.ui import WebDriverWait

        if not self.main_url:
            raise RuntimeError("Chưa cấu hình box_main_url trong config.local.json.")
        self.driver.get(self.main_url)
        try:
            WebDriverWait(self.driver, 15).until(
                EC.presence_of_element_located((By.CSS_SELECTOR, "input[type='search'], input[name='search']"))
            )
            return True
        except Exception:
            if self.sso_url:
                self.logger("Phiên Box hết hạn. Hãy xác thực đăng nhập trên cửa sổ Chrome của PC0680...")
                self.driver.get(self.sso_url)
            WebDriverWait(self.driver, timeout_sec).until(
                EC.presence_of_element_located((By.CSS_SELECTOR, "input[type='search'], input[name='search']"))
            )
            return True

    def download_list(self, software_list: List[str], wait_timeout: int = 180) -> List[str]:
        """Search and download each software code using the authenticated PC0680 session."""
        from selenium.webdriver.common.by import By
        from selenium.webdriver.support import expected_conditions as EC
        from selenium.webdriver.support.ui import WebDriverWait

        downloaded: List[str] = []
        dl_path = Path(self.download_dir)
        for keyword in software_list:
            kw = keyword.strip()
            if not kw:
                continue
            before = {p.name: p.stat().st_mtime for p in dl_path.glob("*.zip")}
            self.driver.get(f"{self.main_url}/search?query={quote_plus(kw)}")
            escaped = kw.replace('"', '\\"')
            target = WebDriverWait(self.driver, 20).until(
                EC.element_to_be_clickable((By.CSS_SELECTOR, f'a[data-resin-target*="item-name"][title*="{escaped}"]'))
            )
            target.click()
            dl_btn = WebDriverWait(self.driver, 20).until(
                EC.element_to_be_clickable((By.CSS_SELECTOR, "button[data-resin-target='download']"))
            )
            dl_btn.click()

            start = time.time()
            while time.time() - start < wait_timeout:
                partials = list(dl_path.glob("*.crdownload")) + list(dl_path.glob("*.tmp"))
                if not partials:
                    after = {p.name: p.stat().st_mtime for p in dl_path.glob("*.zip")}
                    new_files = [n for n, mt in after.items() if n not in before or mt > before[n]]
                    if new_files:
                        downloaded.extend(new_files)
                        break
                time.sleep(1.0)
        return downloaded
