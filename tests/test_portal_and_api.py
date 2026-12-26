"""
Comprehensive integration tests for Subagent B:
- Client portal (GET / and GET /portal)
- API health check (GET /api/v1/health)
- Zero-click Valuation Pack Generation (POST /api/v1/model/generate-pack)
- Dynamic download route (GET /api/v1/model/download/{filename}) for .zip, .xlsx, .pdf, .pptx
- Verification of WordPress embed & Portal HTML
"""

import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from src.ingestion import api
from src.ingestion.api import app
from tests.test_upload_results import _accounts

client = TestClient(app)

def test_portal_routes():
    # GET /
    r1 = client.get("/app")
    assert r1.status_code == 200
    assert "text/html" in r1.headers.get("content-type", "")
    assert "Parvouch" in r1.text
    assert "/api/v1/model/generate-pack" in r1.text

    # GET /portal
    r2 = client.get("/portal")
    assert r2.status_code == 200
    assert "text/html" in r2.headers.get("content-type", "")
    assert r2.content == r1.content

def test_health():
    resp = client.get("/api/v1/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["service"] == "financial-modeling-engine"

@pytest.mark.parametrize("route", ["generate-pack", "generate"])
def test_a_json_file_is_read_in_time_order(route, monkeypatch, tmp_path):
    """The forecast starts from the latest year, whichever year the file lists first."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(api, "OUTPUTS_DIR", tmp_path / "outputs")
    (tmp_path / "outputs").mkdir()
    oldest_first = {**_accounts(), "periods": ["FY23", "FY24", "FY25"]}
    newest_first = {key: line[::-1] if isinstance(line, list) else line for key, line in oldest_first.items()}
    answers = [client.post(f"/api/v1/model/{route}", files={"file": ("acme.json", json.dumps(accounts), "application/json")})
               for accounts in (oldest_first, newest_first)]
    assert [answer.status_code for answer in answers] == [200, 200], answers[0].text
    assert answers[0].json() == answers[1].json()


def test_generate_pack_endpoint():
    sample_file = Path("inputs/clean_infosys_ind_as.xlsx")
    assert sample_file.exists(), f"Sample file {sample_file} not found"

    with open(sample_file, "rb") as f:
        resp = client.post(
            "/api/v1/model/generate-pack",
            files={"file": (sample_file.name, f, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )

    assert resp.status_code == 200, f"Error {resp.status_code}: {resp.text}"
    data = resp.json()

    # Validate schema
    assert data["status"] == "success"
    assert "pack_filename" in data
    assert data["pack_filename"].endswith(".zip")
    assert "zip_download_url" in data
    assert "xlsx_download_url" in data
    assert "pdf_download_url" in data
    assert "pptx_download_url" in data

    # Validate metadata
    assert "metadata" in data
    meta = data["metadata"]
    assert "name" in meta
    assert "currency" in meta
    assert "standard" in meta

    # Validate preview dict
    assert "preview" in data
    prev = data["preview"]
    assert "ev_base" in prev
    assert "equity_base" in prev
    assert "ev_bull" in prev
    assert "ev_bear" in prev
    assert "price_per_share" in prev

    # Test file downloads and MIME types
    dl_zip = client.get(data["zip_download_url"])
    assert dl_zip.status_code == 200
    assert dl_zip.headers.get("content-type") == "application/zip"

    dl_xlsx = client.get(data["xlsx_download_url"])
    assert dl_xlsx.status_code == 200
    assert "spreadsheetml" in dl_xlsx.headers.get("content-type", "")

    dl_pdf = client.get(data["pdf_download_url"])
    assert dl_pdf.status_code == 200
    assert dl_pdf.headers.get("content-type") == "application/pdf"

    dl_pptx = client.get(data["pptx_download_url"])
    assert dl_pptx.status_code == 200
    assert "presentationml" in dl_pptx.headers.get("content-type", "")

def test_wordpress_embed_html():
    embed_path = Path("src/portal/wordpress_saaslauncher_embed.html")
    assert embed_path.exists()
    content = embed_path.read_text(encoding="utf-8")
    assert "Parvouch" in content
    assert "/api/v1/model/generate-pack" in content
    assert "valucore.onrender.com" in content
    assert "valucore.onrender.com" in content

if __name__ == "__main__":
    test_portal_routes()
    test_health()
    test_generate_pack_endpoint()
    test_wordpress_embed_html()
    print("ALL SUBAGENT B TESTS PASSED SUCCESSFULLY!")
