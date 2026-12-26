"""The certificate annexure: one page a valuer can attach to a report and hand to anyone.

Shared by the PDF and Word reports so both say the same thing. It states only what
the system knows: where the numbers came from, which checks ran, and the IDs needed
to verify a copy. It never certifies the valuation conclusion itself.
"""
from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Any

from src.exporters.model_checks import model_checks

TITLE = "Annexure: authenticity certificate"
SCOPE_NOTE = (
    "This certificate shows what went into the model and lets anyone confirm the file is unchanged "
    "since it was issued. The checks below are automatic checks run by the software. This is not an audit, and no "
    "auditor has examined the figures. The conclusion of value is the valuer's own."
)


def verify_address() -> str:
    base = (os.environ.get("PUBLIC_APP_URL") or "").strip().rstrip("/")
    return f"{base}/verify" if base else "the /verify page on the Parvouch site"


def source_label_for(company: Mapping[str, Any]) -> str:
    """Name a fetched company's source from what the fetcher recorded, never from its type."""
    source = str(company.get("data_source") or "").strip()
    tier = str(company.get("data_tier") or "").strip()
    if not source:
        return ""
    return f"{source} ({tier})" if tier else source


def _source_line(meta: Mapping[str, Any]) -> str:
    """Say what was hashed, as the producer stated it. Never guess the kind of source."""
    if meta.get("source_file"):
        return f"Uploaded file: {meta['source_file']}"
    label = str(meta.get("source_label") or "").strip()
    return label or "Not recorded"


def annexure_rows(meta: Mapping[str, Any], issued_on: str) -> list[tuple[str, str]] | None:
    """Rows for the annexure, or None when no real certificate exists for this report."""
    certificate_id = str(meta.get("merkle_root_sha256") or "")
    if len(certificate_id) != 64:
        return None
    provenance = meta.get("provenance_ledger")
    source_hash = str(getattr(provenance, "stage_1_raw_input_sha256", "") or meta.get("source_sha256") or "")
    rows = [
        ("Company", str(meta.get("name") or "")),
        ("Issued on", issued_on),
        ("Source", _source_line(meta)),
    ]
    if meta.get("source_hash_unavailable"):
        rows.append(("Source fingerprint (SHA-256)", "Not available: the source could not be re-read"))
    elif len(source_hash) == 64:
        rows.append(("Source fingerprint (SHA-256)", source_hash))
    rows += [
        *((check.name, check.result) for check in model_checks(meta)),
        ("Certificate ID (SHA-256)", certificate_id),
        ("How to check a copy", _how_to_check(meta)),
    ]
    return rows


def _how_to_check(meta: Mapping[str, Any]) -> str:
    """Promise an online check only for reports the hosted service registers."""
    if not meta.get("registered_online"):
        return ("This report was produced outside the hosted service, so it is not registered for "
                "online checks. Compare the certificate ID with the one the issuer holds.")
    return (f"Upload the file at {verify_address()} to confirm it is unchanged. The file stays on your "
            "computer; only its fingerprint is checked. Entering the certificate ID confirms the "
            "certificate exists, not that a copy is unchanged.")
