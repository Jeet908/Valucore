"""The industry averages can be rebuilt from the published files without saving them by hand."""
from __future__ import annotations

from pathlib import Path

import httpx
import pytest

pytest.importorskip("xlrd")  # only needed to rebuild the figures, so it is not installed with the app

from financial_engine.benchmarks import dataset  # noqa: E402
from scripts import build_damodaran_benchmarks as builder  # noqa: E402


def test_it_fetches_exactly_the_files_the_saved_figures_name(monkeypatch, tmp_path):
    asked = []

    def get(url: str, **_: object) -> httpx.Response:
        asked.append(url)
        return httpx.Response(200, content=url.encode(), request=httpx.Request("GET", url))

    monkeypatch.setattr(builder.httpx, "get", get)
    builder.download(tmp_path)
    published = {file["url"] for region in dataset()["regions"].values() for file in region["files"].values()}
    assert set(asked) == published and len(asked) == 20
    for url in published:
        assert (tmp_path / Path(url).name).read_bytes() == url.encode()


def test_a_file_that_cannot_be_fetched_leaves_the_saved_figures_alone(monkeypatch):
    def refuse(url: str, **_: object) -> httpx.Response:
        return httpx.Response(404, request=httpx.Request("GET", url))

    saved = builder.OUTPUT.read_bytes()
    monkeypatch.setattr(builder.httpx, "get", refuse)
    with pytest.raises(httpx.HTTPStatusError):
        builder.main(["build", "--download"])
    assert builder.OUTPUT.read_bytes() == saved
