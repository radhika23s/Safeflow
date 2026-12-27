"""Preview files, create a review workspace, and grant a manager access."""
from contextlib import closing
import secrets
from threading import BoundedSemaphore

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field, TypeAdapter, ValidationError

import database
import workspaces
from auth import require_roles
from file_risk import populate
from import_files import MAX_BYTES, read_table

router = APIRouter()
reviewer = require_roles("investigator", "manager")
investigator = require_roles("investigator")
_mapping = TypeAdapter(dict[str, dict[str, str]])
_slots = BoundedSemaphore(2)


class Invitation(BaseModel):
    code: str = Field(min_length=1, max_length=128)


def parse(payments: UploadFile = File(...), activity: UploadFile | None = File(None),
          mapping: str = Form("{}"), user=Depends(investigator)):
    try:
        columns = _mapping.validate_json(mapping)
    except ValidationError as exc:
        raise HTTPException(422, "Invalid column mapping.") from exc
    preview, rows, errors = read_table(payments, "payments", columns.get("payments", {}))
    files, events = {"payments": preview}, []
    if activity:
        data, events, issues = read_table(activity, "activity", columns.get("activity", {}))
        files["activity"] = data
        errors.extend(issues)
    return {"files": files, "issues": errors[:12], "issue_count": len(errors)}, rows, events, user


@router.post("/preview")
def preview(batch=Depends(parse)):
    return batch[0]


@router.post("/analyse", status_code=201)
def analyse(request: Request, batch=Depends(parse)):
    public, rows, events, user = batch
    if public["issue_count"]:
        raise HTTPException(422, "Resolve the validation errors before analysis.")
    if not _slots.acquire(blocking=False):
        raise HTTPException(503, "Two imports are running. Please retry shortly.")
    try:
        uri = f"file:review-{secrets.token_hex(16)}?mode=memory&cache=shared"
        db = workspaces.connect(uri)
        try:
            database.init_db(workspace=db)
            summary = populate(db, rows, events, user)
            return workspaces.publish(request, uri, db, summary)
        except Exception:
            db.close()
            raise
    finally:
        _slots.release()


@router.get("/current")
def current(request: Request, user=Depends(reviewer)):
    summary = workspaces.resolve(request).info(request)
    # Investigators may open a case after the initial batch analysis.
    with closing(workspaces.connection(request)) as db:
        cases = {row["transaction_id"]: row["case_id"] for row in db.execute(
            "SELECT case_id, transaction_id FROM cases")}
    summary["rows"] = [{**row, "case_id": cases.get(row["ref"])} for row in summary["rows"]]
    summary["flagged"] = len(cases)
    return summary


@router.delete("/current")
def delete(request: Request, user=Depends(investigator)):
    workspaces.resolve(request, owner=True)
    workspaces.discard(request.headers["x-safeflow-workspace"])
    return {"removed": True}


@router.post("/invite")
def invite(request: Request, user=Depends(investigator)):
    return workspaces.invite(request)


@router.post("/join")
def join(body: Invitation, request: Request, user=Depends(require_roles("manager"))):
    return workspaces.redeem(request, body.code)


class UploadLimit:
    """Bound multipart requests before Starlette opens temporary files."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if (scope["type"] == "http" and scope["method"] == "POST"
                and scope["path"].rstrip("/") in {"/api/imports/preview", "/api/imports/analyse"}):
            from starlette.responses import JSONResponse
            limit = 2 * MAX_BYTES + 65536
            content_length = dict(scope["headers"]).get(b"content-length", b"")
            if not content_length.isdigit() or len(content_length) > 10 or int(content_length) > limit:
                return await JSONResponse({"detail": "Upload files up to 2 MB each."}, 413)(scope, receive, send)
        await self.app(scope, receive, send)
