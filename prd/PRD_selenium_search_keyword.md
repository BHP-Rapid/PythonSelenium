# Product Requirements Document (PRD)

## Feature: Search Keyword Input Before Scraping

**Extension to the Selenium Profile Scraper**

| | |
|---|---|
| **Version** | 0.1 (Draft) |
| **Date** | 2026-12-14 |
| **Status** | Draft for development |
| **Target app** | Profiles Dashboard web app at `http://localhost:5173/` |
| **Extends** | `PRD_selenium_scraper.md` (Selenium Profile Scraper) |
| **Related doc** | `PRD.md` (Profiles Dashboard Web App) |

---

## 1. Overview

Currently the scraper opens the dashboard and scrapes **every** profile across all pages. This feature adds an optional step **before scraping**: the script types a search keyword into the dashboard's search box, waits for the table to filter, and then scrapes only the matching profiles using the existing flow (open modal, scrape, close modal, paginate until the next button is disabled).

## 2. Goals

- Allow the user to scrape only the profiles that match a keyword instead of the whole dataset.
- Keep the existing behavior unchanged when no keyword is given (backward compatible).
- Reuse the existing scraping and pagination logic without duplication.

## 3. Non-Goals (Out of Scope for v0.1)

- Advanced filters (department, country, date range, and so on).
- Regex, wildcard, or boolean search syntax (AND/OR/NOT).
- Scraping with multiple keywords in one run (listed in the backlog).
- Changing how the web app performs its search.

## 4. Requirements Summary (From Stakeholder)

| # | Requirement |
|---|---|
| 1 | Add automation to input a **search keyword** first, **before** scraping starts. |
| 2 | Everything else (login, modal scraping, pagination, JSON output) continues to work as defined in `PRD_selenium_scraper.md`. |

## 5. Updated Process Flow

The new steps are marked with `[NEW]`.

```
[Start]
   |
   v
[Open http://localhost:5173/] --> [Login if needed (admin / admin123)]
   |
   v
[Dashboard with profiles table]
   |
   v
<Keyword provided?> --no--------------------------------------+
   | yes                                                       |
   v                                                           |
[NEW: Locate search box]                                       |
   |                                                           |
   v                                                           |
[NEW: Clear box, type keyword]                                 |
   |                                                           |
   v                                                           |
[NEW: Wait for table to update]                                |
   |                                                           |
   v                                                           |
<NEW: Any rows found?> --no--> [Log "No results", write       |
   | yes                        empty JSON array, end]         |
   v                                                           |
[Confirm table is on page 1] <---------------------------------+
   |
   v
[Existing flow: for each row -> click icon -> scrape modal -> close modal]
   |
   v
<Next page button enabled?> --yes--> [Next page, repeat row loop]
   | no
   v
[Write JSON output] --> [Close browser] --> [End]
```

## 6. Functional Requirements

### 6.1 Keyword Input (Configuration)

| ID | Requirement | Priority |
|---|---|---|
| FR-1 | Accept the keyword as a CLI argument: `--keyword "operations"` (short form `-k`). | Must |
| FR-2 | Also accept the keyword from an environment variable `SEARCH_KEYWORD` as a fallback; the CLI argument takes priority. | Should |
| FR-3 | If no keyword is provided (or it is empty or only whitespace), skip the search step and scrape all profiles exactly as before. | Must |
| FR-4 | Trim leading and trailing whitespace from the keyword before typing it. | Must |
| FR-5 | Support keywords with spaces and non-ASCII characters (UTF-8). | Should |

### 6.2 Search Automation

| ID | Requirement | Priority |
|---|---|---|
| FR-6 | After a successful login and once the table is loaded, locate the dashboard's search input. | Must |
| FR-7 | Clear any existing text in the search box (`clear()`, with a `Ctrl+A` then `Delete` fallback, since `clear()` does not always trigger the app's input events). | Must |
| FR-8 | Type the keyword into the search box. | Must |
| FR-9 | If the app requires it, submit the search (press `Enter` or click a search button). If the app filters live as you type, no submit is needed. The behavior is configurable. | Must |
| FR-10 | Wait explicitly for the table to update after the search (for example, row count changes, or the "Showing N profiles" text changes) rather than using a fixed sleep. If the result is identical to the unfiltered table (a keyword that matches everything), the wait must not hang; use a timeout and then continue. | Must |
| FR-11 | Handle live-search debounce: wait briefly after typing (configurable, default 0.5 s) before checking the table state. | Should |
| FR-12 | Log the keyword used and the number of results after filtering (for example, "Keyword 'operations': 7 profiles found"). | Must |

### 6.3 No Results and Error Handling

| ID | Requirement | Priority |
|---|---|---|
| FR-13 | If the search returns no rows (empty table or "No profiles found" message), log a clear message, write an **empty JSON array** (`[]`) to the output file, and exit with code 0 (a valid search with no matches is not an error). | Must |
| FR-14 | If the search box cannot be found within the timeout, log the error, save a screenshot, and exit with a non-zero code. Do not silently fall back to scraping everything, because that would return data the user did not ask for. | Must |
| FR-15 | If the search box is found but the table does not respond to the input within the timeout, treat it as a failure (non-zero exit), with the same screenshot and logging. | Should |

### 6.4 Interaction With Existing Scraping Flow

| ID | Requirement | Priority |
|---|---|---|
| FR-16 | After the search, scraping proceeds with the existing row loop (open modal, scrape, close modal) on the **filtered** rows only. | Must |
| FR-17 | Make sure the table is on **page 1** of the filtered results before scraping starts. If the app keeps the old page number after filtering, go back to page 1 first, otherwise the first matching pages could be skipped. | Must |
| FR-18 | Pagination works on the **filtered** result set: the script keeps clicking next while the button is enabled and stops when it is disabled. | Must |
| FR-19 | The search box must **not** be cleared or changed while scraping is in progress. | Must |
| FR-20 | If the modal close action or page change resets the search (app behavior), the script must detect that the row count has unexpectedly grown and re-apply the keyword or fail with a clear message. | Should |

### 6.5 Output

| ID | Requirement | Priority |
|---|---|---|
| FR-21 | The JSON output structure stays the same as in `PRD_selenium_scraper.md` (an array of profile objects in the same nested format), so downstream usage is not affected. | Must |
| FR-22 | When a keyword is used, include the keyword in the default output filename (for example, `output/scraped_profiles_operations.json`) so runs with different keywords do not overwrite each other. An explicit `--output` path overrides this. | Should |
| FR-23 | The run summary includes the keyword used, the number of filtered results, and the number of profiles actually scraped. These two numbers should match, and a mismatch is logged as a warning. | Should |

## 7. Search Behavior Assumptions

The web app's search behavior is defined in `PRD.md` (FR-16): a search box that **filters rows across the visible columns**. Based on that, this PRD assumes:

- The match is **case-insensitive** and **substring-based** (for example, `admin` matches `Administration`).
- Only the **visible table columns** are searched. Fields that appear only in the detail modal (such as street address, emergency contact, institution, notes) are **not** searched.
- The filtering is done in the browser on the already loaded data.

These assumptions affect the expected results in Section 10. If the app behaves differently, the acceptance criteria must be adjusted.

## 8. Technical Notes

### 8.1 Suggested Function Changes

| Function | Change |
|---|---|
| `parse_args()` | Add `--keyword/-k` and an optional `--search-submit` flag (`live` or `enter`). |
| `search_keyword(driver, keyword)` | **New.** Locates the search box, clears it, types the keyword, optionally submits, and waits for the table to update. Returns the number of rows found. |
| `reset_to_first_page(driver)` | **New.** Goes to page 1 if the pagination is not already there (uses the previous-page or first-page button, or the page 1 button). |
| `main()` | Call `search_keyword()` and `reset_to_first_page()` between login and the scraping loop, only when a keyword is given. |
| `save_json()` | Use the keyword-aware default filename (FR-22). |

The existing functions (`login`, `scrape_current_page`, `scrape_modal`, `go_next_page`) stay unchanged.

### 8.2 Selector Strategy

Same preference order as `PRD_selenium_scraper.md` (Section 10.2). For the search box, in order of preference:

1. `data-testid="search-input"` (recommended to add to the app)
2. `input[type="search"]` or `input[placeholder*="Search" i]`
3. `aria-label` on the input

### 8.3 Implementation Notes

- **Typing and framework events:** React and similar frameworks track input through their own events. `send_keys()` triggers the real keyboard events and is more reliable than setting the value with JavaScript.
- **Detecting the table update:** Capture the row count (and the first row's text) **before** typing, then wait until they change, or until the "Showing N profiles" text changes. Keep a timeout so a keyword that matches everything does not hang.
- **Debounce:** If the app debounces its search, a short delay or the condition above avoids reading the table before it updates.
- **Stale elements:** The table rows are re-rendered after filtering, so re-query the rows after the search finishes.
- **Page reset:** Some apps keep the current page after filtering and show an empty table; always verify page 1 (FR-17).

### 8.4 CLI Examples

```bash
# Scrape everything (unchanged behavior)
python scraper.py

# Search first, then scrape only matching profiles
python scraper.py --keyword "operations"

# Short form, headless, custom output
python scraper.py -k "research" --headless --output output/research.json
```

## 9. Non-Functional Requirements

| Area | Requirement |
|---|---|
| **Backward compatibility** | Running without a keyword behaves exactly like the version in `PRD_selenium_scraper.md`. |
| **Reliability** | All waits after the search are explicit (`WebDriverWait`); the debounce delay is the only allowed fixed delay. |
| **Maintainability** | Search logic is isolated in its own function and selectors are kept in the central selector config. |
| **Performance** | The search step adds no more than a few seconds to a run. Scraping a filtered subset is faster than scraping the full dataset. |
| **Security** | The keyword is typed only into the app's search box and is never executed or evaluated as code. |

## 10. Acceptance Criteria

Expected results below use the 25 records in `synthetic_profiles.json` and the search assumptions in Section 7 (case-insensitive substring across visible columns).

1. **No keyword:** Running without `--keyword` scrapes all **25** profiles, the same as before.
2. **Keyword with matches:** Running with `--keyword "coordinator"` scrapes exactly the profiles whose visible columns contain "coordinator" (**3** profiles) and no others.
3. **Case-insensitive:** `--keyword "COORDINATOR"` and `--keyword "coordinator"` give the same result.
4. **Keyword matching many rows:** `--keyword "administration"` returns **11** profiles. If the matching rows span multiple pages, the script paginates through the filtered results until the next button is disabled.
5. **No results:** `--keyword "xyzxyz"` logs "No results", writes `[]` to the output file, and exits with code 0.
6. **Search happens first:** The log shows that the keyword was entered and the filtered count was read **before** the first modal was opened.
7. **Page 1 start:** Scraping of the filtered results starts from page 1, and no matching profile is skipped.
8. **Count consistency:** The number of scraped profiles equals the filtered count reported by the app. A mismatch produces a warning in the logs.
9. **Missing search box:** If the search input is not found, the script exits with a non-zero code and a screenshot, and does not scrape the unfiltered table.
10. **Output format:** The JSON structure is identical to the existing output format, and the default filename contains the keyword.

## 11. Dependencies and Assumptions

- The web app has a **search box** on the dashboard. In `PRD.md` this is currently only a "Should" requirement (FR-16); it must be implemented for this feature to work.
- Pagination and the row detail modal are implemented, as already required by `PRD_selenium_scraper.md`.
- The search box has a stable selector (ideally `data-testid="search-input"`).
- The search is applied to the loaded table data, and the table shows how many results match (a count text or the rows themselves).

## 12. Open Questions

1. Does the search filter **live** while typing, or does it need `Enter` or a Search button?
2. What exactly does the app search: all visible columns, or specific ones? Is it substring-based and case-insensitive?
3. Does the app reset to page 1 after a search, or keep the current page?
4. Should a search with **no results** exit with code 0 (current proposal) or a non-zero code?
5. Should the search box be cleared after scraping finishes, to leave the app in its original state?
6. Should the keyword be allowed in a config file as well, or only through the CLI and an environment variable?

## 13. Future Enhancements (Backlog)

- Multiple keywords in one run (for example, `--keyword "operations" --keyword "research"`), producing one output file per keyword or one merged file.
- Read a list of keywords from a text or CSV file.
- Filter by a specific column (for example, `--field department --keyword "Research"`).
- Include the keyword and run metadata (timestamp, result count) in the JSON output as a wrapper object.
- Exact-match and regex search modes.

## 14. Milestones (Suggested)

| Milestone | Scope |
|---|---|
| M1 | Add the `--keyword` argument and the environment variable fallback; skip the search when empty |
| M2 | Implement `search_keyword()`: locate, clear, type, submit, and wait for the table update |
| M3 | Page 1 reset, the no-results path, and error handling for a missing search box |
| M4 | Keyword-aware output filename, logging, and run summary (count consistency check) |
| M5 | Test against all acceptance criteria and update `PRD_selenium_scraper.md` references if needed |
