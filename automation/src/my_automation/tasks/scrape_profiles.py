"""Scrape every profile from the local Profiles Dashboard into JSON.

The scraper logs in when asked to, optionally filters the table by keyword, then
opens the detail modal of every row on every page. Profiles collected before a
failure are still saved.

URLs, selectors and field mappings come from ``config/profile_scrap_config.json``.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

from selenium import webdriver
from selenium.common.exceptions import (
    ElementClickInterceptedException,
    NoSuchElementException,
    TimeoutException,
    WebDriverException,
)
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

from my_automation.config import PROJECT_ROOT, get_env
from my_automation.logger import setup_logging

LOGGER = logging.getLogger(__name__)
LOG_DIR = PROJECT_ROOT / "logs"
PHOTO_DIR = PROJECT_ROOT / "data" / "output" / "images" / "profiles"
CONFIG_PATH = PROJECT_ROOT / "config" / "profile_scrap_config.json"
with CONFIG_PATH.open(encoding="utf-8-sig") as config_file:
    CONFIG = json.load(config_file)

# Selector name -> (By strategy, value), ready for find_element(*selector).
SELECTORS = {
    name: (getattr(By, selector["by"]), selector["value"])
    for name, selector in CONFIG["selectors"].items()
}
PHOTO_SELECTOR = (By.CSS_SELECTOR, "img.detail-photo")

# Modal heading -> field label -> (profile section, key).
# The section is None for fields stored at the top level of the profile.
FIELD_MAP = {
    heading: {
        label: tuple(destination) if destination else None
        for label, destination in fields.items()
    }
    for heading, fields in CONFIG["field_map"].items()
}

PHOTO_EXTENSIONS = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
}
# Download inside the browser so the request uses the logged-in session.
DOWNLOAD_PHOTO_SCRIPT = """
    const url = arguments[0];
    const done = arguments[arguments.length - 1];
    fetch(url).then(response => {
        if (!response.ok) throw new Error(`Photo request failed: ${response.status}`);
        return response.blob();
    }).then(blob => {
        const reader = new FileReader();
        reader.onloadend = () => done({
            contentType: blob.type,
            data: reader.result.split(",")[1]
        });
        reader.onerror = () => done({error: "Could not read downloaded photo"});
        reader.readAsDataURL(blob);
    }).catch(error => done({error: String(error)}));
"""


class TableState(NamedTuple):
    """Visible table content, compared before and after an action."""

    row_texts: tuple[str, ...]
    summary: str


@dataclass
class ScrapeResult:
    """Profiles and counters, updated as the scrape progresses."""

    records: list[dict] = field(default_factory=list)
    seen_emails: set[str] = field(default_factory=set)
    dashboard_loaded: bool = False
    filtered_count: int | None = None  # None when no keyword was used.
    pages_visited: int = 0
    skipped_duplicates: int = 0
    failed_rows: int = 0


# --- Command line ------------------------------------------------------------


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Scrape every profile from the local Profiles Dashboard into JSON."
    )
    parser.add_argument(
        "--url", default=get_env("BASE_URL", CONFIG["url"]), help="Dashboard URL"
    )
    parser.add_argument(
        "--output", type=Path,
        default=Path(get_env("OUTPUT_PATH") or CONFIG["output"]),
        help="JSON output path (relative paths are under the automation project)",
    )
    parser.add_argument(
        "-k", "--keyword", default=get_env("SEARCH_KEYWORD", ""),
        help="Only scrape profiles matching this keyword",
    )
    parser.add_argument(
        "--search-submit", choices=("live", "enter"),
        default=CONFIG["search"]["submit"],
    )
    parser.add_argument(
        "--username", default=get_env("APP_USERNAME", CONFIG["default_username"])
    )
    parser.add_argument(
        "--password", default=get_env("APP_PASSWORD", CONFIG["default_password"])
    )
    parser.add_argument(
        "--headless", action="store_true", help="Run Chrome without a visible window"
    )
    parser.add_argument(
        "--timeout", type=int,
        default=int(get_env("SELENIUM_TIMEOUT", CONFIG["timeout"])),
    )
    parser.add_argument("--max-pages", type=int, default=CONFIG["max_pages"])
    parser.add_argument(
        "--retries", type=int, default=CONFIG["retries"],
        help="Retries after the initial row attempt",
    )
    args = parser.parse_args(argv)
    args.keyword = args.keyword.strip()
    if args.timeout < 1 or args.max_pages < 1 or args.retries < 0:
        parser.error(
            "--timeout and --max-pages must be positive; --retries cannot be negative"
        )
    return args


# --- Browser helpers ---------------------------------------------------------


def build_driver(headless=False):
    options = webdriver.ChromeOptions()
    if headless:
        options.add_argument("--headless=new")
    return webdriver.Chrome(options=options)


def find_first(parent, selector):
    """Return the first matching element, or None instead of raising."""
    elements = parent.find_elements(*selector)
    return elements[0] if elements else None


def wait_for_rows(driver, wait):
    """Return the table rows, or raise TimeoutException if none appear."""
    return wait.until(lambda _: driver.find_elements(*SELECTORS["rows"]))


def scroll_and_click(driver, button):
    """Click a button, using JavaScript when another element covers it."""
    driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", button)
    try:
        button.click()
    except ElementClickInterceptedException:
        driver.execute_script("arguments[0].click();", button)


def is_disabled(button):
    return (
        not button.is_enabled()
        or button.get_attribute("aria-disabled") == "true"
        or button.get_attribute("disabled") is not None
        or "disabled" in (button.get_attribute("class") or "").lower().split()
    )


def save_failure_screenshot(driver):
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    screenshot = LOG_DIR / f"profiles_scraper_failure_{stamp}.png"
    try:
        if driver.save_screenshot(str(screenshot)):
            LOGGER.info("Saved failure screenshot to %s", screenshot)
    except WebDriverException:
        LOGGER.exception("Could not save a failure screenshot")


# --- Opening the dashboard ---------------------------------------------------


def open_dashboard(driver, wait, args):
    try:
        driver.get(args.url)
    except WebDriverException as error:
        raise RuntimeError(f"Cannot reach {args.url}: {error}") from error
    login_if_needed(driver, wait, args.username, args.password)
    wait.until(EC.presence_of_element_located(SELECTORS["table"]))


def login_if_needed(driver, wait, username, password):
    """Log in only when the dashboard redirects to the login screen."""
    wait.until(lambda _: (
        driver.find_elements(*SELECTORS["password"])
        or driver.find_elements(*SELECTORS["table"])
    ))
    if not driver.find_elements(*SELECTORS["password"]):
        return

    username_input = wait.until(
        EC.visibility_of_element_located(SELECTORS["username"])
    )
    username_input.send_keys(username)
    driver.find_element(*SELECTORS["password"]).send_keys(password)
    driver.find_element(*SELECTORS["login_button"]).click()
    try:
        wait.until(EC.presence_of_element_located(SELECTORS["table"]))
    except TimeoutException as error:
        messages = [
            element.text.strip()
            for element in driver.find_elements(*SELECTORS["login_error"])
        ]
        detail = "; ".join(filter(None, messages)) or "dashboard did not load"
        raise RuntimeError(f"Login failed: {detail}") from error


# --- Search and pagination ---------------------------------------------------


def read_table_state(driver):
    rows = driver.find_elements(*SELECTORS["rows"])
    summary = find_first(driver, SELECTORS["results_summary"])
    return TableState(
        row_texts=tuple(row.text for row in rows),
        summary=summary.text if summary else "",
    )


def search_keyword(driver, wait, keyword, submit="live"):
    """Filter the table by keyword and return the number of matching profiles."""
    search_input = wait.until(
        EC.visibility_of_element_located(SELECTORS["search_input"])
    )
    previous = read_table_state(driver)
    try:
        search_input.clear()
    except WebDriverException:
        search_input.send_keys(Keys.CONTROL, "a")
        search_input.send_keys(Keys.DELETE)
    search_input.send_keys(keyword)
    if submit == "enter":
        search_input.send_keys(Keys.ENTER)

    time.sleep(CONFIG["search"]["debounce_seconds"])
    try:
        wait.until(lambda _: read_table_state(driver) != previous)
    except TimeoutException:
        # An unchanged table is valid when every displayed row matches the keyword.
        every_row_matches = previous.row_texts and all(
            keyword.casefold() in text.casefold() for text in previous.row_texts
        )
        if not every_row_matches:
            raise RuntimeError("Search input did not update the profile table")

    count = count_results(read_table_state(driver))
    LOGGER.info("Keyword %r: %d profiles found", keyword, count)
    return count


def count_results(state):
    """Read the total from the summary, falling back to the visible row count."""
    match = re.search(r"Showing (\d+) of", state.summary)
    return int(match.group(1)) if match else len(state.row_texts)


def reset_to_first_page(driver, wait):
    while True:
        button = find_first(driver, SELECTORS["previous_page"])
        if button is None or is_disabled(button):
            return
        previous = read_table_state(driver)
        button.click()
        wait.until(lambda _: read_table_state(driver) != previous)


def go_to_next_page(driver, wait):
    """Open the next page and return True, or return False on the last page."""
    button = find_first(driver, SELECTORS["next_page"])
    if button is None:
        LOGGER.warning("Next-page button not found; treating this as the last page")
        return False
    if is_disabled(button):
        return False
    first_row = find_first(driver, SELECTORS["rows"])
    if first_row is None:
        return False

    previous_first_row = first_row.text
    indicator = find_first(driver, SELECTORS["page_indicator"])
    previous_indicator = indicator.text if indicator else ""
    button = wait.until(EC.element_to_be_clickable(SELECTORS["next_page"]))
    scroll_and_click(driver, button)
    wait.until(
        lambda _: has_page_changed(driver, previous_first_row, previous_indicator)
    )
    return True


def has_page_changed(driver, previous_first_row, previous_indicator):
    indicator = find_first(driver, SELECTORS["page_indicator"])
    if indicator and indicator.text != previous_indicator:
        return True
    first_row = find_first(driver, SELECTORS["rows"])
    return first_row is not None and first_row.text != previous_first_row


# --- Reading one profile -----------------------------------------------------


def make_empty_profile():
    """Return a complete profile record with every expected field present."""
    return {
        "personal_details": {
            "first_name": "", "last_name": "", "date_of_birth": "",
            "gender": "", "nationality": "",
        },
        "contact_information": {
            "email": "", "phone": "", "street_address": "", "city": "",
            "postal_code": "", "country": "",
        },
        "emergency_contact": {"name": "", "relationship": "", "phone": ""},
        "current_position": {
            "job_title": "", "department": "", "employer_organization": "",
            "work_email": "", "start_date": "",
        },
        "education": {
            "highest_degree": "", "field_of_study": "", "institution": "",
            "year_completed": "",
        },
        "skills_experience": "", "notes": "", "date": "", "photo": "",
    }


def get_normalized_email(profile):
    """Return the email in the form used to identify a profile."""
    return profile["contact_information"]["email"].strip().casefold()


def get_full_name(profile):
    details = profile["personal_details"]
    return f"{details['first_name']} {details['last_name']}"


def normalize_label(text):
    """Lowercase and collapse whitespace to match the keys in FIELD_MAP."""
    return " ".join(text.lower().split())


def read_profile_modal(modal):
    """Read modal labels into the nested schema used by synthetic_profiles.json."""
    profile = make_empty_profile()
    for group in modal.find_elements(*SELECTORS["modal_group"]):
        heading = find_first(group, SELECTORS["modal_heading"])
        if heading is None:
            continue
        fields = FIELD_MAP.get(normalize_label(heading.text), {})
        for row in group.find_elements(*SELECTORS["modal_fields"]):
            label = find_first(row, SELECTORS["field_label"])
            value = find_first(row, SELECTORS["field_value"])
            if label is None or value is None:
                continue
            destination = fields.get(normalize_label(label.text))
            if destination is None:
                continue
            section, key = destination
            target = profile if section is None else profile[section]
            target[key] = value.text.strip()
    return profile


def download_photo(driver, url):
    """Return the photo's bytes and file extension."""
    result = driver.execute_async_script(DOWNLOAD_PHOTO_SCRIPT, url) or {}
    if result.get("error") or not result.get("data"):
        raise ValueError(result.get("error", "Empty photo response"))
    content_type = result.get("contentType", "").split(";")[0].lower()
    extension = PHOTO_EXTENSIONS.get(content_type)
    if not extension:
        raise ValueError(f"Unsupported photo type: {result.get('contentType')}")
    return base64.b64decode(result["data"]), extension


def scrape_profile_photo(driver, modal, profile):
    """Save the modal photo and return its project-relative path, or ""."""
    image = find_first(modal, PHOTO_SELECTOR)
    if image is None:
        return ""

    # Hash the identity so the filename is stable but does not expose the email.
    identity = get_normalized_email(profile) or get_full_name(profile).casefold()
    photo_id = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:16]
    try:
        content, extension = download_photo(driver, image.get_attribute("src"))
        PHOTO_DIR.mkdir(parents=True, exist_ok=True)
        photo_path = PHOTO_DIR / f"{photo_id}{extension}"
        photo_path.write_bytes(content)
        return photo_path.relative_to(PROJECT_ROOT).as_posix()
    except Exception as error:  # A missing photo must not lose the profile.
        LOGGER.warning("Could not scrape profile photo: %s", error)
        return ""


def open_profile_modal(driver, wait, row_index):
    rows = wait_for_rows(driver, wait)
    if row_index >= len(rows):
        raise NoSuchElementException(f"Row {row_index + 1} is no longer present")
    button = rows[row_index].find_element(*SELECTORS["row_detail_button"])
    scroll_and_click(driver, button)
    return wait.until(EC.visibility_of_element_located(SELECTORS["modal"]))


def close_modal_if_open(driver, wait, row_number):
    if not driver.find_elements(*SELECTORS["modal"]):
        return
    try:
        try:
            wait.until(EC.element_to_be_clickable(SELECTORS["modal_close"])).click()
        except WebDriverException:
            driver.find_element(*SELECTORS["body"]).send_keys(Keys.ESCAPE)
        wait.until(EC.invisibility_of_element_located(SELECTORS["modal"]))
    except WebDriverException:
        LOGGER.warning("Could not close the profile modal after row %d", row_number)


def scrape_row(driver, wait, row_index, retries):
    """Return the profile behind a table row, or None when every attempt fails.

    The row is looked up again for each attempt so DOM refreshes cannot stale it.
    """
    row_number = row_index + 1
    max_attempts = retries + 1
    last_error = None
    for attempt in range(1, max_attempts + 1):
        try:
            modal = open_profile_modal(driver, wait, row_index)
            profile = read_profile_modal(modal)
            profile["photo"] = scrape_profile_photo(driver, modal, profile)
            return profile
        except WebDriverException as error:  # Base class of all Selenium errors.
            last_error = error
            if attempt < max_attempts:
                LOGGER.warning(
                    "Row %d attempt %d/%d failed: %s",
                    row_number, attempt, max_attempts, error,
                )
        finally:
            close_modal_if_open(driver, wait, row_number)
    LOGGER.error(
        "Skipping row %d after %d attempts: %s", row_number, max_attempts, last_error
    )
    return None


# --- Scraping workflow -------------------------------------------------------


def add_profile(result, profile, position):
    """Store a profile unless its email was already scraped."""
    email = get_normalized_email(profile)
    if email and email in result.seen_emails:
        result.skipped_duplicates += 1
        LOGGER.info("%s: skipped duplicate %s", position, email)
        return
    if email:
        result.seen_emails.add(email)
    result.records.append(profile)
    name = get_full_name(profile).strip() or "unknown profile"
    LOGGER.info("%s: scraped %s", position, name)


def scrape_page(driver, wait, retries, result):
    """Scrape every row on the current page into the result."""
    page_number = result.pages_visited
    row_count = len(wait_for_rows(driver, wait))
    LOGGER.info("Scraping page %d (%d rows)", page_number, row_count)
    for row_index in range(row_count):
        profile = scrape_row(driver, wait, row_index, retries)
        if profile is None:
            result.failed_rows += 1
            continue
        position = f"Page {page_number}, row {row_index + 1}/{row_count}"
        add_profile(result, profile, position)


def scrape_all_pages(driver, wait, args, result):
    while True:
        result.pages_visited += 1
        scrape_page(driver, wait, args.retries, result)
        if result.pages_visited == args.max_pages:
            LOGGER.warning("Reached page safety limit (%d)", args.max_pages)
            return
        if not go_to_next_page(driver, wait):
            return


def scrape_dashboard(driver, args, result):
    """Run the browser steps, updating the result so partial data survives errors."""
    wait = WebDriverWait(driver, args.timeout)
    open_dashboard(driver, wait, args)
    result.dashboard_loaded = True
    if args.keyword:
        result.filtered_count = search_keyword(
            driver, wait, args.keyword, args.search_submit
        )
        reset_to_first_page(driver, wait)
        if result.filtered_count == 0:
            LOGGER.info("No results for keyword %r", args.keyword)
            return
    scrape_all_pages(driver, wait, args, result)


def save_records(records, output_path):
    """Write the profiles as JSON and return whether it succeeded."""
    try:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(
            json.dumps(records, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    except OSError:
        LOGGER.exception("Could not write scraped profiles to %s", output_path)
        return False
    return True


def quit_driver(driver):
    """Close Chrome and return whether it succeeded."""
    try:
        driver.quit()
    except WebDriverException:
        LOGGER.exception("Could not close Chrome cleanly")
        return False
    return True


def log_summary(result, keyword, duration, output_path):
    LOGGER.info(
        "Scrape summary: keyword=%r, filtered=%s, pages=%d, records=%d, "
        "duplicate rows skipped=%d, rows failed=%d, duration=%.1fs, output=%s",
        keyword or None, result.filtered_count, result.pages_visited,
        len(result.records), result.skipped_duplicates, result.failed_rows,
        duration, output_path,
    )
    if result.filtered_count not in (None, len(result.records)):
        LOGGER.warning(
            "Filtered result count (%d) differs from scraped profile count (%d)",
            result.filtered_count, len(result.records),
        )


def scrape(args):
    """Scrape the dashboard and return a process exit code (0 means success)."""
    output_path = PROJECT_ROOT / args.output  # An absolute path is kept as is.
    result = ScrapeResult()
    succeeded = True
    driver = None
    started = time.monotonic()
    try:
        driver = build_driver(args.headless)
        scrape_dashboard(driver, args, result)
    except Exception:
        succeeded = False
        LOGGER.exception(
            "Profile scraping stopped after %d pages", result.pages_visited
        )
        if driver is not None:
            save_failure_screenshot(driver)
    finally:
        # Do not replace earlier output when the dashboard was never reached.
        if result.dashboard_loaded and not save_records(result.records, output_path):
            succeeded = False
        if driver is not None and not quit_driver(driver):
            succeeded = False

    log_summary(result, args.keyword, time.monotonic() - started, output_path)
    return 0 if succeeded and not result.failed_rows else 1


def main(argv=None):
    setup_logging(LOG_DIR / "scrape_profiles.log")
    return scrape(parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
