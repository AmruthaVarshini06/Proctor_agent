import json
import pandas as pd
import streamlit as st
from frontend.api_client import ApiError
from frontend.theme import ATTR_KEY_TO_LABEL, IMPORT_ATTRIBUTES


BIODATA_FIELDS = ["roll_no", "name", "parent_name", "parent_phone"]
IMPORT_PRESETS = {
    "Auto-Detect All": None,
    "Bio-Data Only": BIODATA_FIELDS,
    "Attendance": ["roll_no", "attendance"],
    "Mid-1": ["roll_no", "mid1_marks"],
    "Mid-2": ["roll_no", "mid2_marks"],
    "CGPA": ["roll_no", "semester_results"],
    "Fee & Reg": ["roll_no", "fee_due", "course_reg_status"],
}


def render_import_tab(client, ranges):
    if not ranges:
        st.warning("Configure at least one Roll Range first before importing files.")
        st.stop()

    col_up, col_ai = st.columns([1.05, 1.45], gap="large")
    with col_up:
        with st.container(border=True):
            st.markdown('<div class="section-accent-title" style="margin-bottom:0.35rem;">1. Upload Student or Academic Sheet</div>', unsafe_allow_html=True)
            st.caption("Supports Excel (.xlsx), CSV, DOCX, PDF, Images, or ZIP archives.")
            uploaded_files = st.file_uploader(
                "Upload CSV, XLSX, DOCX, PDF, Images, or ZIP archives",
                type=["csv", "xlsx", "docx", "pdf", "png", "jpg", "jpeg", "webp", "zip"],
                accept_multiple_files=True,
                label_visibility="collapsed",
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

            st.markdown(
                """
                <div style="background:#f8fbff;border:1px solid #dbeafe;border-radius:10px;padding:0.6rem 0.8rem;margin:0.5rem 0 0.75rem 0;font-size:0.78rem;color:#475569;line-height:1.45;">
                  <b>Smart Auto-Detect:</b> Upload a <b>Bio-Data roster</b> (first time) or any <b>Attendance, Marks, CGPA, Fee, or Course Reg</b> sheet.<br/>
                  Columns are matched automatically, and you will review all changes before anything is saved.
                </div>
                """,
                unsafe_allow_html=True,
            )

            act_u1, act_u2, act_u3 = st.columns([1.3, 0.9, 0.9])
            run_prev_btn = act_u1.button(
                "Preview Import",
                type="primary",
                disabled=not uploaded_files or (requires_whole_page and not ack_whole),
                width="stretch",
            )
            if st.session_state["import_preview"]:
                if act_u2.button("Discard", width="stretch"):
                    st.session_state["import_preview"] = None
                    st.session_state["import_assistant_msg"] = ""
                    st.session_state["import_selected_fields"] = None
                    st.rerun()
            else:
                bio_csv = "Roll Number,Student Name,Parent Name,Mobile\n24B11IT001,Aarav Sharma,Rajesh Sharma,9000000101\n"
                acad_csv = "Roll Number,Attendance,Mid-1 Marks,Mid-2 Marks,CGPA,Fee Due,Course Reg Status\n24B11IT001,91%,24/30,27/30,8.6,0,Registered\n"
                act_u2.download_button(
                    "Bio-Data CSV",
                    data=bio_csv,
                    file_name="aditya-biodata-template.csv",
                    mime="text/csv",
                    width="stretch",
                )
                act_u3.download_button(
                    "Academic CSV",
                    data=acad_csv,
                    file_name="aditya-academic-sync-template.csv",
                    mime="text/csv",
                    width="stretch",
                )

    with col_ai:
        with st.container(border=True):
            st.markdown('<div class="section-accent-title" style="margin-bottom:0.35rem;">2. Optional: Filter Specific Columns</div>', unsafe_allow_html=True)
            st.caption("Leave on Auto-Detect All to import every matching column in your file, or pick a preset / type an instruction to limit columns.")
            preset_items = list(IMPORT_PRESETS.items())
            for row_start in (0, 4):
                row_items = preset_items[row_start : row_start + 4]
                preset_cols = st.columns(len(row_items))
                for idx, (preset_label, preset_fields) in enumerate(row_items):
                    if preset_cols[idx].button(preset_label, key=f"preset_{preset_label}", width="stretch"):
                        st.session_state["import_selected_fields"] = list(preset_fields) if preset_fields else None
                        if preset_fields:
                            labels = ", ".join(ATTR_KEY_TO_LABEL.get(k, k) for k in preset_fields)
                            st.session_state["import_assistant_msg"] = f"Filter active — extracting only: {labels}."
                        else:
                            st.session_state["import_assistant_msg"] = ""
                        st.rerun()

            with st.form("import_assistant_form", border=False, clear_on_submit=True):
                ac1, ac2 = st.columns([3.2, 1.2])
                with ac1:
                    assistant_prompt = st.text_input(
                        "Instruction",
                        placeholder='Optional: e.g., "Take only attendance and mid-2 marks"',
                        label_visibility="collapsed",
                    )
                with ac2:
                    apply_ai = st.form_submit_button("Apply Filter", width="stretch")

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
                    st.session_state["import_assistant_msg"] = f"Filter applied — extracting: {labels}."
                except ApiError as exc:
                    st.error(str(exc))

            optional_keys = [k for k, _ in IMPORT_ATTRIBUTES if k != "roll_no"]
            current_sel = st.session_state["import_selected_fields"]
            default_optional = [k for k in optional_keys if (current_sel is None or k in current_sel)]
            chosen_optional = st.multiselect(
                "Fields to Import (Roll Number is always included)",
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
        with st.container(border=True):
            st.markdown(
                f"""
                <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:0.75rem;">
                  <div class="section-accent-title">Import Review · {prev['filename']}</div>
                  <span class="section-accent-pill">{prev['counts']['readyToSave']} ready</span>
                </div>
                """,
                unsafe_allow_html=True,
            )
            counts = prev["counts"]
            c1, c2, c3, c4 = st.columns(4)
            c1.metric("Ready to Save", counts["readyToSave"], f"{counts['newRecords']} new · {counts['overwrites']} updates")
            c2.metric("Excluded / Invalid", counts["outOfRange"] + counts["invalidRolls"] + (prev.get("discardedNonOwnedCount") or 0))
            c3.metric("Duplicates & Conflicts", counts["duplicates"] + counts["conflicts"])
            c4.metric("Images / Missing Roster", f"{counts.get('imageExtracted', 0)} / {counts['missingStudents']}")

            if len(prev.get("processedFiles") or []) == 1 and not (prev.get("imageExtractedRows") or []):
                headers = prev.get("headers") or []
                cur_map = prev.get("mapping") or {}
                matched_n = sum(1 for idx in range(len(headers)) if cur_map.get(str(idx)))
                with st.expander(f"Column Mapping ({matched_n}/{len(headers)} matched — click to customize)"):
                    st.caption("Left shows the column header from your uploaded file; right shows the Proctor Portal field it maps to.")
                    avail_opts = [""] + [f["key"] for f in (prev.get("availableFields") or [])]
                    label_lookup = {"": "Ignore (Skip)", **{f["key"]: f["label"] for f in (prev.get("availableFields") or [])}}
                    new_map = {}
                    for row_start in range(0, len(headers), 2):
                        pair_cols = st.columns([0.9, 1.35, 0.15, 0.9, 1.35], vertical_alignment="center")
                        for offset in (0, 1):
                            idx = row_start + offset
                            if idx >= len(headers):
                                continue
                            h = headers[idx]
                            col_base = 0 if offset == 0 else 3
                            cur_val = cur_map.get(str(idx), "")
                            pair_cols[col_base].markdown(
                                f"<div style='background:#f8fbff;border:1px solid #dbeafe;border-radius:8px;padding:0.42rem 0.65rem;font-size:0.82rem;font-weight:600;color:#0f172a;'>{h or f'Column {idx+1}'}</div>",
                                unsafe_allow_html=True,
                            )
                            sel = pair_cols[col_base + 1].selectbox(
                                h or f"Column {idx+1}",
                                options=avail_opts,
                                index=avail_opts.index(cur_val) if cur_val in avail_opts else 0,
                                format_func=lambda k: label_lookup.get(k, k),
                                key=f"colmap_{idx}_{h}",
                                label_visibility="collapsed",
                            )
                            if sel:
                                new_map[str(idx)] = sel
                    if st.button("Apply Custom Mapping & Re-run Preview", type="primary"):
                        try:
                            execute_import_preview(manual_map=new_map)
                            st.rerun()
                        except ApiError as exc:
                            st.error(str(exc))

            if prev.get("overwrites") or prev.get("invalidRolls") or prev.get("outOfRangeRows") or prev.get("duplicates") or prev.get("conflicts"):
                with st.expander("View Excluded Rolls, Overwrites & Conflicts"):
                    if prev.get("overwrites"):
                        st.markdown("**Updates to Existing Students (Read-Only):**")
                        ow_rows = []
                        for ow in prev["overwrites"]:
                            for ch in ow.get("changedFields", []):
                                ow_rows.append(
                                    {
                                        "Row": ow.get("rowNumber", ""),
                                        "Roll No": ow.get("rollNo", ""),
                                        "Student": ow.get("studentName", ""),
                                        "Field": ch.get("label") or ch.get("field", ""),
                                        "Old Value": ch.get("oldValue") or "—",
                                        "New Value": ch.get("newValue") or "—",
                                    }
                                )
                        if ow_rows:
                            st.dataframe(pd.DataFrame(ow_rows), width="stretch", hide_index=True)

                    excluded_list = prev.get("invalidRolls", []) + prev.get("outOfRangeRows", [])
                    if excluded_list:
                        st.markdown("**Excluded / Out-of-Range Rolls:**")
                        ex_rows = [
                            {
                                "Row": item.get("rowNumber", ""),
                                "Roll No": item.get("rollNo", "—"),
                                "Reason": item.get("reason", "Excluded"),
                                "Source": item.get("sourceFile", ""),
                            }
                            for item in excluded_list
                        ]
                        st.dataframe(pd.DataFrame(ex_rows), width="stretch", hide_index=True)

                    issue_list = prev.get("duplicates", []) + prev.get("conflicts", [])
                    if issue_list:
                        st.markdown("**Duplicates & Conflicts:**")
                        iss_rows = [
                            {
                                "Row": item.get("rowNumber", ""),
                                "Roll No": item.get("rollNo", "—"),
                                "Details": item.get("reason") or item.get("message") or str(item),
                            }
                            for item in issue_list
                        ]
                        st.dataframe(pd.DataFrame(iss_rows), width="stretch", hide_index=True)

            ready_rows = prev.get("readyRows") or []
            if ready_rows:
                has_biodata_in_file = any(
                    str(r["record"].get(k) or "").strip()
                    for r in ready_rows
                    for k in ("name", "parent_name", "parent_phone")
                )
                detected_label = (
                    "Bio-Data / Roster Import" if has_biodata_in_file else "Periodic Academic Sync (Auto-Detected)"
                )
                st.info(f"**Detected Mode:** {detected_label}")
                if counts.get("overwrites"):
                    st.warning(
                        f"{counts['overwrites']} existing student(s) will be updated. "
                        "Review the table or 'View Excluded Rolls, Overwrites & Conflicts' before confirming."
                    )

                attr_keys = [
                    "name",
                    "parent_name",
                    "parent_phone",
                    "mid1_marks",
                    "mid2_marks",
                    "semester_results",
                    "attendance",
                    "fee_due",
                    "course_reg_status",
                ]
                visible_attrs = [
                    k for k in attr_keys
                    if any(str(r["record"].get(k) or "").strip() for r in ready_rows)
                ]
                if not visible_attrs:
                    visible_attrs = ["name", "parent_phone"]
                multi_src = len({r.get("sourceFile", "") for r in ready_rows}) > 1

                table_rows = []
                for r in ready_rows:
                    item = {"Save": True, "roll_no": r["record"]["roll_no"]}
                    for k in visible_attrs:
                        item[k] = r["record"].get(k, "")
                    if multi_src:
                        item["Source"] = r.get("sourceFile", "")
                    table_rows.append(item)

                edit_df = pd.DataFrame(table_rows)
                col_cfg = {
                    "Save": st.column_config.CheckboxColumn("Save", width="small"),
                    "roll_no": st.column_config.TextColumn("Roll No", disabled=True),
                    "name": st.column_config.TextColumn("Student Name"),
                    "parent_name": st.column_config.TextColumn("Parent Name"),
                    "parent_phone": st.column_config.TextColumn("Parent Phone"),
                    "mid1_marks": st.column_config.TextColumn("Mid-1 Marks"),
                    "mid2_marks": st.column_config.TextColumn("Mid-2 Marks"),
                    "semester_results": st.column_config.TextColumn("Semester Results"),
                    "attendance": st.column_config.TextColumn("Attendance"),
                    "fee_due": st.column_config.TextColumn("Fee Due"),
                    "course_reg_status": st.column_config.TextColumn("Course Reg"),
                    "Source": st.column_config.TextColumn("Source File", disabled=True),
                }
                disabled_cols = ["roll_no"] + (["Source"] if multi_src else [])
                edited = st.data_editor(
                    edit_df,
                    width="stretch",
                    hide_index=True,
                    disabled=disabled_cols,
                    column_config={k: v for k, v in col_cfg.items() if k in edit_df.columns},
                    key="import_editor",
                )
                update_only = st.checkbox(
                    "Update registered students only (skip unregistered roll numbers & log changes to Student Timeline)",
                    value=(not has_biodata_in_file),
                )
                has_phones = any(str(r["record"].get("parent_phone") or "").strip() for r in ready_rows)
                consent_ok = True
                if has_phones:
                    consent_ok = st.checkbox("I confirm that every parent whose phone number is being saved agreed to receive academic updates.")
                if st.button("✅ Confirm & Save Selected Rows", type="primary"):
                    base_by_roll = {r["record"]["roll_no"]: dict(r["record"]) for r in ready_rows}
                    rows_to_save = []
                    for row in edited.to_dict("records"):
                        if row.get("Save"):
                            merged = {**base_by_roll.get(row["roll_no"], {})}
                            for k, v in row.items():
                                if k not in ("Save", "Source"):
                                    merged[k] = v
                            rows_to_save.append(merged)
                    try:
                        res = client.request(
                            "POST",
                            "/api/import/confirm",
                            {"rows": rows_to_save, "consentConfirmed": consent_ok, "updateExistingOnly": update_only},
                        )
                        skipped_msg = f" ({res['rejected']} unregistered/skipped)" if res.get("rejected") else ""
                        st.success(f"Saved {res['created']} new and updated {res['updated']} existing student(s){skipped_msg}!")
                        st.session_state["import_preview"] = None
                        st.session_state["import_assistant_msg"] = ""
                        st.session_state["import_selected_fields"] = None
                        st.rerun()
                    except ApiError as exc:
                        st.error(str(exc))

