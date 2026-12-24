import pandas as pd
import streamlit as st
from frontend.api_client import ApiError


def render_messages_tab(client, health, msg_drafts, poll_drafts):
    active_msg_drafts = [d for d in msg_drafts if d["status"] not in ("sent", "cancelled")]
    archived_msg_drafts = [d for d in msg_drafts if d["status"] in ("sent", "cancelled")]
    active_poll_drafts = [p for p in poll_drafts if p["status"] not in ("sent", "closed", "cancelled")]
    archived_poll_drafts = [p for p in poll_drafts if p["status"] in ("sent", "closed", "cancelled")]

    col_compose, col_drafts = st.columns([1.0, 1.45], gap="large")

    with col_compose:
        with st.container(border=True):
            st.markdown('<div class="section-accent-title" style="margin-bottom:0.45rem;">Compose Update or Poll</div>', unsafe_allow_html=True)
            c_ai, c_file, c_cust = st.tabs(["Assistant", "From File", "Custom"])

            with c_ai:
                st.caption("Describe a parent update or poll and the assistant will draft it for review.")
                with st.form("agent_task_form", border=False, clear_on_submit=True):
                    task_input = st.text_area(
                        "Describe the update or poll",
                        placeholder='e.g., "Create a message draft for Mid-2 marks" or "Create a poll on Saturday meeting slot"',
                        height=76,
                        label_visibility="collapsed",
                    )
                    run_agent_btn = st.form_submit_button("Create Draft", type="primary", width="stretch")
                if run_agent_btn:
                    try:
                        res = client.request("POST", "/api/agent/task", {"task": task_input})
                        st.session_state["agent_reply"] = res.get("reply") or "Draft created."
                        st.rerun()
                    except ApiError as exc:
                        st.session_state["agent_reply"] = ""
                        st.warning(f"{exc} — You can use templates or Custom tab instead.")
                if st.session_state.get("agent_reply"):
                    st.info(st.session_state["agent_reply"])

                st.markdown("<div style='margin-top:0.6rem;margin-bottom:0.35rem;font-size:0.78rem;font-weight:700;color:#475569;text-transform:uppercase;'>Quick Semester Templates</div>", unsafe_allow_html=True)
                qt_defs = [
                    (
                        "Attendance Alert",
                        "low_attendance",
                        "Dear {parent_name}, your ward {student_name} ({roll_no}) has {attendance} attendance. Please ensure regular attendance.",
                    ),
                    (
                        "Mid-2 Marks",
                        "all",
                        "Dear {parent_name}, academic update for {student_name} ({roll_no}): Mid-2 Marks {mid2_marks}, Attendance {attendance}, CGPA {semester_results}.",
                    ),
                    (
                        "Fee Due Reminder",
                        "fee_due",
                        "Dear {parent_name}, gentle reminder that {student_name} ({roll_no}) has a pending fee due of {fee_due}. Kindly clear it soon.",
                    ),
                    (
                        "PTM Invite",
                        "all",
                        "Dear {parent_name}, you are invited for the Parent-Proctor counselling review for {student_name} ({roll_no}) this Saturday.",
                    ),
                ]
                for row_i in (0, 2):
                    qc = st.columns(2)
                    for off in (0, 1):
                        q_label, q_flt, q_tpl = qt_defs[row_i + off]
                        if qc[off].button(q_label, key=f"qt_btn_{row_i + off}", width="stretch"):
                            try:
                                client.request(
                                    "POST",
                                    "/api/drafts/messages",
                                    {"title": q_label, "templateText": q_tpl, "recipientFilter": q_flt},
                                )
                                st.rerun()
                            except ApiError as exc:
                                st.error(str(exc))

            with c_file:
                st.caption("Upload Excel, CSV, DOCX, PDF, or ZIP and specify which attributes to send.")
                msg_file = st.file_uploader(
                    "Upload Student Sheet / Document",
                    type=["xlsx", "csv", "docx", "pdf", "png", "jpg", "jpeg", "webp", "zip"],
                    key="msg_file_uploader",
                    label_visibility="collapsed",
                )
                msg_file_ack = False
                if msg_file and msg_file.name.lower().endswith((".pdf", ".png", ".jpg", ".jpeg", ".webp", ".zip")):
                    msg_file_ack = st.checkbox(
                        "I confirm I am authorized to upload this PDF or image file.",
                        key="msg_file_ack",
                    )
                with st.form("msg_from_file_form", border=False):
                    mf_title = st.text_input("Draft Title (optional)", placeholder="Mid-2 & Attendance Update")
                    mf_inst = st.text_input(
                        "Attributes to send",
                        placeholder='e.g., "Send Mid-2 marks and attendance"',
                    )
                    mf_submit = st.form_submit_button("Prepare Parent Messages", type="primary", width="stretch")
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
                                f"Prepared messages for {res['eligibleCount']} parent(s) "
                                f"({res['blockedCount']} blocked, {excl} out-of-range excluded). Review on the right!"
                            )
                        except ApiError as exc:
                            st.error(str(exc))

            with c_cust:
                filter_labels = {
                    "all": "All Allotted Students",
                    "low_attendance": "Low Attendance (<75%)",
                    "fee_due": "Fee Due (>0)",
                    "course_pending": "Course Reg Pending",
                }
                cust_kind = st.radio(
                    "Draft Type",
                    options=["message", "poll"],
                    format_func=lambda k: "Custom Message" if k == "message" else "Custom Poll",
                    horizontal=True,
                    label_visibility="collapsed",
                    key="cust_draft_type",
                )
                if cust_kind == "message":
                    with st.form("new_msg_draft", border=False):
                        cm1, cm2 = st.columns([1.2, 1.0])
                        d_title = cm1.text_input("Title", placeholder="Mid-2 Marks Update")
                        d_flt = cm2.selectbox(
                            "Recipient Filter",
                            list(filter_labels.keys()),
                            format_func=lambda k: filter_labels[k],
                        )
                        d_tpl = st.text_area(
                            "Message Template",
                            placeholder="Dear {parent_name}, update for {student_name} ({roll_no}): Mid-2 marks {mid2_marks}, Attendance {attendance}.",
                            height=95,
                        )
                        st.markdown(
                            "<div style='font-size:0.74rem;color:#64748b;margin:-0.25rem 0 0.5rem 0;'>Placeholders: <code>{student_name}</code> <code>{roll_no}</code> <code>{parent_name}</code> <code>{mid1_marks}</code> <code>{mid2_marks}</code> <code>{semester_results}</code> <code>{attendance}</code> <code>{fee_due}</code> <code>{course_reg_status}</code></div>",
                            unsafe_allow_html=True,
                        )
                        if st.form_submit_button("Save Message Draft", type="primary", width="stretch"):
                            try:
                                client.request("POST", "/api/drafts/messages", {"title": d_title, "templateText": d_tpl, "recipientFilter": d_flt})
                                st.rerun()
                            except ApiError as exc:
                                st.error(str(exc))
                else:
                    st.caption("Parents can reply with an option number (1, 2, 3...) or option text.")
                    with st.form("new_poll_draft", border=False):
                        pq = st.text_input("Poll Question", placeholder="Preferred parent-proctor meeting slot?")
                        po = st.text_input("Options (comma-separated, max 20 chars each)", placeholder="10:00 AM, 2:00 PM, 4:00 PM")
                        pflt = st.selectbox(
                            "Target Group",
                            list(filter_labels.keys()),
                            format_func=lambda k: filter_labels[k],
                        )
                        if st.form_submit_button("Save Poll Draft", type="primary", width="stretch"):
                            opts = [o.strip() for o in po.split(",") if o.strip()]
                            try:
                                client.request("POST", "/api/drafts/polls", {"question": pq, "options": opts, "recipientFilter": pflt})
                                st.rerun()
                            except ApiError as exc:
                                st.error(str(exc))

    with col_drafts:
        with st.container(border=True):
            is_dry = bool((health or {}).get("dryRun", True))
            mode_badge = (
                "<span style='background:#fff7ed;color:#c2410c;border:1px solid #fed7aa;border-radius:999px;padding:0.18rem 0.65rem;font-size:0.74rem;font-weight:700;'>Safe Mode (Dry-Run)</span>"
                if is_dry
                else "<span style='background:#ecfdf5;color:#047857;border:1px solid #a7f3d0;border-radius:999px;padding:0.18rem 0.65rem;font-size:0.74rem;font-weight:700;'>Live SMS Active</span>"
            )
            st.markdown(
                f"""
                <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:0.5rem;margin-bottom:0.45rem;">
                  <div class="section-accent-title">Drafts, Preview &amp; Sent History</div>
                  {mode_badge}
                </div>
                """,
                unsafe_allow_html=True,
            )
            t_msg, t_poll, t_hist = st.tabs([
                f"Message Drafts ({len(active_msg_drafts)})",
                f"Poll Drafts ({len(active_poll_drafts)})",
                "Sent History",
            ])

            with t_msg:
                def _render_msg_card(d: dict) -> None:
                    with st.container(border=True):
                        st.markdown(
                            f"<div style='display:flex;justify-content:space-between;align-items:center;margin-bottom:0.4rem;'>"
                            f"<span style='font-weight:700;color:#0f172a;'>{d['title']}</span>"
                            f"<span style='font-size:0.75rem;color:#0b5aa8;background:#eff6ff;border:1px solid #bfdbfe;border-radius:999px;padding:0.12rem 0.6rem;font-weight:600;'>{d['status']} · {d['recipient_filter']}</span>"
                            f"</div>",
                            unsafe_allow_html=True,
                        )
                        st.markdown(
                            f"<div style='background:#f8fbff;border:1px solid #dbeafe;border-radius:9px;padding:0.65rem 0.8rem;font-size:0.86rem;color:#1e293b;line-height:1.45;margin-bottom:0.55rem;'>{d['template_text']}</div>",
                            unsafe_allow_html=True,
                        )
                        if d.get("translated_text"):
                            st.markdown(
                                f"<div style='background:#fff7ed;border:1px solid #fed7aa;border-radius:9px;padding:0.6rem 0.8rem;font-size:0.84rem;color:#7c2d12;line-height:1.45;margin-bottom:0.55rem;'><b>{d.get('translated_language')}:</b> {d['translated_text']}</div>",
                                unsafe_allow_html=True,
                            )

                        if d.get("translated_text"):
                            b1, b2, b3, b4, b5 = st.columns([1.3, 1.4, 1.2, 1.1, 0.9])
                        else:
                            b1, b3, b4, b5 = st.columns([1.35, 1.25, 1.15, 0.9])
                            b2 = None

                        if b1.button("Preview & Send", key=f"prev_m_{d['id']}", type="primary", disabled=d["status"] == "cancelled", width="stretch"):
                            try:
                                st.session_state["msg_preview"] = client.request("POST", "/api/messages/preview", {"draftId": d["id"], "useTranslated": False})
                                st.session_state["msg_approval"] = None
                            except ApiError as exc:
                                st.error(str(exc))
                        if b2 is not None and b2.button("Preview Translated", key=f"prev_mt_{d['id']}", width="stretch"):
                            try:
                                st.session_state["msg_preview"] = client.request("POST", "/api/messages/preview", {"draftId": d["id"], "useTranslated": True})
                                st.session_state["msg_approval"] = None
                            except ApiError as exc:
                                st.error(str(exc))
                        if b3.button("Telugu", key=f"tr_te_{d['id']}", width="stretch"):
                            try:
                                client.request("POST", f"/api/drafts/messages/{d['id']}/translate", {"targetLanguage": "Telugu"})
                                st.rerun()
                            except ApiError as exc:
                                st.error(str(exc))
                        if b4.button("Hindi", key=f"tr_hi_{d['id']}", width="stretch"):
                            try:
                                client.request("POST", f"/api/drafts/messages/{d['id']}/translate", {"targetLanguage": "Hindi"})
                                st.rerun()
                            except ApiError as exc:
                                st.error(str(exc))
                        if b5.button("Delete", key=f"del_m_{d['id']}", width="stretch"):
                            try:
                                client.request("DELETE", f"/api/drafts/messages/{d['id']}")
                                st.rerun()
                            except ApiError as exc:
                                st.error(str(exc))

                if not active_msg_drafts and not st.session_state.get("msg_preview"):
                    st.markdown(
                        """
                        <div style="background:#f8fbff;border:1px solid #dbeafe;border-radius:12px;padding:1.1rem 1.25rem;margin:0.35rem 0;">
                          <div style="font-size:0.95rem;font-weight:700;color:#0b5aa8;margin-bottom:0.5rem;">Ready to Send Parent Updates</div>
                          <div style="font-size:0.84rem;color:#334155;line-height:1.65;">
                            <b>1. Compose</b> — Use the AI Assistant, upload a sheet in <i>From File</i>, or click a Quick Semester Template on the left.<br/>
                            <b>2. Translate (Optional)</b> — Convert any draft into Telugu or Hindi while keeping student placeholders intact.<br/>
                            <b>3. Preview &amp; Approve</b> — Inspect exact personalized messages and recipient consent before anything is sent.
                          </div>
                        </div>
                        """,
                        unsafe_allow_html=True,
                    )
                for d in active_msg_drafts:
                    _render_msg_card(d)
                if archived_msg_drafts:
                    with st.expander(f"Sent & Archived Message Drafts ({len(archived_msg_drafts)})", expanded=False):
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
                def _render_poll_card(p: dict) -> None:
                    opts_chips = "".join(
                        f"<span style='background:#f8fbff;border:1px solid #dbeafe;color:#1e293b;border-radius:8px;padding:0.2rem 0.6rem;font-size:0.8rem;font-weight:600;'>{idx + 1}. {opt}</span>"
                        for idx, opt in enumerate(p.get("options", []))
                    )
                    with st.container(border=True):
                        st.markdown(
                            f"""
                            <div style="display:flex;justify-content:space-between;align-items:center;gap:0.5rem;margin-bottom:0.45rem;">
                              <span style="font-weight:700;color:#0f172a;">{p['question']}</span>
                              <span style="font-size:0.74rem;color:#0b5aa8;background:#eff6ff;border:1px solid #bfdbfe;border-radius:999px;padding:0.12rem 0.6rem;font-weight:600;">{p['status']} · {p.get('recipient_filter', 'all')}</span>
                            </div>
                            <div style="display:flex;gap:0.4rem;flex-wrap:wrap;margin-bottom:0.6rem;">{opts_chips}</div>
                            """,
                            unsafe_allow_html=True,
                        )
                        pc1, pc2 = st.columns([2.2, 0.9])
                        if p["status"] == "draft" and pc1.button("Preview & Send Poll", key=f"prev_p_{p['id']}", type="primary", width="stretch"):
                            try:
                                st.session_state["poll_preview"] = client.request("POST", f"/api/polls/{p['id']}/preview")
                                st.session_state["poll_approval"] = None
                            except ApiError as exc:
                                st.error(str(exc))
                        if p["status"] in ("sent", "closed") and pc1.button("View Results & Replies", key=f"res_p_{p['id']}", type="primary", width="stretch"):
                            st.session_state["active_poll_results_id"] = p["id"]
                        if pc2.button("Delete", key=f"del_p_{p['id']}", width="stretch"):
                            try:
                                client.request("DELETE", f"/api/drafts/polls/{p['id']}")
                                st.rerun()
                            except ApiError as exc:
                                st.error(str(exc))

                if not active_poll_drafts and not st.session_state.get("poll_preview"):
                    st.markdown(
                        """
                        <div style="background:#f8fbff;border:1px solid #dbeafe;border-radius:12px;padding:1.1rem 1.25rem;margin:0.35rem 0;">
                          <div style="font-size:0.95rem;font-weight:700;color:#0b5aa8;margin-bottom:0.45rem;">No Active Poll Drafts</div>
                          <div style="font-size:0.84rem;color:#334155;line-height:1.6;">
                            Use the <b>Assistant</b> or <b>Custom → Custom Poll</b> on the left to create a parent poll, then preview recipients and send from here.
                          </div>
                        </div>
                        """,
                        unsafe_allow_html=True,
                    )

                for p in active_poll_drafts:
                    _render_poll_card(p)
                if archived_poll_drafts:
                    with st.expander(f"Sent & Closed Polls ({len(archived_poll_drafts)})", expanded=False):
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



def render_timeline_tab(client, proctor, students):
    if not students:
        st.info("No students found yet. Add students or import a sheet first.")
        return

    roll_options = [s["roll_no"] for s in students]
    roll_map = {s["roll_no"]: f"{s['roll_no']} — {s['name']}" for s in students}
    if st.session_state.get("timeline_student_select") not in roll_options:
        default_roll = st.session_state.get("timeline_roll")
        st.session_state["timeline_student_select"] = (
            default_roll if default_roll in roll_options else roll_options[0]
        )

    def _step_timeline(delta: int) -> None:
        cur = st.session_state.get("timeline_student_select")
        idx = roll_options.index(cur) if cur in roll_options else 0
        nxt = roll_options[(idx + delta) % len(roll_options)]
        st.session_state["timeline_roll"] = nxt
        st.session_state["timeline_student_select"] = nxt

    col_left, col_right = st.columns([1.0, 1.85], gap="large")

    with col_left:
        with st.container(border=True):
            st.markdown('<div class="section-accent-title" style="margin-bottom:0.45rem;">Student Selector</div>', unsafe_allow_html=True)
            selected_roll = st.selectbox(
                "Select Student",
                options=roll_options,
                format_func=lambda r: roll_map.get(r, r),
                key="timeline_student_select",
                label_visibility="collapsed",
            )
            st.session_state["timeline_roll"] = selected_roll

            b_prev, b_next = st.columns(2)
            b_prev.button(
                "◀ Previous",
                width="stretch",
                disabled=(len(roll_options) <= 1),
                key="tl_prev_btn",
                on_click=_step_timeline,
                args=(-1,),
            )
            b_next.button(
                "Next ▶",
                width="stretch",
                disabled=(len(roll_options) <= 1),
                key="tl_next_btn",
                on_click=_step_timeline,
                args=(1,),
            )

    try:
        tl_data = client.request("GET", f"/api/proctor/students/{selected_roll}/timeline")
        st_rec = tl_data["student"]
        tl_sum = tl_data["summary"]
        tl_events = tl_data["timeline"]

        parent_lbl = st_rec["parent_name"] or "Parent not set"
        phone_lbl = st_rec["parent_phone_masked"] or "No phone"
        consent_lbl = (
            "Opted Out (STOP)"
            if st_rec["opted_out"]
            else ("Consented" if st_rec["consent_confirmed_at"] else "No Consent")
        )
        consent_bg = "#fef2f2" if st_rec["opted_out"] else ("#ecfdf5" if st_rec["consent_confirmed_at"] else "#fff7ed")
        consent_fg = "#b91c1c" if st_rec["opted_out"] else ("#047857" if st_rec["consent_confirmed_at"] else "#c2410c")
        initials = "".join(p[0].upper() for p in str(st_rec["name"] or "S").split()[:2]) or "S"

        report_lines = [
            "ADITYA UNIVERSITY — STUDENT COUNSELLING RECORD",
            f"Proctor: {proctor['name']} ({proctor.get('department') or ''})",
            f"Student: {st_rec['name']} ({st_rec['roll_no']})",
            f"Parent: {parent_lbl} | Phone: {phone_lbl} | Status: {consent_lbl}",
            "",
            "ACADEMIC & FEE SUMMARY",
            f"- Mid-1 Marks: {st_rec['mid1_marks'] or '—'}",
            f"- Mid-2 Marks: {st_rec['mid2_marks'] or '—'}",
            f"- Semester Results: {st_rec['semester_results'] or '—'}",
            f"- Attendance: {st_rec['attendance'] or '—'}",
            f"- Fee Due: {st_rec['fee_due'] or '0'}",
            f"- Course Reg Status: {st_rec['course_reg_status'] or '—'}",
            "",
            f"COMMUNICATION LOG ({len(tl_events)} event(s))",
        ]
        for ev in tl_events:
            report_lines.append(
                f"[{ev['timestamp']}] {ev['title']} ({ev['status']} · {ev['mode']}): {ev['detail']}"
            )
            if ev.get("error"):
                report_lines.append(f"  Error: {ev['error']}")

        with col_left:
            with st.container(border=True):
                st.markdown(
                    f"""
                    <div style="display:flex;align-items:center;gap:0.75rem;margin-bottom:0.75rem;">
                      <div style="width:46px;height:46px;border-radius:12px;background:linear-gradient(135deg,#0b5aa8,#f97316);color:#ffffff;display:flex;align-items:center;justify-content:center;font-weight:800;font-size:1.05rem;flex-shrink:0;">{initials}</div>
                      <div style="min-width:0;">
                        <div style="font-size:1.08rem;font-weight:800;color:#0f172a;line-height:1.2;">{st_rec['name']}</div>
                        <div style="display:flex;align-items:center;gap:0.4rem;flex-wrap:wrap;margin-top:0.2rem;">
                          <span style="font-family:monospace;font-size:0.78rem;font-weight:700;color:#0b5aa8;background:#eff6ff;padding:0.1rem 0.45rem;border-radius:6px;">{st_rec['roll_no']}</span>
                          <span style="background:{consent_bg};color:{consent_fg};border-radius:999px;padding:0.1rem 0.55rem;font-size:0.72rem;font-weight:700;">{consent_lbl}</span>
                        </div>
                      </div>
                    </div>
                    <div style="background:#f8fafc;border-radius:10px;padding:0.6rem 0.75rem;font-size:0.82rem;color:#334155;line-height:1.6;margin-bottom:0.75rem;">
                      <div><b>Parent:</b> {parent_lbl}</div>
                      <div><b>Phone:</b> <code>{phone_lbl}</code></div>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )
                st.download_button(
                    "Export Counselling Record (.txt)",
                    data="\n".join(report_lines),
                    file_name=f"{st_rec['roll_no']}-counselling-timeline.txt",
                    mime="text/plain",
                    width="stretch",
                )

            with st.container(border=True):
                st.markdown('<div class="section-accent-title" style="margin-bottom:0.35rem;">Log Counselling Remark</div>', unsafe_allow_html=True)
                st.caption("Save counselling notes or follow-up plans.")
                with st.form(f"counselling_note_form_{selected_roll}", border=False, clear_on_submit=True):
                    note_txt = st.text_area(
                        "Remark *",
                        height=95,
                        placeholder="e.g., Counselled student on attendance; parent agreed to monitor.",
                    )
                    follow_dt = st.text_input("Follow-Up Date (optional)", placeholder="2026-12-28")
                    if st.form_submit_button("Save Remark", type="primary", width="stretch"):
                        try:
                            client.request(
                                "POST",
                                f"/api/proctor/students/{selected_roll}/notes",
                                {"noteText": note_txt, "followUpDate": follow_dt},
                            )
                            st.success("Counselling remark saved.")
                            st.rerun()
                        except ApiError as exc:
                            st.error(str(exc))

        with col_right:
            att_raw = str(st_rec.get("attendance") or "").replace("%", "").strip()
            try:
                att_color = "#b91c1c" if (att_raw and float(att_raw) < 75.0) else "#059669"
            except ValueError:
                att_color = "#0f172a"

            fee_raw = str(st_rec.get("fee_due") or "").replace(",", "").strip()
            try:
                fee_color = "#ea580c" if (fee_raw and float(fee_raw) > 0) else "#059669"
            except ValueError:
                fee_color = "#0f172a"

            with st.container(border=True):
                st.markdown(
                    f"""
                    <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:0.5rem;margin-bottom:0.75rem;">
                      <div class="section-accent-title">Academic &amp; Engagement Snapshot</div>
                      <div style="display:flex;gap:0.45rem;flex-wrap:wrap;">
                        <span style="background:#eff6ff;color:#0b5aa8;border-radius:999px;padding:0.18rem 0.65rem;font-size:0.75rem;font-weight:700;">Messages: {tl_sum['messagesSent']}</span>
                        <span style="background:#eef2ff;color:#1e3a8a;border-radius:999px;padding:0.18rem 0.65rem;font-size:0.75rem;font-weight:700;">Polls: {tl_sum['pollsSent']}</span>
                        <span style="background:#ecfdf5;color:#047857;border-radius:999px;padding:0.18rem 0.65rem;font-size:0.75rem;font-weight:700;">Replies: {tl_sum['parentResponses']}</span>
                        <span style="background:#fff7ed;color:#c2410c;border-radius:999px;padding:0.18rem 0.65rem;font-size:0.75rem;font-weight:700;">Notes: {tl_sum.get('counsellingNotes', 0)}</span>
                      </div>
                    </div>
                    <div style="display:grid;grid-template-columns:repeat(6, minmax(0, 1fr));background:#f8fbff;border:1px solid #dbeafe;border-radius:12px;overflow:hidden;margin-bottom:0.65rem;">
                      <div style="padding:0.7rem 0.75rem;border-right:1px solid #dbeafe;">
                        <div style="font-size:0.68rem;font-weight:700;color:#64748b;text-transform:uppercase;">Mid-1</div>
                        <div style="font-size:1.08rem;font-weight:800;color:#0f172a;margin-top:0.15rem;">{st_rec["mid1_marks"] or "—"}</div>
                      </div>
                      <div style="padding:0.7rem 0.75rem;border-right:1px solid #dbeafe;">
                        <div style="font-size:0.68rem;font-weight:700;color:#64748b;text-transform:uppercase;">Mid-2</div>
                        <div style="font-size:1.08rem;font-weight:800;color:#0f172a;margin-top:0.15rem;">{st_rec["mid2_marks"] or "—"}</div>
                      </div>
                      <div style="padding:0.7rem 0.75rem;border-right:1px solid #dbeafe;">
                        <div style="font-size:0.68rem;font-weight:700;color:#64748b;text-transform:uppercase;">CGPA</div>
                        <div style="font-size:1.08rem;font-weight:800;color:#0b5aa8;margin-top:0.15rem;">{st_rec["semester_results"] or "—"}</div>
                      </div>
                      <div style="padding:0.7rem 0.75rem;border-right:1px solid #dbeafe;">
                        <div style="font-size:0.68rem;font-weight:700;color:#64748b;text-transform:uppercase;">Attendance</div>
                        <div style="font-size:1.08rem;font-weight:800;color:{att_color};margin-top:0.15rem;">{st_rec["attendance"] or "—"}</div>
                      </div>
                      <div style="padding:0.7rem 0.75rem;border-right:1px solid #dbeafe;">
                        <div style="font-size:0.68rem;font-weight:700;color:#64748b;text-transform:uppercase;">Fee Due</div>
                        <div style="font-size:1.08rem;font-weight:800;color:{fee_color};margin-top:0.15rem;">{st_rec["fee_due"] or "0"}</div>
                      </div>
                      <div style="padding:0.7rem 0.75rem;">
                        <div style="font-size:0.68rem;font-weight:700;color:#64748b;text-transform:uppercase;">Course Reg</div>
                        <div style="font-size:0.98rem;font-weight:800;color:#0f172a;margin-top:0.18rem;word-break:break-word;">{st_rec["course_reg_status"] or "—"}</div>
                      </div>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )
                st.session_state.setdefault("counselling_briefs", {})
                if st.button("Generate AI Pre-Counselling Brief", key=f"brief_btn_{selected_roll}", width="stretch"):
                    try:
                        with st.spinner("Preparing counselling brief..."):
                            bres = client.request("POST", f"/api/proctor/students/{selected_roll}/counselling-brief", {})
                        st.session_state["counselling_briefs"][selected_roll] = bres["brief"]
                    except ApiError as exc:
                        st.error(str(exc))

                brief = st.session_state["counselling_briefs"].get(selected_roll)
                if brief:
                    pts_html = "".join(f"<li style='margin-bottom:0.22rem;'>{pt}</li>" for pt in (brief.get("focusPoints") or []))
                    st.markdown(
                        f"""
                        <div style="background:#fff7ed;border:1px solid #fed7aa;border-left:4px solid #f97316;border-radius:10px;padding:0.8rem 1rem;margin-top:0.5rem;">
                          <div style="font-size:0.86rem;font-weight:800;color:#9a3412;margin-bottom:0.35rem;">AI Pre-Counselling Brief</div>
                          <div style="font-size:0.84rem;color:#431407;margin-bottom:0.4rem;">{brief.get('summary', '')}</div>
                          <ul style="margin:0 0 0.45rem 1.1rem;padding:0;font-size:0.82rem;color:#431407;">{pts_html}</ul>
                          <div style="font-size:0.82rem;color:#9a3412;"><b>Suggested Next Step:</b> {brief.get('suggestedAction', '')}</div>
                        </div>
                        """,
                        unsafe_allow_html=True,
                    )

            with st.container(border=True):
                tl_h1, tl_h2 = st.columns([1.6, 1.1], vertical_alignment="center")
                tl_h1.markdown('<div class="section-accent-title">Chronological Timeline</div>', unsafe_allow_html=True)
                kind_filter = tl_h2.selectbox(
                    "Timeline Filter",
                    options=["all", "message_sent", "polls_replies", "counselling_note"],
                    format_func=lambda f: {
                        "all": "All Events",
                        "message_sent": "Messages Sent Only",
                        "polls_replies": "Polls & Parent Replies",
                        "counselling_note": "Counselling & Academic Notes",
                    }[f],
                    label_visibility="collapsed",
                )

                shown_events = [
                    ev
                    for ev in tl_events
                    if kind_filter == "all"
                    or (kind_filter == "message_sent" and ev["kind"] == "message_sent")
                    or (kind_filter == "polls_replies" and ev["kind"] in ("poll_sent", "parent_reply"))
                    or (kind_filter == "counselling_note" and ev["kind"] == "counselling_note")
                ]

                if not shown_events:
                    st.info("No messages, poll responses, or counselling remarks recorded for this student yet.")
                else:
                    for ev in shown_events:
                        kind_meta = {
                            "message_sent": ("Message Sent", "#0b5aa8"),
                            "poll_sent": ("Poll Sent", "#1e3a8a"),
                            "parent_reply": ("Parent Response", "#059669"),
                            "counselling_note": ("Counselling Remark", "#ea580c"),
                        }.get(ev["kind"], ("Update", "#475569"))
                        badge_lbl, accent_hex = kind_meta
                        err_html = f'<div style="color:#b91c1c;font-size:0.8rem;margin-top:0.3rem;">Error: {ev["error"]}</div>' if ev.get("error") else ""
                        st.markdown(
                            f"""
                            <div style="background:#ffffff;border:1px solid #e2e8f0;border-left:4px solid {accent_hex};border-radius:10px;padding:0.7rem 0.9rem;margin-bottom:0.55rem;">
                              <div style="display:flex;justify-content:space-between;align-items:center;gap:0.5rem;flex-wrap:wrap;">
                                <div style="font-size:0.85rem;font-weight:700;color:#0f172a;">
                                  <span style="color:{accent_hex};">{badge_lbl}</span> · {ev['title']}
                                  <span style="background:#f1f5f9;color:#475569;border-radius:6px;padding:0.1rem 0.45rem;font-size:0.72rem;font-weight:600;margin-left:0.25rem;">{ev['status']}</span>
                                </div>
                                <div style="font-size:0.74rem;color:#64748b;">{ev['timestamp']} · {ev['mode']}</div>
                              </div>
                              <div style="font-size:0.86rem;color:#334155;margin-top:0.35rem;line-height:1.45;">{ev['detail']}</div>
                              {err_html}
                            </div>
                            """,
                            unsafe_allow_html=True,
                        )
    except ApiError as exc:
        st.error(str(exc))

