import json
from pathlib import Path
from typing import Any

import pytest

from floodalley.common.config import AoiConfig, Settings, load_aoi

FIXTURES = Path(__file__).parent / "fixtures"


def fixture_json(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text())


def fixture_text(name: str) -> str:
    return (FIXTURES / name).read_text()


@pytest.fixture()
def settings() -> Settings:
    # unit tests never talk to real services; endpoints point nowhere on purpose
    return Settings(
        database_url="postgresql://unit:test@localhost:1/none",
        s3_endpoint_url="http://localhost:1",
    )


@pytest.fixture()
def aoi() -> AoiConfig:
    return load_aoi(Path(__file__).parent.parent / "configs" / "aoi.yaml")
