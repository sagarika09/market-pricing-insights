"""
eBay Seller Hub price guidance automation — optimised build.
Optimisations:
  1. Blocks images, fonts, ads, analytics (faster page loads)
  2. Persists login cookies to disk (skips login on repeat runs)
  3. Smart waits (wait_for_selector) instead of fixed time.sleep()
  4. domcontentloaded instead of networkidle
"""

import json
import time
from pathlib import Path
from urllib.parse import quote_plus
from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

_BASE = {"US": "https://www.ebay.com", "UK": "https://www.ebay.co.uk"}
_SESSIONS_DIR = Path(__file__).parent.parent / "sessions"
_SCREENSHOTS_DIR = Path(__file__).parent.parent / "screenshots"
_SESSIONS_DIR.mkdir(exist_ok=True)
_SCREENSHOTS_DIR.mkdir(exist_ok=True)

# ── 1. Resources to block (trackers/ads only — NOT images/fonts which are
#    needed for domcontentloaded to fire on some eBay pages) ──────────────────
_BLOCKED_TYPES = {"media"}   # only video/audio — not images or fonts
_BLOCKED_PATTERNS = [
    "**/ads/**", "**/analytics/**", "**/tracking/**",
    "**googletagmanager**", "**google-analytics**",
    "**doubleclick**", "**facebook**", "**hotjar**",
    "**optimizely**", "**criteo**", "**sentry**",
]

_CAT_IDS = {
    "Women's Jeans":       "11554",
    "Women's Tops":        "53159",
    "Women's Handbags":    "169291",
    "Women's Dresses":     "63861",
    "Women's Jackets":     "57988",
    "Women's Skirts":      "11555",
    "Women's Shoes":       "3034",
    "Women's Accessories": "45333",
}

_SCREENSHOTS = []


def _snap(page, label):
    """Take a screenshot, save to disk, and return the bytes."""
    try:
        data = page.screenshot(full_page=False)
        _SCREENSHOTS.append((label, data))
        with open(_SCREENSHOTS_DIR / f"debug_ebay_{label}.png", "wb") as f:
            f.write(data)
        print(f"[eBay] {label} | {page.url[:80]}")
        return data
    except Exception:
        return None


def _try_click(page, selectors, timeout=2000):
    """Try each selector with a SHORT timeout — fail fast, don't stack."""
    for sel in selectors:
        try:
            el = page.wait_for_selector(sel, timeout=timeout, state="visible")
            if el:
                el.scroll_into_view_if_needed()
                el.click()
                return True
        except Exception:
            pass
    return False


def _try_fill(page, selectors, value, timeout=3000):
    for sel in selectors:
        try:
            el = page.wait_for_selector(sel, timeout=timeout, state="visible")
            if el:
                el.click()
                el.fill(value)
                return True
        except Exception:
            pass
    return False


def _wait_for_any(page, selectors, timeout=8000):
    """Wait up to timeout across ALL selectors combined (not per selector)."""
    import time as _time
    deadline = _time.monotonic() + timeout / 1000
    while _time.monotonic() < deadline:
        for sel in selectors:
            try:
                el = page.query_selector(sel)
                if el and el.is_visible():
                    return el
            except Exception:
                pass
        try:
            page.wait_for_timeout(200)
        except Exception:
            break
    return None


# ── 2. Cookie persistence ─────────────────────────────────────────────────────

def _cookie_path(marketplace):
    return _SESSIONS_DIR / f"ebay_{marketplace}_cookies.json"


def _save_cookies(context, marketplace):
    try:
        cookies = context.cookies()
        with open(_cookie_path(marketplace), "w") as f:
            json.dump(cookies, f)
    except Exception as e:
        print(f"[eBay] Could not save cookies: {e}")


def _load_cookies(context, marketplace):
    path = _cookie_path(marketplace)
    if not path.exists():
        return False
    try:
        with open(path) as f:
            cookies = json.load(f)
        context.add_cookies(cookies)
        return True
    except Exception:
        return False


def _is_logged_in(page, base_url):
    """Navigate to account page and check for a logged-in indicator."""
    try:
        page.goto(f"{base_url}/mye/myebay/summary", wait_until="domcontentloaded", timeout=15000)
        # If redirected to signin, not logged in
        if "signin" in page.url or "login" in page.url:
            return False
        # Check for user-specific element
        el = page.query_selector('[data-testid="gh-ubi"], #gh-ubi, .gh-ubi')
        return el is not None
    except Exception:
        return False


def _login(page, base_url, username, password):
    print(f"[eBay] Logging in as: {username[:4]}***")
    page.goto(f"{base_url}/signin/", wait_until="domcontentloaded", timeout=20000)

    # Wait for and fill the email/username field
    _wait_for_any(page, [
        "#userid",
        'input[name="userid"]',
        'input[placeholder="Email or username"]',
        'input[type="email"]',
        'input[autocomplete="username"]',
    ], timeout=8000)
    _try_fill(page, [
        "#userid",
        'input[name="userid"]',
        'input[placeholder="Email or username"]',
        'input[type="email"]',
        'input[autocomplete="username"]',
    ], username, timeout=5000)

    _try_click(page, [
        "#signin-continue-btn",
        'button:has-text("Continue")',
        'input[value="Continue"]',
    ])

    # Wait for password field then fill it
    _wait_for_any(page, ["#pass", 'input[type="password"]', 'input[name="pass"]'], timeout=8000)
    _try_fill(page, ["#pass", 'input[name="pass"]', 'input[type="password"]'], password, timeout=5000)
    _try_click(page, [
        "#sgnBt",
        'button:has-text("Sign in")',
        'input[value="Sign in"]',
    ])

    page.wait_for_load_state("domcontentloaded", timeout=20000)
    _snap(page, "01_after_login")


def _start_listing(page, base_url, title, brand, _username="", _password=""):
    # title already has brand prepended by price_guidance.py — don't double it
    search_title = title.strip()

    # Seller Hub overview — if stale cookies redirect us to signin, store username/password
    # so we can re-login (passed in via closure from get_price_guidance)
    page.goto(f"{base_url}/sh/ovw", wait_until="domcontentloaded", timeout=20000)

    # If redirected to signin, cookies were stale — re-login
    if "signin" in page.url or "login" in page.url:
        print("[eBay] Redirected to signin — stale cookies, re-logging in")
        _login(page, base_url, _username, _password)
        page.goto(f"{base_url}/sh/ovw", wait_until="domcontentloaded", timeout=20000)

    _wait_for_any(page, ['button:has-text("Create listing")', 'a:has-text("Create listing")'], timeout=8000)
    _snap(page, "02_seller_hub")
    hub_url = page.url

    is_uk = "co.uk" in base_url

    # Click "Create listing"
    _try_click(page, [
        'button:has-text("Create listing")',
        'a:has-text("Create listing")',
        '[data-testid="create-listing-cta"]',
    ], timeout=6000)
    page.wait_for_load_state("domcontentloaded", timeout=15000)
    time.sleep(2)
    _snap(page, "03_after_create_listing")

    if is_uk:
        # UK: "Create listing" opens a dropdown — click "Single listing"
        _try_click(page, [
            'a:has-text("Single listing")',
            'li:has-text("Single listing")',
            'button:has-text("Single listing")',
            '[role="menuitem"]:has-text("Single listing")',
        ], timeout=5000)
        page.wait_for_load_state("domcontentloaded", timeout=15000)
        time.sleep(2)
    # US: clicking "Create listing" goes straight into the listing flow — no dropdown

    _snap(page, "03_after_single_listing")

    # Photo count = 1
    _try_click(page, [
        'label:has-text("1")', 'button:has-text("1")',
        'li:has-text("1 photo")', 'input[value="1"][type="radio"]',
    ], timeout=4000)
    try:
        el = page.query_selector('input[type="number"]')
        if el and el.is_visible():
            el.fill("1")
    except Exception:
        pass

    # Dismiss prompts
    for _ in range(3):
        if not _try_click(page, [
            'button:has-text("Got it")', 'button:has-text("Dismiss")',
            'button:has-text("Skip")', '[aria-label="Close"]',
            '[data-testid="dismiss-button"]',
        ], timeout=2000):
            break
    _snap(page, "03b_prompts_dismissed")

    # Fill title — wait for listing-specific input, never #gh-ac
    _wait_for_any(page, [
        'main input[placeholder*="Tell us"]',
        'main input[placeholder*="What are you"]',
        '[data-testid="search-query-input"]',
        '.sell-home__search input',
        'main input[type="text"]:not(#gh-ac)',
    ], timeout=8000)

    filled = _try_fill(page, [
        'main input[placeholder*="Tell us"]',
        'main input[placeholder*="What are you"]',
        'main input[placeholder*="Search for your item"]',
        '[data-testid="search-query-input"]',
        '.sell-home__search input',
        'input[name="searchQuery"]',
        'main input[type="text"]:not(#gh-ac)',
        'main input[type="search"]:not(#gh-ac)',
    ], search_title, timeout=6000)

    _snap(page, "04_title_filled")
    if not filled:
        return False

    page.keyboard.press("Enter")
    page.wait_for_load_state("domcontentloaded", timeout=15000)
    _snap(page, "05_after_submit")

    # "Find a match" → Continue without matches
    _try_click(page, [
        'button:has-text("Continue without matches")',
        'a:has-text("Continue without matches")',
        'button:has-text("Continue without")',
        '[data-testid="continue-without-match"]',
    ], timeout=6000)
    page.wait_for_load_state("domcontentloaded", timeout=15000)
    _snap(page, "05b_continue_without_matches")

    # Start listing button
    _try_click(page, [
        'button:has-text("Start listing")',
        'button:has-text("Continue listing")',
        '[data-testid="start-listing-button"]',
        'button.btn-primary',
    ], timeout=6000)
    page.wait_for_load_state("domcontentloaded", timeout=20000)
    _snap(page, "06_listing_form")
    return True


def _fill_condition(page, condition):
    labels = (
        ["New with tags", "New without tags", "New"]
        if condition == "New"
        else ["Pre-owned - Excellent", "Pre-owned – Excellent", "Excellent", "Pre-owned"]
    )
    for label in labels:
        if _try_click(page, [
            f'label:has-text("{label}")',
            f'button:has-text("{label}")',
            f'[role="radio"]:has-text("{label}")',
            f'[role="option"]:has-text("{label}")',
        ], timeout=3000):
            break

    # Continue CTA after condition
    _wait_for_any(page, ['button:has-text("Continue")'], timeout=5000)
    _try_click(page, [
        'button:has-text("Continue")',
        '[data-testid="condition-continue-button"]',
        'footer button:has-text("Continue")',
    ], timeout=5000)
    page.wait_for_load_state("domcontentloaded", timeout=15000)
    _snap(page, "07_after_condition")


def _open_pricing_research(page):
    # Scroll and look for "See similar listings"
    for i in range(14):
        page.evaluate("window.scrollBy(0, 400)")
        if _try_click(page, [
            'button:has-text("See similar listings")',
            'a:has-text("See similar listings")',
            '[data-testid="see-similar-listings"]',
            'button:has-text("similar")',
            'a:has-text("similar")',
        ], timeout=1000):
            _snap(page, f"08_clicked_research_scroll_{i}")
            break

    # Wait for Pricing Research modal
    modal = _wait_for_any(page, [
        '[role="dialog"]:has-text("Pricing Research")',
        '[aria-modal="true"]:has-text("Pricing Research")',
        '[role="dialog"]:has-text("Sold listings")',
        '[data-testid="pricing-research-modal"]',
    ], timeout=12000)

    if modal:
        # Wait for the summary stats to appear (Recommended price / Sold price range)
        _wait_for_any(page, [
            'div:has-text("Recommended price")',
            'div:has-text("Sold price range")',
            'div:has-text("Sold listings in the last 90 days")',
        ], timeout=10000)

        # Short pause for item rows to render
        page.wait_for_timeout(2000)

        # Scroll modal to top so summary is fully visible
        try:
            page.evaluate("""
                const m = document.querySelector('[role="dialog"], [aria-modal="true"]');
                if (m) m.scrollTop = 0;
            """)
        except Exception:
            pass

        # Return the bytes from _snap directly — avoids a second modal.screenshot() call
        shot = _snap(page, "09_modal_loaded")
        return shot   # bytes already captured; no second screenshot needed
    return None


def get_price_guidance(
    title, category, condition, brand, image_bytes,
    username, password, marketplace="US",
    timeout_seconds=180,
):
    base_url = _BASE.get(marketplace, _BASE["US"])
    _SCREENSHOTS.clear()

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-blink-features=AutomationControlled",
                  "--disable-dev-shm-usage"],
        )
        context = browser.new_context(
            viewport={"width": 1440, "height": 900},
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
            ),
        )
        context.add_init_script(
            "Object.defineProperty(navigator,'webdriver',{get:()=>undefined})"
        )

        # ── 1. Block unnecessary resources ────────────────────────────────────
        def _block(route):
            if route.request.resource_type in _BLOCKED_TYPES:
                route.abort()
            else:
                route.continue_()

        context.route("**/*", _block)
        for pattern in _BLOCKED_PATTERNS:
            context.route(pattern, lambda r: r.abort())

        page = context.new_page()

        try:
            # ── 2. Try cached cookies first ───────────────────────────────────
            cookies_loaded = _load_cookies(context, marketplace)
            if cookies_loaded and _is_logged_in(page, base_url):
                print(f"[eBay {marketplace}] Reusing saved session — skipping login")
                _snap(page, "01_session_reused")
            else:
                _login(page, base_url, username, password)
                _save_cookies(context, marketplace)

            # Navigate listing form → condition → pricing research
            if not _start_listing(page, base_url, title, brand, username, password):
                return _SCREENSHOTS[-1][1] if _SCREENSHOTS else None

            _fill_condition(page, condition)

            shot = _open_pricing_research(page)
            if shot:
                return shot

            return page.screenshot(full_page=False)

        except Exception as e:
            print(f"[eBay {marketplace}] Error: {e}")
            try:
                return page.screenshot(full_page=False)
            except Exception:
                return _SCREENSHOTS[-1][1] if _SCREENSHOTS else None
        finally:
            # Close browser in a background thread — browser.close() can hang
            # and would prevent the function from ever returning its result.
            import threading
            t = threading.Thread(target=browser.close, daemon=True)
            t.start()
            t.join(timeout=5)  # give it 5s, then abandon
