import sys
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from frontend.api_client import ApiError, DEFAULT_API_BASE, ProctorApiClient
from frontend.pages_auth import render_auth_screen
from frontend.pages_comms import render_messages_tab, render_timeline_tab
from frontend.pages_core import render_ranges_tab, render_students_tab
from frontend.pages_import import render_import_tab
from frontend.theme import CUSTOM_CSS, LOGO_B64, LOGO_PATH

st.set_page_config(
    page_title="Aditya University — Proctor Portal",
    page_icon=str(LOGO_PATH) if LOGO_PATH.exists() else "🎓",
    layout="wide",
    initial_sidebar_state="collapsed",
)
st.markdown(CUSTOM_CSS, unsafe_allow_html=True)


def get_client() -> ProctorApiClient:
    return ProctorApiClient(
        base_url=st.session_state.get("api_base", DEFAULT_API_BASE),
        token=st.session_state.get("token"),
    )


def init_state():
    defaults = {
        "api_base": DEFAULT_API_BASE,
        "token": None,
        "proctor": None,
        "health": {"dryRun": True, "whatsappProvider": "meta", "whatsappConfigured": False},
        "import_preview": None,
        "import_selected_fields": None,
        "import_assistant_msg": "",
        "msg_preview": None,
        "msg_approval": None,
        "agent_reply": "",
        "poll_preview": None,
        "poll_approval": None,
        "active_poll_results_id": None,
    }
    for k, v in defaults.items():
        if k not in st.session_state:
            st.session_state[k] = v


init_state()

# Restore session across browser refreshes via URL query param token
if not st.session_state["token"] and "token" in st.query_params:
    saved_tok = st.query_params.get("token")
    if saved_tok:
        try:
            me_res = ProctorApiClient(
                base_url=st.session_state["api_base"], token=saved_tok
            ).request("GET", "/api/auth/me")
            st.session_state["token"] = saved_tok
            st.session_state["proctor"] = me_res["proctor"]
        except Exception:
            st.query_params.pop("token", None)
            st.query_params.pop("tab", None)

# Fetch health on load
try:
    st.session_state["health"] = get_client().request("GET", "/api/health")
except Exception:
    pass




if not st.session_state["token"] or not st.session_state["proctor"]:
    render_auth_screen(get_client)
    st.stop()

# Authenticated Workspace
client = get_client()
proctor = st.session_state["proctor"]
health = st.session_state["health"]

try:
    ranges_data = client.request("GET", "/api/proctor/ranges")
    students_data = client.request("GET", "/api/proctor/students")
    drafts_data = client.request("GET", "/api/drafts")
except ApiError as exc:
    if exc.status == 401:
        st.session_state["token"] = None
        st.session_state["proctor"] = None
        st.query_params.pop("token", None)
        st.query_params.pop("tab", None)
        st.rerun()
    st.error(f"Backend connection error: {exc}")
    st.stop()

ranges = ranges_data.get("ranges", [])
students = students_data.get("students", [])
out_of_range_count = students_data.get("outOfRangeCount", 0)
msg_drafts = drafts_data.get("messages", [])
poll_drafts = drafts_data.get("polls", [])

ready_count = sum(1 for s in students if not s["opted_out"] and s["consent_confirmed_at"] and s["parent_phone_masked"])
opted_out_count = sum(1 for s in students if s["opted_out"])
unsent_total = (ranges_data.get("unsentDraftsCount", 0) or 0) + (ranges_data.get("unsentPollsCount", 0) or 0)

# Top Navigation Bar (Full Width, Maya Portal Style)
nav_labels = {
    "ranges": f"Roll Ranges ({len(ranges)})",
    "students": f"Students ({len(students)})",
    "timeline": "Student Timeline",
    "import": "Import Data",
    "messages": f"Messages & Polls ({unsent_total})",
}
nav_keys = list(nav_labels.keys())
if "active_tab" not in st.session_state or st.session_state["active_tab"] not in nav_keys:
    qp_tab = st.query_params.get("tab")
    st.session_state["active_tab"] = qp_tab if qp_tab in nav_keys else "ranges"

nav_cols = st.columns([1.95, 1.15, 1.05, 1.2, 1.0, 1.35, 0.9], vertical_alignment="center")
with nav_cols[0]:
    logo_hdr = (
        f'<img src="data:image/png;base64,{LOGO_B64}" alt="Aditya" style="height:40px;width:40px;object-fit:contain;border-radius:50%;" />'
        if LOGO_B64
        else "🎓"
    )
    st.markdown(
        f"""
        <div style="display:flex;align-items:center;gap:0.55rem;">
          {logo_hdr}
          <div>
            <div style="font-size:1rem;font-weight:800;color:#f97316;line-height:1;">ADITYA</div>
            <div style="font-size:0.78rem;font-weight:800;color:#0b5aa8;line-height:1.15;letter-spacing:0.04em;">UNIVERSITY</div>
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

for idx, k in enumerate(nav_keys):
    btn_type = "primary" if st.session_state["active_tab"] == k else "secondary"
    if nav_cols[idx + 1].button(nav_labels[k], key=f"nav_btn_{k}", type=btn_type, width="stretch"):
        st.session_state["active_tab"] = k
        st.query_params["tab"] = k
        st.rerun()

if nav_cols[6].button("Logout", key="top_logout_btn", type="secondary", width="stretch"):
    st.session_state["token"] = None
    st.session_state["proctor"] = None
    st.session_state.pop("active_tab", None)
    st.query_params.pop("token", None)
    st.query_params.pop("tab", None)
    st.rerun()

nav = st.session_state["active_tab"]
if st.query_params.get("tab") != nav:
    st.query_params["tab"] = nav

# Unified Compact Aditya Blue Hero + Integrated KPI Tiles
badge_txt = "Safe Mode" if health.get("dryRun") else "Live SMS"
badge_bg = "rgba(249,115,22,0.28)" if health.get("dryRun") else "rgba(34,197,94,0.24)"
badge_bd = "#fb923c" if health.get("dryRun") else "#4ade80"
st.markdown(
    f"""
    <div class="aditya-topbar" style="margin-top:0.55rem;margin-bottom:1.15rem;padding:1.05rem 1.4rem;">
      <div>
        <div style="display:flex;align-items:center;gap:0.65rem;flex-wrap:wrap;">
          <span class="aditya-topbar-title" style="font-size:1.22rem;">Welcome, {proctor['name']}</span>
          <span class="proctor-chip" style="border-color:{badge_bd};background:{badge_bg};padding:0.18rem 0.65rem;font-size:0.72rem;">{badge_txt}</span>
        </div>
        <div class="aditya-topbar-sub" style="margin-top:0.25rem;">
          {proctor.get('department') or 'Department not set'} · {proctor['email']}
        </div>
      </div>
      <div style="display:flex;gap:0.65rem;flex-wrap:wrap;">
        <div style="background:rgba(255,255,255,0.13);border:1px solid rgba(255,255,255,0.22);border-radius:12px;padding:0.45rem 0.9rem;text-align:center;min-width:86px;">
          <div style="font-size:1.2rem;font-weight:800;line-height:1.1;">{len(students)}</div>
          <div style="font-size:0.68rem;color:#dbeafe;margin-top:0.15rem;">Students</div>
        </div>
        <div style="background:rgba(255,255,255,0.13);border:1px solid rgba(255,255,255,0.22);border-radius:12px;padding:0.45rem 0.9rem;text-align:center;min-width:86px;">
          <div style="font-size:1.2rem;font-weight:800;line-height:1.1;color:#86efac;">{ready_count}</div>
          <div style="font-size:0.68rem;color:#dbeafe;margin-top:0.15rem;">Ready</div>
        </div>
        <div style="background:rgba(255,255,255,0.13);border:1px solid rgba(255,255,255,0.22);border-radius:12px;padding:0.45rem 0.9rem;text-align:center;min-width:86px;">
          <div style="font-size:1.2rem;font-weight:800;line-height:1.1;color:#fdba74;">{opted_out_count}</div>
          <div style="font-size:0.68rem;color:#dbeafe;margin-top:0.15rem;">Opt-Out</div>
        </div>
        <div style="background:rgba(255,255,255,0.13);border:1px solid rgba(255,255,255,0.22);border-radius:12px;padding:0.45rem 0.9rem;text-align:center;min-width:86px;">
          <div style="font-size:1.2rem;font-weight:800;line-height:1.1;">{unsent_total}</div>
          <div style="font-size:0.68rem;color:#dbeafe;margin-top:0.15rem;">Unsent</div>
        </div>
      </div>
    </div>
    """,
    unsafe_allow_html=True,
)

main_col = st.container()
with main_col:
    # ==============================================================================
    if nav == "ranges":
        render_ranges_tab(client, proctor, ranges, students, ready_count)
    elif nav == "students":
        render_students_tab(client, students, out_of_range_count)
    elif nav == "import":
        render_import_tab(client, ranges)
    elif nav == "messages":
        render_messages_tab(client, health, msg_drafts, poll_drafts)
    else:
        render_timeline_tab(client, proctor, students)
