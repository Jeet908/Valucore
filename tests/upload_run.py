"""Runs the upload worker on a file the way the website does."""
from __future__ import annotations

import uuid
from pathlib import Path

from src.portal import database
from src.portal.database import Job, User, init_database, record_api_usage
from src.workers import tasks


def run_upload(tmp_path: Path, upload: Path, chosen: dict[str, str] | None = None) -> tuple[dict, str, str]:
    """`chosen` is the unit and currency picked on the page. Returns the result, the job and its owner."""
    init_database()
    user_id, job_id = f"guest_{uuid.uuid4().hex}", str(uuid.uuid4())
    with database.SessionLocal() as db:
        db.add(User(id=user_id, email=f"{user_id}@guest.valucore.local", org_id=user_id, email_verified=True))
        db.commit()
        db.add(Job(id=job_id, user_id=user_id, tenant_id=user_id, kind="file_upload", status="pending",
                   workspace_path=str(tmp_path), input_name=upload.name))
        db.commit()
        record_api_usage(db, tenant_id=user_id, endpoint="/api/v1/model/generate-pack", job_id=job_id)
    run = getattr(tasks.generate_pack_task, "run", None)
    args = (job_id, user_id, str(upload), None, chosen)
    return (run(*args) if run else tasks.generate_pack_task(None, *args)), job_id, user_id
