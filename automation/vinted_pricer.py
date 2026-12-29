"""
Vinted price guidance automation — optimised build.
Optimisations:
  1. Blocks images, fonts, ads, analytics
  2. Persists login cookies to disk
  3. Smart waits instead of fixed sleeps
  4. domcontentloaded instead of networkidle
"""

import json
import os
import time
import tempfile
from pathlib import Path
from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

_BASE = {"US": "https://www.vinted.com", "UK": "https://www.vinted.co.uk"}
_SESSIONS_DIR = Path(__file__).parent.parent / "sessions"
_SCREENSHOTS_DIR = Path(__file__).parent.parent / "screenshots"
_SESSIONS_DIR.mkdir(exist_ok=True)
_SCREENSHOTS_DIR.mkdir(exist_ok=True)

# ── 1. Block trackers/ads only — not images/fonts (needed for domcontentloaded)
_BLOCKED_TYPES = {"media"}
_BLOCKED_PATTERNS = [
    "**/ads/**", "**/analytics/**", "**/tracking/**",
    "**googletagmanager**", "**google-analytics**",
    "**doubleclick**", "**facebook**", "**hotjar**",
    "**sentry**", "**braze**", "**mixpanel**",
]

_CATEGORY_CHAIN = {
    "Women's Jeans":    ["Women", "Trousers", "Jeans"],
    "Women's Tops":     ["Women", "Tops"],
    "Women's Dresses":  ["Women", "Dresses"],
    "Women's Skirts":   ["Women", "Skirts"],
    "Women's Jackets":  ["Women", "Jackets & Coats"],
    "Women's Handbags": ["Accessories", "Bags"],
}

_CONDITION_LABELS = {
    "New":  ["New with tags", "New without tags"],
    "Used": ["Very good", "Good"],
    "All":  ["Good"],
}


def _snap(page, label):
    try:
        data = page.screenshot(full_page=False)
        with open(_SCREENSHOTS_DIR / f"debug_vinted_{label}.png", "wb") as f:
            f.write(data)
        print(f"[Vinted] {label} | {page.url[:80]}")
    except Exception:
        pass


def _try_click(page, selectors, timeout=2000):
    """Fail fast — short timeout per selector so they don't stack."""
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
    """Poll all selectors until one appears or timeout expires."""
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
    return _SESSIONS_DIR / f"vinted_{marketplace}_cookies.json"


def _save_cookies(context, marketplace):
    try:
        with open(_cookie_path(marketplace), "w") as f:
            json.dump(context.cookies(), f)
    except Exception as e:
        print(f"[Vinted] Could not save cookies: {e}")


def _load_cookies(context, marketplace):
    path = _cookie_path(marketplace)
    if not path.exists():
        return False
    try:
        with open(path) as f:
            context.add_cookies(json.load(f))
        return True
    except Exception:
        return False


def _is_logged_in(page, base_url):
    try:
        page.goto(base_url, wait_until="domcontentloaded", timeout=12000)
        # If the "Log in" link is still visible in the nav, we're not logged in
        login_link = page.query_selector('a:has-text("Log in"), [data-testid="header-login-button"]')
        if login_link and login_link.is_visible():
            return False
        # Check for a logged-in indicator
        return page.query_selector('[data-testid="current-user--profile-link"], [data-testid="header-profile-link"]') is not None
    except Exception:
        return False


def _dismiss_cookie_banner(page):
    """Handle cookie consent. Clicking 'Choose essential' opens an OneTrust
    preferences panel with an overlay — must confirm it to remove the overlay."""
    clicked = _try_click(page, [
        'button:has-text("Choose essential")',
        'button:has-text("Choose Essential")',
        '[data-testid="cookie-essential-only"]',
    ], timeout=2000)

    if clicked:
        # Confirm the OneTrust panel to close it and remove the overlay
        _try_click(page, [
            'button:has-text("Confirm my choices")',
            'button:has-text("Confirm My Choices")',
            'button:has-text("Save preferences")',
            'button:has-text("Save & Exit")',
            '#onetrust-accept-btn-handler',
            '.save-preference-btn-handler',
        ], timeout=4000)
    else:
        # Fallback: accept all (immediate, no overlay panel)
        _try_click(page, [
            'button:has-text("Accept all")',
            '[data-testid="cookie-accept-all"]',
            '#onetrust-accept-btn-handler',
        ], timeout=2000)

    # Wait for any overlay to disappear before proceeding
    try:
        page.wait_for_selector('.onetrust-pc-dark-filter', state="hidden", timeout=3000)
    except Exception:
        pass


def _handle_country_prompt(page):
    """Select United Kingdom if Vinted asks where the user lives."""
    # Check if the prompt is visible
    prompt_visible = False
    for sel in [
        'h2:has-text("Where do you live")',
        'h3:has-text("Where do you live")',
        'h1:has-text("Where do you live")',
        '[data-testid="location-modal"]',
        '[data-testid="country-select-modal"]',
        'div[class*="modal"]:has-text("Where")',
        'div[class*="dialog"]:has-text("Where")',
    ]:
        try:
            el = page.wait_for_selector(sel, timeout=2000, state="visible")
            if el:
                prompt_visible = True
                _snap(page, "country_prompt_detected")
                break
        except Exception:
            pass

    if not prompt_visible:
        # Check via page text as fallback
        try:
            content = page.content()
            if "Where do you live" not in content and "where do you live" not in content:
                return
        except Exception:
            return

    # Select United Kingdom
    selected = _try_click(page, [
        'button:has-text("United Kingdom")',
        'li:has-text("United Kingdom")',
        'a:has-text("United Kingdom")',
        '[data-value="GB"]',
        '[data-testid="country-gb"]',
        'label:has-text("United Kingdom")',
        '[role="option"]:has-text("United Kingdom")',
    ], timeout=4000)

    # If it's a <select> dropdown
    if not selected:
        try:
            for sel in ['select[name="country"]', 'select[data-testid*="country"]', 'select']:
                el = page.query_selector(sel)
                if el and el.is_visible():
                    el.select_option(label="United Kingdom")
                    selected = True
                    break
        except Exception:
            pass

    _snap(page, "country_selected")

    # Click Continue / Confirm
    _try_click(page, [
        'button:has-text("Continue")',
        'button:has-text("Confirm")',
        'button:has-text("Save")',
        'button[type="submit"]',
        '[data-testid="country-confirm"]',
        '[data-testid="submit-button"]',
    ], timeout=4000)

    page.wait_for_load_state("domcontentloaded", timeout=10000)
    _snap(page, "after_country_submit")


def _dismiss_country_modal(page):
    """Dismiss the Vinted 'Where do you live?' domain-select modal."""
    try:
        # Check if the modal overlay is present
        overlay = page.query_selector('[data-testid="domain-select-modal--overlay"]')
        if not overlay:
            return

        # Scroll the modal content to find United Kingdom and click it
        clicked = _try_click(page, [
            '[data-testid="domain-select-modal--overlay"] a:has-text("United Kingdom")',
            '[data-testid="domain-select-modal--overlay"] button:has-text("United Kingdom")',
            '[data-testid="domain-select-modal--overlay"] li:has-text("United Kingdom")',
        ], timeout=3000)

        if not clicked:
            # Try scrolling within the modal to find United Kingdom
            page.evaluate("""
                const modal = document.querySelector('[data-testid="domain-select-modal--overlay"]');
                if (modal) {
                    const items = modal.querySelectorAll('a, button, li');
                    for (const item of items) {
                        if (item.textContent.includes('United Kingdom')) {
                            item.click();
                            break;
                        }
                    }
                }
            """)

        page.wait_for_load_state("domcontentloaded", timeout=8000)
    except Exception as e:
        print(f"[Vinted] Country modal dismiss error: {e}")


def _login(page, base_url, email, password):
    # Go to homepage — /login 404s on some Vinted markets
    page.goto(base_url, wait_until="domcontentloaded", timeout=20000)

    # Handle country modal before anything else (appears on first visit)
    _dismiss_country_modal(page)
    _dismiss_cookie_banner(page)
    _snap(page, "01_homepage")

    # Navigate to the signup/select page (the entry point for login)
    page.goto(f"{base_url}/member/signup/select_type", wait_until="domcontentloaded", timeout=15000)
    _dismiss_country_modal(page)
    _dismiss_cookie_banner(page)
    _snap(page, "01b_signup_page")

    # Click the "Log in" span (React onClick handler, not an <a href>)
    page.evaluate("""
        () => {
            for (const span of document.querySelectorAll('span')) {
                if (span.textContent.trim() === 'Log in' &&
                    span.className.includes('underline')) {
                    span.click(); return;
                }
            }
        }
    """)
    page.wait_for_timeout(2000)
    _snap(page, "01c_welcome_back")

    # Cookie banner re-appears after this click — dismiss it using Accept all
    # (Choose essential opens an OneTrust panel whose overlay blocks next click)
    for selector in ['#onetrust-accept-btn-handler',
                     'button:has-text("Accept all")',
                     '[data-testid="cookie-accept-all"]']:
        try:
            page.locator(selector).click(timeout=2000)
            break
        except Exception:
            pass
    # Wait for the overlay to fully disappear
    try:
        page.wait_for_selector('.onetrust-pc-dark-filter, .onetrust-banner-sdk',
                               state='hidden', timeout=4000)
    except Exception:
        pass
    page.wait_for_timeout(500)

    # Now click the standalone "email" span inside "Or log in with email"
    page.evaluate("""
        () => {
            for (const el of document.querySelectorAll('span, a, button')) {
                if (el.textContent.trim().toLowerCase() === 'email') {
                    el.click(); return;
                }
            }
        }
    """)
    page.wait_for_timeout(1500)
    _snap(page, "01d_email_form")

    # ── Fill email and password ───────────────────────────────────────────────
    # Wait for the email/username input — placeholder is "Username or email"
    _wait_for_any(page, [
        'input[placeholder*="Username"]',
        'input[placeholder*="email"]',
        'input[name="login"]',
        'input[name="email"]',
        'input[type="email"]',
        'input[type="text"]',
    ], timeout=8000)
    _try_fill(page, [
        'input[placeholder*="Username"]',
        'input[placeholder*="email"]',
        'input[name="login"]',
        'input[name="email"]',
        'input[type="email"]',
        'input[type="text"]',
    ], email)
    _try_fill(page, [
        'input[name="password"]',
        'input[type="password"]',
        'input[placeholder*="assword"]',
    ], password)
    _snap(page, "01e_credentials_filled")

    _try_click(page, [
        'button:has-text("Continue")',
        'button[type="submit"]',
        'button:has-text("Log in")',
        'button:has-text("Sign in")',
    ])

    page.wait_for_load_state("domcontentloaded", timeout=20000)
    _dismiss_country_modal(page)
    _snap(page, "02_after_login")

    _handle_country_prompt(page)
    _snap(page, "03_after_country")
    _dismiss_cookie_banner(page)


def _navigate_to_price_step(page, base_url, title, brand, category, condition, image_path):
    # Verify login succeeded before navigating to listing form
    if "sign_up" in page.url or "login" in page.url or "Log in" in (page.title() or ""):
        print("[Vinted] Warning: may not be logged in — nav still shows login link")
        # Check nav for sign of login
        login_still_visible = page.query_selector('a:has-text("Sign up | Log in")')
        if login_still_visible:
            print("[Vinted] Not logged in — aborting listing flow")
            return False

    page.goto(f"{base_url}/items/new", wait_until="domcontentloaded", timeout=20000)
    _dismiss_cookie_banner(page)
    _handle_country_prompt(page)   # can re-appear after navigation
    _snap(page, "04_new_item")

    # Upload photo
    if image_path:
        try:
            file_input = page.query_selector('input[type="file"]')
            if file_input:
                page.set_input_files('input[type="file"]', image_path)
        except Exception:
            pass

    # Next past photo step if needed
    _try_click(page, [
        'button:has-text("Next")',
        'button:has-text("Continue")',
        '[data-testid="next-button"]',
    ], timeout=3000)

    # Fill title — wait for it first
    _wait_for_any(page, [
        'input[data-testid="title-input"]',
        'input[name="title"]',
        'input[placeholder*="title"]',
    ], timeout=8000)

    # title already has brand prepended by price_guidance.py — don't double it
    _try_fill(page, [
        'input[data-testid="title-input"]',
        'input[name="title"]',
        'input[placeholder*="title"]',
        'textarea[name="title"]',
    ], title.strip())
    _snap(page, "05_title_filled")

    # Category chain — scoped to the listing form/main content, NOT the site nav
    for cat_label in _CATEGORY_CHAIN.get(category, []):
        _try_click(page, [
            f'main button:has-text("{cat_label}")',
            f'main li:has-text("{cat_label}")',
            f'[data-testid*="category"]:has-text("{cat_label}")',
            f'form button:has-text("{cat_label}")',
            f'[role="dialog"] button:has-text("{cat_label}")',
            f'[class*="upload"] button:has-text("{cat_label}")',
        ], timeout=4000)

    _try_click(page, [
        'main button:has-text("Confirm")',
        'button:has-text("Confirm")',
        '[data-testid="category-confirm"]',
    ], timeout=3000)

    # Brand
    _try_fill(page, [
        'input[data-testid="brand-input"]',
        'input[placeholder*="brand"]',
        'input[name="brand"]',
    ], brand)
    _try_click(page, [
        '[data-testid="brand-suggestion"]:first-child',
        'ul[role="listbox"] li:first-child',
        '[role="option"]:first-child',
    ], timeout=2000)

    # Condition
    for label in _CONDITION_LABELS.get(condition, ["Good"]):
        if _try_click(page, [
            f'label:has-text("{label}")',
            f'button:has-text("{label}")',
            f'[data-testid*="condition"]:has-text("{label}")',
        ], timeout=3000):
            break

    # Step forward until we hit the price screen
    for step in range(6):
        if _is_on_price_step(page):
            break
        if not _try_click(page, [
            'button:has-text("Next")',
            'button:has-text("Continue")',
            '[data-testid="next-button"]',
        ], timeout=3000):
            break
        page.wait_for_load_state("domcontentloaded", timeout=8000)
        _snap(page, f"06_step_{step}")

    return _is_on_price_step(page)


def _is_on_price_step(page):
    for sel in [
        'input[data-testid="price-input"]',
        'input[name="price"]',
        '[data-testid="pricing-tip"]',
        'label:has-text("Price")',
        'h2:has-text("Price")',
    ]:
        try:
            el = page.query_selector(sel)
            if el and el.is_visible():
                return True
        except Exception:
            pass
    return False


def _screenshot_price_guidance(page):
    # Scroll to price input
    for sel in ['input[data-testid="price-input"]', 'input[name="price"]', 'label:has-text("Price")']:
        try:
            el = page.query_selector(sel)
            if el and el.is_visible():
                el.scroll_into_view_if_needed()
                break
        except Exception:
            pass

    # Try to capture just the guidance panel
    for sel in [
        '[data-testid="pricing-tip"]',
        '[data-testid="price-suggestions"]',
        '[class*="pricing-tip"]',
        '[class*="price-suggestion"]',
    ]:
        try:
            el = page.query_selector(sel)
            if el and el.is_visible():
                _snap(page, "07_price_guidance")
                return el.screenshot()
        except Exception:
            pass

    _snap(page, "07_price_step_fallback")
    return page.screenshot(full_page=False)


def get_price_guidance(
    title, category, condition, brand, image_bytes,
    email, password, marketplace="UK",
    timeout_seconds=180,
):
    base_url = _BASE.get(marketplace, _BASE["UK"])

    image_path = None
    if image_bytes:
        with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as f:
            f.write(image_bytes)
            image_path = f.name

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
            # ── 2. Try cached session first ───────────────────────────────────
            cookies_loaded = _load_cookies(context, marketplace)
            if cookies_loaded and _is_logged_in(page, base_url):
                print(f"[Vinted {marketplace}] Reusing saved session — skipping login")
                _snap(page, "01_session_reused")
            else:
                _login(page, base_url, email, password)
                _save_cookies(context, marketplace)

            reached = _navigate_to_price_step(
                page, base_url, title, brand, category, condition, image_path
            )

            if not reached:
                print(f"[Vinted {marketplace}] Did not reach price step")

            return _screenshot_price_guidance(page)

        except Exception as e:
            print(f"[Vinted {marketplace}] Error: {e}")
            try:
                return page.screenshot(full_page=False)
            except Exception:
                return None
        finally:
            import threading
            t = threading.Thread(target=browser.close, daemon=True)
            t.start()
            t.join(timeout=5)
            if image_path and os.path.exists(image_path):
                os.unlink(image_path)
