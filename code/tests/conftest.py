"""Keep integration tests available without redistributing private inputs."""

from pathlib import Path

import pytest


@pytest.fixture(scope="session")
def private_inputs():
    root = Path(__file__).resolve().parents[2]
    if not (root / "dataset").exists():
        pytest.skip("requires the private campaign archive and reviewed media index")
