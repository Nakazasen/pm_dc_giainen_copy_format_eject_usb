import os
import time
from urllib.parse import quote_plus
from pathlib import Path

from core.config import BOX_SSO_URL as DEFAULT_BOX_SSO_URL, BOX_MAIN_URL as DEFAULT_BOX_MAIN_URL
from core.logger import write_log

SELENIUM_AVAILABLE = False
SELENIUM_ERROR = None
CHROMEDRIVER_PATH = None

try:
    from selenium import webdriver
    from selenium.webdriver.common.by import By
    from selenium.webdriver.common.keys import Keys
    from selenium.webdriver.support.ui import WebDriverWait
    from selenium.webdriver.support import expected_conditions as EC
    from selenium.webdriver.chrome.service import Service as ChromeService
    from selenium.webdriver.chrome.options import Options as ChromeOptions
    from selenium.common.exceptions import TimeoutException, WebDriverException, NoSuchElementException, ElementClickInterceptedException
    from webdriver_manager.chrome import ChromeDriverManager
    SELENIUM_AVAILABLE = True
except Exception as selenium_import_error:
    SELENIUM_AVAILABLE = False
    SELENIUM_ERROR = str(selenium_import_error)


def ensure_chromedriver(logger=print):
    """Đảm bảo có chromedriver, trả về đường dẫn hoặc None"""
    global CHROMEDRIVER_PATH
    if not SELENIUM_AVAILABLE:
        return None
    
    try:
        CHROMEDRIVER_PATH = ChromeDriverManager().install()
        logger(f"✅ Tải/Kiểm tra chromedriver bằng webdriver_manager: {CHROMEDRIVER_PATH}")
        return CHROMEDRIVER_PATH
    except Exception as e:
        logger(f"⚠️ Không thể tải chromedriver tự động: {e}")
        if SELENIUM_ERROR:
            logger(f"⚠️ Selenium lỗi: {SELENIUM_ERROR}")
    return None

ensure_chromedriver(logger=write_log)


class BoxDomAutomation:
    """Tự động hóa Box bằng Selenium (DOM)"""
    BOX_SSO_URL = DEFAULT_BOX_SSO_URL
    BOX_MAIN_URL = DEFAULT_BOX_MAIN_URL

    def __init__(self, username, password, download_dir=None, headless=False, logger=write_log):
        if not SELENIUM_AVAILABLE:
            raise RuntimeError("Selenium chưa khả dụng, không thể dùng DOM automation.")
        self.username = username
        self.password = password
        default_download = download_dir or os.path.join(os.path.expanduser("~"), "Downloads")
        try:
            os.makedirs(default_download, exist_ok=True)
        except Exception as e:
            logger(f"⚠️ Không thể tạo thư mục tải xuống '{default_download}': {e}")
            default_download = download_dir
        self.download_dir = default_download
        self.headless = headless
        self.logger = logger or (lambda msg: None)
        self.driver = None
        self.wait = None
        self.driver_path = ensure_chromedriver(logger=self.logger)

    def start(self):
        if not self.driver_path:
            raise RuntimeError("Không tìm thấy chromedriver. Vui lòng cài đặt hoặc chỉ định đường dẫn.")
        options = ChromeOptions()
        options.add_argument("--disable-blink-features=AutomationControlled")
        options.add_argument("--disable-infobars")
        options.add_argument("--start-maximized")
        options.add_argument("--no-sandbox")
        options.add_argument("--disable-dev-shm-usage")
        if self.headless:
            options.add_argument("--headless=new")

        if self.download_dir:
            prefs = {
                "download.default_directory": self.download_dir,
                "download.prompt_for_download": False,
                "download.directory_upgrade": True,
                "safebrowsing.enabled": True,
            }
            options.add_experimental_option("prefs", prefs)

        try:
            service = ChromeService(executable_path=self.driver_path)
            self.driver = webdriver.Chrome(service=service, options=options)
            self.wait = WebDriverWait(self.driver, 40)
            self.logger("✅ Đã khởi tạo ChromeDriver cho DOM automation")
        except WebDriverException as e:
            raise RuntimeError(f"Không thể khởi tạo ChromeDriver: {e}")

    def stop(self):
        if self.driver:
            try:
                self.driver.quit()
            except Exception:
                pass
            finally:
                self.driver = None
                self.wait = None
                self.logger("✅ Đã đóng ChromeDriver")

    def _wait_for_any(self, locators, description, timeout=40, condition=EC.presence_of_element_located):
        if not self.driver:
            raise RuntimeError("ChromeDriver chưa được khởi tạo")

        wait = WebDriverWait(self.driver, timeout)
        conditions = []
        for by, value in locators:
            try:
                conditions.append(condition((by, value)))
            except Exception as e:
                self.logger(f"⚠️ DOM automation: Không thể tạo condition cho selector {by}={value}: {e}")

        if not conditions:
            raise TimeoutException(f"Không có selector hợp lệ cho {description}")

        try:
            wait.until(EC.any_of(*conditions))
        except Exception as e:
            raise TimeoutException(f"Không tìm thấy {description} bằng các selector đã cho: {e}")

        for by, value in locators:
            try:
                element = self.driver.find_element(by, value)
                if element:
                    return element
            except Exception:
                continue

        raise TimeoutException(f"Không tìm thấy {description} mặc dù điều kiện đã thỏa.")

    def login(self):
        if not self.BOX_SSO_URL:
            raise RuntimeError("Chưa cấu hình BOX_SSO_URL trong config.local.json.")
        if not self.driver:
            self.start()
        self.logger("🔐 Đang mở trang đăng nhập Okta/Box...")
        self.driver.get(self.BOX_SSO_URL)

        username_input = self._wait_for_any(
            [
                (By.ID, "okta-signin-username"),
                (By.NAME, "username"),
                (By.CSS_SELECTOR, "input[type='email']"),
                (By.ID, "idp-discovery-username"),
                (By.NAME, "identifier"),
                (By.CSS_SELECTOR, "input[name='identifier']"),
                (By.CSS_SELECTOR, "input[autocomplete='username']"),
            ],
            "ô Username",
            timeout=45,
            condition=EC.element_to_be_clickable
        )
        username_input.clear()
        username_input.send_keys(self.username)

        try:
            next_button = self.driver.find_element(By.ID, "idp-discovery-submit")
            if next_button.is_displayed() and next_button.is_enabled():
                self.logger("ℹ️ Phát hiện form login 2 bước, nhấn Next...")
                next_button.click()
                time.sleep(2)
        except Exception:
            pass

        password_input = self._wait_for_any(
            [
                (By.ID, "okta-signin-password"),
                (By.NAME, "password"),
                (By.CSS_SELECTOR, "input[type='password']"),
                (By.NAME, "credentials.passcode"),
            ],
            "ô Password",
            timeout=45,
            condition=EC.element_to_be_clickable
        )
        password_input.clear()
        password_input.send_keys(self.password)

        self.logger("🔐 Đang gửi thông tin đăng nhập...")
        password_input.send_keys(Keys.ENTER)

        try:
            sign_in_button = self._wait_for_any(
                [
                    (By.ID, "okta-signin-submit"),
                    (By.CSS_SELECTOR, "input[type='submit']"),
                    (By.XPATH, "//button[contains(@data-type,'save') or contains(@id,'sign-in')][not(@disabled)]"),
                ],
                "nút Sign In",
                timeout=10,
                condition=EC.element_to_be_clickable
            )
            sign_in_button.click()
        except TimeoutException:
            pass

    def wait_for_home(self, timeout=60):
        if not self.driver:
            raise RuntimeError("ChromeDriver chưa được khởi tạo")
        self.logger("⌛ Đang chờ trang Box hiển thị logo/header...")
        try:
            try:
                WebDriverWait(self.driver, min(10, timeout)).until(
                    lambda d: d.execute_script("return document.readyState") == "complete"
                )
            except Exception:
                pass

            try:
                if not self.driver.current_url.startswith(self.BOX_MAIN_URL):
                    self.logger("ℹ️ DOM automation: chuyển hướng tới trang Box chính thủ công.")
                    self.driver.get(self.BOX_MAIN_URL)
            except Exception as nav_err:
                self.logger(f"⚠️ Không thể tự điều hướng tới Box main: {nav_err}")

            self.wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "body")))
            self.wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "header")))

            try:
                header_logo = self._wait_for_any(
                    [
                        (By.CSS_SELECTOR, "header [aria-label='Box']"),
                        (By.CSS_SELECTOR, "[data-resin-target='logo']"),
                        (By.CSS_SELECTOR, "div.logo-wrapper"),
                        (By.CSS_SELECTOR, "div.logo-wrapper img"),
                        (By.CSS_SELECTOR, "div.logo-wrapper svg"),
                        (By.XPATH, "//span[contains(@class,'logo') and contains(translate(text(),'BOX','box'),'box')]"),
                    ],
                    "logo Box",
                    timeout=20,
                    condition=EC.visibility_of_element_located
                )
                if header_logo:
                    self.logger("✅ DOM automation: Đã nhận diện logo Box.")
            except TimeoutException:
                self.logger("⚠️ DOM automation: không thấy logo Box, thử dựa vào ô search.")

            search_input = self.ensure_search_input(timeout=timeout)
            if search_input:
                self.logger("✅ DOM automation: Đã nhận diện ô tìm kiếm.")
                return True
            return False
        except TimeoutException as e:
            raise TimeoutException(f"Không tìm thấy logo Box bằng DOM trong {timeout}s: {e}")

    def ensure_search_input(self, timeout=40):
        selectors = [
            (By.CSS_SELECTOR, "input[placeholder='Search files and folders']"),
            (By.CSS_SELECTOR, "input[placeholder*='Search'][type='search']"),
            (By.CSS_SELECTOR, "input[aria-label='Search files and folders']"),
            (By.CSS_SELECTOR, "input[aria-label*='Search'][type='search']"),
            (By.CSS_SELECTOR, "input[data-resin-target='search-bar-input']"),
            (By.CSS_SELECTOR, "div[data-testid='search-bar'] input"),
            (By.CSS_SELECTOR, "div[data-resin-component='search-bar'] input"),
            (By.CSS_SELECTOR, "input.bp_search_module_searchInput"),
            (By.CSS_SELECTOR, "input[class*='bp_search_module_searchInput']"),
            (By.CSS_SELECTOR, "input[name='search']"),
            (By.CSS_SELECTOR, "form[role='search'] input"),
            (By.XPATH, "//form[@role='search']//input"),
            (By.XPATH, "//input[@role='combobox' and @name='search']"),
            (By.XPATH, "//input[@role='combobox' and contains(@class,'search')]"),
        ]
        return self._wait_for_any(selectors, "ô tìm kiếm Box", timeout=timeout, condition=EC.element_to_be_clickable)

    def _build_search_result_locators(self, keyword):
        safe_keyword = keyword.strip()
        escaped = safe_keyword.replace('"', '\\"')
        lower_keyword = safe_keyword.lower()
        lower_escaped = lower_keyword.replace('"', '\\"')
        return [
            (By.CSS_SELECTOR, f'a[data-resin-target*="item-name"][title="{escaped}"]'),
            (By.CSS_SELECTOR, f'a[data-resin-target*="item-name"][title*="{escaped}"]'),
            (By.CSS_SELECTOR, f'a[data-resin-target*="item-name"] span[title="{escaped}"]'),
            (By.CSS_SELECTOR, f'a[data-resin-target*="item-name"] span[title*="{escaped}"]'),
            (By.XPATH, f'//div[@role="row"]//span[@title="{escaped}"]'),
            (By.XPATH, f'//div[@role="row"]//span[contains(@title,"{escaped}")]'),
            (By.XPATH, f'//span[contains(@class,"item-name") and normalize-space()="{escaped}"]'),
            (By.XPATH, f'//span[contains(@class,"item-name") and contains(normalize-space(),"{escaped}")]'),
            (By.XPATH, f'//span[contains(@class,"item-name") and contains(translate(normalize-space(),"ABCDEFGHIJKLMNOPQRSTUVWXYZ","abcdefghijklmnopqrstuvwxyz"),"{lower_escaped}")]'),
            (By.XPATH, f'//span[contains(@data-resin-target,"item-name") and contains(translate(., "ABCDEFGHIJKLMNOPQRSTUVWXYZ","abcdefghijklmnopqrstuvwxyz"),"{lower_escaped}")]'),
            (By.XPATH, f'//div[@role="option" or @role="row"]//span[contains(translate(., "ABCDEFGHIJKLMNOPQRSTUVWXYZ","abcdefghijklmnopqrstuvwxyz"),"{lower_escaped}")]'),
        ]

    def search(self, keyword):
        keyword = keyword.strip()
        encoded_keyword = quote_plus(keyword)
        search_url = f"{self.BOX_MAIN_URL}/search?query={encoded_keyword}"

        try:
            self.logger(f"🔍 Điều hướng trực tiếp tới trang tìm kiếm: {search_url}")
            self.driver.get(search_url)
            WebDriverWait(self.driver, 3).until(
                lambda d: keyword.lower() in d.title.lower() or d.find_elements(By.CSS_SELECTOR, "div[role='row']")
            )
            return
        except Exception as nav_err:
            self.logger(f"⚠️ Không thể điều hướng trực tiếp: {nav_err}. Thử nhập thủ công.")

        search_input = self.ensure_search_input(timeout=3)
        if not search_input:
            raise TimeoutException("Không tìm thấy ô tìm kiếm trên trang Box bằng DOM.")
        try:
            parent_container = search_input.find_element(By.XPATH, "./ancestor::form")
        except Exception:
            parent_container = None

        if parent_container:
            try:
                parent_container.click()
            except Exception:
                pass
        else:
            try:
                search_input.click()
            except Exception:
                self.driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", search_input)
                search_input.click()

        search_input.send_keys(Keys.CONTROL, 'a')
        search_input.send_keys(Keys.DELETE)
        search_input.send_keys(keyword)
        search_input.send_keys(Keys.ENTER)
        self.logger(f"🔍 Đang tìm '{keyword}' bằng DOM (fallback).")

    def open_item_from_results(self, keyword, timeout=10):
        locator_candidates = self._build_search_result_locators(keyword)

        result_description = f"kết quả tìm kiếm '{keyword}'"
        target = self._wait_for_any(
            locator_candidates,
            result_description,
            timeout=max(5, timeout // 2),
            condition=EC.presence_of_element_located
        )
        try:
            WebDriverWait(self.driver, 3).until(lambda d: target.is_displayed() and target.is_enabled())
        except TimeoutException:
            pass

        try:
            selected_text = target.text.strip()
            if selected_text and selected_text.lower() != keyword.lower():
                self.logger(f"ℹ️ DOM automation: chọn kết quả gần nhất '{selected_text}'.")
        except Exception:
            pass

        try:
            target.click()
        except ElementClickInterceptedException:
            self.driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", target)
            self.driver.execute_script("arguments[0].click();", target)

        self.logger(f"✅ Đã mở kết quả '{keyword}'")
        try:
            WebDriverWait(self.driver, 15).until(EC.url_contains("/file/"))
        except TimeoutException:
            self.logger("⚠️ DOM automation: URL chi tiết file hiển thị chậm.")

    def trigger_download(self, timeout=10):
        button = self._wait_for_any(
            [
                (By.XPATH, "//button[.//span[contains(translate(text(),'DOWNLOAD','download'),'download')]]"),
                (By.CSS_SELECTOR, "button[data-resin-target='download']"),
            ],
            "nút Download",
            timeout=timeout,
            condition=EC.element_to_be_clickable
        )
        button.click()
        self.logger("⬇️ Đã bấm nút Download")

        try:
            menu_item = self._wait_for_any(
                [
                    (By.XPATH, "//button[@role='menuitem' and .//span[contains(text(),'Download')]]"),
                    (By.XPATH, "//span[contains(text(),'Download')]/ancestor::button[@role='menuitem']"),
                ],
                "menu Download",
                timeout=10,
                condition=EC.element_to_be_clickable
            )
            menu_item.click()
            self.logger("⬇️ Đã chọn menu Download")
        except TimeoutException:
            pass

    def wait_for_download_complete(self, timeout=120, poll_interval=1.0, min_wait=2.0):
        if not self.download_dir:
            self.logger("⏳ Tải xuống: không có thư mục download cố định, chờ tĩnh 5 giây.")
            time.sleep(min(timeout, 5))
            return

        download_path = Path(self.download_dir)
        if not download_path.exists():
            self.logger(f"⚠️ Thư mục tải xuống {download_path} không tồn tại, chờ tĩnh 5 giây.")
            time.sleep(min(timeout, 5))
            return

        start_time = time.time()
        existing_files = {item.name: item.stat().st_mtime for item in download_path.glob("*") if item.is_file()}
        self.logger(f"⏳ Đang theo dõi file tải xuống trong {download_path} ...")

        time.sleep(min(min_wait, timeout / 4))

        while time.time() - start_time < timeout:
            crdownloads = list(download_path.glob("*.crdownload")) + list(download_path.glob("*.tmp"))
            if not crdownloads:
                current_files = {item.name: item.stat().st_mtime for item in download_path.glob("*") if item.is_file()}
                new_files = [
                    name for name, mtime in current_files.items()
                    if name not in existing_files or mtime > existing_files.get(name, 0)
                ]
                if new_files:
                    self.logger(f"✅ Hoàn tất tải xuống: {', '.join(new_files)}")
                else:
                    self.logger("✅ Hoàn tất tải xuống (không xác định được tên file mới).")
                return
            time.sleep(poll_interval)

        self.logger("⚠️ Hết thời gian chờ tải xuống, tiếp tục bước kế tiếp.")

    def dismiss_any_popups(self):
        """Thử đóng các pop-up onboarding/coach mark nếu có"""
        if not self.driver:
            return
        dismiss_selectors = [
            (By.CSS_SELECTOR, "button[aria-label='Dismiss']"),
            (By.CSS_SELECTOR, "button[data-resin-target='guide-close']"),
            (By.XPATH, "//button[span[contains(translate(text(),'GOT IT','got it'),'got it')]]"),
        ]
        for by, value in dismiss_selectors:
            try:
                btn = self.driver.find_element(by, value)
                if btn.is_displayed():
                    btn.click()
                    self.logger("ℹ️ Đã đóng pop-up hướng dẫn Box.")
                    time.sleep(1)
            except Exception:
                continue

    def go_home(self, timeout=20):
        if not self.driver:
            return
        try:
            if not self.driver.current_url.startswith(self.BOX_MAIN_URL):
                self.driver.get(self.BOX_MAIN_URL)
            self.ensure_search_input(timeout=timeout)
            self.logger("↪️ Đã trở về trang chính Box.")
        except Exception as e:
            self.logger(f"⚠️ Không thể trở về trang chính Box: {e}")
