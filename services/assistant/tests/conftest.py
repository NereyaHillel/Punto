import pytest

from assistant.settings import Settings


@pytest.fixture
def settings() -> Settings:
    return Settings(_env_file=None)


@pytest.fixture
def anyio_backend():
    return "asyncio"
