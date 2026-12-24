import json
import os
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel
from ..auth import SlidingWindowRateLimiter, get_current_proctor
from ..lib.gemini import extract_students_from_document_with_gemini, parse_import_attributes_with_gemini
from ..lib.phone import validate_parent_phone
from ..lib.roll_numbers import is_roll_owned_by_ranges
from ..lib.table_import import (
    STUDENT_FIELDS,
    SUPPORTED_EXTENSIONS,
    build_import_preview,
    get_mime_type_for_ext,
    is_whole_page_gemini_ext,
    parse_docx_table,
    parse_uploaded_table,
    resolve_column_mappings,
    unpack_zip_entries,
)

router = APIRouter(prefix="/api/import", tags=["import"])
_gemini_limiter = SlidingWindowRateLimiter(
    max_requests=30,
    window_seconds=15 * 60,
    message="Too many AI mapping requests. Please wait a few minutes and try again.",
)

ALLOWED_UPLOAD_EXTS = {*SUPPORTED_EXTENSIONS, ".zip"}
MAX_UPLOAD_BYTES = 10 * 1024 * 1024


def _sanitize_display_path(raw_path: str | None, fallback: str | None) -> str:
    segs = [
        s
        for s in str(raw_path or fallback or "upload").replace("\\", "/").split("/")
        if s and s not in (".", "..")
    ]
    return "/".join(segs)[:160] or "upload"


def _parse_allowed_fields_set(raw_selected: str | None) -> set[str] | None:
    if not raw_selected:
        return None
    try:
        parsed = json.loads(raw_selected)
    except Exception:
        return None
    if not isinstance(parsed, list) or not parsed:
        return None
    valid_keys = {f["key"] for f in STUDENT_FIELDS}
    allowed = {"roll_no"}
    for item in parsed:
        k = str(item or "").strip()
        if k in valid_keys:
            allowed.add(k)
    return allowed


def _filter_mapping(mapping: dict[int, str], allowed_set: set[str] | None) -> dict[int, str]:
    if not allowed_set:
        return mapping
    return {k: v for k, v in mapping.items() if v in allowed_set}


def _map_table_row_to_canonical(raw_row: list[str], col_mapping: dict[int, str]) -> list[str]:
    rec = {f["key"]: "" for f in STUDENT_FIELDS}
    for col_idx, field_key in col_mapping.items():
        ci = int(col_idx)
        if field_key in rec:
            rec[field_key] = str(raw_row[ci] if ci < len(raw_row) else "").strip()
    return [rec[f["key"]] for f in STUDENT_FIELDS]


class AssistantBody(BaseModel):
    instruction: str = ""
    headers: list[str] = []


class ConfirmBody(BaseModel):
    rows: list[dict] = []
    consentConfirmed: bool = False
    updateExistingOnly: bool = False


@router.post("/preview")
async def import_preview(
    request: Request,
    file: list[UploadFile] | None = File(default=None),
    files: list[UploadFile] | None = File(default=None),
    relativePaths: str | None = Form(default=None),
    acknowledgedWholePageUpload: str | None = Form(default=None),
    manualMapping: str | None = Form(default=None),
    selectedFields: str | None = Form(default=None),
    proctor: dict = Depends(get_current_proctor),
):
    _gemini_limiter.check(request.client.host if request.client else "local")
    db = request.app.state.db
    config = request.app.state.config
    gemini_opts = getattr(request.app.state, "gemini_options", {})

    single_files = file or []
    multi_files = files or []
    raw_uploaded = [*single_files, *multi_files]
    if not raw_uploaded:
        raise HTTPException(
            status_code=400,
            detail="Please select a CSV, XLSX, DOCX, PDF, image, ZIP archive, or folder to upload.",
        )

    proctor_ranges = db.execute(
        "SELECT id, prefix, start_serial, end_serial FROM roll_ranges WHERE proctor_id = ?",
        (proctor["id"],),
    ).fetchall()
    if not proctor_ranges:
        raise HTTPException(
            status_code=400,
            detail="Configure at least one roll range before importing student records.",
        )

    rel_paths = []
    if relativePaths:
        try:
            parsed = json.loads(relativePaths)
            if isinstance(parsed, list):
                rel_paths = parsed
        except Exception:
            rel_paths = []

    expanded_files = []
    skipped_files = []

    for idx, up in enumerate(raw_uploaded):
        rel = rel_paths[idx - len(single_files)] if idx >= len(single_files) and (idx - len(single_files)) < len(rel_paths) else up.filename
        display_name = _sanitize_display_path(rel, up.filename)
        ext = os.path.splitext(display_name)[1].lower()
        if ext not in ALLOWED_UPLOAD_EXTS:
            raise HTTPException(
                status_code=400,
                detail="Unsupported file format. Accepted: .csv, .xlsx, .docx, .pdf, .png, .jpg, .jpeg, .webp, .zip.",
            )
        buf = await up.read()
        if len(buf) > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=400, detail=f'File "{display_name}" exceeds the 10 MB upload limit.')

        if ext == ".zip":
            try:
                unpacked = unpack_zip_entries(buf)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc))
            for entry in unpacked["supportedFiles"]:
                expanded_files.append(
                    {"originalname": f"{display_name} -> {entry['originalname']}", "ext": entry["ext"], "buffer": entry["buffer"]}
                )
            for sk in unpacked["skippedFiles"]:
                skipped_files.append({"name": f"{display_name} -> {sk['name']}", "reason": sk["reason"]})
        else:
            expanded_files.append({"originalname": display_name, "ext": ext, "buffer": buf})

    if not expanded_files:
        raise HTTPException(status_code=400, detail="No readable student files found in upload.")

    ack_whole = str(acknowledgedWholePageUpload or "").lower() == "true"
    if any(is_whole_page_gemini_ext(f["ext"]) for f in expanded_files) and not ack_whole:
        raise HTTPException(
            status_code=400,
            detail="Whole-page Gemini privacy warning must be acknowledged before uploading PDF or image files.",
        )

    parsed_manual_mapping = None
    if manualMapping:
        try:
            parsed_manual_mapping = json.loads(manualMapping)
        except Exception:
            raise HTTPException(status_code=400, detail="Invalid manualMapping JSON.")

    allowed_fields_set = _parse_allowed_fields_set(selectedFields)
    existing_students = db.execute(
        """
        SELECT id, roll_no, name, parent_name, parent_phone, consent_confirmed_at, opted_out,
               mid1_marks, mid2_marks, semester_results, attendance, fee_due, course_reg_status
        FROM students WHERE proctor_id = ?
        """,
        (proctor["id"],),
    ).fetchall()

    if len(expanded_files) == 1 and not is_whole_page_gemini_ext(expanded_files[0]["ext"]):
        f_item = expanded_files[0]
        try:
            parsed_tbl = (
                parse_docx_table(f_item["buffer"])
                if f_item["ext"] == ".docx"
                else parse_uploaded_table(f_item["buffer"], f_item["originalname"])
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        mapping_res = await run_in_threadpool(
            resolve_column_mappings,
            headers=parsed_tbl["headers"],
            rows=parsed_tbl["rows"],
            proctor_ranges=proctor_ranges,
            manual_mapping=parsed_manual_mapping,
            gemini_options={"model": config.gemini_model, "api_key": config.gemini_api_key, **gemini_opts},
        )
        active_mapping = (
            mapping_res["mapping"]
            if parsed_manual_mapping
            else _filter_mapping(mapping_res["mapping"], allowed_fields_set)
        )
        row_meta = [{"sourceFile": f_item["originalname"], "fromImage": False, "uncertainFields": []} for _ in parsed_tbl["rows"]]
        preview = build_import_preview(
            rows=parsed_tbl["rows"],
            mapping=active_mapping,
            proctor_ranges=proctor_ranges,
            existing_students=existing_students,
            row_meta=row_meta,
        )

        with db:
            db.execute(
                "INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)",
                (
                    proctor["id"],
                    "IMPORT_PREVIEW_GENERATED",
                    json.dumps(
                        {
                            "filename": f_item["originalname"][:80],
                            "fileCount": 1,
                            "totalRows": preview["counts"]["totalRows"],
                            "readyToSave": preview["counts"]["readyToSave"],
                            "outOfRangeExcluded": preview["counts"]["outOfRange"],
                            "geminiStatus": mapping_res["geminiStatus"],
                            "selectedFields": sorted(allowed_fields_set) if allowed_fields_set else None,
                        }
                    ),
                ),
            )

        return {
            "filename": f_item["originalname"],
            "processedFiles": [
                {
                    "name": f_item["originalname"],
                    "type": f_item["ext"][1:].upper(),
                    "extractedCount": len(parsed_tbl["rows"]),
                    "discardedNonOwnedCount": 0,
                }
            ],
            "skippedFiles": skipped_files,
            "fileWarnings": [],
            "discardedNonOwnedCount": 0,
            "availableFields": STUDENT_FIELDS,
            "selectedFields": sorted(allowed_fields_set) if allowed_fields_set else None,
            "headers": parsed_tbl["headers"],
            "mapping": {str(k): v for k, v in active_mapping.items()},
            "unfamiliarHeaders": mapping_res["unfamiliarHeaders"],
            "geminiUsed": mapping_res["geminiUsed"],
            "geminiStatus": mapping_res["geminiStatus"],
            "geminiError": mapping_res["geminiError"],
            **preview,
        }

    # Unified multi-file / PDF / image pipeline
    canonical_headers = [f["label"] for f in STUDENT_FIELDS]
    canonical_mapping = {idx: f["key"] for idx, f in enumerate(STUDENT_FIELDS)}
    merged_rows = []
    merged_meta = []
    processed_files = []
    file_warnings = []
    discarded_non_owned = 0
    gemini_used = False
    gemini_status = "not_needed"
    gemini_error = None
    unfamiliar_headers: list[str] = []

    for f_item in expanded_files:
        if is_whole_page_gemini_ext(f_item["ext"]):
            ai_res = await run_in_threadpool(
                extract_students_from_document_with_gemini,
                buffer=f_item["buffer"],
                mime_type=get_mime_type_for_ext(f_item["ext"]),
                filename=f_item["originalname"],
                allowed_fields=sorted(allowed_fields_set) if allowed_fields_set else None,
                model=config.gemini_model,
                api_key=config.gemini_api_key,
                **gemini_opts,
            )
            if not ai_res["ok"]:
                gemini_status = ai_res["status"]
                gemini_error = ai_res.get("error")
                file_warnings.append({"file": f_item["originalname"], "error": ai_res.get("error") or "Gemini extraction failed."})
                continue

            gemini_used = True
            gemini_status = "extracted"
            owned_count = 0
            file_discarded = 0

            for ext_row in ai_res["rows"]:
                own = is_roll_owned_by_ranges(ext_row.get("roll_no"), proctor_ranges)
                if own["valid"] and not own["owned"]:
                    discarded_non_owned += 1
                    file_discarded += 1
                    continue

                merged_rows.append(
                    [
                        str(ext_row.get(f["key"]) or "").strip()
                        if (not allowed_fields_set or f["key"] in allowed_fields_set)
                        else ""
                        for f in STUDENT_FIELDS
                    ]
                )
                merged_meta.append(
                    {
                        "sourceFile": f_item["originalname"],
                        "fromImage": True,
                        "uncertainFields": [
                            uf
                            for uf in (ext_row.get("uncertain_fields") or [])
                            if not allowed_fields_set or uf in allowed_fields_set
                        ],
                    }
                )
                if own["valid"] and own["owned"]:
                    owned_count += 1

            processed_files.append(
                {
                    "name": f_item["originalname"],
                    "type": f_item["ext"][1:].upper(),
                    "extractedCount": owned_count,
                    "discardedNonOwnedCount": file_discarded,
                }
            )
        else:
            try:
                parsed_tbl = (
                    parse_docx_table(f_item["buffer"])
                    if f_item["ext"] == ".docx"
                    else parse_uploaded_table(f_item["buffer"], f_item["originalname"])
                )
                mapping_res = resolve_column_mappings(
                    headers=parsed_tbl["headers"],
                    rows=parsed_tbl["rows"],
                    proctor_ranges=proctor_ranges,
                    gemini_options={"model": config.gemini_model, "api_key": config.gemini_api_key, **gemini_opts},
                )
                if mapping_res["geminiUsed"]:
                    gemini_used = True
                for uh in mapping_res.get("unfamiliarHeaders") or []:
                    if uh not in unfamiliar_headers:
                        unfamiliar_headers.append(uh)
                active_file_map = _filter_mapping(mapping_res["mapping"], allowed_fields_set)
                for raw_row in parsed_tbl["rows"]:
                    merged_rows.append(_map_table_row_to_canonical(raw_row, active_file_map))
                    merged_meta.append({"sourceFile": f_item["originalname"], "fromImage": False, "uncertainFields": []})
                processed_files.append(
                    {
                        "name": f_item["originalname"],
                        "type": f_item["ext"][1:].upper(),
                        "extractedCount": len(parsed_tbl["rows"]),
                        "discardedNonOwnedCount": 0,
                    }
                )
            except Exception as exc:
                file_warnings.append({"file": f_item["originalname"], "error": str(exc) or "Could not parse file."})

    if not processed_files and file_warnings:
        raise HTTPException(status_code=400, detail=file_warnings[0]["error"])

    preview = build_import_preview(
        rows=merged_rows,
        mapping=canonical_mapping,
        proctor_ranges=proctor_ranges,
        existing_students=existing_students,
        row_meta=merged_meta,
    )
    summary_name = raw_uploaded[0].filename if len(raw_uploaded) == 1 else f"{len(raw_uploaded)} uploaded files"

    with db:
        db.execute(
            "INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)",
            (
                proctor["id"],
                "IMPORT_PREVIEW_GENERATED",
                json.dumps(
                    {
                        "filename": str(summary_name)[:80],
                        "fileCount": len(processed_files),
                        "totalRows": preview["counts"]["totalRows"],
                        "readyToSave": preview["counts"]["readyToSave"],
                        "outOfRangeExcluded": preview["counts"]["outOfRange"] + discarded_non_owned,
                        "discardedNonOwnedCount": discarded_non_owned,
                        "imageExtractedCount": preview["counts"]["imageExtracted"],
                        "geminiStatus": gemini_status,
                    }
                ),
            ),
        )

    return {
        "filename": summary_name,
        "processedFiles": processed_files,
        "skippedFiles": skipped_files,
        "fileWarnings": file_warnings,
        "discardedNonOwnedCount": discarded_non_owned,
        "availableFields": STUDENT_FIELDS,
        "selectedFields": sorted(allowed_fields_set) if allowed_fields_set else None,
        "headers": canonical_headers,
        "mapping": {str(k): v for k, v in canonical_mapping.items()},
        "unfamiliarHeaders": unfamiliar_headers,
        "geminiUsed": gemini_used,
        "geminiStatus": gemini_status,
        "geminiError": gemini_error,
        **preview,
    }


@router.post("/assistant")
def import_assistant(body: AssistantBody, request: Request, proctor: dict = Depends(get_current_proctor)):
    _gemini_limiter.check(request.client.host if request.client else "local")
    db = request.app.state.db
    config = request.app.state.config
    gemini_opts = getattr(request.app.state, "gemini_options", {})

    instruction = body.instruction.strip()
    if not instruction:
        raise HTTPException(status_code=400, detail="Tell the assistant which attributes you want to take.")

    res = parse_import_attributes_with_gemini(
        instruction=instruction,
        headers=body.headers,
        model=config.gemini_model,
        api_key=config.gemini_api_key,
        **gemini_opts,
    )
    if not res["ok"]:
        raise HTTPException(status_code=400, detail=res.get("error") or "Assistant failed.")

    with db:
        db.execute(
            "INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)",
            (
                proctor["id"],
                "IMPORT_ASSISTANT_APPLIED",
                json.dumps({"selectedFields": res["selectedFields"], "usedGemini": bool(res.get("usedGemini"))}),
            ),
        )
    return res


@router.post("/confirm")
def import_confirm(body: ConfirmBody, request: Request, proctor: dict = Depends(get_current_proctor)):
    db = request.app.state.db
    if not body.rows:
        raise HTTPException(status_code=400, detail="No confirmed rows to save.")

    proctor_ranges = db.execute(
        "SELECT id, prefix, start_serial, end_serial FROM roll_ranges WHERE proctor_id = ?",
        (proctor["id"],),
    ).fetchall()
    if not proctor_ranges:
        raise HTTPException(status_code=400, detail="Configure at least one roll range first.")

    has_any_phone = any(str(item.get("parent_phone") or "").strip() != "" for item in body.rows)
    if has_any_phone and not body.consentConfirmed:
        raise HTTPException(
            status_code=400,
            detail="Please confirm that parents consented to receive messages before saving parent contacts.",
        )

    def clean_cell(val, max_len=120):
        return str(val).strip()[:max_len] if isinstance(val, (str, int, float)) else ""

    created = 0
    updated = 0
    rejected = 0

    with db:
        for item in body.rows:
            ownership = is_roll_owned_by_ranges(item.get("roll_no"), proctor_ranges)
            if not ownership["valid"] or not ownership["owned"]:
                rejected += 1
                continue

            phone_check = validate_parent_phone(item.get("parent_phone"))
            safe_phone = phone_check["normalized"] if phone_check["valid"] else ""

            existing = db.execute(
                """
                SELECT id, name, consent_confirmed_at,
                       mid1_marks, mid2_marks, semester_results,
                       attendance, fee_due, course_reg_status
                FROM students
                WHERE proctor_id = ? AND roll_no = ?
                """,
                (proctor["id"], ownership["normalized"]),
            ).fetchone()
            if body.updateExistingOnly and not existing:
                rejected += 1
                continue
            name = clean_cell(item.get("name"))
            if not existing and not name:
                rejected += 1
                continue

            new_mid1 = clean_cell(item.get("mid1_marks"), 40)
            new_mid2 = clean_cell(item.get("mid2_marks"), 40)
            new_sem = clean_cell(item.get("semester_results"), 60)
            new_att = clean_cell(item.get("attendance"), 40)
            new_fee = clean_cell(item.get("fee_due"), 40)
            new_reg = clean_cell(item.get("course_reg_status"), 60)

            consent_ts = (
                datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
                if safe_phone
                else (existing["consent_confirmed_at"] if existing else None)
            )

            db.execute(
                """
                INSERT INTO students (
                  proctor_id, roll_no, name, parent_name, parent_phone, consent_confirmed_at,
                  mid1_marks, mid2_marks, semester_results, attendance, fee_due, course_reg_status, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
                ON CONFLICT(proctor_id, roll_no) DO UPDATE SET
                  name = CASE WHEN excluded.name != '' THEN excluded.name ELSE students.name END,
                  parent_name = CASE WHEN excluded.parent_name != '' THEN excluded.parent_name ELSE students.parent_name END,
                  parent_phone = CASE WHEN excluded.parent_phone != '' THEN excluded.parent_phone ELSE students.parent_phone END,
                  consent_confirmed_at = COALESCE(excluded.consent_confirmed_at, students.consent_confirmed_at),
                  mid1_marks = CASE WHEN excluded.mid1_marks != '' THEN excluded.mid1_marks ELSE students.mid1_marks END,
                  mid2_marks = CASE WHEN excluded.mid2_marks != '' THEN excluded.mid2_marks ELSE students.mid2_marks END,
                  semester_results = CASE WHEN excluded.semester_results != '' THEN excluded.semester_results ELSE students.semester_results END,
                  attendance = CASE WHEN excluded.attendance != '' THEN excluded.attendance ELSE students.attendance END,
                  fee_due = CASE WHEN excluded.fee_due != '' THEN excluded.fee_due ELSE students.fee_due END,
                  course_reg_status = CASE WHEN excluded.course_reg_status != '' THEN excluded.course_reg_status ELSE students.course_reg_status END,
                  updated_at = datetime('now')
                """,
                (
                    proctor["id"],
                    ownership["normalized"],
                    name,
                    clean_cell(item.get("parent_name")),
                    safe_phone,
                    consent_ts,
                    new_mid1,
                    new_mid2,
                    new_sem,
                    new_att,
                    new_fee,
                    new_reg,
                ),
            )
            if existing:
                updated += 1
                sync_changes = []
                for col_key, label, new_val in (
                    ("attendance", "Attendance", new_att),
                    ("mid1_marks", "Mid-1", new_mid1),
                    ("mid2_marks", "Mid-2", new_mid2),
                    ("semester_results", "CGPA", new_sem),
                    ("fee_due", "Fee Due", new_fee),
                    ("course_reg_status", "Course Reg", new_reg),
                ):
                    old_val = str(existing[col_key] or "").strip()
                    if new_val and new_val != old_val:
                        sync_changes.append(f"{label}: {old_val or '—'} → {new_val}")
                if sync_changes:
                    db.execute(
                        """
                        INSERT INTO counselling_notes (proctor_id, student_id, roll_no, note_text, follow_up_date)
                        VALUES (?, ?, ?, ?, '')
                        """,
                        (
                            proctor["id"],
                            existing["id"],
                            ownership["normalized"],
                            f"[Academic Sync] {'; '.join(sync_changes)}"[:1000],
                        ),
                    )
            else:
                created += 1

        db.execute(
            "INSERT INTO audit_logs (proctor_id, action, details_json) VALUES (?, ?, ?)",
            (proctor["id"], "STUDENTS_IMPORTED", json.dumps({"created": created, "updated": updated, "rejected": rejected})),
        )

    return {"ok": True, "created": created, "updated": updated, "rejected": rejected}
