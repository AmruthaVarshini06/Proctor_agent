import csv
import io
import os
import re
import xml.etree.ElementTree as ET
import zipfile
from datetime import date, datetime
import openpyxl

from .gemini import map_unfamiliar_headers_with_gemini
from .phone import looks_like_phone, mask_phone, validate_parent_phone
from .roll_numbers import is_roll_owned_by_ranges, parse_roll_number

STUDENT_FIELDS = [
    {"key": "roll_no", "label": "Roll Number"},
    {"key": "name", "label": "Student Name"},
    {"key": "parent_name", "label": "Parent Name"},
    {"key": "parent_phone", "label": "Parent Phone"},
    {"key": "mid1_marks", "label": "Mid-1 Marks"},
    {"key": "mid2_marks", "label": "Mid-2 Marks"},
    {"key": "semester_results", "label": "Semester Results"},
    {"key": "attendance", "label": "Attendance"},
    {"key": "fee_due", "label": "Fee Due"},
    {"key": "course_reg_status", "label": "Course Reg Status"},
]

KNOWN_ALIASES = {
    "roll": "roll_no",
    "rollno": "roll_no",
    "rollnumber": "roll_no",
    "rollnum": "roll_no",
    "regno": "roll_no",
    "registrationno": "roll_no",
    "registrationnumber": "roll_no",
    "hallticket": "roll_no",
    "htno": "roll_no",
    "studentid": "roll_no",
    "name": "name",
    "studentname": "name",
    "fullname": "name",
    "student": "name",
    "parentname": "parent_name",
    "parent": "parent_name",
    "guardianname": "parent_name",
    "guardian": "parent_name",
    "fathername": "parent_name",
    "mothername": "parent_name",
    "parentphone": "parent_phone",
    "parentmobile": "parent_phone",
    "parentcontact": "parent_phone",
    "phone": "parent_phone",
    "phonenumber": "parent_phone",
    "phoneno": "parent_phone",
    "mobile": "parent_phone",
    "mobileno": "parent_phone",
    "mobilenumber": "parent_phone",
    "whatsapp": "parent_phone",
    "whatsappno": "parent_phone",
    "whatsappnumber": "parent_phone",
    "contact": "parent_phone",
    "contactno": "parent_phone",
    "mid1": "mid1_marks",
    "mid1marks": "mid1_marks",
    "midterm1": "mid1_marks",
    "m1": "mid1_marks",
    "mid2": "mid2_marks",
    "mid2marks": "mid2_marks",
    "midterm2": "mid2_marks",
    "m2": "mid2_marks",
    "semesterresults": "semester_results",
    "semesterresult": "semester_results",
    "semresults": "semester_results",
    "semresult": "semester_results",
    "results": "semester_results",
    "sgpa": "semester_results",
    "cgpa": "semester_results",
    "gpa": "semester_results",
    "attendance": "attendance",
    "attendancepct": "attendance",
    "attendancepercentage": "attendance",
    "att": "attendance",
    "feedue": "fee_due",
    "feedues": "fee_due",
    "dues": "fee_due",
    "fee": "fee_due",
    "pendingfee": "fee_due",
    "feebalance": "fee_due",
    "courseregstatus": "course_reg_status",
    "courseregistration": "course_reg_status",
    "courseregistrationstatus": "course_reg_status",
    "registrationstatus": "course_reg_status",
    "regstatus": "course_reg_status",
}

SUPPORTED_EXTENSIONS = {".csv", ".xlsx", ".docx", ".pdf", ".png", ".jpg", ".jpeg", ".webp"}
MAX_ZIP_FILES = 25
MAX_ENTRY_BYTES = 5 * 1024 * 1024
MAX_TOTAL_BYTES = 20 * 1024 * 1024


def get_mime_type_for_ext(ext: str) -> str:
    return {
        ".pdf": "application/pdf",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
    }.get(ext, "application/octet-stream")


def is_whole_page_gemini_ext(ext: str) -> bool:
    return ext in {".pdf", ".png", ".jpg", ".jpeg", ".webp"}


def _is_safe_archive_path(entry_name: str) -> bool:
    normalized = str(entry_name or "").replace("\\", "/")
    if not normalized or normalized.startswith("/") or re.match(r"^[a-zA-Z]:", normalized):
        return False
    parts = normalized.split("/")
    if any(p in ("..", ".") for p in parts):
        return False
    if parts[0] == "__MACOSX":
        return False
    base = parts[-1] if parts else ""
    if not base or base.startswith("."):
        return False
    return True


def unpack_zip_entries(buffer: bytes) -> dict:
    try:
        zf = zipfile.ZipFile(io.BytesIO(buffer))
    except Exception:
        raise ValueError("Could not read ZIP archive. Ensure it is a valid .zip file.")

    supported_files = []
    skipped_files = []
    total_bytes = 0

    with zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            if not _is_safe_archive_path(info.filename):
                skipped_files.append(
                    {"name": str(info.filename)[:120], "reason": "Ignored system or unsafe archive path."}
                )
                continue

            ext = os.path.splitext(info.filename)[1].lower()
            if ext not in SUPPORTED_EXTENSIONS:
                skipped_files.append(
                    {"name": info.filename, "reason": f"Unsupported file type ({ext or 'none'})."}
                )
                continue

            if len(supported_files) >= MAX_ZIP_FILES:
                raise ValueError(f"ZIP archive exceeds maximum of {MAX_ZIP_FILES} supported files.")

            if info.file_size > MAX_ENTRY_BYTES:
                raise ValueError(f'Archive entry "{info.filename}" exceeds the 5 MB uncompressed limit.')

            data = zf.read(info.filename)
            if len(data) > MAX_ENTRY_BYTES:
                raise ValueError(f'Archive entry "{info.filename}" exceeds the 5 MB uncompressed limit.')

            total_bytes += len(data)
            if total_bytes > MAX_TOTAL_BYTES:
                raise ValueError("ZIP archive exceeds 20 MB total extracted size limit.")

            supported_files.append({"originalname": info.filename, "ext": ext, "buffer": data})

    if not supported_files:
        raise ValueError("No supported CSV, XLSX, DOCX, PDF, or image files found inside the ZIP archive.")

    return {"supportedFiles": supported_files, "skippedFiles": skipped_files}


def _normalize_header_key(header: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(header or "").strip().lower())


def _cell_to_str(val) -> str:
    if val is None:
        return ""
    if isinstance(val, (datetime, date)):
        return val.isoformat()[:10]
    if isinstance(val, float) and val.is_integer():
        return str(int(val))
    return str(val).strip()


def parse_uploaded_table(buffer: bytes, filename: str) -> dict:
    lower = str(filename or "").lower()

    if lower.endswith(".csv"):
        text = buffer.decode("utf-8-sig")
        reader = csv.reader(io.StringIO(text))
        records = [[_cell_to_str(c) for c in row] for row in reader if any(_cell_to_str(c) != "" for c in row)]
        if not records:
            raise ValueError("The CSV file is empty.")
        headers = records[0]
        rows = [
            [row[idx] if idx < len(row) else "" for idx in range(len(headers))]
            for row in records[1:]
        ]
        return {"headers": headers, "rows": rows}

    if lower.endswith(".xlsx"):
        wb = openpyxl.load_workbook(io.BytesIO(buffer), data_only=True, read_only=True)
        sheet = wb.active
        raw_rows = []
        for row in sheet.iter_rows(values_only=True):
            vals = [_cell_to_str(v) for v in row]
            if any(v != "" for v in vals):
                raw_rows.append(vals)
        wb.close()
        if not raw_rows:
            raise ValueError("The XLSX sheet is empty.")
        col_count = max(len(r) for r in raw_rows)
        headers = [raw_rows[0][i] if i < len(raw_rows[0]) else "" for i in range(col_count)]
        rows = [
            [r[i] if i < len(r) else "" for i in range(col_count)]
            for r in raw_rows[1:]
        ]
        return {"headers": headers, "rows": rows}

    raise ValueError("Unsupported file type. Only .csv and .xlsx files are accepted.")


def parse_docx_table(buffer: bytes) -> dict:
    try:
        with zipfile.ZipFile(io.BytesIO(buffer)) as zf:
            xml_bytes = zf.read("word/document.xml")
    except Exception:
        raise ValueError("No readable student table found in this DOCX file.")

    root = ET.fromstring(xml_bytes)
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    tables = []
    for tbl in root.findall(".//w:tbl", ns):
        parsed_rows = []
        for tr in tbl.findall(".//w:tr", ns):
            cells = []
            for tc in tr.findall(".//w:tc", ns):
                texts = [t.text or "" for t in tc.findall(".//w:t", ns)]
                cells.append(re.sub(r"\s+", " ", "".join(texts)).strip())
            if any(c != "" for c in cells):
                parsed_rows.append(cells)
        if len(parsed_rows) >= 2:
            tables.append(parsed_rows)

    selected = max(tables, key=len) if tables else None
    if not selected:
        # Fallback to delimited paragraphs
        lines = []
        for p in root.findall(".//w:p", ns):
            txt = "".join(t.text or "" for t in p.findall(".//w:t", ns)).strip()
            if txt:
                lines.append(txt)
        for sep in ("\t", "|", ","):
            split_lines = [[c.strip() for c in ln.split(sep)] for ln in lines]
            if len(split_lines) >= 2 and len(split_lines[0]) >= 2:
                selected = split_lines
                break

    if not selected or len(selected) < 2:
        raise ValueError("No readable student table found in this DOCX file.")

    col_count = max(len(r) for r in selected)
    headers = [selected[0][i] if i < len(selected[0]) else "" for i in range(col_count)]
    rows = [
        [r[i] if i < len(r) else "" for i in range(col_count)]
        for r in selected[1:]
        if any(c != "" for c in r)
    ]
    if not rows:
        raise ValueError("The DOCX table has headers but no student rows.")
    return {"headers": headers, "rows": rows}


IGNORED_HEADER_KEYS = {
    "sno", "slno", "srno", "serialno", "serialnumber", "no",
    "branch", "dept", "department", "section", "sec",
    "year", "sem", "semester", "batch", "remarks", "notes", "consent",
}


def map_columns_deterministically(headers: list[str]) -> tuple[dict[int, str], list[int]]:
    mapping: dict[int, str] = {}
    used_fields: set[str] = set()
    unfamiliar_indices: list[int] = []
    for idx, header in enumerate(headers):
        key = _normalize_header_key(header)
        if not key or key in IGNORED_HEADER_KEYS:
            continue
        matched = KNOWN_ALIASES.get(key)
        if matched and matched not in used_fields:
            mapping[idx] = matched
            used_fields.add(matched)
        elif str(header or "").strip() != "":
            unfamiliar_indices.append(idx)
    return mapping, unfamiliar_indices


def detect_roll_column_index(
    headers: list[str], rows: list[list[str]], mapping: dict[int, str], proctor_ranges: list[dict]
) -> int:
    for idx, field in mapping.items():
        if field == "roll_no":
            return int(idx)
    best_idx = -1
    best_score = 0
    for col_idx in range(len(headers)):
        score = 0
        for row in rows[:50]:
            parsed = parse_roll_number(row[col_idx] if col_idx < len(row) else "")
            if parsed["valid"]:
                score += 2 if is_roll_owned_by_ranges(parsed["normalized"], proctor_ranges)["owned"] else 1
        if score > best_score:
            best_score = score
            best_idx = col_idx
    return best_idx


def build_minimized_gemini_payload(
    *, headers: list[str], rows: list[list[str]], mapping: dict[int, str], proctor_ranges: list[dict]
) -> dict:
    roll_idx = detect_roll_column_index(headers, rows, mapping, proctor_ranges)
    if roll_idx < 0:
        return {"headers": list(headers), "sampleRows": []}

    owned_rows = []
    for row in rows:
        raw_roll = row[roll_idx] if roll_idx < len(row) else ""
        if not is_roll_owned_by_ranges(raw_roll, proctor_ranges)["owned"]:
            continue
        masked_row = []
        for col_idx in range(len(headers)):
            raw_cell = row[col_idx] if col_idx < len(row) else ""
            if mapping.get(col_idx) == "parent_phone" or looks_like_phone(raw_cell):
                masked_row.append(mask_phone(raw_cell) if raw_cell else "")
            else:
                masked_row.append(raw_cell)
        owned_rows.append(masked_row)
        if len(owned_rows) >= 3:
            break

    return {"headers": list(headers), "sampleRows": owned_rows}


def resolve_column_mappings(
    *,
    headers: list[str],
    rows: list[list[str]],
    proctor_ranges: list[dict],
    manual_mapping: dict | None = None,
    gemini_options: dict | None = None,
) -> dict:
    gemini_options = gemini_options or {}
    deterministic, unfamiliar_indices = map_columns_deterministically(headers)
    combined = dict(deterministic)

    if isinstance(manual_mapping, dict):
        valid_keys = {f["key"] for f in STUDENT_FIELDS}
        next_mapping: dict[int, str] = {}
        used: set[str] = set()
        for idx_raw, field in manual_mapping.items():
            try:
                idx = int(idx_raw)
            except (TypeError, ValueError):
                continue
            if 0 <= idx < len(headers) and field in valid_keys and field not in used:
                next_mapping[idx] = field
                used.add(field)
        return {
            "mapping": next_mapping,
            "unfamiliarHeaders": [h for i, h in enumerate(headers) if i not in next_mapping and str(h or "").strip()],
            "geminiUsed": False,
            "geminiStatus": "manual",
            "geminiError": None,
        }

    unfamiliar_headers = [headers[i] for i in unfamiliar_indices]
    gemini_used = False
    gemini_status = "not_needed" if not unfamiliar_headers else "skipped"
    gemini_error = None

    if unfamiliar_headers and gemini_options.get("enable_gemini", True):
        minimized = build_minimized_gemini_payload(
            headers=headers, rows=rows, mapping=combined, proctor_ranges=proctor_ranges
        )
        ai_res = map_unfamiliar_headers_with_gemini(
            headers=minimized["headers"],
            sample_rows=minimized["sampleRows"],
            model=gemini_options.get("model", "gemini-3.8-flash"),
            api_key=gemini_options.get("api_key"),
            generate_fn=gemini_options.get("generate_fn"),
        )
        gemini_used = bool(ai_res.get("ok"))
        gemini_status = ai_res.get("status")
        gemini_error = ai_res.get("error")
        if ai_res.get("ok"):
            used_fields = set(combined.values())
            for idx in unfamiliar_indices:
                header_name = headers[idx]
                suggested = ai_res["mappings"].get(header_name)
                if suggested and suggested not in used_fields:
                    combined[idx] = suggested
                    used_fields.add(suggested)

    remaining_unfamiliar = [
        h for idx, h in enumerate(headers) if idx not in combined and str(h or "").strip()
    ]
    return {
        "mapping": combined,
        "unfamiliarHeaders": remaining_unfamiliar,
        "geminiUsed": gemini_used,
        "geminiStatus": gemini_status,
        "geminiError": gemini_error,
    }


def build_import_preview(
    *,
    rows: list[list[str]],
    mapping: dict[int, str],
    proctor_ranges: list[dict],
    existing_students: list[dict],
    row_meta: list[dict] | None = None,
) -> dict:
    row_meta = row_meta or []
    existing_by_roll = {s["roll_no"]: s for s in existing_students}
    roll_col_idx = next((int(k) for k, v in mapping.items() if v == "roll_no"), -1)

    if roll_col_idx < 0:
        return {
            "missingRollColumn": True,
            "readyRows": [],
            "overwrites": [],
            "duplicates": [],
            "conflicts": [],
            "invalidRolls": [],
            "outOfRangeRows": [],
            "invalidPhones": [],
            "missingStudents": [],
            "imageExtractedRows": [],
            "counts": {
                "totalRows": len(rows),
                "readyToSave": 0,
                "newRecords": 0,
                "overwrites": 0,
                "duplicates": 0,
                "conflicts": 0,
                "invalidRolls": 0,
                "outOfRange": 0,
                "invalidPhones": 0,
                "missingStudents": len(existing_students),
                "imageExtracted": 0,
            },
        }

    seen_rolls: dict[str, dict] = {}
    ready_rows = []
    overwrites = []
    duplicates = []
    conflicts = []
    invalid_rolls = []
    out_of_range_rows = []
    invalid_phones = []
    image_extracted_rows = []
    present_owned_rolls: set[str] = set()

    for index, row in enumerate(rows):
        meta = row_meta[index] if index < len(row_meta) else {}
        row_number = index + 2
        raw_roll = row[roll_col_idx] if roll_col_idx < len(row) else ""
        ownership = is_roll_owned_by_ranges(raw_roll, proctor_ranges)

        if not ownership["valid"]:
            invalid_rolls.append(
                {
                    "rowNumber": row_number,
                    "rawRoll": raw_roll,
                    "sourceFile": meta.get("sourceFile", ""),
                    "reason": ownership["reason"],
                }
            )
            continue

        if not ownership["owned"]:
            out_of_range_rows.append(
                {
                    "rowNumber": row_number,
                    "rollNo": ownership["normalized"],
                    "sourceFile": meta.get("sourceFile", ""),
                    "reason": "Outside your allotted roll ranges (excluded).",
                }
            )
            continue

        record = {f["key"]: "" for f in STUDENT_FIELDS}
        record["roll_no"] = ownership["normalized"]
        for col_idx, field in mapping.items():
            if field == "roll_no":
                continue
            ci = int(col_idx)
            record[field] = str(row[ci] if ci < len(row) else "").strip()

        present_owned_rolls.add(record["roll_no"])

        if record["roll_no"] in seen_rolls:
            first_seen = seen_rolls[record["roll_no"]]
            differing = [
                f["key"]
                for f in STUDENT_FIELDS
                if f["key"] != "roll_no"
                and (first_seen["record"].get(f["key"]) or "") != (record.get(f["key"]) or "")
            ]
            duplicates.append(
                {
                    "rollNo": record["roll_no"],
                    "firstRow": first_seen["rowNumber"],
                    "duplicateRow": row_number,
                    "sourceFile": meta.get("sourceFile", ""),
                    "hasConflictingValues": len(differing) > 0,
                    "differingFields": differing,
                }
            )
            if differing:
                conflicts.append(
                    {
                        "rowNumber": row_number,
                        "rollNo": record["roll_no"],
                        "sourceFile": meta.get("sourceFile", ""),
                        "type": "duplicate_conflict",
                        "message": f"Duplicate row differs on: {', '.join(differing)}",
                    }
                )
            continue

        seen_rolls[record["roll_no"]] = {"rowNumber": row_number, "record": record}

        phone_check = validate_parent_phone(record["parent_phone"])
        phone_warning = None
        if not phone_check["valid"]:
            invalid_phones.append(
                {
                    "rowNumber": row_number,
                    "rollNo": record["roll_no"],
                    "rawPhone": record["parent_phone"],
                    "missing": phone_check["missing"],
                    "reason": phone_check["reason"],
                }
            )
            phone_warning = phone_check["reason"]
            record["parent_phone"] = ""
        else:
            record["parent_phone"] = phone_check["normalized"]

        if meta.get("fromImage"):
            summary_parts = [
                f"{f['label']}: {mask_phone(record[f['key']]) if f['key'] == 'parent_phone' else record[f['key']]}"
                for f in STUDENT_FIELDS
                if f["key"] != "roll_no" and record[f["key"]]
            ]
            image_extracted_rows.append(
                {
                    "rowNumber": row_number,
                    "rollNo": record["roll_no"],
                    "studentName": record["name"] or "",
                    "sourceFile": meta.get("sourceFile", ""),
                    "uncertainFields": list(meta.get("uncertainFields") or []),
                    "summary": ", ".join(summary_parts),
                }
            )

        existing = existing_by_roll.get(record["roll_no"])
        if existing:
            changed_fields = []
            for f in STUDENT_FIELDS:
                if f["key"] == "roll_no":
                    continue
                incoming_val = record[f["key"]]
                existing_val = str(existing.get(f["key"]) or "")
                if incoming_val != "" and incoming_val != existing_val:
                    changed_fields.append(
                        {
                            "field": f["key"],
                            "label": f["label"],
                            "oldValue": mask_phone(existing_val) if f["key"] == "parent_phone" else existing_val,
                            "newValue": mask_phone(incoming_val) if f["key"] == "parent_phone" else incoming_val,
                        }
                    )
            if record["name"] and existing.get("name") and record["name"].lower() != existing["name"].lower():
                conflicts.append(
                    {
                        "rowNumber": row_number,
                        "rollNo": record["roll_no"],
                        "sourceFile": meta.get("sourceFile", ""),
                        "type": "name_mismatch",
                        "message": f'Uploaded name "{record["name"]}" differs from saved "{existing["name"]}"',
                    }
                )
            if changed_fields:
                overwrites.append(
                    {
                        "rowNumber": row_number,
                        "rollNo": record["roll_no"],
                        "studentName": record["name"] or existing.get("name", ""),
                        "changedFields": changed_fields,
                    }
                )

        ready_rows.append(
            {
                "rowNumber": row_number,
                "action": "update" if existing else "create",
                "phoneValid": phone_check["valid"],
                "phoneWarning": phone_warning,
                "fromImage": bool(meta.get("fromImage")),
                "sourceFile": meta.get("sourceFile", ""),
                "uncertainFields": list(meta.get("uncertainFields") or []),
                "record": record,
            }
        )

    missing_students = [
        {"rollNo": s["roll_no"], "name": s["name"]}
        for s in existing_students
        if is_roll_owned_by_ranges(s["roll_no"], proctor_ranges)["owned"]
        and s["roll_no"] not in present_owned_rolls
    ]

    return {
        "missingRollColumn": False,
        "readyRows": ready_rows,
        "overwrites": overwrites,
        "duplicates": duplicates,
        "conflicts": conflicts,
        "invalidRolls": invalid_rolls,
        "outOfRangeRows": out_of_range_rows,
        "invalidPhones": invalid_phones,
        "missingStudents": missing_students,
        "imageExtractedRows": image_extracted_rows,
        "counts": {
            "totalRows": len(rows),
            "readyToSave": len(ready_rows),
            "newRecords": sum(1 for r in ready_rows if r["action"] == "create"),
            "overwrites": len(overwrites),
            "duplicates": len(duplicates),
            "conflicts": len(conflicts),
            "invalidRolls": len(invalid_rolls),
            "outOfRange": len(out_of_range_rows),
            "invalidPhones": len(invalid_phones),
            "missingStudents": len(missing_students),
            "imageExtracted": len(image_extracted_rows),
        },
    }
