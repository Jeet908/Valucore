from __future__ import annotations

import asyncio
import json
import logging
import os
from src.runtime_config import is_production
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, RedirectResponse
from starlette.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from src.cli import SUPPORTED_EXTS
from src.engine.assumption_overrides import AssumptionError, parse_overrides, to_payload
from src.ingestion.units import chosen_units
from src.storage import object_store
from src.workers.celery_app import celery_app
from src.workers.tasks import JOB_ERROR_GUIDANCE, generate_pack_task, live_scrape_task

from . import database
from .progress_bus import subscribe_job_progress
from .report_fingerprints import record_report_bytes
from .database import (
    DATA_DIR,
    AuditArtifact,
    AuditLedgerEntry,
    Job,
    User,
    find_audit_entry_by_hash,
    get_audit_ledger_entry,
    get_db,
    get_tenant_job,
    init_database,
    list_tenant_jobs,
    record_api_usage,
    utc_now,
)
from .dependencies import AuthContext, get_verified_user, optional_audit_auth, require_model_write, require_scope
from .plans import account_summary, effective_plan, has_plan_feature, require_plan_feature, reserve_job
from .security import _secure_cookies, check_csrf
from .firm import validate_folder_for_upload
from .report_purposes import get_purpose
from .word_report import DOCX_MEDIA_TYPE, build_word_report, report_filename

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1", tags=["valuation"])
MAX_UPLOAD_BYTES = int(os.environ.get("MAX_UPLOAD_BYTES", str(25 * 1024 * 1024)))
JOB_RETENTION_HOURS = int(os.environ.get("JOB_RETENTION_HOURS", "24"))
# Reading a long PDF takes many seconds. It has threads of its own, so that nobody else on the site waits for it, and only
# two, so that many files sent at once cannot take up the whole server.
_FILE_CHECKS = ThreadPoolExecutor(max_workers=2, thread_name_prefix="file-check")
FILE_DETAILS = {
    "dashboard_html": ("text/html; charset=utf-8", False),
    "investment_memo_md": ("text/markdown; charset=utf-8", True),
    "audit_certificate_json": ("application/json", True),
    "valuation_output_json": ("application/json", True),
    "engine_model_xlsx": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", True),
    "zip_pack": ("application/zip", True),
    "xlsx_model": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", True),
    "pdf_tearsheet": ("application/pdf", True),
    "pptx_pitchbook": ("application/vnd.openxmlformats-officedocument.presentationml.presentation", True),
}


class LiveScrapeRequest(BaseModel):
    domain: str | None = Field(default="Any Random Domain", max_length=120)
    ticker: str | None = Field(default=None, max_length=32)
    entity_id: str | None = Field(default=None, max_length=64)
    market: str = Field(default="random", pattern="^(india|us|global|random)$")


def _job_workspace(user_id: str, job_id: str) -> Path:
    return DATA_DIR / "accounts" / user_id / "jobs" / job_id


def purge_expired_job_workspaces(retention_hours: int | None = None) -> dict[str, int]:
    """Delete tenant job workspaces older than retention_hours (default 24h) from DATA_DIR."""
    hours = JOB_RETENTION_HOURS if retention_hours is None else retention_hours
    if hours <= 0:
        return {"purged_workspaces": 0, "purged_bytes": 0}

    import tempfile

    candidate_dirs: list[Path] = []
    accounts_root = DATA_DIR / "accounts"
    if accounts_root.exists():
        candidate_dirs.extend(p for p in accounts_root.glob("*/jobs/*") if p.is_dir())
    tmp_root = Path(tempfile.gettempdir())
    if tmp_root.exists():
        candidate_dirs.extend(p for p in tmp_root.glob("ml_job_*") if p.is_dir())
        candidate_dirs.extend(p for p in tmp_root.glob("ml_upload_*") if p.is_dir())

    if not candidate_dirs:
        return {"purged_workspaces": 0, "purged_bytes": 0}

    cutoff = time.time() - (hours * 3600)
    purged_workspaces = 0
    purged_bytes = 0

    for job_dir in candidate_dirs:
        try:
            latest_mtime = job_dir.stat().st_mtime
            total_size = 0
            for child in job_dir.rglob("*"):
                try:
                    st = child.stat()
                    if st.st_mtime > latest_mtime:
                        latest_mtime = st.st_mtime
                    if child.is_file():
                        total_size += st.st_size
                except OSError:
                    continue
            if latest_mtime < cutoff:
                shutil.rmtree(job_dir)
                purged_workspaces += 1
                purged_bytes += total_size
        except OSError as exc:
            logger.warning("Failed to inspect/purge expired workspace %s: %s", job_dir, exc)

    if purged_workspaces > 0:
        logger.info(
            "TTL Auto-Purge: removed %d expired job workspace(s) (%.2f MB) older than %dh.",
            purged_workspaces,
            purged_bytes / (1024 * 1024),
            hours,
        )
    return {"purged_workspaces": purged_workspaces, "purged_bytes": purged_bytes}


def _update_job(job_id: str, *, status: str, result: dict[str, Any] | None = None, error_code: str | None = None) -> None:
    init_database()
    with database.SessionLocal() as db:
        # Locked so overlapping completions can't leave the status and the metered unit disagreeing.
        job = db.get(Job, job_id, with_for_update=True)
        if job is None:
            logger.error("Background valuation job %s disappeared from storage.", job_id)
            return
        job.status = status
        job.updated_at = utc_now()
        job.error_code = error_code
        job.result_json = json.dumps(result) if result is not None else None
        database.settle_run_usage(db, [job_id], status)
        db.commit()


def _run_live_job_fallback(
    job_id: str,
    user_id: str,
    domain: str | None,
    market: str,
    ticker: str | None = None,
    entity_id: str | None = None,
) -> None:
    """Fallback in-process execution when Celery is not active."""
    try:
        if hasattr(live_scrape_task, "apply"):
            live_scrape_task.apply(args=[job_id, user_id, domain, market, ticker, entity_id])
        else:
            live_scrape_task(None, job_id, user_id, domain, market, ticker=ticker, entity_id=entity_id)
    except Exception as exc:
        logger.exception("Fallback live valuation job failed for %s: %s", job_id, exc)
        _update_job(job_id, status="failed", error_code="execution_failed")


def _run_upload_job_fallback(
    job_id: str,
    user_id: str,
    input_path: str,
    assumption_overrides: list | None = None,
    chosen: dict[str, str] | None = None,
) -> None:
    """Fallback in-process execution for file uploads when Celery is not active."""
    try:
        if hasattr(generate_pack_task, "apply"):
            generate_pack_task.apply(args=[job_id, user_id, input_path, assumption_overrides, chosen])
        else:
            generate_pack_task(None, job_id, user_id, input_path, assumption_overrides, chosen)
    except Exception as exc:
        logger.exception("Fallback upload valuation job failed for %s: %s", job_id, exc)
        _update_job(job_id, status="failed", error_code="execution_failed")


@router.post("/model/live-scrape", status_code=202)
def live_scrape(
    payload: LiveScrapeRequest,
    request: Request,
    response: Response,
    background_tasks: BackgroundTasks,
    auth: AuthContext = Depends(require_model_write),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    try:
        check_csrf(request)
        user = auth.user
        job_id = str(uuid4())
        workspace = _job_workspace(user.id, job_id)
        job = reserve_job(db, user, "live_scrape", workspace, job_id=job_id)
        if auth.auth_type == "guest":
            try:
                request.session["guest_run_used"] = True
            except Exception:
                logger.warning("Could not mark guest run in session; cookie flag still applied.", exc_info=True)
            response.set_cookie(
                "marketlens_guest_run",
                "1",
                max_age=30 * 86400,
                httponly=True,
                secure=_secure_cookies(),
                samesite="lax",
            )
        try:
            workspace.mkdir(parents=True, exist_ok=True)
        except OSError:
            logger.warning("Could not allocate primary workspace for job %s; using temporary fallback.", job.id)
            import tempfile
            workspace = Path(tempfile.mkdtemp(prefix=f"ml_job_{job.id}_"))
            job.workspace_path = str(workspace.resolve())
            db.commit()

        # Record API usage event for metering (non-fatal)
        try:
            record_api_usage(
                db,
                tenant_id=auth.tenant_id,
                endpoint="/api/v1/model/live-scrape",
                http_status=202,
                api_key_id=getattr(auth.api_key, "id", None),
                job_id=job.id,
                compute_ms=5.0,
                billable_units=1,
            )
        except Exception as exc:
            logger.warning("Non-fatal: could not record API usage event (%s)", exc)
            try:
                db.rollback()
            except Exception:
                logger.exception("Database rollback failed after usage-event error.")

        # Celery dispatch with non-blocking fallback
        use_celery = (
            bool(os.environ.get("USE_CELERY_WORKERS"))
            and bool(os.environ.get("REDIS_URL"))
            and celery_app is not None
        )
        if use_celery:
            try:
                live_scrape_task.apply_async(
                    args=[job.id, user.id, payload.domain, payload.market, payload.ticker, payload.entity_id],
                    queue="valuation_heavy",
                )
            except Exception as exc:
                logger.warning("Failed to enqueue live_scrape_task via Celery (%s); falling back to background thread.", exc)
                background_tasks.add_task(_run_live_job_fallback, job.id, user.id, payload.domain, payload.market, payload.ticker, payload.entity_id)
        else:
            background_tasks.add_task(_run_live_job_fallback, job.id, user.id, payload.domain, payload.market, payload.ticker, payload.entity_id)

        return {"job_id": job.id, "status": job.status}
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Live valuation endpoint failed: %s", exc)
        try:
            db.rollback()
        except Exception:
            logger.exception("Database rollback failed after valuation error.")
        _is_prod = is_production()
        raise HTTPException(
            status_code=500,
            detail="Valuation pipeline initialization error." if _is_prod else f"Valuation pipeline initialization error: {exc}",
        )


@router.post("/model/inspect-upload")
async def inspect_upload(
    file: UploadFile = File(...),
):
    """
    Zero-quota pre-flight upload inspector: detects accounting standard, currency,
    periods, and CoA mapping report before running a full valuation job.
    """
    import tempfile

    filename = Path(file.filename or "upload").name
    extension = Path(filename).suffix.lower()
    if extension not in SUPPORTED_EXTS:
        raise HTTPException(status_code=415, detail="Upload an XLSX, XLS, CSV, JSON, or PDF financial file.")

    with tempfile.NamedTemporaryFile(suffix=extension, delete=False) as tmp:
        total_bytes = 0
        try:
            while chunk := await file.read(1024 * 1024):
                total_bytes += len(chunk)
                if total_bytes > MAX_UPLOAD_BYTES:
                    raise HTTPException(status_code=413, detail="File exceeds the 25 MB upload limit.")
                tmp.write(chunk)
        finally:
            await file.close()
        tmp_path = Path(tmp.name)

    if total_bytes == 0:
        tmp_path.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail="Uploaded file is empty (0 bytes).")

    try:
        from src.ingestion.ingester import UniversalIngester

        norm = await asyncio.get_running_loop().run_in_executor(_FILE_CHECKS, UniversalIngester().ingest_file, str(tmp_path))
        has_rev = any(v is not None for v in getattr(norm, "revenue", []))
        has_assets = any(v is not None for v in getattr(norm, "total_assets", []))
        if not has_rev and not has_assets:
            raise HTTPException(
                status_code=422,
                detail="Could not detect Revenue or Total Assets in the uploaded file.",
            )
        return {
            "status": "ok",
            "filename": filename,
            "standard": norm.standard,
            "currency": norm.currency,
            "unit": norm.unit,
            "periods": norm.periods,
            "coa_mapping_report": norm.coa_mapping_report,
            "summary": {
                "latest_revenue": next((v for v in reversed(norm.revenue) if v is not None), None),
                "latest_total_assets": next((v for v in reversed(norm.total_assets) if v is not None), None),
                "latest_pat": next((v for v in reversed(norm.pat) if v is not None), None),
            },
        }
    except HTTPException:
        raise
    except Exception as exc:
        _is_prod = is_production()
        raise HTTPException(
            status_code=422,
            detail="Pre-flight inspection failed. Verify the file format and statement structure." if _is_prod else f"Pre-flight inspection failed: {exc}",
        )
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass


@router.post("/model/generate-pack", status_code=202)
async def generate_pack(
    request: Request,
    response: Response,
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    assumptions: str | None = Form(None, max_length=8000),
    client_folder_id: str | None = Form(None, max_length=36),
    unit: str | None = Form(None, max_length=40),
    currency: str | None = Form(None, max_length=40),
    auth: AuthContext = Depends(require_model_write),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    try:
        check_csrf(request)
        user = auth.user
        try:
            overrides_payload = to_payload(parse_overrides(assumptions)) or None
        except AssumptionError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        try:
            chosen = chosen_units(unit, currency)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        filename = Path(file.filename or "upload").name
        extension = Path(filename).suffix.lower()
        if extension not in SUPPORTED_EXTS:
            raise HTTPException(status_code=415, detail="Upload an XLSX, XLS, CSV, JSON, or PDF financial file.")

        job_id = str(uuid4())
        workspace = _job_workspace(user.id, job_id)
        folder_id = validate_folder_for_upload(db, client_folder_id, auth.tenant_id) if auth.auth_type != "guest" else None
        job = reserve_job(db, user, "file_upload", workspace, job_id=job_id)
        job.input_name = filename
        job.client_folder_id = folder_id
        db.commit()
        if auth.auth_type == "guest":
            try:
                request.session["guest_run_used"] = True
            except Exception:
                logger.warning("Could not mark guest run in session; cookie flag still applied.", exc_info=True)
            response.set_cookie(
                "marketlens_guest_run",
                "1",
                max_age=30 * 86400,
                httponly=True,
                secure=_secure_cookies(),
                samesite="lax",
            )
        try:
            workspace.mkdir(parents=True, exist_ok=True)
        except OSError:
            logger.warning("Could not allocate private workspace for uploaded job %s; using temp fallback.", job.id)
            import tempfile
            workspace = Path(tempfile.mkdtemp(prefix=f"ml_upload_{job.id}_"))
            job.workspace_path = str(workspace.resolve())
            db.commit()

        # Record API usage event for metering (non-fatal)
        try:
            record_api_usage(
                db,
                tenant_id=auth.tenant_id,
                endpoint="/api/v1/model/generate-pack",
                http_status=202,
                api_key_id=getattr(auth.api_key, "id", None),
                job_id=job.id,
                compute_ms=10.0,
                billable_units=1,
            )
        except Exception as exc:
            logger.warning("Non-fatal: could not record API usage event (%s)", exc)
            try:
                db.rollback()
            except Exception:
                logger.exception("Database rollback failed after usage-event error.")

        input_path = workspace / "client_inbox" / f"source{extension}"
        input_path.parent.mkdir(parents=True, exist_ok=True)
        size = 0
        try:
            with input_path.open("wb") as target:
                while chunk := await file.read(1024 * 1024):
                    size += len(chunk)
                    if size > MAX_UPLOAD_BYTES:
                        input_path.unlink(missing_ok=True)
                        max_mb = MAX_UPLOAD_BYTES / (1024 * 1024)
                        _update_job(job.id, status="failed", error_code="upload_too_large")
                        raise HTTPException(status_code=413, detail=f"File is larger than the {max_mb:g} MB upload limit.")
                    target.write(chunk)
            if size == 0:
                input_path.unlink(missing_ok=True)
                _update_job(job.id, status="failed", error_code="empty_upload")
                raise HTTPException(status_code=400, detail="Uploaded file is empty (0 bytes). Please upload a populated financial statement.")
        except OSError:
            logger.exception("Could not save an uploaded file for job %s.", job.id)
            input_path.unlink(missing_ok=True)
            _update_job(job.id, status="failed", error_code="upload_write_failed")
            raise HTTPException(status_code=500, detail="The uploaded file could not be stored.")
        finally:
            await file.close()

        use_celery = (
            bool(os.environ.get("USE_CELERY_WORKERS"))
            and bool(os.environ.get("REDIS_URL"))
            and celery_app is not None
        )
        if use_celery:
            try:
                generate_pack_task.apply_async(
                    args=[job.id, user.id, str(input_path), overrides_payload, chosen],
                    queue="valuation_heavy",
                )
            except Exception as exc:
                logger.warning("Failed to enqueue generate_pack_task via Celery (%s); falling back to background thread.", exc)
                background_tasks.add_task(_run_upload_job_fallback, job.id, user.id, str(input_path), overrides_payload, chosen)
        else:
            background_tasks.add_task(_run_upload_job_fallback, job.id, user.id, str(input_path), overrides_payload, chosen)

        return {"job_id": job.id, "status": job.status}
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Upload valuation endpoint failed: %s", exc)
        try:
            db.rollback()
        except Exception:
            logger.exception("Database rollback failed after valuation error.")
        raise HTTPException(status_code=500, detail="Upload valuation pipeline initialization error.")


def _offered_files(result: dict[str, Any], plan_key: str) -> dict[str, str]:
    """Links to the files this plan may download. The page hides a button that has no link."""
    with_pack = has_plan_feature(plan_key, "zip_packs")
    return {key: link for key, link in (result.get("files") or {}).items() if with_pack or key != "zip_pack"}


@router.get("/jobs/{job_id}")
def get_job(
    job_id: str,
    auth: AuthContext = Depends(require_scope("model:read", allow_guest=True)),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    user = auth.user
    tenant_id = auth.tenant_id
    job = get_tenant_job(db, job_id, tenant_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Valuation job not found.")

    result = json.loads(job.result_json) if job.result_json else None
    if result and job.status == "succeeded":
        result.pop("_private_files", None)
        result.pop("_s3_keys", None)
        result["account"] = account_summary(db, user)
        result["files"] = _offered_files(result, effective_plan(db, user.id)[0])

    _ERROR_GUIDANCE = {
        **JOB_ERROR_GUIDANCE,
        "empty_upload": "The uploaded file was empty (0 bytes). Your monthly usage was not charged.",
        "upload_too_large": "The uploaded file exceeded the 25 MB limit. Your monthly usage was not charged.",
        "upload_validation_failed": "Could not detect valid financial statements (Revenue or Total Assets) in the uploaded file. Your monthly usage was not charged. Please download our .xlsx/.csv/.json template and retry.",
    }
    return {
        "job_id": job.id,
        "status": job.status,
        "error": (
            _ERROR_GUIDANCE.get(
                getattr(job, "error_code", None) or "",
                "The valuation could not be completed. Your monthly usage was not charged. Please try again.",
            )
            if job.status == "failed"
            else None
        ),
        "result": result,
    }


@router.get("/jobs/{job_id}/stream")
async def stream_job_progress(
    job_id: str,
    request: Request,
    auth: AuthContext = Depends(require_scope("model:read", allow_guest=True)),
    db: Session = Depends(get_db),
):
    """
    Real-time Server-Sent Events (SSE) progress pipeline for valuation jobs.
    Streams computational telemetry milestones (15%, 32%, 50%, 70%, 88%, 96%, 100%)
    with 15-second heartbeats and proxy-buffering disabling headers.
    """
    user = auth.user
    tenant_id = auth.tenant_id
    job = get_tenant_job(db, job_id, tenant_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Valuation job not found.")

    headers = {
        "Cache-Control": "no-cache",
        "Connection": "keep-alive",
        "X-Accel-Buffering": "no",
    }
    generator = subscribe_job_progress(job_id, request=request)
    return StreamingResponse(generator, media_type="text/event-stream", headers=headers)


@router.get("/jobs")
def list_jobs(
    limit: int = Query(default=20, ge=1, le=50),
    folder_id: str | None = Query(default=None, max_length=36),
    auth: AuthContext = Depends(require_scope("model:read", allow_guest=True)),
    db: Session = Depends(get_db),
) -> dict[str, list[dict[str, object]]]:
    tenant_id = auth.tenant_id
    recent_jobs = list_tenant_jobs(db, tenant_id, limit=limit, folder_id=folder_id)
    plan_key, _ = effective_plan(db, auth.user.id)
    items: list[dict[str, object]] = []
    for job in recent_jobs:
        result = json.loads(job.result_json) if job.result_json else {}
        result.pop("_private_files", None)
        result.pop("_s3_keys", None)
        items.append(
            {
                "job_id": job.id,
                "kind": job.kind,
                "status": job.status,
                "created_at": job.created_at.isoformat(),
                "company": (result.get("company") or {}).get("name"),
                "folder_id": job.client_folder_id,
                "files": _offered_files(result, plan_key),
            }
        )
    return {"jobs": items}


def _remove_local_path(path_text: str | None) -> bool:
    """Remove a file or folder inside DATA_DIR. Paths outside it are left alone. True if gone."""
    if not path_text:
        return True
    data_root = DATA_DIR.resolve()
    try:
        resolved = Path(path_text).resolve()
        if resolved == data_root or not resolved.is_relative_to(data_root):
            return True
        if resolved.is_dir():
            shutil.rmtree(resolved)
        elif resolved.exists():
            resolved.unlink()
        return True
    except OSError as exc:
        logger.warning("Could not remove %s: %s", resolved, exc)
        return False


def _job_object_keys(db: Session, job: Job, result: dict[str, Any]) -> set[str]:
    """Stored-object keys of a job: from its result and from its audit artifacts (ERP syncs)."""
    prefix = f"tenants/{job.tenant_id}/jobs/{job.id}/"
    keys = {key for key in (result.get("_s3_keys") or {}).values() if isinstance(key, str)}
    artifacts = db.query(AuditArtifact).filter(AuditArtifact.job_id == job.id).all()
    keys.update(a.s3_key for a in artifacts if a.s3_key)
    return {key for key in keys if key.startswith(prefix)}


def _erase_job_files(db: Session, job: Job, result: dict[str, Any]) -> bool:
    """Remove a job's report files: local copies and stored objects. True only if all are gone.

    Safe to repeat: files already removed by an earlier attempt count as gone.
    """
    local_paths = [job.workspace_path]
    local_paths += [a.local_path for a in db.query(AuditArtifact).filter(AuditArtifact.job_id == job.id).all()]
    erased = all([_remove_local_path(path) for path in local_paths])

    object_keys = _job_object_keys(db, job, result)
    if object_keys and not object_store.is_s3_configured():
        logger.warning("Job %s has stored objects but object storage is not configured.", job.id)
        return False
    return all([object_store.delete_file(key) for key in object_keys]) and erased


@router.delete("/jobs/{job_id}")
def delete_job(
    job_id: str,
    request: Request,
    auth: AuthContext = Depends(require_model_write),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Delete a valuation from history and erase its results and report files.

    The row is kept, marked deleted, so the month's usage still counts it and its
    SHA-256 audit ledger entry still verifies certificates already handed out.
    """
    check_csrf(request)
    if auth.auth_type == "guest":
        raise HTTPException(status_code=403, detail="Sign in to delete valuations.")
    job = get_tenant_job(db, job_id, auth.tenant_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Valuation job not found.")
    if job.user_id != auth.user.id and job.tenant_id != auth.user.id:
        raise HTTPException(status_code=403, detail="Only the person who ran it or the firm owner can delete it.")
    if job.status in ("pending", "running"):
        raise HTTPException(status_code=409, detail="This valuation is still running. Delete it once it finishes.")

    result = json.loads(job.result_json) if job.result_json else {}
    if not _erase_job_files(db, job, result):
        # Nothing is marked deleted, so the user can simply try again.
        raise HTTPException(status_code=503, detail="Could not erase all report files. Please try again.")
    job.result_json = None
    job.input_name = None
    job.client_folder_id = None
    job.deleted_at = utc_now()
    db.commit()
    return {"job_id": job.id, "deleted": True}


@router.get("/jobs/{job_id}/files/{file_key}")
def download_job_file(
    job_id: str,
    file_key: str,
    request: Request,
    auth: AuthContext = Depends(require_scope("model:read", allow_guest=True)),
    db: Session = Depends(get_db),
):
    user = auth.user
    tenant_id = auth.tenant_id
    if file_key == "zip_pack":
        require_plan_feature("zip_packs", db, user)
    if request.query_params.get("white_label") == "true":
        require_plan_feature("white_label_export", db, user)

    job = get_tenant_job(db, job_id, tenant_id)
    if job is None or job.status != "succeeded":
        raise HTTPException(status_code=404, detail="Report not found.")
    if file_key not in FILE_DETAILS:
        raise HTTPException(status_code=404, detail="Report not found.")

    result = json.loads(job.result_json or "{}")

    # 1. Pre-signed S3/R2 URL redirect when Object Storage is configured
    s3_keys = result.get("_s3_keys") or {}
    s3_key = s3_keys.get(file_key)
    expected_s3_prefix = f"tenants/{tenant_id}/jobs/{job_id}/"
    if s3_key and isinstance(s3_key, str) and s3_key.startswith(expected_s3_prefix) and object_store.is_s3_configured():
        try:
            presigned_url = object_store.generate_presigned_url(
                s3_key=s3_key,
                filename=Path(s3_key).name,
                expires_in=900,
                inline=(file_key == "dashboard_html"),
            )
            return RedirectResponse(url=presigned_url, status_code=307)
        except Exception as exc:
            logger.warning("Could not generate pre-signed URL for %s, falling back to local file: %s", s3_key, exc)

    # 2. Local FileResponse fallback
    file_url = (result.get("files") or {}).get(file_key)
    if file_url != f"/api/v1/jobs/{job_id}/files/{file_key}":
        raise HTTPException(status_code=404, detail="Report not found.")

    files = result.get("_private_files") or {}
    file_value = files.get(file_key)
    if not file_value:
        raise HTTPException(status_code=404, detail="Report not found.")
    base = Path(job.workspace_path).resolve()
    path = Path(file_value).resolve()
    if not path.is_relative_to(base) or not path.is_file():
        logger.error("Private report path validation failed for job %s.", job.id)
        raise HTTPException(status_code=404, detail="Report not found.")

    media_type, attachment = FILE_DETAILS[file_key]
    if request.query_params.get("inline") == "true" or file_key == "dashboard_html":
        attachment = False

    headers = {
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
        "X-Robots-Tag": "noindex, nofollow",
    }
    if file_key == "dashboard_html":
        headers["Content-Security-Policy"] = (
            "sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline' https://cdn.jsdelivr.net; "
            "style-src 'unsafe-inline' https://fonts.googleapis.com; font-src https://fonts.gstatic.com data:; "
            "img-src data:; connect-src 'none'; frame-ancestors 'self'; base-uri 'none'"
        )
    return FileResponse(
        path,
        media_type=media_type,
        filename=path.name if attachment else None,
        headers=headers,
    )


@router.get("/jobs/{job_id}/report.docx")
def download_word_report(
    job_id: str,
    purpose: str = Query(default="general", pattern="^(general|rule_11ua|fema|companies_act)$"),
    auth: AuthContext = Depends(require_scope("model:read", allow_guest=True)),
    db: Session = Depends(get_db),
) -> Response:
    """Editable Word valuation report, built on demand from the finished job's result."""
    report_purpose = get_purpose(purpose)
    job = get_tenant_job(db, job_id, auth.tenant_id)
    if job is None or job.status != "succeeded":
        raise HTTPException(status_code=404, detail="Report not found.")
    result = json.loads(job.result_json or "{}")
    if not result.get("company"):
        raise HTTPException(status_code=404, detail="Report not found.")

    content = build_word_report(result, generated_at=job.updated_at or job.created_at, purpose=report_purpose)
    record_report_bytes(db, job.id, result, "docx_report", content)
    return Response(
        content=content,
        media_type=DOCX_MEDIA_TYPE,
        headers={
            "Content-Disposition": f'attachment; filename="{report_filename(result, report_purpose)}"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "X-Robots-Tag": "noindex, nofollow",
        },
    )


@router.get("/jobs/{job_id}/preview/{file_key}")
def preview_job_file(
    job_id: str,
    file_key: str,
    request: Request,
    auth: AuthContext = Depends(require_scope("model:read", allow_guest=True)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """
    Lightweight in-browser deliverable preview endpoint.
    Returns rendered text, JSON payloads, or download coordinates for modals and tabbed viewers.
    """
    user = auth.user
    tenant_id = auth.tenant_id
    job = get_tenant_job(db, job_id, tenant_id)
    if job is None or job.status != "succeeded":
        raise HTTPException(status_code=404, detail="Valuation deliverable not found.")
    if file_key not in FILE_DETAILS:
        raise HTTPException(status_code=404, detail="Deliverable type not recognized.")

    result = json.loads(job.result_json or "{}")
    files = result.get("_private_files") or {}
    file_value = files.get(file_key)
    download_url = f"/api/v1/jobs/{job_id}/files/{file_key}"
    inline_url = f"/api/v1/jobs/{job_id}/files/{file_key}?inline=true"

    if not file_value:
        raise HTTPException(status_code=404, detail="File path not found for job.")
    base = Path(job.workspace_path).resolve()
    path = Path(file_value).resolve()
    if not path.is_relative_to(base) or not path.is_file():
        raise HTTPException(status_code=404, detail="Deliverable file not found on disk.")

    media_type, _ = FILE_DETAILS[file_key]
    response_payload = {
        "job_id": job_id,
        "file_key": file_key,
        "filename": path.name,
        "media_type": media_type,
        "file_size_bytes": path.stat().st_size,
        "download_url": download_url,
        "inline_url": inline_url,
    }

    # Text / structured payloads
    if file_key in ("investment_memo_md", "audit_certificate_json", "valuation_output_json"):
        try:
            content_str = path.read_text(encoding="utf-8")
            if file_key.endswith("_json"):
                response_payload["content_json"] = json.loads(content_str)
            else:
                response_payload["content_text"] = content_str
        except Exception as exc:
            logger.warning("Could not read preview text for %s: %s", file_key, exc)
            response_payload["error"] = str(exc)

    return response_payload


class VerifyHashRequest(BaseModel):
    hash: str | None = None
    merkle_root_sha256: str | None = None


@router.get("/audit/verify/{job_id}")
def verify_audit_ledger_by_job(
    job_id: str,
    audit_auth: Optional[AuthContext] = Depends(optional_audit_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """
    Public look-up of the record kept for a job.
    Returns its SHA-256 fingerprints and how its accounting checks came out.
    Accepts browser session or scoped API key (audit:read).
    """
    entry = get_audit_ledger_entry(db, job_id=job_id)
    if entry is None:
        raise HTTPException(
            status_code=404,
            detail=f"No record was found for job {job_id}.",
        )

    if audit_auth:
        record_api_usage(
            db,
            tenant_id=audit_auth.tenant_id,
            endpoint=f"/api/v1/audit/verify/{job_id}",
            http_status=200,
            api_key_id=getattr(audit_auth.api_key, "id", None),
            job_id=job_id,
            compute_ms=1.0,
            billable_units=0,
        )

    manifest = json.loads(entry.lineage_manifest_json or "{}")
    inv_status = manifest.get("invariant_status")
    is_verified = bool(isinstance(inv_status, dict) and inv_status.get("all_passed") is True)
    return {
        "verified": is_verified,
        "job_id": entry.job_id,
        "merkle_root_sha256": entry.merkle_root_sha256,
        "provenance_stages": {
            "stage_1_raw_input_sha256": entry.stage_1_raw_input_sha256,
            "stage_2_coa_mapping_sha256": entry.stage_2_coa_mapping_sha256,
            "stage_3_model_solve_sha256": entry.stage_3_model_solve_sha256,
            "stage_4_merkle_root_sha256": entry.merkle_root_sha256,
        },
        "invariant_status": inv_status if isinstance(inv_status, dict) else {
            "all_passed": False,
            "overall_status": "UNVERIFIED",
            "max_discrepancy": None,
        },
        "lineage_nodes_count": len(manifest.get("lineage_nodes", [])),
        "created_at": entry.created_at.isoformat() if entry.created_at else None,
        "attestation": (
            "This certificate ID was recorded when the report was made, and its checks passed. This is not an audit."
            if is_verified
            else "A record exists, but its checks did not all pass or were not recorded."
        ),
    }


@router.post("/audit/verify-hash")
def verify_audit_ledger_by_hash(
    payload: VerifyHashRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """
    Looks up any hash (Merkle root or raw input SHA-256) among the recorded ones.
    """
    target_hash = (payload.merkle_root_sha256 or payload.hash or "").strip().lower()
    if not target_hash:
        raise HTTPException(status_code=400, detail="Missing hash to verify.")

    entry = find_audit_entry_by_hash(db, target_hash)
    if entry is None:
        return {
            "verified": False,
            "query_hash": target_hash,
            "message": "No record has this fingerprint. The file may have been changed, or it was not made by Parvouch (formerly ValuCore).",
        }

    manifest = json.loads(entry.lineage_manifest_json or "{}")
    inv_status = manifest.get("invariant_status")
    is_verified = bool(isinstance(inv_status, dict) and inv_status.get("all_passed") is True)
    return {
        "verified": is_verified,
        "match_type": "merkle_root" if entry.merkle_root_sha256.lower() == target_hash else "raw_input",
        "job_id": entry.job_id,
        "merkle_root_sha256": entry.merkle_root_sha256,
        "stages": {
            "stage_1": entry.stage_1_raw_input_sha256,
            "stage_2": entry.stage_2_coa_mapping_sha256,
            "stage_3": entry.stage_3_model_solve_sha256,
            "stage_4": entry.merkle_root_sha256,
        },
        "invariant_status": inv_status if isinstance(inv_status, dict) else {},
        "created_at": entry.created_at.isoformat() if entry.created_at else None,
    }
