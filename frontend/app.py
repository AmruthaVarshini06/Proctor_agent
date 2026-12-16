import base64
import json
import sys
from pathlib import Path

import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from frontend.api_client import ApiError, DEFAULT_API_BASE, ProctorApiClient

LOGO_PATH = Path(__file__).resolve().parent / "assets" / "aditya_logo.png"


def _get_logo_b64() -> str:
    if LOGO_PATH.exists():
        return base64.b64encode(LOGO_PATH.read_bytes()).decode("ascii")
    return ""


LOGO_B64 = _get_logo_b64()
LOGO_IMG_HTML = (
    f'<img src="data:image/png;base64,{LOGO_B64}" alt="Aditya University" '
    'style="height:52px;width:52px;object-fit:contain;background:#ffffff;border-radius:10px;padding:4px;" />'
    if LOGO_B64
    else "🎓"
)

st.set_page_config(
    page_title="Aditya University — Proctor Portal",
    page_icon=str(LOGO_PATH) if LOGO_PATH.exists() else "🎓",
    layout="wide",
    initial_sidebar_state="expanded",
)

CUSTOM_CSS = """
<style>
  @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');
  html, body, [class*="css"] {
    font-family: 'Inter', -apple-system, BlinkMacSystemFont, sans-serif;
  }
  .stApp {
    background-color: #f8fafc;
  }
  .hero-header {
    background: linear-gradient(135deg, #0f172a 0%, #1e3a8a 100%);
    color: #ffffff;
    padding: 1.25rem 1.5rem;
    border-radius: 14px;
    margin-bottom: 1.25rem;
    box-shadow: 0 8px 24px rgba(15, 23, 42, 0.12);
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 0.75rem;
  }
  .hero-title {
    font-size: 1.35rem;
    font-weight: 700;
    margin: 0;
    letter-spacing: -0.02em;
  }
  .hero-sub {
    font-size: 0.85rem;
    color: #cbd5e1;
    margin-top: 0.2rem;
  }
  .badge-pill {
    display: inline-block;
    padding: 0.28rem 0.75rem;
    border-radius: 999px;
    font-size: 0.75rem;
    font-weight: 600;
    letter-spacing: 0.02em;
  }
  .badge-dry { background: #fef3c7; color: #92400e; border: 1px solid #fcd34d; }
  .badge-live { background: #dcfce7; color: #166534; border: 1px solid #86efac; }
  .kpi-card {
    background: #ffffff;
    border: 1px solid #e2e8f0;
    border-radius: 12px;
    padding: 1rem 1.15rem;
    box-shadow: 0 1px 3px rgba(15, 23, 42, 0.04);
  }
  .kpi-label { font-size: 0.75rem; font-weight: 600; color: #64748b; text-transform: uppercase; letter-spacing: 0.04em; }
  .kpi-val { font-size: 1.65rem; font-weight: 700; color: #0f172a; margin-top: 0.25rem; }
  .kpi-hint { font-size: 0.75rem; color: #64748b; margin-top: 0.15rem; }
  .section-card {
    background: #ffffff;
    border: 1px solid #e2e8f0;
    border-radius: 12px;
    padding: 1.1rem 1.25rem;
    margin-bottom: 1rem;
  }
  .assistant-box {
    background: linear-gradient(180deg, #eff6ff 0%, #f8fafc 100%);
    border: 1px solid #bfdbfe;
    border-radius: 12px;
    padding: 1rem 1.2rem;
    margin-bottom: 1rem;
  }
</style>
"""
st.markdown(CUSTOM_CSS, unsafe_allow_html=True)

IMPORT_ATTRIBUTES = [
    ("roll_no", "Roll Number (required)"),
    ("name", "Student Name"),
    ("parent_name", "Parent Name"),
    ("parent_phone", "Parent Phone"),
    ("mid1_marks", "Mid-1 Marks"),
    ("mid2_marks", "Mid-2 Marks"),
    ("semester_results", "Semester Results"),
    ("attendance", "Attendance"),
    ("fee_due", "Fee Due"),
    ("course_reg_status", "Course Reg Status"),
]
ATTR_KEY_TO_LABEL = dict(IMPORT_ATTRIBUTES)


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


def render_auth_screen():
    st.markdown(
        f"""
        <div class="hero-header">
          <div style="display:flex;align-items:center;gap:0.9rem;">
            {LOGO_IMG_HTML}
            <div>
              <div class="hero-title">Aditya University — Proctor Portal</div>
              <div class="hero-sub">Student Records &amp; Parent Communication</div>
            </div>
          </div>
          <span class="badge-pill badge-live">Aditya University</span>
        </div>
        """,
        unsafe_allow_html=True,
    )

    col_left, col_right = st.columns([1.2, 1], gap="large")
    with col_left:
        st.markdown("### Proctor Sign In")
        st.caption("Only `@adityauniversity.in` email addresses are allowed.")
        tab_login, tab_reg = st.tabs(["Sign In", "Register"])

        with tab_login:
            with st.form("login_form"):
                email = st.text_input("University Email", placeholder="name@adityauniversity.in")
                password = st.text_input("Password", type="password", placeholder="••••••••")
                submitted = st.form_submit_button("Sign In", type="primary", width="stretch")
            if submitted:
                try:
                    res = get_client().request("POST", "/api/auth/login", {"email": email, "password": password})
                    st.session_state["token"] = res["token"]
                    st.session_state["proctor"] = res["proctor"]
                    st.query_params["token"] = res["token"]
                    st.rerun()
                except ApiError as exc:
                    st.error(str(exc))

        with tab_reg:
            with st.form("register_form"):
                r_name = st.text_input("Full Name", placeholder="Dr. Priya Nair")
                r_email = st.text_input("University Email", placeholder="name@adityauniversity.in")
                r_dept = st.text_input("Department", placeholder="Information Technology")
                r_pass = st.text_input("Password (8+ chars)", type="password")
                reg_sub = st.form_submit_button("Create Account", type="primary", width="stretch")
            if reg_sub:
                try:
                    res = get_client().request(
                        "POST",
                        "/api/auth/register",
                        {"name": r_name, "email": r_email, "department": r_dept, "password": r_pass},
                    )
                    st.session_state["token"] = res["token"]
                    st.session_state["proctor"] = res["proctor"]
                    st.query_params["token"] = res["token"]
                    st.rerun()
                except ApiError as exc:
                    st.error(str(exc))

    with col_right:
        st.info(
            "**Aditya University Proctor Guidelines**\n\n"
            "- Sign in with your official `@adityauniversity.in` email.\n"
            "- Proctors can only view students and message their parents within their allotted roll ranges.\n"
            "- Every message and poll requires your review and confirmation before sending."
        )


if not st.session_state["token"] or not st.session_state["proctor"]:
    render_auth_screen()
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

# Sidebar
with st.sidebar:
    if LOGO_PATH.exists():
        st.image(str(LOGO_PATH), width=90)
    st.markdown(f"### {proctor['name']}")
    st.caption(f"{proctor.get('department') or 'Department not set'} · {proctor['email']}")
    st.divider()
    nav_labels = {
        "ranges": f"Roll Ranges ({len(ranges)})",
        "students": f"Allotted Students ({len(students)})",
        "import": "Import Data",
        "messages": f"Messages & Polls ({unsent_total})",
        "audit": "Activity Log",
    }
    nav_keys = list(nav_labels.keys())
    if "active_tab" not in st.session_state or st.session_state["active_tab"] not in nav_keys:
        qp_tab = st.query_params.get("tab")
        st.session_state["active_tab"] = qp_tab if qp_tab in nav_keys else "ranges"

    for k in nav_keys:
        btn_type = "primary" if st.session_state["active_tab"] == k else "secondary"
        if st.button(nav_labels[k], key=f"nav_btn_{k}", type=btn_type, width="stretch"):
            st.session_state["active_tab"] = k
            st.query_params["tab"] = k
            st.rerun()

    nav = st.session_state["active_tab"]
    if st.query_params.get("tab") != nav:
        st.query_params["tab"] = nav
    st.divider()
    if st.button("Sign Out", width="stretch"):
        st.session_state["token"] = None
        st.session_state["proctor"] = None
        st.session_state.pop("active_tab", None)
        st.query_params.pop("token", None)
        st.query_params.pop("tab", None)
        st.rerun()

# Top Hero & KPI Bar
badge_cls = "badge-dry" if health.get("dryRun") else "badge-live"
badge_txt = "Safe Mode" if health.get("dryRun") else "Live Messaging"
st.markdown(
    f"""
    <div class="hero-header">
      <div style="display:flex;align-items:center;gap:0.9rem;">
        {LOGO_IMG_HTML}
        <div>
          <div class="hero-title">Aditya University — Proctor Portal</div>
          <div class="hero-sub">{proctor.get('department') or 'Department'} · {proctor['name']}</div>
        </div>
      </div>
      <span class="badge-pill {badge_cls}">{badge_txt}</span>
    </div>
    """,
    unsafe_allow_html=True,
)

k1, k2, k3, k4 = st.columns(4)
with k1:
    st.markdown(
        f'<div class="kpi-card"><div class="kpi-label">Allotted Students</div><div class="kpi-val">{len(students)}</div><div class="kpi-hint">{len(ranges)} active range(s)</div></div>',
        unsafe_allow_html=True,
    )
with k2:
    st.markdown(
        f'<div class="kpi-card"><div class="kpi-label">Messaging Ready</div><div class="kpi-val" style="color:#047857">{ready_count}</div><div class="kpi-hint">Consented & valid phone</div></div>',
        unsafe_allow_html=True,
    )
with k3:
    st.markdown(
        f'<div class="kpi-card"><div class="kpi-label">Opted Out (STOP)</div><div class="kpi-val" style="color:#b45309">{opted_out_count}</div><div class="kpi-hint">Blocked from sends</div></div>',
        unsafe_allow_html=True,
    )
with k4:
    st.markdown(
        f'<div class="kpi-card"><div class="kpi-label">Unsent Drafts & Polls</div><div class="kpi-val" style="color:#1d4ed8">{unsent_total}</div><div class="kpi-hint">Awaiting approval</div></div>',
        unsafe_allow_html=True,
    )

st.write("")

# ==============================================================================
# TAB 1: ROLL RANGES
# ==============================================================================
if nav == "ranges":
    st.subheader("Allotted Roll Ranges & Department")
    c_dept, c_add = st.columns(2, gap="large")

    with c_dept:
        with st.form("dept_form"):
            st.markdown("#### Department")
            new_dept = st.text_input("Department Name", value=proctor.get("department") or "")
            if st.form_submit_button("Save Department", width="stretch"):
                try:
                    res = client.request("PUT", "/api/proctor/department", {"department": new_dept})
                    st.session_state["proctor"] = res["proctor"]
                    st.success("Department updated.")
                    st.rerun()
                except ApiError as exc:
                    st.error(str(exc))

        with st.form("check_roll_form"):
            st.markdown("#### Quick Roll Ownership Check")
            check_roll_val = st.text_input("Roll Number", placeholder="24B11IT005")
            if st.form_submit_button("Check Ownership", width="stretch"):
                try:
                    res = client.request("POST", "/api/proctor/check-roll", {"rollNo": check_roll_val})
                    if res["owned"]:
                        st.success(f"{res['normalized']} is OWNED by your ranges.")
                    else:
                        st.warning(f"{res['normalized'] or check_roll_val}: {res.get('reason')}")
                except ApiError as exc:
                    st.error(str(exc))

    with c_add:
        with st.form("add_range_form"):
            st.markdown("#### Add New Roll Range")
            st.caption("Adding, editing, or deleting a range automatically cancels unsent drafts & polls.")
            start_roll = st.text_input("Start Roll", placeholder="24B11IT001 or 24B21IT001")
            end_roll = st.text_input("End Roll", placeholder="24B11IT110 or 24B21IT110")
            if st.form_submit_button("Add Roll Range", type="primary", width="stretch"):
                try:
                    res = client.request("POST", "/api/proctor/ranges", {"startRoll": start_roll, "endRoll": end_roll})
                    st.success(f"Range added. Cancelled {res['cancelledDrafts']} draft(s) and {res['cancelledPolls']} poll(s).")
                    st.rerun()
                except ApiError as exc:
                    st.error(str(exc))

    st.markdown("#### Active Ranges")
    if not ranges:
        st.info("No roll ranges configured yet. Add one above.")
    else:
        for r in ranges:
            col_info, col_edit, col_del = st.columns([2.5, 2.5, 1])
            with col_info:
                st.markdown(f"**`{r['start_roll']}` → `{r['end_roll']}`** · Prefix `{r['prefix']}` · Capacity `{r['capacity']}`")
            with col_edit:
                with st.expander("Edit Range"):
                    with st.form(f"edit_r_{r['id']}"):
                        es = st.text_input("Start", value=r["start_roll"], key=f"es_{r['id']}")
                        ee = st.text_input("End", value=r["end_roll"], key=f"ee_{r['id']}")
                        if st.form_submit_button("Update"):
                            try:
                                client.request("PUT", f"/api/proctor/ranges/{r['id']}", {"startRoll": es, "endRoll": ee})
                                st.rerun()
                            except ApiError as exc:
                                st.error(str(exc))
            with col_del:
                if st.button("Delete", key=f"del_r_{r['id']}"):
                    try:
                        client.request("DELETE", f"/api/proctor/ranges/{r['id']}")
                        st.rerun()
                    except ApiError as exc:
                        st.error(str(exc))

# ==============================================================================
# TAB 2: ALLOTTED STUDENTS
# ==============================================================================
elif nav == "students":
    st.subheader("Allotted Students Roster")
    if out_of_range_count:
        st.warning(f"{out_of_range_count} student record(s) outside your current roll ranges are hidden automatically.")

    search_q = st.text_input("Search by roll number, student name, or parent name", placeholder="Filter students...")
    filtered_students = [
        s
        for s in students
        if not search_q.strip()
        or search_q.lower() in s["roll_no"].lower()
        or search_q.lower() in s["name"].lower()
        or search_q.lower() in (s.get("parent_name") or "").lower()
    ]

    if filtered_students:
        df = pd.DataFrame(
            [
                {
                    "Roll No": s["roll_no"],
                    "Student Name": s["name"],
                    "Parent": s["parent_name"],
                    "Phone (Masked)": s["parent_phone_masked"] or "—",
                    "Status": "Opted Out (STOP)" if s["opted_out"] else ("Ready" if s["consent_confirmed_at"] else "No Consent"),
                    "Mid-1": s["mid1_marks"] or "—",
                    "Mid-2": s["mid2_marks"] or "—",
                    "Sem Results": s["semester_results"] or "—",
                    "Attendance": s["attendance"] or "—",
                    "Fee Due": s["fee_due"] or "0",
                    "Course Reg": s["course_reg_status"] or "—",
                }
                for s in filtered_students
            ]
        )
        st.dataframe(df, width="stretch", hide_index=True)

        with st.expander("Manage Parent Opt-Out (STOP) Status"):
            sel_roll = st.selectbox("Select Student", [f"{s['roll_no']} — {s['name']}" for s in filtered_students])
            roll_code = sel_roll.split(" — ")[0]
            cur_s = next(s for s in filtered_students if s["roll_no"] == roll_code)
            next_opt = not cur_s["opted_out"]
            btn_lbl = f"Mark {roll_code} as Opted Out (STOP)" if next_opt else f"Re-enable Messaging for {roll_code}"
            if st.button(btn_lbl):
                try:
                    client.request("POST", f"/api/proctor/students/{roll_code}/opt-out", {"optedOut": next_opt})
                    st.rerun()
                except ApiError as exc:
                    st.error(str(exc))
    else:
        st.info("No students match your filter yet. Add one below or use Import Data.")

    with st.expander("➕ Add / Update Student Manually"):
        with st.form("manual_student_form"):
            mc1, mc2, mc3 = st.columns(3)
            with mc1:
                m_roll = st.text_input("Roll Number *", placeholder="24B11IT004")
                m_name = st.text_input("Student Name *", placeholder="Sneha Kulkarni")
                m_pname = st.text_input("Parent Name", placeholder="Prakash Kulkarni")
                m_phone = st.text_input("Parent Phone", placeholder="+919000000104")
            with mc2:
                m_m1 = st.text_input("Mid-1 Marks", placeholder="25/30")
                m_m2 = st.text_input("Mid-2 Marks", placeholder="28/30")
                m_sem = st.text_input("Semester Results", placeholder="8.8 SGPA")
                m_att = st.text_input("Attendance", placeholder="92%")
            with mc3:
                m_fee = st.text_input("Fee Due", placeholder="0")
                m_reg = st.text_input("Course Reg Status", placeholder="Registered")
                m_consent = st.checkbox("Parent consented to receive messages")
            if st.form_submit_button("Save Student", type="primary"):
                try:
                    res = client.request(
                        "POST",
                        "/api/proctor/students",
                        {
                            "rollNo": m_roll,
                            "name": m_name,
                            "parentName": m_pname,
                            "parentPhone": m_phone,
                            "consentConfirmed": m_consent,
                            "mid1Marks": m_m1,
                            "mid2Marks": m_m2,
                            "semesterResults": m_sem,
                            "attendance": m_att,
                            "feeDue": m_fee,
                            "courseRegStatus": m_reg,
                        },
                    )
                    st.success(f"Saved {res['rollNo']}.")
                    st.rerun()
                except ApiError as exc:
                    st.error(str(exc))

# ==============================================================================
# TAB 3: IMPORT DATA + IMPORT AI ASSISTANT
# ==============================================================================
elif nav == "import":
    st.subheader("Import Student Records & AI Attribute Filter")
    if not ranges:
        st.warning("Configure at least one Roll Range first before importing files.")
        st.stop()

    uploaded_files = st.file_uploader(
        "Upload CSV, XLSX, DOCX, PDF, Images, or ZIP archives (multi-file supported)",
        type=["csv", "xlsx", "docx", "pdf", "png", "jpg", "jpeg", "webp", "zip"],
        accept_multiple_files=True,
    )

    requires_whole_page = any(
        f.name.lower().endswith((".pdf", ".png", ".jpg", ".jpeg", ".webp", ".zip"))
        for f in (uploaded_files or [])
    )
    ack_whole = False
    if requires_whole_page:
        ack_whole = st.checkbox(
            "I confirm I am authorized to upload these PDF or image files."
        )

    # Import AI Assistant Card
    with st.container(border=True):
        st.markdown("#### 🤖 Import Assistant")
        st.caption(
            "Tell the assistant which attributes to take from your uploaded files. Unselected fields are left untouched."
        )
        with st.form("import_assistant_form"):
            ac1, ac2 = st.columns([4, 1])
            with ac1:
                assistant_prompt = st.text_input(
                    "Instruction",
                    placeholder='e.g., "Take only student name, attendance, and mid-2 marks"',
                    label_visibility="collapsed",
                )
            with ac2:
                apply_ai = st.form_submit_button("✨ Apply Attributes", width="stretch")

        if apply_ai:
            try:
                headers_hint = (st.session_state["import_preview"] or {}).get("headers", [])
                ares = client.request(
                    "POST",
                    "/api/import/assistant",
                    {"instruction": assistant_prompt, "headers": headers_hint},
                )
                st.session_state["import_selected_fields"] = ares["selectedFields"]
                labels = ", ".join(ATTR_KEY_TO_LABEL.get(k, k) for k in ares["selectedFields"])
                st.session_state["import_assistant_msg"] = f"{ares.get('summary', '')} Extracting only: {labels}."
            except ApiError as exc:
                st.error(str(exc))

        # Manual attribute multiselect chips
        optional_keys = [k for k, _ in IMPORT_ATTRIBUTES if k != "roll_no"]
        current_sel = st.session_state["import_selected_fields"]
        default_optional = [k for k in optional_keys if (current_sel is None or k in current_sel)]
        chosen_optional = st.multiselect(
            "Active Attributes (Roll Number is always included)",
            options=optional_keys,
            default=default_optional,
            format_func=lambda k: ATTR_KEY_TO_LABEL[k],
        )
        if len(chosen_optional) < len(optional_keys):
            st.session_state["import_selected_fields"] = ["roll_no", *chosen_optional]
        else:
            st.session_state["import_selected_fields"] = None

        if st.session_state["import_assistant_msg"]:
            st.info(st.session_state["import_assistant_msg"])

    col_p1, col_p2 = st.columns([1, 4])
    with col_p1:
        run_prev_btn = st.button(
            "🔍 Preview Import",
            type="primary",
            disabled=not uploaded_files or (requires_whole_page and not ack_whole),
            width="stretch",
        )
    with col_p2:
        if st.session_state["import_preview"] and st.button("Discard Preview"):
            st.session_state["import_preview"] = None
            st.rerun()

    def execute_import_preview(manual_map=None):
        files_payload = [("files", (f.name, f.getvalue(), f.type or "application/octet-stream")) for f in uploaded_files]
        form_data = {"relativePaths": json.dumps([f.name for f in uploaded_files])}
        if requires_whole_page:
            form_data["acknowledgedWholePageUpload"] = "true" if ack_whole else "false"
        if st.session_state["import_selected_fields"]:
            form_data["selectedFields"] = json.dumps(st.session_state["import_selected_fields"])
        if manual_map:
            form_data["manualMapping"] = json.dumps(manual_map)
        data = client.upload("/api/import/preview", files_payload, form_data)
        st.session_state["import_preview"] = data

    if run_prev_btn:
        try:
            with st.spinner("Analyzing uploaded files..."):
                execute_import_preview()
            st.rerun()
        except ApiError as exc:
            st.error(str(exc))

    prev = st.session_state["import_preview"]
    if prev:
        st.markdown(f"### Import Review · `{prev['filename']}`")
        counts = prev["counts"]
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Ready to Save", counts["readyToSave"], f"{counts['newRecords']} new · {counts['overwrites']} overwrites")
        c2.metric("Excluded / Invalid", counts["outOfRange"] + counts["invalidRolls"] + (prev.get("discardedNonOwnedCount") or 0))
        c3.metric("Duplicates & Conflicts", counts["duplicates"] + counts["conflicts"])
        c4.metric("Images / Missing Roster", f"{counts.get('imageExtracted', 0)} / {counts['missingStudents']}")

        if len(prev.get("processedFiles") or []) == 1 and not (prev.get("imageExtractedRows") or []):
            with st.expander("Column Mapping (Click to Customize)"):
                headers = prev.get("headers") or []
                cur_map = prev.get("mapping") or {}
                avail_opts = [""] + [f["key"] for f in (prev.get("availableFields") or [])]
                label_lookup = {"": "Ignore", **{f["key"]: f["label"] for f in (prev.get("availableFields") or [])}}
                new_map = {}
                cols = st.columns(3)
                for idx, h in enumerate(headers):
                    with cols[idx % 3]:
                        cur_val = cur_map.get(str(idx), "")
                        sel = st.selectbox(
                            h or f"Column {idx+1}",
                            options=avail_opts,
                            index=avail_opts.index(cur_val) if cur_val in avail_opts else 0,
                            format_func=lambda k: label_lookup.get(k, k),
                            key=f"colmap_{idx}_{h}",
                        )
                        if sel:
                            new_map[str(idx)] = sel
                if st.button("Re-run Preview with Mapping"):
                    try:
                        execute_import_preview(manual_map=new_map)
                        st.rerun()
                    except ApiError as exc:
                        st.error(str(exc))

        if prev.get("overwrites") or prev.get("invalidRolls") or prev.get("outOfRangeRows") or prev.get("duplicates") or prev.get("conflicts"):
            with st.expander("View Excluded Rolls, Overwrites & Conflicts"):
                if prev.get("overwrites"):
                    st.write("**Overwrites:**", prev["overwrites"])
                if prev.get("invalidRolls") or prev.get("outOfRangeRows"):
                    st.write("**Excluded / Invalid Rolls:**", prev.get("invalidRolls", []) + prev.get("outOfRangeRows", []))
                if prev.get("duplicates") or prev.get("conflicts"):
                    st.write("**Duplicates & Conflicts:**", prev.get("duplicates", []) + prev.get("conflicts", []))

        ready_rows = prev.get("readyRows") or []
        if ready_rows:
            edit_df = pd.DataFrame(
                [
                    {
                        "Save": True,
                        "roll_no": r["record"]["roll_no"],
                        "name": r["record"]["name"],
                        "parent_name": r["record"]["parent_name"],
                        "parent_phone": r["record"]["parent_phone"],
                        "mid1_marks": r["record"]["mid1_marks"],
                        "mid2_marks": r["record"]["mid2_marks"],
                        "semester_results": r["record"]["semester_results"],
                        "attendance": r["record"]["attendance"],
                        "fee_due": r["record"]["fee_due"],
                        "course_reg_status": r["record"]["course_reg_status"],
                        "Source": r.get("sourceFile", ""),
                    }
                    for r in ready_rows
                ]
            )
            edited = st.data_editor(
                edit_df,
                width="stretch",
                hide_index=True,
                disabled=["roll_no", "Source"],
                key="import_editor",
            )
            consent_ok = st.checkbox("I confirm that every parent whose phone number is being saved agreed to receive academic updates.")
            if st.button("✅ Confirm & Save Selected Rows", type="primary"):
                rows_to_save = [
                    {k: v for k, v in row.items() if k not in ("Save", "Source")}
                    for row in edited.to_dict("records")
                    if row.get("Save")
                ]
                try:
                    res = client.request("POST", "/api/import/confirm", {"rows": rows_to_save, "consentConfirmed": consent_ok})
                    st.success(f"Saved {res['created']} new and updated {res['updated']} existing student(s)!")
                    st.session_state["import_preview"] = None
                    st.rerun()
                except ApiError as exc:
                    st.error(str(exc))

# ==============================================================================
# TAB 4: MESSAGES & POLLS
# ==============================================================================
elif nav == "messages":
    st.subheader("AI Draft Assistant, Messages & Interactive Polls")

    with st.expander("🤖 AI Draft Assistant (Create Message or Poll Draft)", expanded=True):
        with st.form("agent_task_form", clear_on_submit=True):
            task_input = st.text_input(
                "Describe the update or poll",
                placeholder='e.g., "Create a message draft for Mid-2 marks" or "Create a poll on Saturday meeting slot"',
            )
            run_agent_btn = st.form_submit_button("✨ Run Draft Assistant", type="primary")
        if run_agent_btn:
            try:
                res = client.request("POST", "/api/agent/task", {"task": task_input})
                st.session_state["agent_reply"] = res.get("reply") or "Draft created."
                st.rerun()
            except ApiError as exc:
                st.session_state["agent_reply"] = ""
                st.warning(f"{exc} — You can create drafts manually below.")
        if st.session_state.get("agent_reply"):
            st.info(st.session_state["agent_reply"])

    active_msg_drafts = [d for d in msg_drafts if d["status"] not in ("sent", "cancelled")]
    archived_msg_drafts = [d for d in msg_drafts if d["status"] in ("sent", "cancelled")]
    active_poll_drafts = [p for p in poll_drafts if p["status"] not in ("sent", "closed", "cancelled")]
    archived_poll_drafts = [p for p in poll_drafts if p["status"] in ("sent", "closed", "cancelled")]

    t_msg, t_poll, t_hist = st.tabs([
        f"Message Drafts ({len(active_msg_drafts)})",
        f"Poll Drafts ({len(active_poll_drafts)})",
        "Sent History",
    ])

    with t_msg:
        with st.expander("📄 Send Updates from Excel / File", expanded=False):
            st.caption(
                "Upload an Excel sheet, CSV, DOCX, PDF, or ZIP and tell the assistant which attributes from the file to send to each student's parent."
            )
            msg_file = st.file_uploader(
                "Upload Student Sheet / Document",
                type=["xlsx", "csv", "docx", "pdf", "png", "jpg", "jpeg", "webp", "zip"],
                key="msg_file_uploader",
            )
            msg_file_ack = False
            if msg_file and msg_file.name.lower().endswith((".pdf", ".png", ".jpg", ".jpeg", ".webp", ".zip")):
                msg_file_ack = st.checkbox(
                    "I confirm I am authorized to upload this PDF or image file.",
                    key="msg_file_ack",
                )
            with st.form("msg_from_file_form"):
                mf_title = st.text_input("Draft Title (optional)", placeholder="Mid-2 & Attendance Update")
                mf_inst = st.text_input(
                    "Which attributes should be sent to each parent?",
                    placeholder='e.g., "Send Mid-2 marks and attendance"',
                )
                mf_submit = st.form_submit_button("✨ Prepare Parent Messages from File", type="primary")
            if mf_submit:
                if not msg_file:
                    st.error("Please upload an Excel, CSV, DOCX, PDF, or ZIP file first.")
                else:
                    try:
                        with st.spinner("Reading file and preparing personalized parent messages..."):
                            res = client.upload(
                                "/api/messages/from-file",
                                [("file", (msg_file.name, msg_file.getvalue(), msg_file.type or "application/octet-stream"))],
                                {
                                    "instruction": mf_inst,
                                    "title": mf_title,
                                    "acknowledgedWholePageUpload": "true" if msg_file_ack else "false",
                                },
                            )
                        st.session_state["msg_preview"] = res
                        st.session_state["msg_approval"] = None
                        excl = res.get("excludedCount") or 0
                        st.success(
                            f"Prepared personalized messages for {res['eligibleCount']} parent(s) "
                            f"({res['blockedCount']} blocked, {excl} out-of-range excluded). Review & approve below!"
                        )
                    except ApiError as exc:
                        st.error(str(exc))

        with st.expander("➕ New Message Draft"):
            st.caption("Allowed placeholders: `{student_name}`, `{roll_no}`, `{parent_name}`, `{mid1_marks}`, `{mid2_marks}`, `{semester_results}`, `{attendance}`, `{fee_due}`, `{course_reg_status}`")
            with st.form("new_msg_draft"):
                d_title = st.text_input("Title", placeholder="Mid-2 Marks Update")
                d_flt = st.selectbox("Recipient Filter", ["all", "fee_due", "low_attendance", "course_pending"])
                d_tpl = st.text_area("Template", placeholder="Dear {parent_name}, update for {student_name} ({roll_no}): Mid-2 marks {mid2_marks}, Attendance {attendance}.")
                if st.form_submit_button("Save Message Draft", type="primary"):
                    try:
                        client.request("POST", "/api/drafts/messages", {"title": d_title, "templateText": d_tpl, "recipientFilter": d_flt})
                        st.rerun()
                    except ApiError as exc:
                        st.error(str(exc))

        def _render_msg_card(d: dict) -> None:
            with st.container(border=True):
                h1, h2 = st.columns([3, 1])
                h1.markdown(f"**{d['title']}** · `{d['status']}` · Filter: `{d['recipient_filter']}`")
                st.code(d["template_text"], language=None)
                if d.get("translated_text"):
                    st.caption(f"Translated ({d.get('translated_language')}):")
                    st.code(d["translated_text"], language=None)

                b1, b2, b3, b4, b5 = st.columns(5)
                if b1.button("Preview & Send", key=f"prev_m_{d['id']}", type="primary", disabled=d["status"] == "cancelled"):
                    try:
                        st.session_state["msg_preview"] = client.request("POST", "/api/messages/preview", {"draftId": d["id"], "useTranslated": False})
                        st.session_state["msg_approval"] = None
                    except ApiError as exc:
                        st.error(str(exc))
                if d.get("translated_text") and b2.button("Preview Translated", key=f"prev_mt_{d['id']}"):
                    try:
                        st.session_state["msg_preview"] = client.request("POST", "/api/messages/preview", {"draftId": d["id"], "useTranslated": True})
                        st.session_state["msg_approval"] = None
                    except ApiError as exc:
                        st.error(str(exc))
                if b3.button("Translate Telugu", key=f"tr_te_{d['id']}"):
                    try:
                        client.request("POST", f"/api/drafts/messages/{d['id']}/translate", {"targetLanguage": "Telugu"})
                        st.rerun()
                    except ApiError as exc:
                        st.error(str(exc))
                if b4.button("Translate Hindi", key=f"tr_hi_{d['id']}"):
                    try:
                        client.request("POST", f"/api/drafts/messages/{d['id']}/translate", {"targetLanguage": "Hindi"})
                        st.rerun()
                    except ApiError as exc:
                        st.error(str(exc))
                if b5.button("Delete", key=f"del_m_{d['id']}"):
                    try:
                        client.request("DELETE", f"/api/drafts/messages/{d['id']}")
                        st.rerun()
                    except ApiError as exc:
                        st.error(str(exc))

        for d in active_msg_drafts:
            _render_msg_card(d)
        if archived_msg_drafts:
            with st.expander(f"📦 Sent & Archived Message Drafts ({len(archived_msg_drafts)})", expanded=False):
                for d in archived_msg_drafts:
                    _render_msg_card(d)

        # Message Preview & Approval Gate
        mp = st.session_state.get("msg_preview")
        if mp:
            st.markdown("---")
            st.markdown(f"### Review & Confirm · `{mp['draft']['title']}`")
            st.caption(f"Eligible: {mp['eligibleCount']} · Blocked: {mp['blockedCount']}")

            eligible_recs = [r for r in mp["recipients"] if r["eligible"]]
            blocked_recs = [r for r in mp["recipients"] if not r["eligible"]]

            if blocked_recs:
                with st.expander(f"Blocked Recipients ({len(blocked_recs)})"):
                    for br in blocked_recs:
                        st.write(f"- `{br['rollNo']}` ({br['studentName']}): **{br['blockReason']}**")

            with st.form("msg_approve_form"):
                edited_rec_items = []
                for idx, r in enumerate(eligible_recs):
                    col_chk, col_txt = st.columns([1, 4])
                    include = col_chk.checkbox(f"{r['rollNo']} ({r['studentName']})", value=True, key=f"inc_m_{r['rollNo']}")
                    txt = col_txt.text_area(f"Message for {r['rollNo']}", value=r["renderedText"], key=f"txt_m_{r['rollNo']}", label_visibility="collapsed", height=68)
                    if include:
                        edited_rec_items.append({"rollNo": r["rollNo"], "renderedText": txt})
                approve_clicked = st.form_submit_button("1. Approve Preview", type="primary")

            if approve_clicked:
                if not edited_rec_items:
                    st.error("Select at least one recipient to approve.")
                else:
                    try:
                        ap = client.request("POST", "/api/messages/approve", {"draftId": mp["draft"]["id"], "recipients": edited_rec_items})
                        st.session_state["msg_approval"] = {
                            "contentHash": ap["contentHash"],
                            "dataFingerprint": ap["dataFingerprint"],
                            "recipients": edited_rec_items,
                            "approvedCount": ap["approvedCount"],
                        }
                        st.rerun()
                    except ApiError as exc:
                        st.error(str(exc))

            approval = st.session_state.get("msg_approval")
            if approval:
                st.success(f"Approved {approval.get('approvedCount', len(approval.get('recipients', [])))} recipient(s). Ready to send!")

            ac2, ac3 = st.columns(2)
            if ac2.button("2. Send Approved Batch", disabled=not approval):
                try:
                    res = client.request(
                        "POST",
                        "/api/messages/send",
                        {
                            "draftId": mp["draft"]["id"],
                            "contentHash": approval["contentHash"],
                            "dataFingerprint": approval["dataFingerprint"],
                            "recipients": approval["recipients"],
                        },
                    )
                    st.success(f"Batch #{res['batch']['id']} status: {res['batch']['status']} ({len(res['sends'])} recipient(s)).")
                    st.session_state["msg_preview"] = None
                    st.session_state["msg_approval"] = None
                    st.rerun()
                except ApiError as exc:
                    st.error(str(exc))
                    if exc.payload.get("leaks"):
                        st.error(f"Leak Scanner Details: {exc.payload['leaks']}")

            if ac3.button("Close Preview"):
                st.session_state["msg_preview"] = None
                st.session_state["msg_approval"] = None
                st.rerun()

    with t_poll:
        with st.expander("➕ New Poll Draft"):
            with st.form("new_poll_draft"):
                pq = st.text_input("Poll Question", placeholder="Preferred parent-proctor meeting slot?")
                po = st.text_input("Options (comma-separated, max 20 chars each)", placeholder="10:00 AM, 2:00 PM, 4:00 PM")
                pflt = st.selectbox("Target Group", ["all", "fee_due", "low_attendance", "course_pending"])
                if st.form_submit_button("Save Poll Draft", type="primary"):
                    opts = [o.strip() for o in po.split(",") if o.strip()]
                    try:
                        client.request("POST", "/api/drafts/polls", {"question": pq, "options": opts, "recipientFilter": pflt})
                        st.rerun()
                    except ApiError as exc:
                        st.error(str(exc))

        def _render_poll_card(p: dict) -> None:
            with st.container(border=True):
                st.markdown(f"**{p['question']}** · `{p['status']}` · Options: `{', '.join(p.get('options', []))}`")
                pc1, pc2, pc3 = st.columns(3)
                if p["status"] == "draft" and pc1.button("Preview & Send Poll", key=f"prev_p_{p['id']}", type="primary"):
                    try:
                        st.session_state["poll_preview"] = client.request("POST", f"/api/polls/{p['id']}/preview")
                        st.session_state["poll_approval"] = None
                    except ApiError as exc:
                        st.error(str(exc))
                if p["status"] in ("sent", "closed") and pc1.button("View Results & Replies", key=f"res_p_{p['id']}", type="primary"):
                    st.session_state["active_poll_results_id"] = p["id"]
                if pc3.button("Delete", key=f"del_p_{p['id']}"):
                    try:
                        client.request("DELETE", f"/api/drafts/polls/{p['id']}")
                        st.rerun()
                    except ApiError as exc:
                        st.error(str(exc))

        for p in active_poll_drafts:
            _render_poll_card(p)
        if archived_poll_drafts:
            with st.expander(f"📦 Sent & Closed Polls ({len(archived_poll_drafts)})", expanded=False):
                for p in archived_poll_drafts:
                    _render_poll_card(p)

        pp = st.session_state.get("poll_preview")
        if pp:
            st.markdown("---")
            st.markdown(f"### Review & Confirm Poll · `{pp['poll']['renderedQuestion']}`")
            elig_p = [r for r in pp["recipients"] if r["eligible"]]
            sel_rolls_p = st.multiselect(
                "Approved Recipients",
                options=[r["rollNo"] for r in elig_p],
                default=[r["rollNo"] for r in elig_p],
            )
            pa1, pa2, pa3 = st.columns(3)
            if pa1.button("1. Approve Poll", type="primary", disabled=not sel_rolls_p):
                try:
                    ap = client.request(
                        "POST",
                        f"/api/polls/{pp['poll']['id']}/approve",
                        {"recipients": [{"rollNo": r} for r in sel_rolls_p]},
                    )
                    st.session_state["poll_approval"] = {
                        "contentHash": ap["contentHash"],
                        "dataFingerprint": ap["dataFingerprint"],
                        "recipients": [{"rollNo": r} for r in sel_rolls_p],
                    }
                    st.success("Poll approved!")
                except ApiError as exc:
                    st.error(str(exc))
            p_app = st.session_state.get("poll_approval")
            if pa2.button("2. Send Poll", disabled=not p_app):
                try:
                    client.request("POST", f"/api/polls/{pp['poll']['id']}/send", p_app)
                    st.success("Poll sent!")
                    st.session_state["active_poll_results_id"] = pp["poll"]["id"]
                    st.session_state["poll_preview"] = None
                    st.session_state["poll_approval"] = None
                    st.rerun()
                except ApiError as exc:
                    st.error(str(exc))
            if pa3.button("Close Poll Preview"):
                st.session_state["poll_preview"] = None
                st.session_state["poll_approval"] = None
                st.rerun()

        active_pid = st.session_state.get("active_poll_results_id")
        if active_pid:
            try:
                pres = client.request("GET", f"/api/polls/{active_pid}/results")
                st.markdown("---")
                st.markdown(f"### 📊 Poll Results · {pres['poll']['question']} (`{pres['poll']['status']}`)")
                sm = pres["summary"]
                pm1, pm2, pm3, pm4 = st.columns(4)
                pm1.metric("Total Sent", sm["totalSent"])
                pm2.metric("Responded", sm["respondedCount"])
                pm3.metric("Pending", sm["pendingCount"])
                pm4.metric("Late Votes", sm["lateCount"])

                opt_df = pd.DataFrame(pres["optionCounts"])
                if not opt_df.empty:
                    st.bar_chart(opt_df.set_index("label")[["onTimeCount", "lateCount"]])

                rec_df = pd.DataFrame(
                    [
                        {
                            "Roll No": r["roll_no"],
                            "Student": r["student_name"],
                            "Send Status": r["send_status"],
                            "Latest Answer": r["latest_answer_text"] or "—",
                            "Late": "Yes" if r["late_after_close"] else "No",
                            "History": len(r["answer_history"]),
                        }
                        for r in pres["recipients"]
                    ]
                )
                st.dataframe(rec_df, width="stretch", hide_index=True)

                if pres.get("unmatchedReplies"):
                    st.write("**Unmatched Free-Text Replies:**", pres["unmatchedReplies"])

                if pres["recipients"]:
                    with st.expander("Record Parent Reply"):
                        with st.form("sim_reply_form"):
                            sr_roll = st.selectbox("Recipient Roll", [r["roll_no"] for r in pres["recipients"]])
                            sr_opt = st.selectbox(
                                "Choose Option (or leave blank for free-text)",
                                options=[None, *range(len(pres["poll"]["options"]))],
                                format_func=lambda idx: "— Free-text only —" if idx is None else pres["poll"]["options"][idx],
                            )
                            sr_txt = st.text_input("Or Free-Text Reply", placeholder="Can we meet at 5 PM?")
                            if st.form_submit_button("Record Reply"):
                                try:
                                    client.request(
                                        "POST",
                                        f"/api/polls/{active_pid}/simulate-reply",
                                        {"rollNo": sr_roll, "optionIndex": sr_opt, "freeText": sr_txt},
                                    )
                                    st.rerun()
                                except ApiError as exc:
                                    st.error(str(exc))

                bc1, bc2 = st.columns(2)
                if pres["poll"]["status"] == "sent" and bc1.button("Close Poll"):
                    client.request("POST", f"/api/polls/{active_pid}/close")
                    st.rerun()
                csv_data = client.download_text(f"/api/polls/{active_pid}/export.csv")
                bc2.download_button("⬇️ Export CSV", data=csv_data, file_name=f"poll-{active_pid}-results.csv", mime="text/csv")
            except ApiError as exc:
                st.error(str(exc))

    with t_hist:
        try:
            batches = client.request("GET", "/api/messages/batches").get("batches", [])
            if not batches:
                st.info("No message batches sent yet.")
            for b in batches:
                with st.expander(f"Batch #{b['id']} · {b['title']} · {b['status']} ({'DRY RUN' if b['dry_run'] else 'LIVE'})"):
                    s_df = pd.DataFrame(
                        [
                            {
                                "Roll No": s["roll_no"],
                                "Phone": s["parent_phone_masked"],
                                "Status": s["status"],
                                "Error": s["error_message"] or "—",
                                "Retries": s["retry_count"],
                            }
                            for s in b["sends"]
                        ]
                    )
                    st.dataframe(s_df, width="stretch", hide_index=True)
                    failed_retriable = [s for s in b["sends"] if s["status"] == "failed" and s["retry_count"] == 0]
                    for fs in failed_retriable:
                        if st.button(f"Retry Once ({fs['roll_no']})", key=f"retry_{fs['id']}"):
                            try:
                                ap = client.request("POST", f"/api/messages/sends/{fs['id']}/retry-approve", {})
                                client.request(
                                    "POST",
                                    f"/api/messages/sends/{fs['id']}/retry",
                                    {
                                        "contentHash": ap["contentHash"],
                                        "dataFingerprint": ap["dataFingerprint"],
                                        "renderedText": ap["renderedText"],
                                    },
                                )
                                st.rerun()
                            except ApiError as exc:
                                st.error(str(exc))
        except ApiError as exc:
            st.error(str(exc))

# ==============================================================================
# TAB 5: ACTIVITY LOG
# ==============================================================================
else:
    st.subheader("Audit & Activity Log")
    try:
        logs = client.request("GET", "/api/proctor/audit-logs").get("logs", [])
        if not logs:
            st.info("No audit events yet.")
        else:
            log_df = pd.DataFrame(
                [
                    {
                        "Timestamp": l["created_at"],
                        "Action": l["action"],
                        "Details": json.dumps(l["details"]),
                    }
                    for l in logs
                ]
            )
            st.dataframe(log_df, width="stretch", hide_index=True)
    except ApiError as exc:
        st.error(str(exc))
