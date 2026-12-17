"""The audit annexure: one page a valuer can attach to a report and hand to anyone.

Shared by the PDF and Word reports so both say the same thing. It states only what
the system knows: where the numbers came from, which checks ran, and the IDs needed
to verify a copy. It never certifies the valuation conclusion itself.
"""
from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Any

TITLE = "Annexure: audit certificate"
SCOPE_NOTE = (
    "This certificate shows what went into the model and lets anyone confirm the file is unchanged "
    "since it was issued. It does not certify the conclusion of value, which is the valuer's own."
)


def verify_address() -> str:
    base = (os.environ.get("PUBLIC_APP_URL") or "").strip().rstrip("/")
    return f"{base}/verify" if base else "the /verify page on the ValuCore site"


def _pass_fail(passed: bool | None) -> str:
    if passed is None:
        return "Not run"
    return "Passed" if passed else "Failed"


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
    """Rows for the annexure, or None when no real audit certificate exists for this report."""
    certificate_id = str(meta.get("merkle_root_sha256") or "")
    if len(certificate_id) != 64:
        return None
    provenance = meta.get("provenance_ledger")
    source_hash = str(getattr(provenance, "stage_1_raw_input_sha256", "") or meta.get("source_sha256") or "")
    max_disc = meta.get("max_discrepancy")
    balanced = None if max_disc is None else float(max_disc) < 1e-4
    rows = [
        ("Company", str(meta.get("name") or "")),
        ("Issued on", issued_on),
        ("Source", _source_line(meta)),
    ]
    if meta.get("source_hash_unavailable"):
        rows.append(("Source fingerprint (SHA-256)", "Not available: the source could not be re-read"))
    elif len(source_hash) == 64:
        rows.append(("Source fingerprint (SHA-256)", source_hash))
    largest = "" if max_disc is None else f" (largest difference {float(max_disc):.2f})"
    rows += [
        ("Balance sheet balances in every year", _pass_fail(balanced) + largest),
        ("Excel formulas scanned for errors", _pass_fail(meta.get("formula_scan_clean"))),
        ("Audit certificate ID (SHA-256)", certificate_id),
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
