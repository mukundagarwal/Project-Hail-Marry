"""
S P Spices – Business Management Diary
Entry point: home dashboard only.
All feature logic lives in pages/ and shared utils live in utils/.
"""

import streamlit as st
from utils.db import _ensure_schema_once
from utils.styles import get_dashboard_css, BRAND_BAR_HTML, LOGO_ICON_PATH
from utils.auth import require_login, render_logout_button

st.set_page_config(
    page_title="S P Spices – Business Diary",
    page_icon=LOGO_ICON_PATH,
    layout="wide",
    initial_sidebar_state="collapsed",
)

require_login()
render_logout_button()
_ensure_schema_once()

st.markdown(get_dashboard_css(), unsafe_allow_html=True)
st.markdown(BRAND_BAR_HTML, unsafe_allow_html=True)

st.markdown('<div class="page-title">Dashboard</div>', unsafe_allow_html=True)
st.markdown('<div class="page-sub">Select a module to continue</div>', unsafe_allow_html=True)

# The whole card is the way in, so there is no separate button under it.
# Streamlit has no clickable block, and a plain <a> would reload the page and
# drop the sign-in, so each card keeps a real st.button — laid invisibly over
# the card itself. Every rule is scoped to a column that actually holds a
# card, so if a browser cannot read :has() the buttons simply stay visible
# below the cards, which is where they used to be.
st.markdown("""
<style>
[data-testid="stColumn"]:has(.nav-card){position:relative}
/* The overlay button is out of the layout flow, so it no longer props the
   rows apart the way the old "Open" button did. Put that breathing space
   back on the card itself. */
[data-testid="stColumn"]:has(.nav-card){padding-bottom:1.1rem}
[data-testid="stColumn"]:has(.nav-card) .nav-card{height:100%}
/* Streamlit wraps each element in its own positioned container, so the
   button has to be lifted from that container outwards, not from itself. */
[data-testid="stColumn"]:has(.nav-card) [data-testid="stElementContainer"]:has(.stButton){
    position:absolute!important;top:0;left:0;right:0;bottom:1.1rem;margin:0!important;z-index:3}
[data-testid="stColumn"]:has(.nav-card) [data-testid="stElementContainer"]:has(.stButton) .stButton{
    position:static;height:100%;margin:0}
[data-testid="stColumn"]:has(.nav-card) .stButton>button{
    width:100%;height:100%;background:transparent!important;border:none!important;
    color:transparent!important;box-shadow:none!important;padding:0!important}
[data-testid="stColumn"]:has(.nav-card) .stButton>button:hover,
[data-testid="stColumn"]:has(.nav-card) .stButton>button:focus,
[data-testid="stColumn"]:has(.nav-card) .stButton>button:active{
    background:transparent!important;border:none!important;color:transparent!important}
/* Keep the card's own lift and gold edge, now that the pointer is on the
   button rather than on the card. */
[data-testid="stColumn"]:has(.stButton>button:hover) .nav-card{
    border-color:#e8c97e;transform:translateY(-3px)}
</style>
""", unsafe_allow_html=True)


def nav_card(num: str, icon: str, label: str, desc: str, key: str, page: str):
    """One dashboard tile: the card, with its click target laid over it."""
    st.markdown(f'<div class="nav-card"><div class="card-num">{num}</div>'
                f'<div class="card-icon">{icon}</div>'
                f'<div class="card-label">{label}</div>'
                f'<div class="card-desc">{desc}</div></div>',
                unsafe_allow_html=True)
    if st.button(f"Open {label}", key=key, use_container_width=True):
        st.switch_page(page)

# Row 1: Customer Payments · Vendor Payments · Stock Register
c1, c2, c3 = st.columns(3, gap="medium")

with c1:
    nav_card("01", "💰", "Customer Payments",
             "Broker ledgers, billing &amp; settlements",
             "go_cust", "pages/1_Customer_Payments.py")

with c2:
    nav_card("02", "🏭", "Vendor Payments",
             "Track supplier invoices &amp; dues",
             "go_vendor", "pages/2_Vendor_Payments.py")

with c3:
    nav_card("03", "📦", "Stock Register",
             "Inventory levels &amp; movements",
             "go_stock", "pages/3_Stock_Register.py")

# Row 2: Passbook sits directly below Customer Payments (first column)
r2c1, r2c2, r2c3 = st.columns(3, gap="medium")

with r2c1:
    nav_card("04", "📒", "Passbook",
             "Bank ledgers for both firms",
             "go_passbook", "pages/4_Passbook.py")

with r2c2:
    nav_card("05", "⚖️", "Tol Parchi",
             "Daily weighing slips, one sheet per day",
             "go_parchi", "pages/5_Tol_Parchi.py")
