import csv
import time
from typing import List, Optional
from urllib.parse import urljoin

from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException, NoSuchElementException
from webdriver_manager.chrome import ChromeDriverManager
from bs4 import BeautifulSoup
from pydantic import BaseModel, field_validator


class Doctor(BaseModel):
    name: str

    @field_validator("name")
    @classmethod
    def name_not_empty(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Doctor name cannot be empty")
        return v.strip()


class DoximityScraper:
    BASE_URL = "https://www.doximity.com"

    def __init__(self, delay: float = 2.0, headless: bool = True):
        """
        Initialize scraper with Selenium
        Respects robots.txt Crawl-Delay: 2 seconds

        Args:
            delay: Delay between requests in seconds (minimum 2.0 per robots.txt)
            headless: Run browser in headless mode (no visible window)
        """
        # Enforce minimum delay from robots.txt
        self.delay = max(delay, 2.0)

        print(f"Using {self.delay}s delay between requests (respecting robots.txt)")

        # Setup Chrome options
        chrome_options = Options()
        if headless:
            chrome_options.add_argument("--headless=new")
        chrome_options.add_argument("--no-sandbox")
        chrome_options.add_argument("--disable-dev-shm-usage")
        chrome_options.add_argument("--disable-gpu")
        chrome_options.add_argument("--window-size=1920,1080")
        chrome_options.add_argument("--disable-blink-features=AutomationControlled")
        chrome_options.add_argument(
            "--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )
        chrome_options.add_argument("--disable-extensions")
        chrome_options.add_argument("--disable-infobars")
        chrome_options.add_experimental_option("excludeSwitches", ["enable-automation"])
        chrome_options.add_experimental_option("useAutomationExtension", False)

        # Initialize the driver with webdriver-manager
        print("Initializing Chrome driver...")
        service = Service(ChromeDriverManager().install())
        self.driver = webdriver.Chrome(service=service, options=chrome_options)

        # Execute CDP commands to hide webdriver property more effectively
        self.driver.execute_cdp_cmd(
            "Page.addScriptToEvaluateOnNewDocument",
            {
                "source": """
                Object.defineProperty(navigator, 'webdriver', {
                    get: () => undefined
                });
                Object.defineProperty(navigator, 'plugins', {
                    get: () => [1, 2, 3, 4, 5]
                });
                Object.defineProperty(navigator, 'languages', {
                    get: () => ['en-US', 'en']
                });
                window.navigator.chrome = {
                    runtime: {}
                };
            """
            },
        )

        self.wait = WebDriverWait(self.driver, 30)
        print("✓ Driver initialized successfully\n")

    def __del__(self):
        """Cleanup: close the browser"""
        if hasattr(self, "driver"):
            try:
                self.driver.quit()
            except:
                pass

    def scrape_page(self, url: str) -> tuple[List[Doctor], Optional[str]]:
        """
        Scrape a single page for doctor information

        Args:
            url: URL to scrape

        Returns:
            Tuple of (list of doctors, next page URL or None)
        """
        try:
            print(f"  Loading page...")
            self.driver.get(url)

            # Wait for page to be loaded
            time.sleep(3)

            # Check for blocking patterns
            page_text = self.driver.page_source.lower()
            if "captcha" in page_text or "recaptcha" in page_text:
                print("  ⚠️  CAPTCHA detected - scraping may be blocked")
                with open("captcha_page.html", "w", encoding="utf-8") as f:
                    f.write(self.driver.page_source)
                return [], None

            if "access denied" in page_text or "forbidden" in page_text:
                print("  ⚠️  Access denied - scraping blocked")
                return [], None

            # Try multiple selectors for the doctor list
            doctor_list_found = False
            selectors = [
                "ul.list-4-col",
                "ul[data-cache_key*='profiles']",
                "ul[class*='list']",
            ]

            for selector in selectors:
                try:
                    element = self.wait.until(
                        EC.presence_of_element_located((By.CSS_SELECTOR, selector))
                    )
                    print(f"  ✓ Found doctor list with selector: {selector}")
                    doctor_list_found = True
                    break
                except TimeoutException:
                    continue

            if not doctor_list_found:
                print("  ✗ No doctor list found")
                print(f"  Page title: {self.driver.title}")

                # Save for debugging
                with open("debug_page.html", "w", encoding="utf-8") as f:
                    f.write(self.driver.page_source)
                print("  Debug saved to debug_page.html")
                return [], None

        except Exception as e:
            print(f"  ✗ Error loading page: {e}")
            return [], None

        # Parse the page with BeautifulSoup
        soup = BeautifulSoup(self.driver.page_source, "html.parser")
        doctors = []

        # Find the doctor list - try multiple methods
        doctor_list = soup.find("ul", class_="list-4-col")

        if not doctor_list:
            # Try: ul with data-cache_key attribute
            doctor_list = soup.find("ul", attrs={"data-cache_key": True})

        if not doctor_list:
            # Try: find any ul containing /pub/ links
            all_uls = soup.find_all("ul")
            for ul in all_uls:
                links = ul.find_all("a", href=True)
                if links and any("/pub/" in link.get("href", "") for link in links):
                    doctor_list = ul
                    break

        if doctor_list:
            for li in doctor_list.find_all("li"):
                link = li.find("a")
                if link and link.get("href") and "/pub/" in link.get("href"):
                    try:
                        doctor = Doctor(
                            name=link.get_text(strip=True),
                        )
                        doctors.append(doctor)
                    except Exception as e:
                        print(f"  Warning: Error parsing doctor: {e}")
        else:
            print("  ✗ Could not parse doctor list")

        # Find next page link
        next_url = None
        try:
            next_link = soup.find("a", class_="next_page")
            if not next_link:
                # Try alternative: find by text content
                next_link = soup.find("a", string=lambda t: t and "next" in t.lower())

            if next_link and next_link.get("href"):
                next_url = urljoin(self.BASE_URL, next_link["href"])
        except Exception as e:
            print(f"  Note: Could not find next page link")

        return doctors, next_url

    def scrape_all_pages(
        self, start_url: str, max_pages: Optional[int] = None
    ) -> List[Doctor]:
        """
        Scrape all pages starting from a URL
        Respects robots.txt crawl delay

        Args:
            start_url: Starting URL
            max_pages: Maximum number of pages to scrape

        Returns:
            List of all doctors found
        """
        all_doctors = []
        current_url = start_url
        page_count = 0

        while current_url:
            if max_pages and page_count >= max_pages:
                print(f"\n✓ Reached max_pages limit ({max_pages})")
                break

            page_count += 1
            print(f"\n{'=' * 70}")
            print(
                f"Page {page_count}"
                + (f"/{max_pages}" if max_pages else "")
                + f": {current_url[:70]}..."
            )
            print(f"{'=' * 70}")

            doctors, next_url = self.scrape_page(current_url)
            all_doctors.extend(doctors)
            print(f"  ✓ Extracted {len(doctors)} doctors (Total: {len(all_doctors)})")

            current_url = next_url

            if current_url:
                print(f"  Waiting {self.delay}s (respecting robots.txt)...")
                time.sleep(self.delay)

        return all_doctors

    def save_to_csv(self, doctors: List[Doctor], filename: str):
        """
        Save doctors to CSV file

        Args:
            doctors: List of doctors to save
            filename: Output CSV filename
        """
        with open(filename, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=["name"])
            writer.writeheader()
            for doctor in doctors:
                writer.writerow({"name": doctor.name})
        print(f"\n✓ Saved {len(doctors)} doctors to {filename}")


def main():
    """Main function to run the scraper"""

    print("\n" + "=" * 70)
    print("Doximity Directory Scraper")
    print("Respecting robots.txt: Crawl-Delay 2s, /directory/ allowed")
    print("=" * 70 + "\n")

    # URL to scrape
    url = "https://www.doximity.com/directory/md/location/pennsylvania/pittsburgh"

    # Initialize scraper with 2s delay (respecting robots.txt)
    scraper = DoximityScraper(delay=2.0, headless=True)

    try:
        # Start with 2 pages for testing, then set to None for all pages
        doctors = scraper.scrape_all_pages(url, max_pages=2)

        # Save to CSV
        if doctors:
            scraper.save_to_csv(doctors, "pittsburgh_doctors.csv")
            print(f"\n✓ SUCCESS: Scraped {len(doctors)} doctors")
        else:
            print("\n✗ FAILED: No doctors found")
            print("Check debug_page.html or captcha_page.html for details")

    except KeyboardInterrupt:
        print("\n\n⚠️  Interrupted by user")
    except Exception as e:
        print(f"\n✗ Error: {e}")
        import traceback

        traceback.print_exc()
    finally:
        print("\nClosing browser...")
        del scraper


if __name__ == "__main__":
    main()
