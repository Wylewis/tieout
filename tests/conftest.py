from __future__ import annotations

import pytest

# Settings read these from the environment; a developer's shell must not change test results.
_TIEOUT_ENV = (
    "SEC_USER_AGENT",
    "TIEOUT_CACHE_DIR",
    "TIEOUT_OFFLINE",
    "TIEOUT_SEC_MAX_RPS",
    "TIEOUT_SEC_PINNED",
)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(autouse=True)
def _hermetic_env(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    if request.node.get_closest_marker("live"):
        return  # live tests use the real configuration on purpose
    for name in _TIEOUT_ENV:
        monkeypatch.delenv(name, raising=False)
