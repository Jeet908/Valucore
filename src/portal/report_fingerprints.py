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

from sqlalchemy.exc import IntegrityError, SQLAlchemyError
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


def _already_recorded(db: Session, sha256: str) -> bool:
    return db.query(ReportFingerprint.id).filter(ReportFingerprint.sha256 == sha256).first() is not None


def _record(db: Session, *, sha256: str, file_kind: str, job_id: str, certificate_id: str,
            company_name: str, checks_passed: bool) -> bool:
    """Add one fingerprint in its own savepoint, so a duplicate only skips itself.

    The lookup runs inside the savepoint too: on Postgres a failed statement outside one
    would abort the caller's whole transaction, job status included.
    """
    try:
        with db.begin_nested():
            if _already_recorded(db, sha256):
                return False
            db.add(ReportFingerprint(
                sha256=sha256,
                file_kind=file_kind,
                job_id=job_id,
                certificate_id=certificate_id,
                company_name=company_name[:255],
                checks_passed=checks_passed,
            ))
    except IntegrityError:
        # A parallel job recorded the same bytes first; its row stands.
        return False
    except SQLAlchemyError:
        logger.exception("Could not record a report fingerprint for job %s", job_id)
        return False
    return True


def _commit(db: Session, job_id: str) -> bool:
    try:
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        logger.exception("Could not store report fingerprints for job %s", job_id)
        return False
    return True


def record_report_files(db: Session, job_id: str, result: Mapping, *, commit: bool = True) -> int:
    """Fingerprint every client-facing file of a finished job. Returns how many were stored.

    With commit=False the rows join the caller's transaction and land with its commit,
    for producers that already hold a write lock (SQLite) and mark the job done in it.
    """
    certificate_id = str(result.get("merkle_root_sha256") or "")
    if not is_sha256(certificate_id):
        return 0
    company_name = str((result.get("company") or {}).get("name") or "")
    checks_passed = bool((result.get("accounting_audit") or {}).get("is_valid"))
    stored = 0
    try:
        for key, file_path in (result.get("_private_files") or {}).items():
            if key not in FILE_KINDS or not file_path:
                continue
            try:
                if not Path(file_path).is_file():
                    continue
                digest = sha256_of_file(Path(file_path))
            except OSError:
                # One unreadable file only skips itself; the others are still recorded.
                logger.warning("Could not read %s to fingerprint it for job %s", key, job_id, exc_info=True)
                continue
            stored += _record(db, sha256=digest, file_kind=key, job_id=job_id,
                              certificate_id=certificate_id, company_name=company_name, checks_passed=checks_passed)
    except SQLAlchemyError:
        logger.exception("Could not record report fingerprints for job %s", job_id)
        if commit:
            db.rollback()
        return 0
    if not commit:
        return stored
    return stored if _commit(db, job_id) else 0


def record_report_bytes(db: Session, job_id: str, result: Mapping, file_kind: str, content: bytes) -> None:
    """Fingerprint a report built on request, such as the Word report.

    Never raises: the download is still served if the fingerprint cannot be stored.
    That copy then verifies by certificate ID only, which the failure log records.
    """
    certificate_id = str(result.get("merkle_root_sha256") or "")
    if not is_sha256(certificate_id):
        return
    try:
        _record(db, sha256=hashlib.sha256(content).hexdigest(), file_kind=file_kind, job_id=job_id,
                certificate_id=certificate_id,
                company_name=str((result.get("company") or {}).get("name") or ""),
                checks_passed=bool((result.get("accounting_audit") or {}).get("is_valid")))
    except SQLAlchemyError:
        db.rollback()
        logger.exception("Could not record the %s fingerprint for job %s", file_kind, job_id)
        return
    _commit(db, job_id)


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

    return _look_up_certificate(db, sha256)


def _look_up_certificate(db: Session, certificate_id: str) -> dict:
    """Combine every report and ledger entry with this ID before naming a company.

    The same inputs give the same certificate ID, so one ID can belong to several
    reports, and a report may sit in only one of the two records. The company is named
    only when all of them agree, and the checks pass only when all of them passed.
    """
    import json

    # (company, checks passed, issued at) per job, so one job is never counted twice.
    by_job: dict[str, tuple[str, bool, object]] = {}
    for row in db.query(ReportFingerprint).filter(ReportFingerprint.certificate_id == certificate_id):
        by_job.setdefault(row.job_id, (row.company_name, row.checks_passed, row.created_at))
    for entry in db.query(AuditLedgerEntry).filter(AuditLedgerEntry.merkle_root_sha256 == certificate_id):
        if entry.job_id in by_job:
            continue
        manifest = json.loads(entry.lineage_manifest_json or "{}")
        passed = bool((manifest.get("invariant_status") or {}).get("all_passed"))
        by_job[entry.job_id] = (_company_for_job(db, entry.job_id), passed, entry.created_at)
    if not by_job:
        return {"verified": False}
    records = list(by_job.values())
    companies = {company for company, _, _ in records}
    return _public_view(match="certificate", certificate_id=certificate_id,
                        company_name=companies.pop() if len(companies) == 1 else "",
                        checks_passed=all(passed for _, passed, _ in records),
                        issued_at=min(issued for _, _, issued in records))
