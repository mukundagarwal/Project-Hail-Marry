"""
Shared CSS and HTML brand constants injected by every page.
The app is dark-themed throughout; every page injects APP_CSS directly.
logo_img() returns the S P Spices logo as an inline <img>, used by the
brand bar, the login card and printed reports.
"""

import base64
import functools
import pathlib

APP_CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Playfair+Display:wght@600;700&family=DM+Sans:wght@300;400;500;600&display=swap');
*,*::before,*::after{box-sizing:border-box}
html,body,[data-testid="stAppViewContainer"]{background:#0f0e0c!important;color:#f0ebe0!important;font-family:'DM Sans',sans-serif!important}
[data-testid="stAppViewContainer"]>.main{padding:0!important}
[data-testid="block-container"]{padding:2rem 2.5rem!important}
#MainMenu,footer,header{visibility:hidden}
[data-testid="stDecoration"]{display:none}
.brand-bar{display:flex;align-items:center;gap:12px;padding:0.6rem 0 1.4rem 0;border-bottom:1px solid #2a2820;margin-bottom:2rem}
.brand-icon{display:flex;align-items:center;line-height:0}
.brand-name{font-family:'Playfair Display',serif;font-size:1.6rem;font-weight:700;color:#e8c97e;letter-spacing:0.02em}
.brand-sub{font-size:0.72rem;color:#7a7060;letter-spacing:0.12em;text-transform:uppercase;margin-top:2px}
.page-title{font-family:'Playfair Display',serif;font-size:1.9rem;font-weight:600;color:#e8c97e;margin-bottom:0.3rem}
.page-sub{color:#6b6454;font-size:0.82rem;letter-spacing:0.08em;text-transform:uppercase;margin-bottom:1.6rem}
.nav-card{background:#181610;border:1px solid #2a2820;border-radius:14px;padding:2rem 1.4rem;position:relative;overflow:hidden;transition:border-color 0.2s,transform 0.18s}
.nav-card:hover{border-color:#e8c97e;transform:translateY(-3px)}
.nav-card.disabled{opacity:0.35}
.nav-card .card-num{font-family:'Playfair Display',serif;font-size:2.8rem;color:#2e2b22;font-weight:700;position:absolute;top:12px;right:18px;line-height:1}
.nav-card .card-icon{font-size:2rem;margin-bottom:0.7rem}
.nav-card .card-label{font-size:1.05rem;font-weight:600;color:#e0d8c8;margin-bottom:0.3rem}
.nav-card .card-desc{font-size:0.78rem;color:#5a5448}
.stat-row{display:flex;gap:1rem;margin-bottom:1.6rem;flex-wrap:wrap}
.stat-pill{background:#181610;border:1px solid #2a2820;border-radius:10px;padding:0.7rem 1.3rem;display:flex;flex-direction:column;min-width:130px}
.stat-pill .sp-label{font-size:0.7rem;color:#5a5448;text-transform:uppercase;letter-spacing:0.1em}
.stat-pill .sp-value{font-size:1.3rem;font-weight:600;color:#e8c97e;margin-top:2px}
.stat-pill .sp-sub{font-size:0.72rem;color:#4a4438;margin-top:1px}
[data-testid="stTextInput"] input{background:#181610!important;border:1px solid #2a2820!important;border-radius:10px!important;color:#f0ebe0!important;padding:0.6rem 1rem!important}
[data-testid="stTextInput"] input:focus{border-color:#e8c97e!important;box-shadow:0 0 0 2px rgba(232,201,126,0.12)!important}
[data-testid="stTextInput"] label{color:#5a5448!important;font-size:0.78rem!important}
[data-testid="stDateInput"] input{background:#0f0e0c!important;border-color:#2a2820!important;color:#f0ebe0!important;border-radius:8px!important}
/* The date picker's own header. Streamlit builds a complete one - the month
   and year as pickers, with an arrow either side - and then hides it,
   leaving a blank strip above the weekday row and no way to tell which month
   is on screen. Show it again. */
[data-testid="stDateInputCalendar"] header,
[data-testid="stDateInputCalendar"] header *{visibility:visible!important}
[data-testid="stDateInputCalendar"] header{padding:0 0 0.4rem}
/* The month and year pickers already name both, so the heading sitting
   beside them is a duplicate kept for screen readers. Leave that hidden. */
[data-testid="stDateInputCalendar"] header .react-aria-Heading{visibility:hidden!important}
[data-testid="stDateInputCalendar"] header button{color:#e8c97e!important}
[data-testid="stDateInputCalendar"] header button:hover{color:#f0ebe0!important}
.stButton>button{background:#1e1c14!important;color:#c8bfa8!important;border:1px solid #2a2820!important;border-radius:9px!important;font-family:'DM Sans',sans-serif!important;font-weight:500!important;font-size:0.85rem!important;transition:all 0.15s!important;padding:0.45rem 1.1rem!important}
.stButton>button:hover{background:#e8c97e!important;color:#0f0e0c!important;border-color:#e8c97e!important}
.back-btn>button{background:transparent!important;color:#6b6454!important;border:none!important;padding:0!important;font-size:0.8rem!important}
.back-btn>button:hover{color:#e8c97e!important;background:transparent!important}
.filter-bar{background:#141210;border:1px solid #2a2820;border-radius:12px;padding:1rem 1.4rem;margin-bottom:1.2rem;display:flex;align-items:center;gap:1rem;flex-wrap:wrap}
.filter-label{font-size:0.72rem;color:#5a5448;text-transform:uppercase;letter-spacing:0.1em;white-space:nowrap}
.ledger-header{background:linear-gradient(135deg,#1a1810 0%,#201e14 100%);border:1px solid #2e2b1e;border-radius:14px;padding:1.2rem 1.6rem;margin-bottom:1.2rem;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:1rem}
.lh-name{font-family:'Playfair Display',serif;font-size:1.4rem;color:#e8c97e}
.lh-id{font-size:0.75rem;color:#4a4438;margin-top:3px}
.cart-item{background:#0f0e0c;border:1px solid #2a2820;border-radius:9px;padding:0.7rem 1rem;margin-bottom:0.5rem}
.ci-header{display:flex;justify-content:space-between;align-items:center;margin-bottom:0.3rem}
.ci-name{font-size:0.88rem;font-weight:600;color:#e8c97e}
.ci-total{font-size:0.88rem;font-weight:600;color:#8dd87a}
.ci-detail{font-size:0.75rem;color:#5a5448;line-height:1.6}
.bill-total-box{background:#0d1209;border:1px solid #1e3018;border-radius:10px;padding:0.9rem 1.2rem;margin:0.8rem 0}
.bt-row{display:flex;justify-content:space-between;font-size:0.83rem;padding:0.2rem 0;color:#6a8060}
.bt-total{font-family:'Playfair Display',serif;font-size:1.3rem;color:#8dd87a;font-weight:700;margin-top:0.5rem}
.items-table{width:100%;border-collapse:collapse;font-size:0.8rem;margin:0.8rem 0}
.items-table th{text-align:left;padding:5px 8px;font-size:0.65rem;color:#3a3628;text-transform:uppercase;letter-spacing:0.1em;border-bottom:1px solid #252318}
.items-table td{padding:6px 8px;color:#c8bfa8;border-bottom:1px solid #1a1810}
.items-table tr:last-child td{border-bottom:none}
.items-table .td-goods{font-weight:600;color:#e0d8c8}
.items-table .td-total{font-weight:600;color:#8dd87a;text-align:right}
.items-table .td-num{text-align:right;color:#8a8070}
.items-footer{display:flex;justify-content:flex-end;padding:6px 8px;border-top:2px solid #2a3820;font-weight:700;color:#e8c97e;font-size:0.9rem}
.timeline-wrap{margin:1rem 0;position:relative;padding-left:28px}
.timeline-wrap::before{content:"";position:absolute;left:10px;top:0;bottom:0;width:2px;background:linear-gradient(to bottom,#2a3820,#1a2030)}
.tl-node{position:relative;margin-bottom:1.1rem}
.tl-dot{position:absolute;left:-24px;top:6px;width:12px;height:12px;border-radius:50%;border:2px solid #2a4020;background:#0d1209}
.tl-dot.paid{background:#6dbf67;border-color:#2a4a2a}
.tl-dot.remaining{background:#6a9fd4;border-color:#2a3460}
.tl-card{background:#181610;border:1px solid #252318;border-radius:10px;padding:0.8rem 1.1rem}
.tl-card:hover{border-color:#3a3628}
.tl-date{font-size:0.7rem;color:#5a5448;letter-spacing:0.05em;margin-bottom:4px}
.tl-row{display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:0.5rem}
.tl-label{font-size:0.8rem;color:#8a8070}
.tl-amount{font-size:1rem;font-weight:600;color:#e0d8c8}
.tl-interest{font-size:0.8rem;color:#6a9fd4}
.tl-days{font-size:0.75rem;color:#4a5460;background:#13141f;border-radius:5px;padding:2px 8px}
.tl-remaining{background:#0d1118;border:1px dashed #2a3460;border-radius:10px;padding:0.8rem 1.1rem;margin-top:0.5rem}
.tl-remaining-label{font-size:0.7rem;color:#3a4060;text-transform:uppercase;letter-spacing:0.1em;margin-bottom:4px}
.bb-row{display:flex;justify-content:space-between;padding:0.38rem 0;border-bottom:1px solid #141e10;font-size:0.88rem}
.bb-row:last-child{border-bottom:none}
.bb-row .bb-label{color:#6a8060}
.bb-row .bb-val{color:#c8bfa8;font-weight:500}
.bb-row.bb-neg .bb-val{color:#d4864a}
.bb-row.bb-pos .bb-val{color:#6a9fd4}
.bb-row.bb-total{margin-top:0.5rem;padding-top:0.65rem;border-top:2px solid #2a4020!important;border-bottom:none}
.bb-row.bb-total .bb-label{color:#8dd87a;font-weight:700;font-size:0.95rem}
.bb-row.bb-total .bb-val{color:#8dd87a;font-weight:700;font-size:1.15rem}
.bill-breakdown{background:#0d1209;border:1px solid #1a2a14;border-radius:12px;padding:1.2rem 1.5rem;margin:1rem 0}
.cs-calculated{display:inline-flex;align-items:center;gap:5px;font-size:0.7rem;font-weight:600;background:#0d1e0d;color:#8dd87a;border:1px solid #1e3e1e;border-radius:20px;padding:2px 9px;text-transform:uppercase}
.cs-pending{display:inline-flex;align-items:center;gap:5px;font-size:0.7rem;font-weight:600;background:#1e1808;color:#b89040;border:1px solid #3a2e10;border-radius:20px;padding:2px 9px;text-transform:uppercase}
.detail-grid{display:grid;grid-template-columns:repeat(4,1fr);gap:0.7rem;margin-top:0.8rem;padding:0 0.2rem}
.detail-cell{background:#0f0e0c;border-radius:8px;padding:0.6rem 0.9rem}
.dc-label{font-size:0.65rem;color:#3a3628;text-transform:uppercase;letter-spacing:0.1em}
.dc-value{font-size:0.92rem;color:#c8bfa8;font-weight:500;margin-top:3px}
.sum-panel{background:#0d0e1a;border:1px solid #1e2040;border-radius:14px;padding:1.4rem 1.6rem;margin-top:1rem}
.sum-panel-title{font-family:'Playfair Display',serif;font-size:1.2rem;color:#8a9fd4;margin-bottom:1rem}
.sum-grid{display:grid;grid-template-columns:repeat(4,1fr);gap:0.8rem;margin-bottom:1.2rem}
.sum-cell{background:#13141f;border:1px solid #252840;border-radius:10px;padding:0.8rem 1rem}
.sum-cell .sc-l{font-size:0.65rem;color:#3a4060;text-transform:uppercase;letter-spacing:0.1em}
.sum-cell .sc-v{font-size:1.2rem;font-weight:600;color:#8a9fd4;margin-top:4px}
.warn-box{background:#1e1000;border:1px solid #4a2800;border-radius:10px;padding:0.9rem 1.2rem;margin-bottom:1rem;font-size:0.85rem;color:#d4864a}
.warn-box strong{color:#e8a060}
.rule-note{background:#1e1808;border:1px solid #3a2e10;border-radius:8px;padding:0.55rem 0.9rem;font-size:0.78rem;color:#8a7840;margin:0.4rem 0 0.9rem 0}
.info-chip{background:#13141f;border:1px solid #252840;border-radius:6px;padding:3px 9px;font-size:0.72rem;color:#6a8ad4;display:inline-block;margin-bottom:0.5rem}
.txn-badge{font-size:0.7rem;font-weight:600;border-radius:20px;padding:3px 10px;letter-spacing:0.05em;text-transform:uppercase}
.badge-paid{background:#1a2e1a;color:#6dbf67;border:1px solid #2a4a2a}
.badge-pending{background:#2e2218;color:#d4864a;border:1px solid #4a3420}
.badge-partial{background:#1e2030;color:#6a8ad4;border:1px solid #2a3460}
.badge-bp-paid{background:#1a2e1a;color:#6dbf67;border:1px solid #2a4a2a;font-size:0.65rem}
.badge-bp-unpaid{background:#2e1818;color:#bf6767;border:1px solid #4a2a2a;font-size:0.65rem}
.txn-tbl-hdr{display:grid;grid-template-columns:28px 2fr 1.2fr 1fr 1fr 1.1fr 0.9fr;gap:0.5rem;padding:0.3rem 1rem 0.4rem 1rem}
.txn-tbl-hdr span{font-size:0.64rem;color:#3a3628;text-transform:uppercase;letter-spacing:0.1em}
[data-testid="stExpander"]{background:#181610!important;border:1px solid #252318!important;border-radius:11px!important;margin-bottom:0.5rem!important}
[data-testid="stExpander"] summary{font-size:0.88rem!important;color:#c8bfa8!important}
[data-testid="stForm"]{background:#181610!important;border:1px solid #2a2820!important;border-radius:12px!important;padding:1.2rem!important}
.stSelectbox>div>div,.stNumberInput>div>div>input{background:#0f0e0c!important;border-color:#2a2820!important;color:#f0ebe0!important;border-radius:8px!important}
hr{border-color:#1e1c14!important;margin:1rem 0!important}
.overdue-alert{display:flex;align-items:center;gap:10px;background:#2a0808;border:1px solid #7a1a1a;border-radius:10px;padding:0.55rem 1rem;margin-bottom:0.35rem;font-size:0.8rem;color:#ff8080;font-weight:500}
.overdue-alert .oa-icon{font-size:1.1rem;flex-shrink:0}
.overdue-alert .oa-days{font-weight:700;color:#ff6060}
::-webkit-scrollbar{width:5px;height:5px}
::-webkit-scrollbar-track{background:#0f0e0c}
::-webkit-scrollbar-thumb{background:#2a2820;border-radius:10px}
.empty-state{text-align:center;padding:3rem;color:#3a3628;font-size:0.88rem}
.empty-state .es-icon{font-size:2.5rem;margin-bottom:0.6rem}
@media print{.no-print{display:none!important}body{background:#fff!important;color:#000!important;font-family:serif}.print-section{padding:24px}}
</style>
"""

_ASSETS = pathlib.Path(__file__).resolve().parent.parent / "assets"

#: Square emblem, for st.set_page_config(page_icon=...) — an absolute path so
#: it resolves no matter which directory Streamlit was started from.
LOGO_ICON_PATH = str(_ASSETS / "logo.png")


@functools.lru_cache(maxsize=None)
def _logo_data_uri(filename: str) -> str:
    """Base64 data URI for an asset, cached per file."""
    raw = (_ASSETS / filename).read_bytes()
    return "data:image/png;base64," + base64.b64encode(raw).decode("ascii")


def logo_img(height: int = 38, variant: str = "mark") -> str:
    """
    <img> tag for the S P Spices logo, inlined as a data URI.

    Streamlit cannot serve arbitrary local files to st.markdown(), and the
    printed settlement report is opened as a standalone document, so the
    bytes have to travel with the markup.

    variant  "mark" = the SP emblem (reads on dark and on white paper)
             "full" = emblem plus the SP SPICES wordmark (dark backgrounds
                      only; the wordmark is cream)
    """
    filename = {"mark": "logo-mark.png", "full": "logo-full.png"}[variant]
    return (f'<img src="{_logo_data_uri(filename)}" alt="S P Spices" '
            f'style="height:{height}px;width:auto;display:block" />')


BRAND_BAR_HTML = f"""
<div class="brand-bar">
  <div class="brand-icon">{logo_img(42)}</div>
  <div>
    <div class="brand-name">S P Spices</div>
    <div class="brand-sub">Business Management Diary</div>
  </div>
</div>
"""


def get_dashboard_css() -> str:
    """Full CSS for the dashboard page."""
    return APP_CSS
