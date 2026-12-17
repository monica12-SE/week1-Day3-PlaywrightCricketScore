from datetime import datetime
from pathlib import Path
import re

from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError

LIVE_URL = "https://www.cricbuzz.com/cricket-match/live-scores"
OUTPUT_DIR = Path(__file__).resolve().parent / "cricket_score_output"
WAIT_TIMEOUT_MS = 20_000

SCORE_PATTERN = re.compile(
    r"\b\d{1,3}\s*(?:/|-)\s*\d{1,2}\b|\b\d{1,3}\s*\(\s*\d+(?:\.\d+)?\s*\)",
    re.IGNORECASE,
)
RESULT_PATTERN = re.compile(
    r"\b(won by|drawn|match tied|tied|no result|abandoned|"
    r"innings victory|run(s)?|wicket(s)?)\b",
    re.IGNORECASE,
)


def get_live_candidates(page) -> list[str]:
    """Extract live match snippets from the rendered page text."""
    lines = [line.strip() for line in page.locator("body").inner_text().splitlines()
             if line.strip()]
    candidates = []

    for index, line in enumerate(lines):
        # LIVE is often part of the match link/title; inspect nearby lines too.
        start = max(0, index - 2)
        end = min(len(lines), index + 5)
        snippet = " | ".join(lines[start:end])

        if re.search(r"\bLIVE\b", snippet, re.IGNORECASE) and SCORE_PATTERN.search(snippet):
            if snippet not in candidates:
                candidates.append(snippet)

    return candidates


def open_recent_tab(page) -> None:
    """Navigate to Cricbuzz's Recent matches tab."""
    recent_link = page.get_by_role("link", name="Recent", exact=True).last
    recent_link.wait_for(state="visible", timeout=10_000)
    recent_link.click()
    page.wait_for_load_state("domcontentloaded", timeout=15_000)


def get_latest_recent_match(page) -> str | None:
    """
    Return the first score/result-bearing match link on the Recent page.
    Cricbuzz lists recent matches newest-first, so the first matching entry
    is treated as the most recently held match.
    """
    page.locator("body").wait_for(state="visible", timeout=WAIT_TIMEOUT_MS)

    # Read rendered anchor text and hrefs. The Recent tab is expected to list
    # matches in reverse chronological order (latest first).
    links = page.locator("a").evaluate_all(
        """anchors => anchors.map(a => ({
            text: (a.innerText || a.textContent || "").trim(),
            href: a.href
        })).filter(x => x.text.length > 0)"""
    )

    for item in links:
        text = re.sub(r"\s+", " ", item["text"]).strip()
        has_score = bool(SCORE_PATTERN.search(text))
        has_result = bool(RESULT_PATTERN.search(text))

        # Exclude generic navigation links and accept match entries containing
        # a score or a result description.
        if (has_score or has_result) and len(text) >= 12:
            return f'{text} | Match page: {item["href"]}'

    # Fallback: inspect body text in case Cricbuzz renders match cards without
    # useful anchor text in the current layout.
    body_text = page.locator("body").inner_text()
    lines = [line.strip() for line in body_text.splitlines() if line.strip()]

    for index, line in enumerate(lines):
        if SCORE_PATTERN.search(line) or RESULT_PATTERN.search(line):
            start = max(0, index - 2)
            end = min(len(lines), index + 3)
            return " | ".join(lines[start:end])

    return None


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    screenshot_path = OUTPUT_DIR / f"cricbuzz_score_{stamp}.png"

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        page = browser.new_page(viewport={"width": 1440, "height": 1000})

        try:
            print("Opening Cricbuzz Live Scores...")
            page.goto(LIVE_URL, wait_until="domcontentloaded", timeout=45_000)
            page.locator("body").wait_for(state="visible", timeout=WAIT_TIMEOUT_MS)

            print("Checking for a live match...")
            try:
                page.wait_for_function(
                    """() => {
                        const text = document.body?.innerText || "";
                        const live = /\\bLIVE\\b/i.test(text);
                        const score = /\\b\\d{1,3}\\s*(?:\\/|-)\\s*\\d{1,2}\\b|\\b\\d{1,3}\\s*\\(\\s*\\d+(?:\\.\\d+)?\\s*\\)/i.test(text);
                        return live && score;
                    }""",
                    timeout=WAIT_TIMEOUT_MS,
                )
            except PlaywrightTimeoutError:
                print("No live score detected within the wait period.")

            live_scores = get_live_candidates(page)

            if live_scores:
                print("\nSOURCE: LIVE MATCH")
                print("=" * 65)
                for number, score in enumerate(live_scores, start=1):
                    print(f"{number}. {score}\n")
                result_type = "live"
            else:
                print("\nFalling back to Cricbuzz Recent matches...")
                open_recent_tab(page)

                # Wait for the Recent tab content to show a score or result.
                try:
                    page.wait_for_function(
                        """() => {
                            const text = document.body?.innerText || "";
                            const score = /\\b\\d{1,3}\\s*(?:\\/|-)\\s*\\d{1,2}\\b|\\b\\d{1,3}\\s*\\(\\s*\\d+(?:\\.\\d+)?\\s*\\)/i.test(text);
                            const result = /won by|drawn|match tied|no result|abandoned/i.test(text);
                            return score || result;
                        }""",
                        timeout=WAIT_TIMEOUT_MS,
                    )
                except PlaywrightTimeoutError:
                    print("No completed-match score appeared before timeout.")

                latest_match = get_latest_recent_match(page)

                if latest_match:
                    print("\nSOURCE: MOST RECENT MATCH (Cricbuzz Recent tab)")
                    print("=" * 65)
                    print(latest_match)
                    result_type = "recent"
                else:
                    print("\nNo live match or recent completed match score could be identified.")
                    result_type = "not_found"

            page.screenshot(path=str(screenshot_path), full_page=True)
            print(f"\nResult type: {result_type}")
            print(f"Screenshot saved: {screenshot_path.resolve()}")

        except PlaywrightTimeoutError as exc:
            print(f"Playwright timed out: {exc}")
            try:
                page.screenshot(path=str(screenshot_path), full_page=True)
                print(f"Diagnostic screenshot saved: {screenshot_path.resolve()}")
            except Exception:
                pass

        except Exception as exc:
            print(f"Automation failed: {type(exc).__name__}: {exc}")
            try:
                page.screenshot(path=str(screenshot_path), full_page=True)
                print(f"Diagnostic screenshot saved: {screenshot_path.resolve()}")
            except Exception:
                pass

        finally:
            browser.close()


if __name__ == "__main__":
    main()