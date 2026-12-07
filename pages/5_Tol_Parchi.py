"""
Tol Parchi — the daily weighing register.

One sheet per day. Parchis are written through the day as drafts; nothing
reaches Customer Payments or the Stock Register until "Post day" is pressed,
so the whole day can be checked once and committed together.

Navigation: st.session_state.tp_page in ("day", "new", "edit")
"""

import streamlit as st
from datetime import date, timedelta

from utils.db import (
    get_conn, get_all_brokers_cached, get_merged_goods_cached,
    invalidate_customer_cache, _ensure_schema_once)
from utils.styles import APP_CSS, BRAND_BAR_HTML, logo_img
from utils.formatters import (fmt_inr, fmt_date, fmt_date_words,
                              fmt_month_words, h, parse_slash_amount)
from utils.auth import require_login, render_logout_button
from utils.live_sync import render_live_sync
from utils.tol_parchi import (
    PARCHI_STOCK_LOCATION, STATUS_DRAFT, STATUS_POSTED,
    check_stock_for_day, day_parchis, day_summary, delete_parchi,
    last_rate_for_good, parchi_line_total, parchi_totals,
    post_day, resolve_customer_name, save_parchi, set_parchi_flag,
    update_parchi)

st.set_page_config(
    page_title="Tol Parchi – S P Spices",
    page_icon="⚖️",
    layout="wide",
    initial_sidebar_state="collapsed",
)
require_login()
render_logout_button()
st.markdown(APP_CSS, unsafe_allow_html=True)
st.markdown(BRAND_BAR_HTML, unsafe_allow_html=True)
_ensure_schema_once()

_CELL = "display:flex;align-items:center;min-height:30px;font-size:0.84rem"


# ══════════════════════════════════════════════════════════════
#  STATE
# ══════════════════════════════════════════════════════════════

if "tp_page" not in st.session_state:
    st.session_state.tp_page = "day"
if "tp_date" not in st.session_state:
    st.session_state.tp_date = date.today()
if "tp_items" not in st.session_state:
    st.session_state.tp_items = []
if "tp_edit_id" not in st.session_state:
    st.session_state.tp_edit_id = None


def _goods_options() -> list:
    """
    Every good in the register, category by category.

    get_merged_goods() also returns the bookkeeping keys '__all__' and
    '__empty__' (the latter a bool), so only real category keys are walked.
    """
    merged = get_merged_goods_cached()
    out = []
    for cat in sorted(k for k in merged if not k.startswith("__")):
        out += sorted(merged[cat])
    return out


#: Entry fields emptied together when the form is reset.
_FORM_FIELDS = ("tp_bags", "tp_bagrate", "tp_kg", "tp_rate",
                "tp_majduri", "tp_note", "tp_customer")


def _reset_form():
    """
    Empty the entry form.

    The fields themselves are emptied at the top of the next run rather than
    here, because this is called while those widgets are already on screen —
    Streamlit refuses to let their state be written at that point, and a plain
    pop looks right but is undone by Streamlit's own widget cache.
    """
    st.session_state.tp_items = []
    st.session_state.tp_edit_id = None
    st.session_state.pop("_tp_prev_goods", None)
    st.session_state["_tp_clear_form"] = True


# ══════════════════════════════════════════════════════════════
#  DAY SHEET
# ══════════════════════════════════════════════════════════════

def render_day():
    # A day chosen by the arrows or by "Today" is applied here, at the top of
    # the run, because this is the only moment the two halves of the date can
    # be brought into step. Once the picker below has been built its value
    # cannot be written, and on every run after the first it ignores the
    # `value=` it is given and reports its own stored date instead. A button
    # that moved only tp_date was therefore undone a line later, when the
    # picker handed back the day before and that looked like a fresh choice.
    _goto = st.session_state.pop("_tp_goto", None)
    if _goto is not None:
        st.session_state.tp_date = _goto
        st.session_state["tp_datepick"] = _goto

    d = st.session_state.tp_date

    if st.button("← Dashboard", key="tp_home"):
        st.switch_page("app.py")

    st.markdown('<div class="page-title">Tol Parchi</div>', unsafe_allow_html=True)
    st.markdown('<div class="page-sub">Daily weighing register</div>',
                unsafe_allow_html=True)

    nav1, nav2, nav3, nav4, nav5 = st.columns([0.7, 2.2, 0.7, 1, 1.6])
    with nav1:
        if st.button("‹", key="tp_prev", use_container_width=True,
                     help="Previous day"):
            st.session_state["_tp_goto"] = d - timedelta(days=1)
            st.rerun()
    with nav2:
        # The browser draws the picker itself and puts no month heading on
        # it, so the month is named here instead, right above the field.
        st.markdown(
            f'<div style="font-size:0.72rem;color:#e8c97e;letter-spacing:0.08em;'
            f'text-transform:uppercase;text-align:center;margin-bottom:2px">'
            f'{fmt_month_words(d)}</div>', unsafe_allow_html=True)
        picked = st.date_input("Sheet for", value=d, key="tp_datepick",
                               format="DD/MM/YYYY", label_visibility="collapsed")
        if picked and picked != d:
            st.session_state.tp_date = picked
            st.rerun()
    with nav3:
        if st.button("›", key="tp_next", use_container_width=True, help="Next day"):
            st.session_state["_tp_goto"] = d + timedelta(days=1)
            st.rerun()
    with nav4:
        if st.button("Today", key="tp_today", use_container_width=True):
            st.session_state["_tp_goto"] = date.today()
            st.rerun()
    with nav5:
        if st.button("➕ New Parchi", key="tp_new", use_container_width=True,
                     type="primary"):
            _reset_form()
            st.session_state.tp_page = "new"
            st.rerun()

    conn = get_conn()
    try:
        parchis = day_parchis(conn, d)
    finally:
        conn.close()

    summary = day_summary(parchis)

    st.markdown(f'<div style="color:#7a7060;font-size:0.78rem;letter-spacing:0.08em;'
                f'text-transform:uppercase;margin:0.6rem 0 0.9rem">'
                f'{fmt_date_words(d)}</div>', unsafe_allow_html=True)

    s1, s2 = st.columns([1, 3])
    with s1:
        st.markdown(
            f'<div style="background:#181610;border:1px solid #2a2820;border-radius:12px;'
            f'padding:0.8rem 1.1rem"><div style="font-size:0.66rem;color:#6b6454;'
            f'letter-spacing:0.12em;text-transform:uppercase">Parchis today</div>'
            f'<div style="font-family:\'Playfair Display\',serif;font-size:1.5rem;'
            f'color:#f0ebe0">{summary["count"]}</div></div>', unsafe_allow_html=True)
    with s2:
        if summary["drafts"]:
            _pending = (f'<div style="color:#c9a84a">{summary["drafts"]} not yet '
                        f'posted to Bills &amp; Stock</div>')
        elif summary["count"]:
            _pending = '<div style="color:#8dd87a">All posted</div>'
        else:
            # A day with nothing on it has not been posted, it is simply empty.
            _pending = ''
        st.markdown(
            f'<div style="background:#181610;border:1px solid #3a3528;border-radius:12px;'
            f'padding:0.8rem 1.1rem;display:flex;justify-content:space-between;'
            f'align-items:center"><div><div style="font-size:0.66rem;color:#6b6454;'
            f'letter-spacing:0.12em;text-transform:uppercase">Day total</div>'
            f'<div style="font-family:\'Playfair Display\',serif;font-size:1.5rem;'
            f'color:#e8c97e">{fmt_inr(summary["total"])}</div></div>'
            f'<div style="text-align:right;font-size:0.72rem;color:#7a7060;'
            f'line-height:1.8">Goods {fmt_inr(summary["goods"])} &nbsp;·&nbsp; '
            f'Bardana {fmt_inr(summary["bardana"])} &nbsp;·&nbsp; '
            f'Majduri {fmt_inr(summary["majduri"])}{_pending}</div></div>',
            unsafe_allow_html=True)

    st.markdown("<div style='height:0.9rem'></div>", unsafe_allow_html=True)

    if not parchis:
        st.info("No parchi written for this day yet. Press **New Parchi** to start.")
        return

    for p in parchis:
        _render_parchi(p)

    _render_post_bar(d, summary)


def _render_parchi(p: dict):
    t = p["totals"]
    posted = p["status"] == STATUS_POSTED
    chip_col = "#8dd87a" if posted else "#c9a84a"
    chip_bd = "#2f4a2a" if posted else "#4a3f1e"

    with st.container(border=True):
        c1, c2, c3, c4 = st.columns([1.5, 3, 1, 1.6])

        with c1:
            st.markdown(
                f'<div style="font-family:\'Playfair Display\',serif;font-size:1.05rem;'
                f'color:#e8c97e">{h(p["broker_name"])}</div>'
                f'<div style="font-size:0.7rem;color:#6b6454;margin-top:2px">'
                f'Parchi #{p["parchi_id"]}</div>'
                f'<div style="display:inline-block;margin-top:6px;font-size:0.6rem;'
                f'color:{chip_col};border:1px solid {chip_bd};border-radius:20px;'
                f'padding:1px 9px;letter-spacing:0.1em;text-transform:uppercase">'
                f'{p["status"]}</div>', unsafe_allow_html=True)

        with c2:
            cust = resolve_customer_name(p["customer_name"], p["broker_name"])
            _own = "" if (p["customer_name"] or "").strip() else \
                   ' <span style="color:#6b6454;font-size:0.7rem">(broker)</span>'
            rows = "".join(
                f'<div style="display:grid;grid-template-columns:1fr auto;gap:10px;'
                f'font-size:0.82rem;color:#b8ae99;padding:2px 0">'
                f'<div>{h(i["goods"])}</div>'
                f'<div style="color:#f0ebe0">{i["bags"]:g} bags · {i["quantity_kg"]:g} kg</div>'
                f'</div>' for i in p["items"])
            st.markdown(
                f'<div style="font-size:0.9rem;color:#f0ebe0;font-weight:500">'
                f'{h(cust)}{_own}</div><div style="margin-top:6px">{rows}</div>',
                unsafe_allow_html=True)

        with c3:
            rates = "".join(
                f'<div style="font-size:0.82rem;color:#b8ae99;text-align:right;'
                f'padding:2px 0">{fmt_inr(i["rate"])}</div>' for i in p["items"])
            st.markdown(f'<div style="margin-top:1.45rem">{rates}</div>',
                        unsafe_allow_html=True)

        with c4:
            st.markdown(
                f'<div style="text-align:right">'
                f'<div style="font-size:0.72rem;color:#7a7060">Goods {fmt_inr(t["goods"])}</div>'
                f'<div style="font-size:0.72rem;color:#c79a6a">+ Bardana {fmt_inr(t["bardana"])}</div>'
                f'<div style="font-size:0.72rem;color:#8dd87a">+ Majduri {fmt_inr(t["majduri"])}</div>'
                f'<div style="margin-top:6px;border:1px solid #3a3528;border-radius:9px;'
                f'padding:5px 10px;background:#201d16">'
                f'<div style="font-size:0.58rem;color:#6b6454;letter-spacing:0.1em;'
                f'text-transform:uppercase">Total bill</div>'
                f'<div style="font-family:\'Playfair Display\',serif;font-size:1.15rem;'
                f'color:#e8c97e">{fmt_inr(t["total"])}</div></div></div>',
                unsafe_allow_html=True)

        # The note, if one was written. It was being saved all along but drawn
        # nowhere, so there was no way to tell it had been kept.
        if (p["notes"] or "").strip():
            st.markdown(
                f'<div style="margin:0.1rem 0 0.5rem;padding:0.5rem 0.8rem;'
                f'background:#15130e;border-left:2px solid #3a3528;'
                f'border-radius:0 7px 7px 0;font-size:0.8rem;color:#b8ae99">'
                f'<span style="color:#6b6454">Note · </span>'
                f'{h(p["notes"].strip())}</div>', unsafe_allow_html=True)

        f1, f2, _fsp = st.columns([1.4, 1.6, 4])
        with f1:
            _bill_on = bool(p["bill_made"])
            if st.button(("✓ Bill made" if _bill_on else "Bill made"),
                         key=f"tp_bm_{p['parchi_id']}", use_container_width=True,
                         type=("primary" if _bill_on else "secondary"),
                         help="Tick once the bill has been written"):
                _toggle_flag(p["parchi_id"], "bill_made", not _bill_on)
        with f2:
            _del_on = bool(p["goods_delivered"])
            if st.button(("✓ Goods delivered" if _del_on else "Goods delivered"),
                         key=f"tp_gd_{p['parchi_id']}", use_container_width=True,
                         type=("primary" if _del_on else "secondary"),
                         help="Tick once the goods have left the shop"):
                _toggle_flag(p["parchi_id"], "goods_delivered", not _del_on)

        b1, b2, b3, _sp = st.columns([1, 1, 1, 4])
        with b1:
            if st.button("Edit", key=f"tp_e_{p['parchi_id']}",
                         use_container_width=True):
                _load_for_edit(p)
                st.rerun()
        with b2:
            if st.button("Print", key=f"tp_p_{p['parchi_id']}",
                         use_container_width=True):
                st.session_state[f"tp_show_print_{p['parchi_id']}"] = True
        with b3:
            if st.button("Delete", key=f"tp_d_{p['parchi_id']}",
                         use_container_width=True):
                st.session_state[f"tp_confirm_del_{p['parchi_id']}"] = True

        if st.session_state.get(f"tp_confirm_del_{p['parchi_id']}"):
            warn = (" This parchi is posted — its bill will be deleted and its "
                    "stock put back.") if posted else ""
            st.warning(f"Delete parchi #{p['parchi_id']}?{warn}")
            d1, d2, _ = st.columns([1, 1, 4])
            with d1:
                if st.button("Yes, delete", key=f"tp_dy_{p['parchi_id']}",
                             use_container_width=True):
                    conn = get_conn()
                    try:
                        with conn:
                            delete_parchi(conn, p["parchi_id"])
                        invalidate_customer_cache()
                        st.session_state.pop(f"tp_confirm_del_{p['parchi_id']}", None)
                        st.rerun()
                    except Exception as e:
                        conn.rollback()
                        st.error(f"Delete failed: {e}")
                    finally:
                        conn.close()
            with d2:
                if st.button("Cancel", key=f"tp_dn_{p['parchi_id']}",
                             use_container_width=True):
                    st.session_state.pop(f"tp_confirm_del_{p['parchi_id']}", None)
                    st.rerun()

        if st.session_state.get(f"tp_show_print_{p['parchi_id']}"):
            st.markdown(_print_html(p), unsafe_allow_html=True)
            if st.button("Close", key=f"tp_pc_{p['parchi_id']}"):
                st.session_state.pop(f"tp_show_print_{p['parchi_id']}", None)
                st.rerun()


def _toggle_flag(parchi_id: int, flag: str, value: bool):
    """Tick or untick one of the follow-up markers and redraw."""
    conn = get_conn()
    try:
        with conn:
            set_parchi_flag(conn, parchi_id, flag, value)
        st.rerun()
    except Exception as e:
        conn.rollback()
        st.error(f"Could not update: {e}")
    finally:
        conn.close()


def _render_post_bar(d: date, summary: dict):
    if not summary["drafts"]:
        return

    st.markdown("<div style='height:0.4rem'></div>", unsafe_allow_html=True)
    with st.container(border=True):
        st.markdown(
            f'<div style="font-family:\'Playfair Display\',serif;font-size:1.05rem;'
            f'color:#e8c97e">Post this day to Bills &amp; Stock</div>'
            f'<div style="font-size:0.76rem;color:#8a8070;margin-top:4px">'
            f'Nothing leaves this page until you press it. Check the '
            f'{summary["drafts"]} parchi(s) above, then post them together — each '
            f'becomes a customer bill and deducts its goods from '
            f'{PARCHI_STOCK_LOCATION} stock.</div>', unsafe_allow_html=True)

        conn = get_conn()
        try:
            short = check_stock_for_day(conn, d)
        finally:
            conn.close()

        if short:
            lines = "\n".join(
                f"- **{s['goods']}** — need {s['needed_bags']:g} bags / "
                f"{s['needed_kg']:g} kg, "
                + ("not in the Stock Register at all" if s["missing"] else
                   f"have {s['have_bags']:g} bags / {s['have_kg']:g} kg")
                for s in short)
            st.warning("Short stock at " + PARCHI_STOCK_LOCATION + ":\n\n" + lines
                       + "\n\nYou can still post — stock will go negative where it "
                         "is short.")

        pc1, pc2 = st.columns([3, 1])
        with pc2:
            if st.button("Post day →", key="tp_post", use_container_width=True,
                         type="primary"):
                conn = get_conn()
                try:
                    with conn:
                        result = post_day(conn, d)
                    invalidate_customer_cache()
                    msg = (f"Posted {result['posted']} parchi(s) — "
                           f"{len(result['transaction_ids'])} bill(s) created and "
                           f"stock updated.")
                    for w in result["warnings"]:
                        st.warning(w)
                    st.success(msg)
                    st.rerun()
                except Exception as e:
                    conn.rollback()
                    st.error(f"Posting failed — nothing was changed. {e}")
                finally:
                    conn.close()


def _print_html(p: dict) -> str:
    t = p["totals"]
    cust = resolve_customer_name(p["customer_name"], p["broker_name"])
    rows = "".join(
        f'<tr><td>{h(i["goods"])}</td>'
        f'<td class="r">{i["bags"]:g}</td>'
        f'<td class="r">{fmt_inr(i["bag_rate"])}</td>'
        f'<td class="r">{i["quantity_kg"]:g}</td>'
        f'<td class="r">{fmt_inr(i["rate"])}</td>'
        f'<td class="r b">{fmt_inr(i["line_total"])}</td></tr>'
        for i in p["items"])

    # Whatever was written on the slip belongs on the printed copy too.
    _note = (p["notes"] or "").strip()
    _note_block = (
        f'<div style="margin-top:14px;padding-top:10px;border-top:1px solid #ddd;'
        f'font-size:12px;color:#333"><span style="font-size:10px;color:#777;'
        f'text-transform:uppercase;letter-spacing:0.06em">Note</span><br>'
        f'{h(_note)}</div>') if _note else ""

    return f"""
<div style="background:#fff;color:#1a1a1a;border-radius:6px;padding:26px 30px;
            margin-top:10px;font-family:system-ui,sans-serif">
  <style>
    .tp-print table{{width:100%;border-collapse:collapse;font-size:13px}}
    .tp-print th{{text-align:left;border-bottom:1.5px solid #1a1a1a;padding:7px 5px;
                 font-size:10px;letter-spacing:0.08em;text-transform:uppercase;color:#555}}
    .tp-print td{{padding:7px 5px;border-bottom:1px solid #e4e4e4}}
    .tp-print .r{{text-align:right}} .tp-print .b{{font-weight:700}}
  </style>
  <div class="tp-print">
    <div style="display:flex;justify-content:space-between;align-items:flex-start;
                border-bottom:2px solid #1a1a1a;padding-bottom:12px">
      <div style="display:flex;gap:10px;align-items:flex-start">
        {logo_img(38)}
        <div><div style="font-size:20px;font-weight:700">S P Spices</div>
             <div style="font-size:13px;font-weight:600">Tol Parchi</div></div>
      </div>
      <div style="text-align:right;font-size:12px;color:#444">
        <div>Date: <strong>{fmt_date(p["parchi_date"])}</strong></div>
        <div>Parchi No: <strong>{p["parchi_id"]}</strong></div>
      </div>
    </div>
    <div style="display:grid;grid-template-columns:1fr 1fr;gap:18px;margin:14px 0">
      <div><div style="font-size:10px;color:#777;text-transform:uppercase">Broker name</div>
           <div style="font-size:15px;font-weight:600">{h(p["broker_name"])}</div></div>
      <div><div style="font-size:10px;color:#777;text-transform:uppercase">Customer name</div>
           <div style="font-size:15px;font-weight:600">{h(cust)}</div></div>
    </div>
    <table>
      <thead><tr><th>Goods sold</th><th class="r">Bags</th><th class="r">₹/bag</th>
      <th class="r">Weight (kg)</th><th class="r">@ Rate</th><th class="r">Amount</th></tr></thead>
      <tbody>{rows}</tbody>
    </table>
    <div style="display:flex;justify-content:flex-end;margin-top:14px">
      <div style="width:290px;font-size:13px">
        <div style="display:flex;justify-content:space-between;padding:4px 0">
          <span style="color:#555">Goods ({t["kg"]:g} kg)</span><span>{fmt_inr(t["goods"])}</span></div>
        <div style="display:flex;justify-content:space-between;padding:4px 0">
          <span style="color:#555">Bardana ({t["bags"]:g} bags)</span><span>{fmt_inr(t["bardana"])}</span></div>
        <div style="display:flex;justify-content:space-between;padding:4px 0;
                    border-bottom:1px solid #ddd">
          <span style="color:#555">Add Majduri</span><span>{fmt_inr(t["majduri"])}</span></div>
        <div style="display:flex;justify-content:space-between;align-items:center;
                    margin-top:9px;border:2px solid #1a1a1a;border-radius:3px;padding:9px 11px">
          <span style="font-size:11px;text-transform:uppercase;font-weight:600">Total Bill</span>
          <span style="font-size:21px;font-weight:700">{fmt_inr(t["total"])}</span></div>
      </div>
    </div>
    {_note_block}
  </div>
</div>"""


# ══════════════════════════════════════════════════════════════
#  NEW / EDIT FORM
# ══════════════════════════════════════════════════════════════

def _load_for_edit(p: dict):
    # Drop any pending "empty the form" order before loading this parchi.
    # _reset_form only asks for the clear; it happens the next time the form
    # is drawn. Saving or cancelling a parchi leaves that order outstanding
    # while the day sheet is up, so without this the clear fired on the way
    # into the editor and wiped the customer name, majduri and note that were
    # just read out of the database — and saving from there wrote the blanks
    # back over the stored note.
    st.session_state.pop("_tp_clear_form", None)

    st.session_state.tp_edit_id = p["parchi_id"]
    st.session_state.tp_items = [
        {"goods": i["goods"], "bags": i["bags"], "bag_rate": i["bag_rate"],
         "quantity_kg": i["quantity_kg"], "rate": i["rate"]}
        for i in p["items"]]
    st.session_state.tp_customer = p["customer_name"]
    # :g so ₹1200 comes back as "1200" rather than "1200.0".
    st.session_state.tp_majduri = f'{p["majduri"]:g}' if p["majduri"] else ""
    st.session_state.tp_note = p["notes"] or ""
    st.session_state.tp_broker_preset = p["broker_id"]
    # Name the broker in the picker's own state as well. The picker has a key,
    # so Streamlit ignores the index it is handed on every run after the
    # first: an edit opened showing whichever broker was chosen last, not this
    # parchi's, and saving from there moved the parchi to that broker.
    st.session_state["tp_broker"] = p["broker_name"]
    # Forget which good was last chosen, so the price fields are filled in
    # again from this parchi's own lines. Without this the form opened with
    # Price/Bag and Rate blank while the caption claimed they were filled in,
    # and a line added on top of that went in at ₹0.
    st.session_state.pop("_tp_prev_goods", None)
    st.session_state.tp_page = "edit"


def render_form():
    # Emptying the form happens here, at the very top, before a single widget
    # of it exists. Streamlit refuses to let a widget's value be written once
    # that widget is on the page, and deleting the key instead looks right but
    # is undone by its own widget cache. The customer name is built only a few
    # lines below, so anywhere later than this throws.
    if st.session_state.pop("_tp_clear_form", False):
        for _k in _FORM_FIELDS:
            st.session_state[_k] = ""

    editing = st.session_state.tp_edit_id is not None
    d = st.session_state.tp_date

    st.markdown(f'<div class="page-title">'
                f'{"Edit Parchi" if editing else "New Parchi"}</div>',
                unsafe_allow_html=True)
    st.markdown(f'<div class="page-sub">{fmt_date(d)}</div>', unsafe_allow_html=True)

    brokers = get_all_brokers_cached()
    if not brokers:
        st.error("No brokers found. Add a broker in Customer Payments first.")
        if st.button("← Back"):
            st.session_state.tp_page = "day"
            st.rerun()
        return

    names = [b["broker_name"] for b in brokers]

    # A remembered broker who has since been removed from the directory would
    # make the picker raise, so let it fall back to the index below.
    if st.session_state.get("tp_broker") not in names:
        st.session_state.pop("tp_broker", None)

    preset = st.session_state.pop("tp_broker_preset", None)
    idx = 0
    if preset is not None:
        for n, b in enumerate(brokers):
            if b["broker_id"] == preset:
                idx = n
                break

    w1, w2 = st.columns(2)
    with w1:
        broker_name = st.selectbox("Broker name *", names, index=idx, key="tp_broker")
    with w2:
        customer = st.text_input(
            "Customer name", key="tp_customer",
            placeholder="Leave blank to use the broker's name")

    broker_id = next(b["broker_id"] for b in brokers
                     if b["broker_name"] == broker_name)

    # ── goods lines ──
    st.markdown("<div style='height:0.5rem'></div>", unsafe_allow_html=True)
    st.markdown('<div style="font-size:0.7rem;color:#8a8070;letter-spacing:0.08em;'
                'text-transform:uppercase">Goods sold · can be multiple</div>',
                unsafe_allow_html=True)

    if st.session_state.tp_items:
        for n, it in enumerate(st.session_state.tp_items):
            lt = parchi_line_total(it["bags"], it["bag_rate"],
                                   it["quantity_kg"], it["rate"])
            g1, g2, g3, g4 = st.columns([4, 2, 0.8, 0.8])
            with g1:
                st.markdown(
                    f'<div style="{_CELL}">{h(it["goods"])} &nbsp;·&nbsp; '
                    f'<span style="color:#7a7060">{it["bags"]:g} bags × '
                    f'{fmt_inr(it["bag_rate"])} + {it["quantity_kg"]:g} kg × '
                    f'{fmt_inr(it["rate"])}</span></div>', unsafe_allow_html=True)
            with g2:
                st.markdown(f'<div style="{_CELL};justify-content:flex-end;'
                            f'color:#e8c97e">{fmt_inr(lt)}</div>',
                            unsafe_allow_html=True)
            with g3:
                if st.button("✎", key=f"tp_ed_{n}", use_container_width=True,
                             help="Edit this line"):
                    # Lift the line back into the entry fields and drop it from
                    # the list, so pressing "Add line" puts the edited version
                    # back in place of the old one.
                    st.session_state.tp_items.pop(n)
                    st.session_state["_tp_edit_line"] = it
                    st.rerun()
            with g4:
                if st.button("✕", key=f"tp_rm_{n}", use_container_width=True,
                             help="Remove this line"):
                    st.session_state.tp_items.pop(n)
                    st.rerun()
    else:
        st.caption("No goods lines yet — add the first one below.")

    goods_list = _goods_options()
    if not goods_list:
        st.error("No goods found in the Stock Register.")
        return

    # A line sent back for editing pre-fills the fields with its own figures,
    # and must not be overwritten by the remembered-rate defaults below.
    _editing_line = st.session_state.pop("_tp_edit_line", None)

    # Emptying a field has to happen before that field is built. Deleting the
    # key afterwards looks right but Streamlit restores the old value from its
    # own widget cache, which is why the bags and weight used to stay on
    # screen after "Add line" — and a second press, or a stray double click,
    # silently added the same weighing twice.
    if st.session_state.pop("_tp_clear_line", False):
        st.session_state["tp_bags"] = ""
        st.session_state["tp_kg"] = ""

    if _editing_line:
        if _editing_line["goods"] in goods_list:
            st.session_state["tp_goods"] = _editing_line["goods"]
        st.session_state["tp_bags"] = f'{_editing_line["bags"]:g}'
        st.session_state["tp_bagrate"] = f'{_editing_line["bag_rate"]:g}'
        st.session_state["tp_kg"] = f'{_editing_line["quantity_kg"]:g}'
        st.session_state["tp_rate"] = f'{_editing_line["rate"]:g}'
        st.session_state["_tp_prev_goods"] = _editing_line["goods"]

    sel_goods = st.selectbox("Goods", goods_list, key="tp_goods")

    # Remembered rates for this good. A line for the same good already on this
    # parchi wins over the last parchi from another day: a second line of the
    # same goods almost always carries the price just agreed, and reading the
    # older figure back would quietly overwrite it.
    _same_good_today = next(
        (it for it in reversed(st.session_state.tp_items)
         if it["goods"] == sel_goods), None)
    if _same_good_today:
        remembered = {"bag_rate": _same_good_today["bag_rate"],
                      "rate": _same_good_today["rate"]}
    else:
        conn = get_conn()
        try:
            remembered = last_rate_for_good(conn, sel_goods)
        finally:
            conn.close()

    if st.session_state.get("_tp_prev_goods") != sel_goods:
        st.session_state["_tp_prev_goods"] = sel_goods
        st.session_state["tp_bagrate"] = (f'{remembered["bag_rate"]:g}'
                                          if remembered else "")
        st.session_state["tp_rate"] = f'{remembered["rate"]:g}' if remembered else ""

    f1, f2, f3, f4 = st.columns(4)
    with f1:
        bags_s = st.text_input("No. of Bags", placeholder="0", key="tp_bags")
    with f2:
        bagrate_s = st.text_input("Price / Bag (₹)", placeholder="0", key="tp_bagrate")
    with f3:
        kg_s = st.text_input("Weight (Kg)", placeholder="0", key="tp_kg")
    with f4:
        rate_s = st.text_input("Rate (₹/Kg)", placeholder="0", key="tp_rate")

    if _editing_line:
        st.caption("Editing that line — change what you need and press "
                   "**Add line** to put it back.")
    elif remembered:
        _where = ("the line above on this parchi" if _same_good_today
                  else f"the last **{sel_goods}** parchi")
        st.caption(f"Filled in from {_where} — "
                   f"₹{remembered['bag_rate']:g}/bag and ₹{remembered['rate']:g}/kg. "
                   f"Change them if today differs.")

    if st.button("➕ Add line", key="tp_add"):
        try:
            bags = parse_slash_amount(bags_s or "0")
            bagrate = parse_slash_amount(bagrate_s or "0")
            kg = parse_slash_amount(kg_s or "0")
            rate = parse_slash_amount(rate_s or "0")
        except Exception:
            st.error("Bags, price per bag, weight and rate must be numbers.")
        else:
            if min(bags, bagrate, kg, rate) < 0:
                st.error("Values cannot be negative.")
            elif bags == 0 and kg == 0:
                st.error("Enter bags or weight (or both).")
            elif kg > 0 and rate == 0:
                # Weight with no rate bills the goods at nothing. It has
                # happened once already, on a parchi opened for editing while
                # the rate field sat blank, so refuse it rather than let a
                # ₹0 line reach a customer's bill.
                st.error("This line has weight but no rate — it would bill "
                         "the goods at ₹0. Fill in the rate per kg.")
            else:
                st.session_state.tp_items.append(
                    {"goods": sel_goods, "bags": bags, "bag_rate": bagrate,
                     "quantity_kg": kg, "rate": rate})
                st.session_state["_tp_clear_line"] = True
                st.rerun()

    # ── charges and total ──
    st.markdown("<div style='height:0.6rem'></div>", unsafe_allow_html=True)
    m1, _m2 = st.columns(2)
    with m1:
        majduri_s = st.text_input("Add Majduri (₹)", placeholder="0", key="tp_majduri")

    try:
        majduri = parse_slash_amount(majduri_s or "0")
    except Exception:
        majduri = 0.0

    totals = parchi_totals(st.session_state.tp_items, majduri)
    st.markdown(
        f'<div style="background:#181610;border:1px solid #3a3528;border-radius:12px;'
        f'padding:0.9rem 1.1rem;margin-top:0.5rem">'
        f'<div style="display:flex;justify-content:space-between;font-size:0.84rem;'
        f'color:#b8ae99"><span>Goods · {totals["kg"]:g} kg</span>'
        f'<span style="color:#f0ebe0">{fmt_inr(totals["goods"])}</span></div>'
        f'<div style="display:flex;justify-content:space-between;font-size:0.84rem;'
        f'color:#c79a6a;margin-top:4px"><span>+ Bardana · {totals["bags"]:g} bags'
        f'</span><span>{fmt_inr(totals["bardana"])}</span></div>'
        f'<div style="display:flex;justify-content:space-between;font-size:0.84rem;'
        f'color:#8dd87a;margin-top:4px"><span>+ Majduri</span>'
        f'<span>{fmt_inr(totals["majduri"])}</span></div>'
        f'<div style="border-top:1px solid #2f2b21;margin-top:9px;padding-top:9px;'
        f'display:flex;justify-content:space-between;align-items:center">'
        f'<span style="font-size:0.66rem;color:#6b6454;letter-spacing:0.12em;'
        f'text-transform:uppercase">Total bill</span>'
        f'<span style="font-family:\'Playfair Display\',serif;font-size:1.6rem;'
        f'color:#e8c97e">{fmt_inr(totals["total"])}</span></div></div>',
        unsafe_allow_html=True)

    note = st.text_input("Note (optional)", key="tp_note")

    st.caption("Saving adds this parchi to the day's sheet only. It becomes a "
               "customer bill and touches stock when you post the day.")

    a1, a2, _ = st.columns([1, 1, 3])
    with a1:
        if st.button("Cancel", key="tp_cancel", use_container_width=True):
            _reset_form()
            st.session_state.tp_page = "day"
            st.rerun()
    with a2:
        if st.button("Save parchi", key="tp_save", use_container_width=True,
                     type="primary"):
            if not st.session_state.tp_items:
                st.error("Add at least one goods line before saving.")
            else:
                conn = get_conn()
                try:
                    with conn:
                        if editing:
                            update_parchi(conn, st.session_state.tp_edit_id,
                                          broker_id, customer,
                                          st.session_state.tp_items,
                                          majduri, note)
                        else:
                            save_parchi(conn, d, broker_id, customer,
                                        st.session_state.tp_items,
                                        majduri, note)
                    invalidate_customer_cache()
                    _reset_form()
                    st.session_state.tp_page = "day"
                    st.rerun()
                except Exception as e:
                    conn.rollback()
                    st.error(f"Save failed: {e}")
                finally:
                    conn.close()


# ══════════════════════════════════════════════════════════════
#  ROUTER
# ══════════════════════════════════════════════════════════════

if st.session_state.tp_page == "day":
    render_day()
else:
    if st.button("← Back to day sheet", key="tp_back"):
        _reset_form()
        st.session_state.tp_page = "day"
        st.rerun()
    render_form()

# Keep this screen in step with the other computer (see utils/live_sync).
# Suspended while the entry form is open, so nothing typed is lost.
render_live_sync(suspended=st.session_state.tp_page != "day")
