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

# Row 1: Customer Payments · Vendor Payments · Stock Register
c1, c2, c3 = st.columns(3, gap="medium")

with c1:
    st.markdown('<div class="nav-card"><div class="card-num">01</div>'
                '<div class="card-icon">💰</div><div class="card-label">Customer Payments</div>'
                '<div class="card-desc">Broker ledgers, billing &amp; settlements</div></div>',
                unsafe_allow_html=True)
    if st.button("Open →", key="go_cust", use_container_width=True):
        st.switch_page("pages/1_Customer_Payments.py")

with c2:
    st.markdown('<div class="nav-card"><div class="card-num">02</div>'
                '<div class="card-icon">🏭</div><div class="card-label">Vendor Payments</div>'
                '<div class="card-desc">Track supplier invoices &amp; dues</div></div>',
                unsafe_allow_html=True)
    if st.button("Open →", key="go_vendor", use_container_width=True):
        st.switch_page("pages/2_Vendor_Payments.py")

with c3:
    st.markdown('<div class="nav-card"><div class="card-num">03</div>'
                '<div class="card-icon">📦</div><div class="card-label">Stock Register</div>'
                '<div class="card-desc">Inventory levels &amp; movements</div></div>',
                unsafe_allow_html=True)
    if st.button("Open →", key="go_stock", use_container_width=True):
        st.switch_page("pages/3_Stock_Register.py")

# Row 2: Passbook sits directly below Customer Payments (first column)
r2c1, r2c2, r2c3 = st.columns(3, gap="medium")

with r2c1:
    st.markdown('<div class="nav-card"><div class="card-num">04</div>'
                '<div class="card-icon">📒</div><div class="card-label">Passbook</div>'
                '<div class="card-desc">Bank ledgers for both firms</div></div>',
                unsafe_allow_html=True)
    if st.button("Open →", key="go_passbook", use_container_width=True):
        st.switch_page("pages/4_Passbook.py")

with r2c2:
    st.markdown('<div class="nav-card"><div class="card-num">05</div>'
                '<div class="card-icon">⚖️</div><div class="card-label">Tol Parchi</div>'
                '<div class="card-desc">Daily weighing slips, one sheet per day</div></div>',
                unsafe_allow_html=True)
    if st.button("Open →", key="go_parchi", use_container_width=True):
        st.switch_page("pages/5_Tol_Parchi.py")
