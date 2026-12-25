"""Checking an uploaded file must not keep everybody else on the website waiting."""
from __future__ import annotations

import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pandas as pd
import pytest

from app import app
from src.ingestion.ingester import UniversalIngester
from src.ingestion.normalizer import NormalizedFinancials

ACCOUNTS = b"Particulars,FY24,FY25\nSales,1380,1560\nTotal assets,1021,1218\n"
LONGEST_WAIT = 3  # seconds


async def _check(visitor: httpx.AsyncClient) -> httpx.Response:
    return await visitor.post("/api/v1/model/inspect-upload", files={"file": ("accounts.csv", ACCOUNTS, "text/csv")})


@pytest.mark.parametrize("files", [1, 5])
def test_the_site_answers_others_while_files_are_checked(monkeypatch: pytest.MonkeyPatch, files: int) -> None:
    begun, may_end = threading.Event(), threading.Event()
    read = UniversalIngester.ingest_file

    def read_slowly(self: UniversalIngester, path: str) -> NormalizedFinancials:
        begun.set()
        assert may_end.wait(LONGEST_WAIT), "nobody else was answered until the file was read"
        return read(self, path)

    async def visit() -> tuple[int, list[bool], list[httpx.Response]]:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as visitor:
            checks = [asyncio.create_task(_check(visitor)) for _ in range(files)]
            while not begun.is_set():
                await asyncio.sleep(0.01)
            health = await visitor.get("/api/v1/health")
            done = [check.done() for check in checks]
            may_end.set()
            return health.status_code, done, await asyncio.gather(*checks)

    monkeypatch.setattr(UniversalIngester, "ingest_file", read_slowly)
    health, done, answers = asyncio.run(visit())

    assert (health, done) == (200, [False] * files)
    assert [(answer.status_code, answer.json()["summary"]["latest_revenue"]) for answer in answers] == [(200, 1560)] * files


def test_only_one_pdf_is_read_at_a_time(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """PyMuPDF does not support threads: used by two at once it can give wrong figures or crash the site."""
    now, most, counting = 0, 0, threading.Lock()

    def read(_: Path) -> pd.DataFrame:
        nonlocal now, most
        with counting:
            now += 1
            most = max(most, now)
        time.sleep(0.05)
        with counting:
            now -= 1
        return pd.DataFrame([["Sales", 1380, 1560]], columns=["Particulars", "FY24", "FY25"])

    monkeypatch.setattr(UniversalIngester, "_read_pdf", staticmethod(read))
    path = tmp_path / "accounts.pdf"
    path.write_bytes(b"%PDF-1.7")
    with ThreadPoolExecutor(4) as several:
        reads = list(several.map(lambda _: UniversalIngester().ingest_file(str(path)).revenue, range(4)))

    assert (reads, most) == ([[1380, 1560]] * 4, 1)
