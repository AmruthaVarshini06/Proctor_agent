import hashlib
import hmac
import io
import json
import zipfile
import pytest
from fastapi.testclient import TestClient

from backend.config import load_config
from backend.db import init_database
from backend.lib.draft_validator import validate_draft_template, validate_poll_draft, verify_translation_placeholders
from backend.lib.roll_numbers import is_roll_owned_by_ranges, parse_roll_number, parse_roll_range
from backend.main import create_app


def make_test_client(*, dry_run: bool = True, whatsapp_provider: str = "meta", extra_config: dict | None = None, whatsapp_options: dict | None = None, gemini_options: dict | None = None, agent_options: dict | None = None, translate_options: dict | None = None):
    cfg = load_config(
        {
            "db_path": ":memory:",
            "jwt_secret": "test-secret-key-1234567890",
            "dry_run": dry_run,
            "whatsapp_provider": whatsapp_provider,
            **(extra_config or {}),
        }
    )
    db = init_database(":memory:")
    app = create_app(
        db=db,
        config=cfg,
        gemini_options=gemini_options,
        agent_options=agent_options,
        translate_options=translate_options,
        whatsapp_options=whatsapp_options,
    )
    return TestClient(app), db, cfg


def register_proctor(client: TestClient, name: str, email: str, department: str) -> str:
    res = client.post(
        "/api/auth/register",
        json={"name": name, "email": email, "password": "Password123!", "department": department},
    )
    assert res.status_code == 201, res.text
    return res.json()["token"]


def test_roll_numbers_and_validators():
    assert parse_roll_number(" 24b11it001 ")["normalized"] == "24B11IT001"
    assert parse_roll_number("24B21IT049")["valid"]
    assert parse_roll_number("25B11CS010")["valid"]
    assert parse_roll_number("26B21EC005")["valid"]
    assert parse_roll_number("27B11IT001")["valid"]
    assert parse_roll_number("30B21CS015")["valid"]
    assert not parse_roll_number("23B11IT001")["valid"]
    assert not parse_roll_number("24B31IT001")["valid"]
    assert not parse_roll_number("BADROLL99")["valid"]
    assert not parse_roll_range("24B11IT010", "24B11IT001")["valid"]
    assert is_roll_owned_by_ranges("24B11IT005", [{"prefix": "24B11IT", "start_serial": 1, "end_serial": 10}])["owned"]
    assert not is_roll_owned_by_ranges("24B11CS005", [{"prefix": "24B11IT", "start_serial": 1, "end_serial": 10}])["owned"]

    assert not validate_draft_template("Hello {unknown_tag}", [])["valid"]
    assert not validate_draft_template("Call +919876543210 now", [])["valid"]
    assert not validate_draft_template("Update for 24B11IT001", [])["valid"]
    assert not validate_draft_template("Hello Aarav Sharma", [{"name": "Aarav Sharma"}])["valid"]
    assert validate_draft_template("Update for {student_name} ({roll_no}): {mid2_marks}", [{"name": "Aarav Sharma"}])["valid"]

    assert not verify_translation_placeholders("Marks for {student_name}", "మార్కులు")["valid"]
    assert verify_translation_placeholders("Marks for {student_name}", "{student_name} మార్కులు")["valid"]
    assert not validate_poll_draft("Slot?", ["Option longer than twenty chars"])["valid"]
    assert validate_poll_draft("Preferred slot?", ["10:00 AM", "2:00 PM"])["valid"]


def test_proctor_isolation_and_range_change_cancels_drafts():
    client, _db, _cfg = make_test_client()
    # Non-@adityauniversity.in emails must be blocked
    bad_reg = client.post(
        "/api/auth/register",
        json={"name": "Outsider", "email": "outsider@gmail.com", "password": "Password123!", "department": "IT"},
    )
    assert bad_reg.status_code == 400
    bad_login = client.post(
        "/api/auth/login",
        json={"email": "outsider@gmail.com", "password": "Password123!"},
    )
    assert bad_login.status_code == 403

    t1 = register_proctor(client, "Dr. One", "one@adityauniversity.in", "IT")
    t2 = register_proctor(client, "Dr. Two", "two@adityauniversity.in", "CS")

    r = client.post("/api/proctor/ranges", headers={"Authorization": f"Bearer {t1}"}, json={"startRoll": "24B11IT001", "endRoll": "24B11IT010"})
    assert r.status_code == 201

    d = client.post(
        "/api/drafts/messages",
        headers={"Authorization": f"Bearer {t1}"},
        json={"title": "Test", "templateText": "Marks for {student_name}: {mid2_marks}"},
    )
    assert d.status_code == 201

    # Proctor 2 cannot see Proctor 1's drafts
    d2 = client.get("/api/drafts", headers={"Authorization": f"Bearer {t2}"})
    assert len(d2.json()["messages"]) == 0

    # Adding another range cancels Proctor 1's unsent draft
    r2 = client.post("/api/proctor/ranges", headers={"Authorization": f"Bearer {t1}"}, json={"startRoll": "24B11IT020", "endRoll": "24B11IT030"})
    assert r2.json()["cancelledDrafts"] == 1


def test_import_assistant_and_csv_zip_preview_confirm():
    client, _db, _cfg = make_test_client()
    t1 = register_proctor(client, "Dr. One", "one@adityauniversity.in", "IT")
    client.post("/api/proctor/ranges", headers={"Authorization": f"Bearer {t1}"}, json={"startRoll": "24B11IT001", "endRoll": "24B11IT010"})

    # Test Import AI Assistant deterministic matching
    ares = client.post(
        "/api/import/assistant",
        headers={"Authorization": f"Bearer {t1}"},
        json={"instruction": "Take only student name, attendance, and mid-2 marks"},
    )
    assert ares.status_code == 200
    selected = ares.json()["selectedFields"]
    assert "roll_no" in selected and "name" in selected and "attendance" in selected and "mid2_marks" in selected
    assert "fee_due" not in selected

    csv_bytes = (
        "Roll No,Student Name,Parent Phone,Mid 2,Attendance,Fee Due\n"
        "24B11IT004,Sneha,+919000000104,28/30,92%,5000\n"
        "24B11CS009,Other,+919000000299,20/30,80%,0\n"
        "BADROLL99,Bad,+919000000199,15/30,65%,0\n"
    ).encode("utf-8")

    prev = client.post(
        "/api/import/preview",
        headers={"Authorization": f"Bearer {t1}"},
        files={"file": ("students.csv", csv_bytes, "text/csv")},
        data={"selectedFields": json.dumps(selected)},
    )
    assert prev.status_code == 200, prev.text
    pdata = prev.json()
    assert pdata["counts"]["readyToSave"] == 1
    assert pdata["counts"]["outOfRange"] == 1
    assert pdata["counts"]["invalidRolls"] == 1
    # Filtered field fee_due must be blank
    assert pdata["readyRows"][0]["record"]["fee_due"] == ""
    assert pdata["readyRows"][0]["record"]["attendance"] == "92%"

    # Confirm save
    conf = client.post(
        "/api/import/confirm",
        headers={"Authorization": f"Bearer {t1}"},
        json={"rows": [pdata["readyRows"][0]["record"]], "consentConfirmed": True},
    )
    assert conf.status_code == 200
    assert conf.json()["created"] == 1

    # Test ZIP unpacking with zip-slip blocked
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w") as zf:
        zf.writestr("../../evil.csv", "a,b\n1,2\n")
        zf.writestr("valid.csv", csv_bytes)
    zprev = client.post(
        "/api/import/preview",
        headers={"Authorization": f"Bearer {t1}"},
        files={"file": ("batch.zip", zbuf.getvalue(), "application/zip")},
        data={"acknowledgedWholePageUpload": "true"},
    )
    assert zprev.status_code == 200
    assert len(zprev.json()["skippedFiles"]) == 1


def test_dry_run_approval_leak_scanner_and_polls():
    client, _db, _cfg = make_test_client(dry_run=True)
    login = client.post("/api/auth/login", json={"email": "harika@adityauniversity.in", "password": "ProctorPass123!"})
    token = login.json()["token"]

    # Preview draft #1
    prev = client.post("/api/messages/preview", headers={"Authorization": f"Bearer {token}"}, json={"draftId": 1})
    assert prev.status_code == 200
    elig = [r for r in prev.json()["recipients"] if r["eligible"]]
    assert len(elig) == 2  # 24B11IT003 is opted out

    # Inject another student's roll number -> Leak scanner blocks
    leaked_items = [
        {"rollNo": elig[0]["rollNo"], "renderedText": f"{elig[0]['renderedText']} also see {elig[1]['rollNo']}"},
        {"rollNo": elig[1]["rollNo"], "renderedText": elig[1]["renderedText"]},
    ]
    ap_leak = client.post("/api/messages/approve", headers={"Authorization": f"Bearer {token}"}, json={"draftId": 1, "recipients": leaked_items})
    assert ap_leak.status_code == 200
    send_leak = client.post(
        "/api/messages/send",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "draftId": 1,
            "contentHash": ap_leak.json()["contentHash"],
            "dataFingerprint": ap_leak.json()["dataFingerprint"],
            "recipients": leaked_items,
        },
    )
    assert send_leak.status_code == 422

    # Clean approve & idempotent send
    clean_items = [{"rollNo": r["rollNo"], "renderedText": r["renderedText"]} for r in elig]
    ap = client.post("/api/messages/approve", headers={"Authorization": f"Bearer {token}"}, json={"draftId": 1, "recipients": clean_items})
    s1 = client.post(
        "/api/messages/send",
        headers={"Authorization": f"Bearer {token}"},
        json={"draftId": 1, "contentHash": ap.json()["contentHash"], "dataFingerprint": ap.json()["dataFingerprint"], "recipients": clean_items},
    )
    assert s1.status_code == 201
    assert s1.json()["deduplicated"] is False

    s2 = client.post(
        "/api/messages/send",
        headers={"Authorization": f"Bearer {token}"},
        json={"draftId": 1, "contentHash": ap.json()["contentHash"], "dataFingerprint": ap.json()["dataFingerprint"], "recipients": clean_items},
    )
    assert s2.status_code == 200
    assert s2.json()["deduplicated"] is True

    # Poll lifecycle + simulation + CSV export
    pp = client.post("/api/polls/1/preview", headers={"Authorization": f"Bearer {token}"})
    p_elig = [{"rollNo": r["rollNo"]} for r in pp.json()["recipients"] if r["eligible"]]
    pap = client.post("/api/polls/1/approve", headers={"Authorization": f"Bearer {token}"}, json={"recipients": p_elig})
    psend = client.post(
        "/api/polls/1/send",
        headers={"Authorization": f"Bearer {token}"},
        json={"contentHash": pap.json()["contentHash"], "dataFingerprint": pap.json()["dataFingerprint"], "recipients": p_elig},
    )
    assert psend.status_code == 201

    sim1 = client.post("/api/polls/1/simulate-reply", headers={"Authorization": f"Bearer {token}"}, json={"rollNo": "24B11IT001", "optionIndex": 0})
    assert sim1.status_code == 200
    client.post("/api/polls/1/close", headers={"Authorization": f"Bearer {token}"})
    sim2 = client.post("/api/polls/1/simulate-reply", headers={"Authorization": f"Bearer {token}"}, json={"rollNo": "24B11IT002", "optionIndex": 1})
    assert sim2.json()["late"] is True

    csv_res = client.get("/api/polls/1/export.csv", headers={"Authorization": f"Bearer {token}"})
    assert csv_res.status_code == 200
    assert "24B11IT001" in csv_res.text

    note_res = client.post(
        "/api/proctor/students/24B11IT001/notes",
        headers={"Authorization": f"Bearer {token}"},
        json={"noteText": "Counselled student on attendance.", "followUpDate": "2026-12-28"},
    )
    assert note_res.status_code == 201

    sms_wh = client.post(
        "/webhook/sms",
        headers={"X-SMS-Token": _cfg.android_sms_gateway_token} if _cfg.android_sms_gateway_token else {},
        json={"from": "+919000000101", "message": "2"},
    )
    assert sms_wh.status_code == 200
    assert sms_wh.json()["type"] == "poll_reply"

    tl_res = client.get("/api/proctor/students/24B11IT001/timeline", headers={"Authorization": f"Bearer {token}"})
    assert tl_res.status_code == 200
    tl_body = tl_res.json()
    assert tl_body["student"]["roll_no"] == "24B11IT001"
    assert tl_body["summary"]["messagesSent"] == 1
    assert tl_body["summary"]["pollsSent"] == 1
    assert tl_body["summary"]["parentResponses"] == 2
    assert tl_body["summary"]["counsellingNotes"] == 1
    kinds = {ev["kind"] for ev in tl_body["timeline"]}
    assert {"message_sent", "poll_sent", "parent_reply", "counselling_note"}.issubset(kinds)

    clr_res = client.post(
        "/api/proctor/students/clear-attribute",
        headers={"Authorization": f"Bearer {token}"},
        json={"field": "mid1_marks", "rollNo": "24B11IT001"},
    )
    assert clr_res.status_code == 200
    assert clr_res.json()["updated"] == 1


def test_live_android_sms_and_webhook_stop():
    sent_calls = []

    class FakeResp:
        status_code = 200
        text = "OK"

    def fake_post(url, headers=None, json=None, timeout=10.0):
        sent_calls.append({"url": url, "json": json})
        return FakeResp()

    client, db, cfg = make_test_client(
        dry_run=False,
        whatsapp_provider="android_sms",
        extra_config={
            "android_sms_gateway_url": "http://10.0.0.5:8082",
            "whatsapp_app_secret": "app_sec",
            "whatsapp_verify_token": "ver_tok",
        },
        whatsapp_options={"post_fn": fake_post},
    )
    login = client.post("/api/auth/login", json={"email": "harika@adityauniversity.in", "password": "ProctorPass123!"})
    token = login.json()["token"]

    prev = client.post("/api/messages/preview", headers={"Authorization": f"Bearer {token}"}, json={"draftId": 1})
    elig = [{"rollNo": r["rollNo"], "renderedText": r["renderedText"]} for r in prev.json()["recipients"] if r["eligible"]]
    ap = client.post("/api/messages/approve", headers={"Authorization": f"Bearer {token}"}, json={"draftId": 1, "recipients": elig})
    send_res = client.post(
        "/api/messages/send",
        headers={"Authorization": f"Bearer {token}"},
        json={"draftId": 1, "contentHash": ap.json()["contentHash"], "dataFingerprint": ap.json()["dataFingerprint"], "recipients": elig},
    )
    assert send_res.status_code == 201
    assert len(sent_calls) == 2
    assert sent_calls[0]["url"] == "http://10.0.0.5:8082"

    # Webhook STOP opt-out
    wh_payload = json.dumps(
        {
            "entry": [
                {
                    "changes": [
                        {"value": {"messages": [{"id": "wamid.1", "from": "919000000101", "text": {"body": "STOP"}}]}}
                    ]
                }
            ]
        }
    ).encode("utf-8")
    sig = "sha256=" + hmac.new(b"app_sec", wh_payload, hashlib.sha256).hexdigest()
    wh = client.post("/webhook", content=wh_payload, headers={"X-Hub-Signature-256": sig})
    assert wh.status_code == 200
    assert wh.json()["optOutsProcessed"] == 1


def test_send_messages_from_excel_file_with_attribute_filter():
    import openpyxl

    client, _db, _cfg = make_test_client(dry_run=True)
    login = client.post("/api/auth/login", json={"email": "harika@adityauniversity.in", "password": "ProctorPass123!"})
    token = login.json()["token"]

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Roll No", "Student Name", "Mid 2", "Attendance", "Fee Due"])
    ws.append(["24B11IT001", "Aarav Sharma", "29/30", "95%", "9999"])
    ws.append(["24B11IT003", "Karthik Varma", "20/30", "77%", "12000"])
    ws.append(["24B11CS009", "Other Dept", "28/30", "90%", "0"])
    xbuf = io.BytesIO()
    wb.save(xbuf)

    res = client.post(
        "/api/messages/from-file",
        headers={"Authorization": f"Bearer {token}"},
        files={"file": ("mid2.xlsx", xbuf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        data={"instruction": "Send only Mid-2 marks and attendance", "title": "Excel Mid-2 Update"},
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["excludedCount"] == 1  # 24B11CS009 excluded
    assert data["eligibleCount"] == 1  # 24B11IT001 eligible
    assert data["blockedCount"] == 1   # 24B11IT003 opted out

    msg_text = [r for r in data["recipients"] if r["eligible"]][0]["renderedText"]
    assert "29/30" in msg_text
    assert "95%" in msg_text
    assert "9999" not in msg_text


def test_from_file_status_filter_and_proctor_name_collision():
    import openpyxl

    client, _db, _cfg = make_test_client(dry_run=True)
    # Register a proctor whose name matches a student's name
    t = register_proctor(client, "Shaik Akbar Basha", "akbar@adityauniversity.in", "IT")
    client.post("/api/proctor/ranges", headers={"Authorization": f"Bearer {t}"}, json={"startRoll": "24B11IT001", "endRoll": "24B11IT100"})
    client.post(
        "/api/proctor/students",
        headers={"Authorization": f"Bearer {t}"},
        json={"rollNo": "24B11IT094", "name": "Akbar Basha", "parentPhone": "+919000000194", "consentConfirmed": True},
    )
    client.post(
        "/api/proctor/students",
        headers={"Authorization": f"Bearer {t}"},
        json={"rollNo": "24B11IT049", "name": "Varshini", "parentPhone": "+919000000149", "consentConfirmed": True},
    )

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Roll No", "Student Name", "Course Reg Status"])
    ws.append(["24B11IT094", "Akbar Basha", "NO"])
    ws.append(["24B11IT049", "Varshini", "YES"])
    xbuf = io.BytesIO()
    wb.save(xbuf)

    res = client.post(
        "/api/messages/from-file",
        headers={"Authorization": f"Bearer {t}"},
        files={"file": ("course_reg.xlsx", xbuf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        data={"instruction": "Send Course Registration Status whose status is NO", "title": "Course Reg"},
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["eligibleCount"] == 1
    assert data["recipients"][0]["rollNo"] == "24B11IT094"
    assert "NO" in data["recipients"][0]["renderedText"]

    # Also verify sending to Varshini when Akbar Basha is in the roster does NOT false-positive on proctor's own prefix
    wb2 = openpyxl.Workbook()
    ws2 = wb2.active
    ws2.append(["Roll No", "Student Name", "Course Reg Status"])
    ws2.append(["24B11IT049", "Varshini", "NO"])
    xbuf2 = io.BytesIO()
    wb2.save(xbuf2)
    res2 = client.post(
        "/api/messages/from-file",
        headers={"Authorization": f"Bearer {t}"},
        files={"file": ("course_reg2.xlsx", xbuf2.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        data={"instruction": "Send Course Registration Status whose status is NO", "title": "Course Reg 2"},
    )
    assert res2.status_code == 200
    rec2 = [{"rollNo": r["rollNo"], "renderedText": r["renderedText"]} for r in res2.json()["recipients"] if r["eligible"]]
    ap2 = client.post("/api/messages/approve", headers={"Authorization": f"Bearer {t}"}, json={"draftId": res2.json()["draft"]["id"], "recipients": rec2})
    send2 = client.post(
        "/api/messages/send",
        headers={"Authorization": f"Bearer {t}"},
        json={"draftId": res2.json()["draft"]["id"], "contentHash": ap2.json()["contentHash"], "dataFingerprint": ap2.json()["dataFingerprint"], "recipients": rec2},
    )
    assert send2.status_code == 201, send2.text


