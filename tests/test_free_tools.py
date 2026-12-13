"""Free calculator pages: served, listed in the sitemap, and their JS logic tests pass."""
import shutil
import subprocess  # nosec B404 - runs the repo's own Node unit tests
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import app

ROOT = Path(__file__).resolve().parents[1]


def test_rule_11ua_page_is_served_and_listed():
    client = TestClient(app)
    page = client.get("/tools/rule-11ua-calculator")
    assert page.status_code == 200
    assert "(A + B + C + D − L) × PV ÷ PE" in page.text
    assert "/static/modules/rule11ua_page.js" in page.text
    assert client.get("/static/modules/rule11ua.js").status_code == 200
    assert "/tools/rule-11ua-calculator" in client.get("/sitemap.xml").text


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
def test_rule_11ua_logic_node_suite_passes():
    node = shutil.which("node")
    result = subprocess.run(  # nosec B603 - fixed arguments, no user input
        [node, "--test", str(ROOT / "tests" / "js")],
        capture_output=True, text=True, timeout=120, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
