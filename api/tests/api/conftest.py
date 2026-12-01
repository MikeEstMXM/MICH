from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from mich_api.config import Settings
from mich_api.main import create_app
from . import world


@pytest.fixture(scope="session")
def data_dir(tmp_path_factory):
    return world.build(tmp_path_factory.mktemp("data"))


@pytest.fixture(scope="session")
def index_dir(tmp_path_factory):
    return world.build_index(tmp_path_factory.mktemp("index"))


@pytest.fixture(scope="session")
def settings(data_dir, index_dir, tmp_path_factory):
    return Settings(data_dir=data_dir, index_dir=index_dir, cache_dir=tmp_path_factory.mktemp("cache"), run_rate_burst=1000, run_rate_per_min=1000,
                    light_rate_burst=1000, light_rate_per_min=1000)


@pytest.fixture(scope="session")
def client(settings):
    with TestClient(create_app(settings)) as c:
        yield c


def run(client, h, **params):
    return client.get("/api/backtest", params={"h": h, "from": "2024-01-02", "to": world.S[-1].isoformat(), "slip": "0", "fill": "close", **params})
