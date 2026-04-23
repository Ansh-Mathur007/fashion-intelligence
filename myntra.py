import csv
import logging
import random
import re
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from selenium import webdriver
from selenium.common.exceptions import NoSuchElementException, TimeoutException, WebDriverException
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.remote.webelement import WebElement
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait
from webdriver_manager.chrome import ChromeDriverManager


class MyntraOversizedTScraper:
    """
    Scrapes men's oversized t-shirts from Myntra listing page.
    """

    BASE_URL = "https://www.myntra.com/men-oversized-tshirts"

    def __init__(self, headless: bool = True, target_count: int = 50) -> None:
        self.target_count = max(20, min(target_count, 50))  # enforce 20-50
        self.output_dir = Path("outputs")
        self.output_dir.mkdir(parents=True, exist_ok=True)

        self.logger = self._configure_logger()
        self.driver = self._create_driver(headless=headless)
        self.wait = WebDriverWait(self.driver, 20)

    def _configure_logger(self) -> logging.Logger:
        logger = logging.getLogger("myntra_scraper")
        logger.setLevel(logging.INFO)

        if not logger.handlers:
            formatter = logging.Formatter("%(asctime)s | %(levelname)s | %(message)s")

            stream_handler = logging.StreamHandler()
            stream_handler.setFormatter(formatter)
            logger.addHandler(stream_handler)

            file_handler = logging.FileHandler("myntra_scraper.log", encoding="utf-8")
            file_handler.setFormatter(formatter)
            logger.addHandler(file_handler)

        return logger

    def _create_driver(self, headless: bool) -> webdriver.Chrome:
        chrome_options = Options()
        if headless:
            chrome_options.add_argument("--headless=new")

        chrome_options.add_argument("--window-size=1920,1080")
        chrome_options.add_argument("--disable-blink-features=AutomationControlled")
        chrome_options.add_argument("--no-sandbox")
        chrome_options.add_argument("--disable-dev-shm-usage")
        chrome_options.add_argument("--lang=en-IN")
        chrome_options.add_argument(
            "--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        )

        service = Service(ChromeDriverManager().install())
        return webdriver.Chrome(service=service, options=chrome_options)

    @staticmethod
    def _random_wait(low: float = 1.1, high: float = 3.0) -> None:
        time.sleep(random.uniform(low, high))

    @staticmethod
    def _extract_number(text: Optional[str]) -> Optional[float]:
        if not text:
            return None
        cleaned = text.replace(",", "")
        match = re.search(r"(\d+(?:\.\d+)?)", cleaned)
        return float(match.group(1)) if match else None

    @staticmethod
    def _extract_int_from_compact(value: str) -> Optional[int]:
        """
        Converts '1.2k' -> 1200, '567' -> 567
        """
        if not value:
            return None
        s = value.strip().lower().replace(",", "")
        try:
            if s.endswith("k"):
                return int(float(s[:-1]) * 1000)
            return int(float(s))
        except ValueError:
            return None

    def _safe_text(self, root: WebElement, css: str) -> Optional[str]:
        try:
            el = root.find_element(By.CSS_SELECTOR, css)
            text = el.text.strip()
            return text if text else None
        except NoSuchElementException:
            return None

    def _safe_attr(self, root: WebElement, css: str, attr: str) -> Optional[str]:
        try:
            el = root.find_element(By.CSS_SELECTOR, css)
            val = (el.get_attribute(attr) or "").strip()
            return val if val else None
        except NoSuchElementException:
            return None

    def _parse_rating_and_reviews(self, rating_block: Optional[str]) -> Tuple[Optional[float], Optional[int]]:
        """
        Myntra listing usually has text like:
        '4.2 | 1.3k' or '4.1'
        """
        if not rating_block:
            return None, None

        parts = [p.strip() for p in rating_block.split("|")]
        rating = self._extract_number(parts[0]) if parts else None

        review_count = None
        if len(parts) > 1:
            review_count = self._extract_int_from_compact(parts[1])

        return rating, review_count

    def _scroll_until_cards(self) -> List[WebElement]:
        """
        Scrolls to load enough listing cards.
        """
        previous_count = 0
        stable_rounds = 0

        while True:
            cards = self.driver.find_elements(By.CSS_SELECTOR, "li.product-base")
            current_count = len(cards)

            self.logger.info("Loaded cards: %s", current_count)

            if current_count >= self.target_count:
                return cards

            if current_count == previous_count:
                stable_rounds += 1
            else:
                stable_rounds = 0

            if stable_rounds >= 4:
                # no new cards loaded in multiple rounds
                return cards

            self.driver.execute_script("window.scrollBy(0, 2500);")
            self._random_wait(1.2, 2.5)
            previous_count = current_count

    def scrape(self) -> List[Dict[str, Optional[str]]]:
        data: List[Dict[str, Optional[str]]] = []

        try:
            self.logger.info("Opening Myntra page: %s", self.BASE_URL)
            self.driver.get(self.BASE_URL)

            self.wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "li.product-base")))
            self._random_wait()

            cards = self._scroll_until_cards()
            cards = cards[: self.target_count]

            self.logger.info("Scraping %s product cards...", len(cards))

            for idx, card in enumerate(cards, start=1):
                try:
                    title = self._safe_text(card, "h4.product-product")
                    brand = self._safe_text(card, "h3.product-brand")
                    price_text = self._safe_text(card, "span.product-discountedPrice")
                    original_price_text = self._safe_text(card, "span.product-strike")
                    discount_text = self._safe_text(card, "span.product-discountPercentage")
                    rating_text = self._safe_text(card, "div.product-ratingsContainer")
                    product_url = self._safe_attr(card, "a", "href")
                    image_url = self._safe_attr(card, "img", "src") or self._safe_attr(card, "img", "data-src")

                    rating, review_count = self._parse_rating_and_reviews(rating_text)

                    row = {
                        "product_title": title,
                        "brand": brand,
                        "price": self._extract_number(price_text),
                        "original_price": self._extract_number(original_price_text),
                        "discount_percent": self._extract_number(discount_text),
                        "rating": rating,
                        "review_count": review_count,
                        "product_url": product_url,
                        "image_url": image_url,
                    }
                    data.append(row)

                    self.logger.info("Scraped %s/%s: %s", idx, len(cards), title or "N/A")
                    self._random_wait(0.5, 1.5)

                except Exception as item_error:
                    self.logger.exception("Failed to parse card %s: %s", idx, item_error)

            self.logger.info("Scraping completed. Total records: %s", len(data))
            return data

        except TimeoutException:
            self.logger.exception("Timeout waiting for Myntra product listings.")
            return data
        except WebDriverException as wd_error:
            self.logger.exception("WebDriver error: %s", wd_error)
            return data
        except Exception as e:
            self.logger.exception("Unexpected scraping error: %s", e)
            return data

    def save_to_csv(self, rows: List[Dict[str, Optional[str]]]) -> Path:
        output_file = self.output_dir / "myntra_mens_oversized_tshirts.csv"
        fieldnames = [
            "product_title",
            "brand",
            "price",
            "original_price",
            "discount_percent",
            "rating",
            "review_count",
            "product_url",
            "image_url",
        ]

        try:
            with output_file.open("w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=fieldnames)
                writer.writeheader()
                writer.writerows(rows)
            self.logger.info("CSV saved: %s", output_file.resolve())
        except Exception as e:
            self.logger.exception("Failed to save CSV: %s", e)
            raise

        return output_file

    def close(self) -> None:
        try:
            self.driver.quit()
        except Exception:
            pass


def run_scraper(headless: bool = True, target_count: int = 50) -> None:
    scraper = MyntraOversizedTScraper(headless=headless, target_count=target_count)
    try:
        records = scraper.scrape()
        scraper.save_to_csv(records)
    finally:
        scraper.close()


if __name__ == "__main__":
    run_scraper(headless=True, target_count=50)