import json
import pandas as pd
import streamlit as st
from frontend.api_client import ApiError


def render_ranges_tab(client, proctor, ranges, students, ready_count):
    col_main, col_side = st.columns([1.45, 1.0], gap="large")
    with col_main:
        with st.container(border=True):
            total_cap = sum(int(r.get("capacity") or 0) for r in ranges)
            cov_pct = min(100, int(round((len(students) / total_cap) * 100))) if total_cap else 0
            ready_pct = int(round((ready_count / len(students)) * 100)) if students else 0
            st.markdown(
                f"""
                <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:0.75rem;flex-wrap:wrap;gap:0.5rem;">
                  <div class="section-accent-title">Allotted Roll Ranges</div>
                  <span class="section-accent-pill">{len(ranges)} active · {total_cap} total capacity</span>
                </div>
                """,
                unsafe_allow_html=True,
            )

            if not ranges:
                st.info("No roll ranges configured yet. Use Add Range on the right to assign your first series.")
            else:
                range_df = pd.DataFrame(
                    [
                        {
                            "Series": r["prefix"],
                            "Start Roll": r["start_roll"],
                            "End Roll": r["end_roll"],
                            "Capacity": r["capacity"],
                        }
                        for r in ranges
                    ]
                )
                st.dataframe(range_df, width="stretch", hide_index=True, height=min(220, 38 + 36 * len(ranges)))

                with st.expander("Modify or Remove a Roll Range"):
                    range_map = {r["id"]: f"{r['start_roll']} → {r['end_roll']} ({r['prefix']})" for r in ranges}
                    sel_rid = st.selectbox(
                        "Select Range",
                        options=[r["id"] for r in ranges],
                        format_func=lambda rid: range_map.get(rid, str(rid)),
                    )
                    cur_r = next(r for r in ranges if r["id"] == sel_rid)
                    er1, er2 = st.columns(2)
                    es = er1.text_input("Start Roll", value=cur_r["start_roll"], key=f"edit_s_{sel_rid}")
                    ee = er2.text_input("End Roll", value=cur_r["end_roll"], key=f"edit_e_{sel_rid}")
                    eb1, eb2 = st.columns(2)
                    if eb1.button("Save Range Changes", type="primary", width="stretch", key=f"upd_r_{sel_rid}"):
                        try:
                            client.request("PUT", f"/api/proctor/ranges/{sel_rid}", {"startRoll": es, "endRoll": ee})
                            st.success("Roll range updated.")
                            st.rerun()
                        except ApiError as exc:
                            st.error(str(exc))
                    if eb2.button("Delete Range", width="stretch", key=f"del_r_{sel_rid}"):
                        try:
                            client.request("DELETE", f"/api/proctor/ranges/{sel_rid}")
                            st.rerun()
                        except ApiError as exc:
                            st.error(str(exc))

            st.markdown(
                f"""
                <div style="display:grid;grid-template-columns:1fr 1fr;gap:0.75rem;margin-top:0.85rem;margin-bottom:0.45rem;">
                  <div style="background:#f8fbff;border:1px solid #dbeafe;border-radius:10px;padding:0.65rem 0.85rem;">
                    <div style="font-size:0.72rem;font-weight:700;color:#64748b;text-transform:uppercase;">Saved Students</div>
                    <div style="font-size:1.05rem;font-weight:800;color:#0b5aa8;margin:0.15rem 0;">{len(students)} of {total_cap or 0} in range</div>
                    <div style="height:5px;background:#dbeafe;border-radius:999px;overflow:hidden;">
                      <div style="width:{cov_pct}%;height:100%;background:#0b5aa8;border-radius:999px;"></div>
                    </div>
                  </div>
                  <div style="background:#f8fbff;border:1px solid #dbeafe;border-radius:10px;padding:0.65rem 0.85rem;">
                    <div style="font-size:0.72rem;font-weight:700;color:#64748b;text-transform:uppercase;">Messaging Ready</div>
                    <div style="font-size:1.05rem;font-weight:800;color:#059669;margin:0.15rem 0;">{ready_count} / {len(students)} ({ready_pct}%)</div>
                    <div style="height:5px;background:#d1fae5;border-radius:999px;overflow:hidden;">
                      <div style="width:{ready_pct}%;height:100%;background:#059669;border-radius:999px;"></div>
                    </div>
                  </div>
                </div>
                """,
                unsafe_allow_html=True,
            )

    with col_side:
        with st.container(border=True):
            st.markdown('<div class="section-accent-title" style="margin-bottom:0.55rem;">Range &amp; Department Setup</div>', unsafe_allow_html=True)
            t_add, t_chk, t_dept = st.tabs(["Add Range", "Verify Roll", "Department"])

            with t_add:
                st.caption("Adding, editing, or deleting a range cancels unsent drafts & polls.")
                with st.form("add_range_form", border=False):
                    start_roll = st.text_input("Start Roll", placeholder="24B11IT001 or 24B21IT001")
                    end_roll = st.text_input("End Roll", placeholder="24B11IT110 or 24B21IT110")
                    if st.form_submit_button("Add Roll Range", type="primary", width="stretch"):
                        try:
                            res = client.request("POST", "/api/proctor/ranges", {"startRoll": start_roll, "endRoll": end_roll})
                            st.success(f"Range added. Cancelled {res['cancelledDrafts']} draft(s) and {res['cancelledPolls']} poll(s).")
                            st.rerun()
                        except ApiError as exc:
                            st.error(str(exc))

            with t_chk:
                st.caption("Verify whether a student roll number belongs to your allotted ranges.")
                with st.form("check_roll_form", border=False):
                    check_roll_val = st.text_input("Roll Number", placeholder="24B11IT005")
                    if st.form_submit_button("Verify Roll Ownership", type="primary", width="stretch"):
                        try:
                            res = client.request("POST", "/api/proctor/check-roll", {"rollNo": check_roll_val})
                            if res["owned"]:
                                st.success(f"{res['normalized']} is OWNED by your ranges.")
                            else:
                                st.warning(f"{res['normalized'] or check_roll_val}: {res.get('reason')}")
                        except ApiError as exc:
                            st.error(str(exc))

            with t_dept:
                st.caption("Update your department shown on parent messages.")
                with st.form("dept_form", border=False):
                    new_dept = st.text_input("Department Name", value=proctor.get("department") or "")
                    if st.form_submit_button("Save Department", type="primary", width="stretch"):
                        try:
                            res = client.request("PUT", "/api/proctor/department", {"department": new_dept})
                            st.session_state["proctor"] = res["proctor"]
                            st.success("Department updated.")
                            st.rerun()
                        except ApiError as exc:
                            st.error(str(exc))



def _render_student_form_module(client):
    prefill_s = st.session_state.get("edit_student_prefill") or {}
    is_edit = bool(prefill_s)
    title = f"Update Student — {prefill_s.get('roll_no', '')}" if is_edit else "Add New Student"

    hdr_l, hdr_r = st.columns([3.5, 1.0], vertical_alignment="center")
    hdr_l.markdown(f'<div class="section-accent-title">{title}</div>', unsafe_allow_html=True)
    if hdr_r.button("← Back to Students", width="stretch"):
        st.session_state["student_form_open"] = False
        st.session_state["edit_student_prefill"] = None
        st.rerun()

    with st.container(border=True):
        with st.form("manual_student_form", border=False):
            st.markdown("**Student Bio-Data**")
            b1, b2, b3, b4 = st.columns(4)
            with b1:
                m_roll = st.text_input(
                    "Roll Number *",
                    value=prefill_s.get("roll_no", ""),
                    placeholder="24B11IT004",
                    disabled=is_edit,
                )
            with b2:
                m_name = st.text_input("Student Name *", value=prefill_s.get("name", ""), placeholder="Sneha Kulkarni")
            with b3:
                m_pname = st.text_input("Parent Name", value=prefill_s.get("parent_name", ""), placeholder="Prakash Kulkarni")
            with b4:
                m_phone = st.text_input(
                    "Parent Phone",
                    placeholder="+919000000104 (blank to keep)" if is_edit else "+919000000104",
                )

            st.markdown("**Academic & Administrative Details (Optional)**")
            a1, a2, a3 = st.columns(3)
            with a1:
                m_m1 = st.text_input("Mid-1 Marks", value=prefill_s.get("mid1_marks", ""), placeholder="25/30")
                m_att = st.text_input("Attendance", value=prefill_s.get("attendance", ""), placeholder="92%")
            with a2:
                m_m2 = st.text_input("Mid-2 Marks", value=prefill_s.get("mid2_marks", ""), placeholder="28/30")
                m_fee = st.text_input("Fee Due", value=prefill_s.get("fee_due", ""), placeholder="0")
            with a3:
                m_sem = st.text_input("Semester Results (CGPA)", value=prefill_s.get("semester_results", ""), placeholder="8.8")
                m_reg = st.text_input("Course Reg Status", value=prefill_s.get("course_reg_status", ""), placeholder="Registered")

            m_consent = st.checkbox(
                "Parent consented to receive academic updates",
                value=bool(prefill_s.get("consent_confirmed_at")),
            )

            sc1, sc2 = st.columns([1.2, 3.0])
            submitted = sc1.form_submit_button("Save Student Record", type="primary", width="stretch")
            if submitted:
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
                    st.session_state["student_form_open"] = False
                    st.session_state["edit_student_prefill"] = None
                    st.success(f"Saved {res['rollNo']}.")
                    st.rerun()
                except ApiError as exc:
                    st.error(str(exc))


def render_students_tab(client, students, out_of_range_count):
    if st.session_state.get("student_form_open"):
        _render_student_form_module(client)
        return

    if out_of_range_count:
        st.warning(f"{out_of_range_count} student record(s) outside your current roll ranges are hidden automatically.")

    if st.session_state.get("import_success_msg"):
        st.success(st.session_state.pop("import_success_msg"))

    if students:
        try:
            radar = client.request("GET", "/api/proctor/risk-radar")
            rc = radar.get("counts") or {}
            total_alerts = (rc.get("flagged", 0) + rc.get("followUps", 0) + rc.get("urgentReplies", 0))
            if total_alerts > 0:
                has_urgent = bool(rc.get("urgentReplies", 0)) or any(f.get("overdue") for f in (radar.get("followUps") or []))
                with st.container(border=True):
                    st.markdown(
                        f"""
                        <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:0.5rem;margin-bottom:0.45rem;">
                          <div class="section-accent-title">Proactive Risk Radar</div>
                          <div style="display:flex;gap:0.45rem;flex-wrap:wrap;">
                            <span style="background:#fff7ed;color:#c2410c;border:1px solid #fed7aa;border-radius:999px;padding:0.15rem 0.65rem;font-size:0.74rem;font-weight:700;">Flagged: {rc.get('flagged', 0)}</span>
                            <span style="background:#eff6ff;color:#0b5aa8;border:1px solid #bfdbfe;border-radius:999px;padding:0.15rem 0.65rem;font-size:0.74rem;font-weight:700;">Follow-Ups: {rc.get('followUps', 0)}</span>
                            <span style="background:#fef2f2;color:#b91c1c;border:1px solid #fecaca;border-radius:999px;padding:0.15rem 0.65rem;font-size:0.74rem;font-weight:700;">Urgent SMS: {rc.get('urgentReplies', 0)}</span>
                          </div>
                        </div>
                        """,
                        unsafe_allow_html=True,
                    )
                    with st.expander("View Flagged Students, Follow-Ups & Urgent Replies", expanded=has_urgent):
                        if radar.get("urgentReplies"):
                            st.markdown("**Urgent Parent SMS Replies:**")
                            for u in radar["urgentReplies"]:
                                uc1, uc2 = st.columns([3.5, 1.0], vertical_alignment="center")
                                uc1.error(f"**{u['rollNo']} — {u['name']}**: {u['message']} ({u['timestamp']})")
                                if uc2.button("Open Timeline", key=f"radar_u_{u['rollNo']}", width="stretch"):
                                    st.session_state["timeline_roll"] = u["rollNo"]
                                    st.session_state["timeline_student_select"] = u["rollNo"]
                                    st.session_state["active_tab"] = "timeline"
                                    st.query_params["tab"] = "timeline"
                                    st.rerun()

                        if radar.get("followUps"):
                            st.markdown("**Upcoming / Overdue Counselling Follow-Ups:**")
                            for f in radar["followUps"]:
                                fc_a, fc_b = st.columns([3.5, 1.0], vertical_alignment="center")
                                tag_txt = "OVERDUE" if f.get("overdue") else "Due Soon"
                                msg_txt = f"**{f['rollNo']} — {f['name']}** · `{tag_txt}: {f['followUpDate']}` — {f['note']}"
                                if f.get("overdue"):
                                    fc_a.warning(msg_txt)
                                else:
                                    fc_a.info(msg_txt)
                                if fc_b.button("Open Timeline", key=f"radar_f_{f['rollNo']}_{f['followUpDate']}", width="stretch"):
                                    st.session_state["timeline_roll"] = f["rollNo"]
                                    st.session_state["timeline_student_select"] = f["rollNo"]
                                    st.session_state["active_tab"] = "timeline"
                                    st.query_params["tab"] = "timeline"
                                    st.rerun()

                        if radar.get("flaggedStudents"):
                            st.markdown("**Students Needing Attention (Marks Drop / Low Attendance / Fee / Reg):**")
                            radar_df = pd.DataFrame(
                                [
                                    {
                                        "Roll No": fs["rollNo"],
                                        "Student": fs["name"],
                                        "Flags": " · ".join(fs["reasons"]),
                                    }
                                    for fs in radar["flaggedStudents"]
                                ]
                            )
                            st.dataframe(radar_df, width="stretch", hide_index=True)
        except ApiError:
            pass

    with st.container(border=True):
        st.markdown(
            f"""
            <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:0.75rem;flex-wrap:wrap;gap:0.5rem;">
              <div class="section-accent-title">Allotted Student Roster</div>
              <span class="section-accent-pill">{len(students)} allotted student(s)</span>
            </div>
            """,
            unsafe_allow_html=True,
        )
        fc1, fc2, fc3 = st.columns([2.2, 1.1, 0.9], vertical_alignment="bottom")
        def _student_status(s: dict) -> str:
            if s["opted_out"]:
                return "Opted Out (STOP)"
            return "Ready" if s["consent_confirmed_at"] else "No Consent"

        def _is_low_att(s: dict) -> bool:
            raw = str(s.get("attendance") or "").replace("%", "").strip()
            try:
                return bool(raw) and float(raw) < 75.0
            except ValueError:
                return False

        def _has_fee_due(s: dict) -> bool:
            raw = str(s.get("fee_due") or "").replace(",", "").strip()
            try:
                return bool(raw) and float(raw) > 0
            except ValueError:
                return False

        def _is_course_pending(s: dict) -> bool:
            val = str(s.get("course_reg_status") or "").strip().lower()
            return val in ("pending", "no", "incomplete", "not registered")

        low_att_n = sum(1 for s in students if _is_low_att(s))
        fee_due_n = sum(1 for s in students if _has_fee_due(s))
        course_pend_n = sum(1 for s in students if _is_course_pending(s))
        no_cons_n = sum(1 for s in students if _student_status(s) == "No Consent")

        st.markdown(
            f"""
            <div style="display:flex;gap:0.55rem;flex-wrap:wrap;margin-bottom:0.7rem;">
              <span style="background:#fef2f2;color:#b91c1c;border:1px solid #fecaca;border-radius:999px;padding:0.2rem 0.7rem;font-size:0.76rem;font-weight:600;">Low Attendance (&lt;75%): {low_att_n}</span>
              <span style="background:#fff7ed;color:#c2410c;border:1px solid #fed7aa;border-radius:999px;padding:0.2rem 0.7rem;font-size:0.76rem;font-weight:600;">Fee Due: {fee_due_n}</span>
              <span style="background:#eff6ff;color:#0b5aa8;border:1px solid #bfdbfe;border-radius:999px;padding:0.2rem 0.7rem;font-size:0.76rem;font-weight:600;">Course Reg Pending: {course_pend_n}</span>
              <span style="background:#f8fafc;color:#475569;border:1px solid #cbd5e1;border-radius:999px;padding:0.2rem 0.7rem;font-size:0.76rem;font-weight:600;">No Consent: {no_cons_n}</span>
            </div>
            """,
            unsafe_allow_html=True,
        )

        search_q = fc1.text_input("Search", placeholder="Search by roll number, student name, or parent...", label_visibility="collapsed")
        status_flt = fc2.selectbox(
            "Status",
            options=["all", "Ready", "Opted Out (STOP)", "No Consent", "low_att", "fee_due", "course_pending"],
            format_func=lambda v: {
                "all": "All Students",
                "low_att": "Low Attendance (<75%)",
                "fee_due": "Fee Due (>0)",
                "course_pending": "Course Reg Pending",
            }.get(v, v),
            label_visibility="collapsed",
        )

        filtered_students = [
            s
            for s in students
            if (
                not search_q.strip()
                or search_q.lower() in s["roll_no"].lower()
                or search_q.lower() in s["name"].lower()
                or search_q.lower() in (s.get("parent_name") or "").lower()
            )
            and (
                status_flt == "all"
                or (status_flt == "low_att" and _is_low_att(s))
                or (status_flt == "fee_due" and _has_fee_due(s))
                or (status_flt == "course_pending" and _is_course_pending(s))
                or _student_status(s) == status_flt
            )
        ]

        if filtered_students:
            roster_view = st.radio(
                "Roster View",
                options=["all", "bio", "academic"],
                format_func=lambda m: {
                    "all": "All Columns",
                    "bio": "Bio-Data Only",
                    "academic": "Academic & Status",
                }[m],
                horizontal=True,
                label_visibility="collapsed",
                key="students_roster_view",
            )

            optional_cols = [
                ("Parent", "parent_name", ""),
                ("Mid-1", "mid1_marks", "—"),
                ("Mid-2", "mid2_marks", "—"),
                ("Sem Results", "semester_results", "—"),
                ("Attendance", "attendance", "—"),
                ("Fee Due", "fee_due", "0"),
                ("Course Reg", "course_reg_status", "—"),
            ]
            active_opt_cols = [
                (lbl, key, fallback)
                for lbl, key, fallback in optional_cols
                if any(str(s.get(key) or "").strip() not in ("", "0") for s in filtered_students)
            ]

            academic_keys = {"mid1_marks", "mid2_marks", "semester_results", "attendance", "fee_due", "course_reg_status"}
            if roster_view == "bio":
                shown_opt_cols = [(lbl, key, fb) for lbl, key, fb in active_opt_cols if key == "parent_name"]
            elif roster_view == "academic":
                shown_opt_cols = [(lbl, key, fb) for lbl, key, fb in active_opt_cols if key in academic_keys]
            else:
                shown_opt_cols = active_opt_cols

            rows_display = []
            for s in filtered_students:
                if roster_view == "academic":
                    row = {
                        "Roll No": s["roll_no"],
                        "Student Name": s["name"],
                    }
                else:
                    row = {
                        "Roll No": s["roll_no"],
                        "Student Name": s["name"],
                        "Phone (Masked)": s["parent_phone_masked"] or "—",
                        "Status": _student_status(s),
                    }
                for lbl, key, fallback in shown_opt_cols:
                    row[lbl] = s.get(key) or fallback
                rows_display.append(row)

            df = pd.DataFrame(rows_display)
            fc3.download_button(
                "Export CSV",
                data=df.to_csv(index=False),
                file_name="allotted-students.csv",
                mime="text/csv",
                width="stretch",
            )
            st.dataframe(df, width="stretch", hide_index=True, height=min(400, 38 + 35 * len(df)))
            if active_opt_cols:
                with st.expander("Delete Roster Column"):
                    dc1, dc2 = st.columns([2.4, 1.0], vertical_alignment="bottom")
                    del_col_key = dc1.selectbox(
                        "Select column to remove from Allotted Student Roster",
                        options=[k for _, k, _ in active_opt_cols],
                        format_func=lambda k: next(lbl for lbl, key, _ in active_opt_cols if key == k),
                        key="roster_del_col_key",
                    )
                    if dc2.button("Delete Column", width="stretch", key="roster_del_col_btn"):
                        try:
                            r = client.request(
                                "POST",
                                "/api/proctor/students/clear-attribute",
                                {"field": del_col_key, "rollNo": ""},
                            )
                            col_lbl = next(lbl for lbl, key, _ in active_opt_cols if key == del_col_key)
                            st.success(f"Removed '{col_lbl}' column across {r['updated']} student(s).")
                            st.rerun()
                        except ApiError as exc:
                            st.error(str(exc))
        else:
            fc3.button("Export CSV", disabled=True, width="stretch")
            st.info("No students match your filter yet. Add one below or use Import Data.")

    with st.container(border=True):
        ah1, ah2 = st.columns([3.2, 1.1], vertical_alignment="center")
        ah1.markdown('<div class="section-accent-title">Student Actions</div>', unsafe_allow_html=True)
        if ah2.button("+ Add New Student", type="primary", width="stretch", key="open_add_student_module"):
            st.session_state["edit_student_prefill"] = None
            st.session_state["student_form_open"] = True
            st.rerun()

        if filtered_students:
            ac_sel, ac_tl, ac_ed, ac_opt = st.columns([2.4, 1.0, 1.0, 1.0], vertical_alignment="bottom")
            sel_roll = ac_sel.selectbox("Select Student", [f"{s['roll_no']} — {s['name']}" for s in filtered_students])
            roll_code = sel_roll.split(" — ")[0]
            cur_s = next(s for s in filtered_students if s["roll_no"] == roll_code)
            next_opt = not cur_s["opted_out"]

            if ac_tl.button("Open Timeline", width="stretch"):
                st.session_state["timeline_roll"] = roll_code
                st.session_state["active_tab"] = "timeline"
                st.query_params["tab"] = "timeline"
                st.rerun()
            if ac_ed.button("Edit Student", width="stretch"):
                st.session_state["edit_student_prefill"] = cur_s
                st.session_state["student_form_open"] = True
                st.rerun()
            if ac_opt.button("Opt-Out" if next_opt else "Re-enable", width="stretch"):
                try:
                    client.request("POST", f"/api/proctor/students/{roll_code}/opt-out", {"optedOut": next_opt})
                    st.rerun()
                except ApiError as exc:
                    st.error(str(exc))
        else:
            st.caption("Click **+ Add New Student** above or use **Import Data** to add students to your roster.")

