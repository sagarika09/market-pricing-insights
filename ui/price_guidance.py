import streamlit as st
from concurrent.futures import ThreadPoolExecutor, as_completed, TimeoutError as FutureTimeout
from data.product_store import CATEGORIES

try:
    from automation import ebay_pricer, vinted_pricer
    _AUTOMATION_AVAILABLE = True
except ImportError:
    _AUTOMATION_AVAILABLE = False

_AUTOMATION_TIMEOUT = 180  # seconds


def _ebay_user_key(region):    return f"saved_ebay_user_{region}"
def _ebay_pass_key(region):    return f"saved_ebay_pass_{region}"
def _vinted_user_key(region):  return f"saved_vinted_user_{region}"
def _vinted_pass_key(region):  return f"saved_vinted_pass_{region}"


def _ebay_ready(region):
    return bool(
        st.session_state.get(_ebay_user_key(region)) and
        st.session_state.get(_ebay_pass_key(region))
    )

def _vinted_ready(region):
    return bool(
        st.session_state.get(_vinted_user_key(region)) and
        st.session_state.get(_vinted_pass_key(region))
    )


def _render_credentials_form(region: str):
    st.markdown("#### 🔑 Credentials *(session only — never stored on disk)*")

    # ── eBay credentials ──────────────────────────────────────────────────────
    saved_user = st.session_state.get(_ebay_user_key(region), "")
    saved_pass = st.session_state.get(_ebay_pass_key(region), "")

    with st.expander("eBay credentials", expanded=not bool(saved_user)):
        c1, c2 = st.columns(2)
        # Use temporary input keys — values only committed on "Save" click
        ebay_user_input = c1.text_input(
            "eBay username / email",
            value=saved_user,
            key=f"input_ebay_user_{region}",
        )
        ebay_pass_input = c2.text_input(
            "eBay password",
            type="password",
            value=saved_pass,
            key=f"input_ebay_pass_{region}",
        )
        if st.button("💾 Save eBay credentials", key=f"save_ebay_{region}"):
            st.session_state[_ebay_user_key(region)] = ebay_user_input
            st.session_state[_ebay_pass_key(region)] = ebay_pass_input
            st.success("eBay credentials saved.")
            st.rerun()

    # ── Vinted credentials (shown but not used yet) ───────────────────────────
    label = "UK" if region == "UK" else "US"
    site  = "vinted.co.uk" if region == "UK" else "vinted.com"
    saved_vemail = st.session_state.get(_vinted_user_key(region), "")
    saved_vpass  = st.session_state.get(_vinted_pass_key(region), "")

    with st.expander(f"Vinted {label} credentials ({site}) — coming soon", expanded=False):
        c1, c2 = st.columns(2)
        vinted_email_input = c1.text_input(
            f"Vinted {label} email",
            value=saved_vemail,
            key=f"input_vinted_user_{region}",
        )
        vinted_pass_input = c2.text_input(
            f"Vinted {label} password",
            type="password",
            value=saved_vpass,
            key=f"input_vinted_pass_{region}",
        )
        if st.button(f"💾 Save Vinted {label} credentials", key=f"save_vinted_{region}"):
            st.session_state[_vinted_user_key(region)] = vinted_email_input
            st.session_state[_vinted_pass_key(region)] = vinted_pass_input
            st.success(f"Vinted {label} credentials saved.")
            st.rerun()


def render_price_guidance(region: str):
    # Initialise saved credential keys
    for key in [_ebay_user_key(region), _ebay_pass_key(region),
                _vinted_user_key(region), _vinted_pass_key(region)]:
        if key not in st.session_state:
            st.session_state[key] = ""

    st.divider()
    st.subheader("🔍 Price Guidance")
    st.caption("Navigate eBay's listing flow to capture live price guidance.")

    if not _AUTOMATION_AVAILABLE:
        st.info("Price guidance automation requires a local deployment with Playwright installed (`pip install playwright && playwright install chromium`). This feature is not available on Streamlit Cloud.")
        return

    _render_credentials_form(region)

    if not _ebay_ready(region):
        st.info("Save your eBay credentials above to enable price guidance.")
        return

    st.success("✓ eBay credentials ready.")
    st.divider()

    # ── Item details form ─────────────────────────────────────────────────────
    with st.form(key=f"price_guidance_form_{region}"):
        st.markdown("#### Item details")
        col_img, col_fields = st.columns([1, 2])

        with col_img:
            uploaded = st.file_uploader(
                "Photo (optional)",
                type=["jpg", "jpeg", "png", "webp"],
                key=f"pg_image_{region}",
            )
            if uploaded:
                st.image(uploaded, use_container_width=True)

        with col_fields:
            title     = st.text_input("Item title *", placeholder="e.g. White midi skirt")
            brand     = st.text_input("Brand", placeholder="e.g. M&S")
            cat_col, cond_col = st.columns(2)
            category  = cat_col.selectbox("Category", CATEGORIES, key=f"pg_cat_{region}")
            condition = cond_col.selectbox("Condition", ["Used", "New", "All"], key=f"pg_cond_{region}")
            size      = st.text_input("Size (optional)", placeholder="e.g. UK 12 / M")
            color     = st.text_input("Colour (optional)", placeholder="e.g. White")

        submitted = st.form_submit_button("🔍 Get Price Guidance", use_container_width=True, type="primary")

    if not submitted:
        return
    if not title:
        st.error("Please enter an item title.")
        return

    image_bytes  = uploaded.read() if uploaded else None
    search_title = " ".join(filter(None, [brand, title, size, color])).strip()
    ebay_marketplace = "UK" if region == "UK" else "US"
    ebay_site        = "eBay UK" if region == "UK" else "eBay US"

    ebay_username = st.session_state.get(_ebay_user_key(region), "")
    ebay_password = st.session_state.get(_ebay_pass_key(region), "")

    print(f"[PG] eBay user: {ebay_username[:4]}*** | title: {search_title[:40]}")

    def _run_ebay():
        return ebay_pricer.get_price_guidance(
            title=search_title, category=category, condition=condition, brand=brand,
            image_bytes=image_bytes,
            username=ebay_username,
            password=ebay_password,
            marketplace=ebay_marketplace,
        )

    # ── eBay only ─────────────────────────────────────────────────────────────
    st.markdown(f"**{ebay_site}**")
    ebay_placeholder = st.empty()
    ebay_placeholder.info(f"⏳ Navigating {ebay_site} listing flow…")

    executor  = ThreadPoolExecutor(max_workers=1)
    fut_ebay  = executor.submit(_run_ebay)
    future_map = {fut_ebay: (ebay_site, ebay_placeholder)}

    try:
        for future in as_completed(future_map, timeout=_AUTOMATION_TIMEOUT):
            site_name, placeholder = future_map[future]
            try:
                shot = future.result(timeout=0)
                if shot:
                    placeholder.image(shot, caption=f"{site_name} — Price Guidance")
                else:
                    placeholder.error(f"Could not capture {site_name} price guidance.")
            except Exception as e:
                placeholder.error(f"{site_name} error: {e}")
    except FutureTimeout:
        for future, (site_name, placeholder) in future_map.items():
            if not future.done():
                placeholder.error(
                    f"{site_name} timed out after {_AUTOMATION_TIMEOUT}s. "
                    "Check screenshots/ folder for debug images."
                )

    executor.shutdown(wait=False)
