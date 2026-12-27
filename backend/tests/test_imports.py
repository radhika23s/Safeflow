from io import BytesIO
from pathlib import Path

import pytest
from openpyxl import Workbook
from test_workflow import ok, login, MANAGER

EXAMPLES = Path(__file__).resolve().parents[2] / "frontend" / "public" / "examples"
PAYMENTS = (EXAMPLES / "payments.csv").read_bytes()
ACTIVITY = (EXAMPLES / "activity.csv").read_bytes()


def send(api, headers, payments=PAYMENTS, events=ACTIVITY, action="analyse", **data):
    files = {"payments": ("payments.csv", payments)}
    if events is not None:
        files["activity"] = ("activity.csv", events)
    return api.post(f"/api/imports/{action}", files=files, headers=headers, data=data)


def workspace(api):
    auth = login(api)
    result = send(api, auth)
    assert result.status_code == 201, result.text
    batch = result.json()
    auth["X-SafeFlow-Workspace"] = batch["workspace"]
    return auth, batch


def test_file_review_isolated_and_scoped(api):
    auth, batch = workspace(api)
    assert batch["employee_flags"] == 3
    assert len(batch["rows"]) == 6
    assert not any(r["staff"] for r in batch["rows"] if r["ref"] in ("SF-101", "SF-105"))
    cases = ok(api.get("/api/cases/", headers=auth))
    assert cases["total"] == batch["flagged"]
    case = next(r for r in batch["rows"] if r["ref"] == "SF-104")
    assert "Rapid transfers" in case["signals"]
    assert (case["sender"], case["recipient"], case["channel"]) == ("A-20", "B-23", "IMPS")
    assert next(r for r in batch["rows"] if r["ref"] == "SF-106")["type"] == "PAYMENT"
    path = "/api/cases/" + case["case_id"]
    assert api.get(path, headers=login(api)).status_code == 404
    leaked = {**login(api), "X-SafeFlow-Workspace": batch["workspace"]}
    assert api.get(path, headers=leaked).status_code == 410
    graph = ok(api.get("/api/graph/" + case["case_id"], headers=auth))
    assert graph["insider_alerts"][0]["pattern_type"] == "ACCESS_CHANGE_TRANSFER"
    assert len(graph["activity_timeline"]) == 5
    result = ok(api.post("/api/investigate/" + case["case_id"], headers=auth))
    assert result["reasoning_source"] == "local-template"
    assert result["ml_risk_score"] == case["score"]
    saved = ok(api.get(path, headers=auth))
    assert saved["str_draft"]
    assert saved["signals"] == case["signals"]
    ok(api.delete("/api/imports/current", headers=auth))
    assert api.get(path, headers=auth).status_code == 410


def test_approval_requires_session_invite(api):
    auth, batch = workspace(api)
    manager = login(api, MANAGER)
    assert send(api, manager).status_code == 403
    assert send(api, {}).status_code == 401
    path = "/api/cases/" + batch["rows"][0]["case_id"] + "/decision"
    ok(api.post(path, headers=auth, json={"decision": "ESCALATE"}))
    invitation = ok(api.post("/api/imports/invite", headers=auth))
    payload = {"code": invitation["code"]}
    grant = ok(api.post("/api/imports/join", headers=manager, json=payload))
    assert api.post("/api/imports/join", headers=manager, json=payload).status_code == 410
    manager["X-SafeFlow-Workspace"] = grant["workspace"]
    ok(api.post(path, headers=manager, json={"decision": "APPROVE_BLOCK"}))
    assert api.delete("/api/imports/current", headers=manager).status_code == 403
    ok(api.delete("/api/imports/current", headers=auth))


def test_validate_before_writing(api):
    auth = login(api)
    damaged = PAYMENTS.replace(b"1850", b"-11").replace(b"SF-103", b"SF-102")
    preview = ok(send(api, auth, damaged, None, "preview"))
    assert [e["row"] for e in preview["issues"]] == [2, 4]
    assert send(api, auth, damaged).status_code == 422
    assert send(api, auth, b"", None, "preview").status_code == 422
    assert send(api, auth, b"x" * (2 * 1024 * 1024 + 1), None, "preview").status_code == 422


def test_excel_repair_mapping_and_reject_formulas(api):
    auth = login(api)
    book = Workbook()
    sheet = book.active
    sheet.append(["Memo", "Sender", "Recipient", "Amount", "Timestamp"])
    sheet.append(["T-77", "A", "B", 300000, "2026-12-01 11:00"])
    def call(**data):
        buf = BytesIO()
        book.save(buf)
        return api.post("/api/imports/preview", headers=auth, data=data,
                        files={"payments": ("input.xlsx", buf.getvalue())})
    assert ok(call())["issue_count"] == 1
    assert ok(call(mapping='{"payments":{"transaction_id":"Memo"}}'))["issue_count"] == 0
    sheet["D2"] = "=1+2"
    assert call().status_code == 422


def test_pdf_belongs_to_the_import(api):
    auth, batch = workspace(api)
    case_id = batch["rows"][0]["case_id"]
    url = "/api/reports/" + case_id + "/pdf"
    assert api.get(url).status_code == 401
    assert api.get(url, headers=login(api)).status_code == 404
    ok(api.post("/api/investigate/" + case_id, headers=auth))
    pdf = api.get(url, headers=auth)
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF-")
    assert case_id in pdf.headers["content-disposition"]
    assert "no-store" in pdf.headers["cache-control"]
    ok(api.delete("/api/imports/current", headers=auth))


@pytest.mark.parametrize("events", [
    ACTIVITY.replace(b"10:03", b"09:58"),
    ACTIVITY.replace(b"09:59", b"08:59"),
    ACTIVITY.replace(b"EMP-07,A-20,VIEW", b"EMP-17,A-20,VIEW"),
    ACTIVITY.replace(b"EMP-07,A-20,VIEW", b"EMP-07,A-12,VIEW"),
    ACTIVITY.replace(b",no", b",yes"),
])
def test_unrelated_access_does_not_trigger_sequence(api, events):
    auth = login(api)
    result = send(api, auth, events=events)
    assert result.status_code == 201
    assert result.json()["employee_flags"] == 0
    ok(api.delete("/api/imports/current", headers={**auth, "X-SafeFlow-Workspace": result.json()["workspace"]}))


def test_manual_review_of_unflagged_payment(api):
    auth, batch = workspace(api)
    assert not next(r for r in batch["rows"] if r["ref"] == "SF-101")["case_id"]
    path = "/api/investigate/SF-101"
    case = ok(api.post(path, headers=auth))["case_id"]
    assert ok(api.post(path, headers=auth))["case_id"] == case
    updated = ok(api.get("/api/imports/current", headers=auth))
    assert updated["flagged"] == batch["flagged"] + 1
    assert next(r for r in updated["rows"] if r["ref"] == "SF-101")["case_id"] == case
    assert "Manual review" in ok(api.get("/api/cases/" + case, headers=auth))["signals"]
    ok(api.delete("/api/imports/current", headers=auth))


def test_readiness_requires_file_model(api, monkeypatch):
    from state import app_state
    assert api.get("/ready").status_code == 200
    monkeypatch.setattr(app_state, "import_model", None)
    assert api.get("/ready").status_code == 503
    assert send(api, login(api)).status_code == 503


def test_full_file_limit_and_wider_review(api):
    auth = login(api)
    header = b"Reference,Sender,Recipient,Amount,Timestamp,Type\n"
    rows = [f"T-{i},A-{i},B-{i},42500,2026-10-12 10:08,TRANSFER\n".encode() for i in range(1001)]
    assert send(api, auth, header + b"".join(rows), None, "preview").status_code == 422
    response = send(api, auth, header + b"".join(rows[:1000]), None)
    assert response.status_code == 201
    batch = response.json()
    assert len(batch["rows"]) == 1000
    assert batch["review_cutoff"] < batch["transfer_cutoff"] < 50
    row = batch["rows"][0]
    assert row["signals"] == ["Wider review"] and not row["case_id"]
    auth["X-SafeFlow-Workspace"] = batch["workspace"]
    case = ok(api.post("/api/investigate/" + row["ref"], headers=auth))
    saved = ok(api.get("/api/cases/" + case["case_id"], headers=auth))
    assert "Wider review" in saved["signals"] and saved["ml_risk_score"] == row["score"]
    ok(api.delete("/api/imports/current", headers=auth))
