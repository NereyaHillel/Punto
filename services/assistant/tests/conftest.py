import os

import pytest

from assistant.settings import Settings

# Tests never talk to Langfuse, whatever the developer's .env or shell holds. Set before
# anything imports assistant.main, which builds the app (and its tracer) on import.
os.environ["LANGFUSE_PUBLIC_KEY"] = os.environ["LANGFUSE_SECRET_KEY"] = ""


@pytest.fixture
def settings() -> Settings:
    return Settings(_env_file=None)


@pytest.fixture
def anyio_backend():
    return "asyncio"
