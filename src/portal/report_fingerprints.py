"""Fingerprints of finished report files, so anyone holding a copy can check it.

A report's own annexure cannot contain the hash of the file it sits in, so the
annexure prints the audit certificate ID and the file's SHA-256 is recorded here
when the file is made. The public verify page looks a copy up by either.
"""
from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Mapping
from pathlib import Path

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .database import AuditLedgerEntry, Job, ReportFingerprint

logger = logging.getLogger(__name__)

SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
CHUNK_BYTES = 1024 * 1024

# Only files a client is handed. JSON and Markdown working files are left out.
FILE_KINDS: dict[str, str] = {
    "pdf_tearsheet": "PDF report",
    "docx_report": "Word report",
    "xlsx_model": "Excel model",
    "engine_model_xlsx": "Excel model",
    "pptx_pitchbook": "Presentation",
    "zip_pack": "Report pack (.zip)",
}


def is_sha256(value: str) -> bool:
    return bool(SHA256_PATTERN.match(value))


def sha256_of_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _record(db: Session, *, sha256: str, file_kind: str, job_id: str, certificate_id: str,
            company_name: str, checks_passed: bool) -> None:
    if db.query(ReportFingerprint.id).filter(ReportFingerprint.sha256 == sha256).first():
        return
    db.add(ReportFingerprint(
        sha256=sha256,
        file_kind=file_kind,
        job_id=job_id,
        certificate_id=certificate_id,
        company_name=company_name[:255],
        checks_passed=checks_passed,
    ))


def record_report_files(db: Session, job_id: str, result: Mapping) -> int:
    """Fingerprint every client-facing file of a finished job. Returns how many were stored."""
    certificate_id = str(result.get("merkle_root_sha256") or "")
    if not is_sha256(certificate_id):
        return 0
    company_name = str((result.get("company") or {}).get("name") or "")
    checks_passed = bool((result.get("accounting_audit") or {}).get("is_valid"))
    stored = 0
    for key, file_path in (result.get("_private_files") or {}).items():
        if key not in FILE_KINDS or not file_path or not Path(file_path).is_file():
            continue
        _record(db, sha256=sha256_of_file(Path(file_path)), file_kind=key, job_id=job_id,
                certificate_id=certificate_id, company_name=company_name, checks_passed=checks_passed)
        stored += 1
    try:
        db.commit()
    except IntegrityError:
        # The same bytes were recorded by a parallel request; the existing row stands.
        db.rollback()
    return stored


def record_report_bytes(db: Session, job_id: str, result: Mapping, file_kind: str, content: bytes) -> None:
    """Fingerprint a report built on request, such as the Word report."""
    certificate_id = str(result.get("merkle_root_sha256") or "")
    if not is_sha256(certificate_id):
        return
    _record(db, sha256=hashlib.sha256(content).hexdigest(), file_kind=file_kind, job_id=job_id,
            certificate_id=certificate_id,
            company_name=str((result.get("company") or {}).get("name") or ""),
            checks_passed=bool((result.get("accounting_audit") or {}).get("is_valid")))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()


def _public_view(*, match: str, certificate_id: str, company_name: str, checks_passed: bool,
                 issued_at, file_kind: str | None = None) -> dict:
    return {
        "verified": True,
        "match": match,
        "file_kind": FILE_KINDS.get(file_kind or "", None),
        "company": company_name or None,
        "certificate_id": certificate_id,
        "checks_passed": checks_passed,
        "issued_at": issued_at.isoformat() if issued_at else None,
    }


def _company_for_job(db: Session, job_id: str) -> str:
    import json

    job = db.get(Job, job_id)
    if job is None or not job.result_json:
        return ""
    try:
        return str((json.loads(job.result_json).get("company") or {}).get("name") or "")
    except ValueError:
        return ""


def look_up(db: Session, sha256: str) -> dict:
    """Public lookup by a file's SHA-256 or by an audit certificate ID. Never exposes tenant data."""
    row = db.query(ReportFingerprint).filter(ReportFingerprint.sha256 == sha256).first()
    if row is not None:
        return _public_view(match="file", certificate_id=row.certificate_id, company_name=row.company_name,
                            checks_passed=row.checks_passed, issued_at=row.created_at, file_kind=row.file_kind)

    row = db.query(ReportFingerprint).filter(ReportFingerprint.certificate_id == sha256).first()
    if row is not None:
        return _public_view(match="certificate", certificate_id=row.certificate_id, company_name=row.company_name,
                            checks_passed=row.checks_passed, issued_at=row.created_at)

    entry = db.query(AuditLedgerEntry).filter(AuditLedgerEntry.merkle_root_sha256 == sha256).first()
    if entry is not None:
        import json

        manifest = json.loads(entry.lineage_manifest_json or "{}")
        status = manifest.get("invariant_status") or {}
        return _public_view(match="certificate", certificate_id=entry.merkle_root_sha256,
                            company_name=_company_for_job(db, entry.job_id),
                            checks_passed=bool(status.get("all_passed")), issued_at=entry.created_at)
    return {"verified": False}
