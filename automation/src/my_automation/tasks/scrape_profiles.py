"""Scrape every profile from the local Profiles Dashboard into JSON."""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import logging
import re
import time
from datetime import datetime
from pathlib import Path

from selenium import webdriver
from selenium.common.exceptions import (
    ElementClickInterceptedException,
    NoSuchElementException,
    StaleElementReferenceException,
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
CONFIG_PATH = PROJECT_ROOT / "config" / "profile_scrap_config.json"
with CONFIG_PATH.open(encoding="utf-8-sig") as config_file:
    CONFIG = json.load(config_file)

DEFAULT_URL = CONFIG["url"]
DEFAULT_OUTPUT = PROJECT_ROOT / CONFIG["output"]
DEFAULT_TIMEOUT = CONFIG["timeout"]
DEFAULT_MAX_PAGES = CONFIG["max_pages"]
DEFAULT_RETRIES = CONFIG["retries"]
SELECTORS = {
    key: (getattr(By, selector["by"]), selector["value"])
    for key, selector in CONFIG["selectors"].items()
}
FIELD_MAP = {
    group: {label: tuple(destination) if destination else None for label, destination in fields.items()}
    for group, fields in CONFIG["field_map"].items()
}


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


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=get_env("BASE_URL", DEFAULT_URL), help="Dashboard URL")
    parser.add_argument(
        "--output", type=Path, default=None,
        help="JSON output path (relative paths are under the automation project)",
    )
    parser.add_argument("-k", "--keyword", default=get_env("SEARCH_KEYWORD", ""), help="Only scrape profiles matching this keyword")
    parser.add_argument("--search-submit", choices=("live", "enter"), default=CONFIG["search"]["submit"])
    parser.add_argument("--username", default=get_env("APP_USERNAME", CONFIG["default_username"]))
    parser.add_argument("--password", default=get_env("APP_PASSWORD", CONFIG["default_password"]))
    parser.add_argument("--headless", action="store_true", help="Run Chrome without a visible window")
    parser.add_argument("--timeout", type=int, default=int(get_env("SELENIUM_TIMEOUT", DEFAULT_TIMEOUT)))
    parser.add_argument("--max-pages", type=int, default=DEFAULT_MAX_PAGES)
    parser.add_argument("--retries", type=int, default=DEFAULT_RETRIES, help="Retries after the initial row attempt")
    args = parser.parse_args(argv)
    args.keyword = args.keyword.strip()
    if args.output is None:
        configured_output = get_env("OUTPUT_PATH")
        output = Path(configured_output) if configured_output else DEFAULT_OUTPUT
        args.output = output
    if args.timeout < 1 or args.max_pages < 1 or args.retries < 0:
        parser.error("--timeout and --max-pages must be positive; --retries cannot be negative")
    return args


def build_driver(headless=False):
    options = webdriver.ChromeOptions()
    if headless:
        options.add_argument("--headless=new")
    return webdriver.Chrome(options=options)


def login_if_needed(driver, wait, username, password):
    """Log in only when the dashboard redirects to the login screen."""
    wait.until(lambda browser: (
        browser.find_elements(*SELECTORS["password"])
        or browser.find_elements(*SELECTORS["table"])
    ))
    if not driver.find_elements(*SELECTORS["password"]):
        return
    wait.until(EC.visibility_of_element_located(SELECTORS["username"])).send_keys(username)
    driver.find_element(*SELECTORS["password"]).send_keys(password)
    driver.find_element(*SELECTORS["login_button"]).click()
    try:
        wait.until(EC.presence_of_element_located(SELECTORS["table"]))
    except TimeoutException as error:
        messages = [element.text.strip() for element in driver.find_elements(*SELECTORS["login_error"])]
        detail = "; ".join(message for message in messages if message) or "dashboard did not load"
        raise RuntimeError(f"Login failed: {detail}") from error


def read_profile_modal(modal):
    """Read modal labels into the nested schema used by synthetic_profiles.json."""
    profile = make_empty_profile()
    for group in modal.find_elements(*SELECTORS["modal_group"]):
        headings = group.find_elements(*SELECTORS["modal_heading"])
        if not headings:
            continue
        fields = FIELD_MAP.get(" ".join(headings[0].text.lower().split()), {})
        for row in group.find_elements(*SELECTORS["modal_fields"]):
            labels = row.find_elements(*SELECTORS["field_label"])
            values = row.find_elements(*SELECTORS["field_value"])
            if not labels or not values:
                continue
            destination = fields.get(" ".join(labels[0].text.lower().split()))
            if destination is None:
                continue
            section, key = destination
            value = values[0].text.strip()
            if section is None:
                profile[key] = value
            else:
                profile[section][key] = value
    return profile


def scrape_profile_photo(driver, modal, profile):
    """Download the profile modal photo and return its project-relative path."""
    images = modal.find_elements(By.CSS_SELECTOR, "img.detail-photo")
    if not images:
        return ""

    email = profile["contact_information"]["email"].strip().casefold()
    if not email:
        email = " ".join((
            profile["personal_details"]["first_name"],
            profile["personal_details"]["last_name"],
        )).casefold()
    photo_id = hashlib.sha256(email.encode("utf-8")).hexdigest()[:16]
    try:
        result = driver.execute_async_script("""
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
        """, images[0].get_attribute("src"))
        if not result or result.get("error") or not result.get("data"):
            raise ValueError((result or {}).get("error", "Empty photo response"))
        extensions = {
            "image/jpeg": ".jpg",
            "image/png": ".png",
            "image/webp": ".webp",
        }
        extension = extensions.get(result.get("contentType", "").split(";")[0].lower())
        if not extension:
            raise ValueError(f"Unsupported photo type: {result.get('contentType')}")
        photo_dir = PROJECT_ROOT / "data" / "output" / "images" / "profiles"
        photo_dir.mkdir(parents=True, exist_ok=True)
        photo_path = photo_dir / f"{photo_id}{extension}"
        photo_path.write_bytes(base64.b64decode(result["data"]))
        return photo_path.relative_to(PROJECT_ROOT).as_posix()
    except Exception as error:
        LOGGER.warning("Could not scrape profile photo: %s", error)
        return ""


def close_modal(driver, wait):
    try:
        wait.until(EC.element_to_be_clickable(SELECTORS["modal_close"])).click()
    except (TimeoutException, WebDriverException):
        driver.find_element(*SELECTORS["body"]).send_keys(Keys.ESCAPE)
    wait.until(EC.invisibility_of_element_located(SELECTORS["modal"]))


def scrape_row(driver, wait, row_index, retries):
    """Re-query the row for each attempt so DOM refreshes cannot stale it."""
    last_error = None
    for attempt in range(retries + 1):
        try:
            rows = wait.until(lambda browser: browser.find_elements(*SELECTORS["rows"]))
            if row_index >= len(rows):
                raise NoSuchElementException(f"Row {row_index + 1} is no longer present")
            button = rows[row_index].find_element(*SELECTORS["row_detail_button"])
            driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", button)
            try:
                button.click()
            except ElementClickInterceptedException:
                driver.execute_script("arguments[0].click();", button)
            modal = wait.until(EC.visibility_of_element_located(SELECTORS["modal"]))
            profile = read_profile_modal(modal)
            profile["photo"] = scrape_profile_photo(driver, modal, profile)
            return profile
        except (TimeoutException, NoSuchElementException, StaleElementReferenceException, ElementClickInterceptedException, WebDriverException) as error:
            last_error = error
            if attempt < retries:
                LOGGER.warning(
                    "Row %d attempt %d/%d failed: %s",
                    row_index + 1, attempt + 1, retries + 1, error,
                )
        finally:
            if driver.find_elements(*SELECTORS["modal"]):
                try:
                    close_modal(driver, wait)
                except (TimeoutException, WebDriverException):
                    LOGGER.warning("Could not close the profile modal after row %d", row_index + 1)
    LOGGER.error("Skipping row %d after %d attempts: %s", row_index + 1, retries + 1, last_error)
    return None


def _search_state(driver):
    rows = driver.find_elements(*SELECTORS["rows"])
    summaries = driver.find_elements(*SELECTORS["results_summary"])
    summary = summaries[0].text if summaries else ""
    return len(rows), tuple(row.text for row in rows), summary


def search_keyword(driver, wait, keyword, submit="live"):
    search = wait.until(EC.visibility_of_element_located(SELECTORS["search_input"]))
    previous = _search_state(driver)
    try:
        search.clear()
    except WebDriverException:
        search.send_keys(Keys.CONTROL, "a")
        search.send_keys(Keys.DELETE)
    search.send_keys(keyword)
    if submit == "enter":
        search.send_keys(Keys.ENTER)
    time.sleep(CONFIG["search"]["debounce_seconds"])
    try:
        wait.until(lambda browser: _search_state(browser) != previous)
    except TimeoutException:
        # An unchanged table is valid when every displayed row matches the keyword.
        if not previous[1] or not all(keyword.casefold() in row.casefold() for row in previous[1]):
            raise RuntimeError("Search input did not update the profile table")
    state = _search_state(driver)
    match = re.search(r"Showing (\d+) of", state[2])
    count = int(match.group(1)) if match else state[0]
    LOGGER.info("Keyword %r: %d profiles found", keyword, count)
    return count


def reset_to_first_page(driver, wait):
    while True:
        buttons = driver.find_elements(*SELECTORS["previous_page"])
        if not buttons or is_disabled(buttons[0]):
            return
        before = _search_state(driver)
        buttons[0].click()
        wait.until(lambda browser: _search_state(browser) != before)


def next_page_button(driver):
    buttons = driver.find_elements(*SELECTORS["next_page"])
    return buttons[0] if buttons else None


def is_disabled(button):
    return (
        not button.is_enabled()
        or button.get_attribute("aria-disabled") == "true"
        or button.get_attribute("disabled") is not None
        or "disabled" in (button.get_attribute("class") or "").lower().split()
    )


def go_to_next_page(driver, wait):
    button = next_page_button(driver)
    if button is None:
        LOGGER.warning("Next-page button not found; treating this as the last page")
        return False
    if is_disabled(button):
        return False
    rows = driver.find_elements(*SELECTORS["rows"])
    if not rows:
        return False
    previous_first_row = rows[0].text
    indicators = driver.find_elements(*SELECTORS["page_indicator"])
    previous_indicator = indicators[0].text if indicators else ""
    button = wait.until(EC.element_to_be_clickable(SELECTORS["next_page"]))
    driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", button)
    try:
        button.click()
    except ElementClickInterceptedException:
        driver.execute_script("arguments[0].click();", button)
    wait.until(lambda browser: _page_changed(browser, previous_first_row, previous_indicator))
    return True


def _page_changed(driver, previous_first_row, previous_indicator):
    indicators = driver.find_elements(*SELECTORS["page_indicator"])
    if indicators and indicators[0].text != previous_indicator:
        return True
    rows = driver.find_elements(*SELECTORS["rows"])
    return bool(rows and rows[0].text != previous_first_row)


def save_json(records, output_path):
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(records, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def save_failure_screenshot(driver):
    if driver is None:
        return
    screenshot_dir = PROJECT_ROOT / "logs"
    screenshot_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    screenshot = screenshot_dir / f"profiles_scraper_failure_{stamp}.png"
    if driver.save_screenshot(str(screenshot)):
        LOGGER.info("Saved failure screenshot to %s", screenshot)


def scrape(args):
    output_path = args.output if args.output.is_absolute() else PROJECT_ROOT / args.output
    driver = None
    records = []
    seen_emails = set()
    failed_rows = 0
    skipped_duplicates = 0
    pages_visited = 0
    should_write_output = False
    started = time.monotonic()
    unrecoverable_error = None
    filtered_count = None
    try:
        driver = build_driver(args.headless)
        wait = WebDriverWait(driver, args.timeout)
        try:
            driver.get(args.url)
        except WebDriverException as error:
            raise RuntimeError(f"Cannot reach {args.url}: {error}") from error
        login_if_needed(driver, wait, args.username, args.password)
        wait.until(EC.presence_of_element_located(SELECTORS["table"]))
        should_write_output = True
        if args.keyword:
            filtered_count = search_keyword(driver, wait, args.keyword, args.search_submit)
            reset_to_first_page(driver, wait)
            if filtered_count == 0:
                LOGGER.info("No results for keyword %r", args.keyword)

        while filtered_count != 0 and pages_visited < args.max_pages:
            pages_visited += 1
            rows = wait.until(lambda browser: browser.find_elements(*SELECTORS["rows"]))
            row_count = len(rows)
            LOGGER.info("Scraping page %d (%d rows)", pages_visited, row_count)
            if row_count == 0:
                LOGGER.warning("The profiles table is empty")
                break
            for row_index in range(row_count):
                profile = scrape_row(driver, wait, row_index, args.retries)
                if profile is None:
                    failed_rows += 1
                    continue
                email = profile["contact_information"]["email"].strip().casefold()
                if email and email in seen_emails:
                    skipped_duplicates += 1
                    LOGGER.info("Page %d, row %d/%d: skipped duplicate %s", pages_visited, row_index + 1, row_count, email)
                    continue
                if email:
                    seen_emails.add(email)
                name = " ".join((profile["personal_details"]["first_name"], profile["personal_details"]["last_name"])).strip() or "unknown profile"
                records.append(profile)
                LOGGER.info("Page %d, row %d/%d: scraped %s", pages_visited, row_index + 1, row_count, name)

            if pages_visited == args.max_pages:
                LOGGER.warning("Reached page safety limit (%d)", args.max_pages)
                break
            if not go_to_next_page(driver, wait):
                break
    except Exception as error:
        unrecoverable_error = error
        LOGGER.exception("Profile scraping stopped after %d pages", pages_visited)
        if driver is not None:
            try:
                save_failure_screenshot(driver)
            except WebDriverException:
                LOGGER.exception("Could not save a failure screenshot")
    finally:
        if should_write_output:
            try:
                save_json(records, output_path)
            except OSError:
                LOGGER.exception("Could not write scraped profiles to %s", output_path)
                unrecoverable_error = unrecoverable_error or RuntimeError("Output file could not be written")
        if driver is not None:
            try:
                driver.quit()
            except WebDriverException:
                LOGGER.exception("Could not close Chrome cleanly")
                unrecoverable_error = unrecoverable_error or RuntimeError("Browser cleanup failed")

    duration = time.monotonic() - started
    LOGGER.info(
        "Scrape summary: keyword=%r, filtered=%s, pages=%d, records=%d, duplicate rows skipped=%d, rows failed=%d, duration=%.1fs, output=%s",
        args.keyword or None, filtered_count, pages_visited, len(records), skipped_duplicates, failed_rows, duration, output_path,
    )
    if filtered_count is not None and filtered_count != len(records):
        LOGGER.warning("Filtered result count (%d) differs from scraped profile count (%d)", filtered_count, len(records))
    if unrecoverable_error:
        return 1
    return 1 if failed_rows else 0


def main(argv=None):
    setup_logging(PROJECT_ROOT / "logs" / "scrape_profiles.log")
    args = parse_args(argv)
    return scrape(args)


if __name__ == "__main__":
    raise SystemExit(main())

