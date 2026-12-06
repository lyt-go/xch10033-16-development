"""pytest 公共夹具：每个测试会话使用独立临时 SQLite，避免污染开发库。"""
from __future__ import annotations

import os
import pathlib
import tempfile

_DB_DIR = pathlib.Path(tempfile.mkdtemp(prefix="rp-pytest-"))
os.environ["WORKBENCH_DB"] = str(_DB_DIR / "pytest-review-package.sqlite3")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.review_package.service import review_package_service  # noqa: E402


@pytest.fixture
def client() -> TestClient:
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(autouse=True)
def reset_review_scenario() -> None:
    """每个用例回到「V1 边界 + 四个章节 + 无下载/补审」的种子状态。"""
    review_package_service.reset_scenario()
    yield
