import pytest
from conftest import require_test_database


def test_rejects_a_non_test_database():
    with pytest.raises(pytest.UsageError, match="_test"):
        require_test_database("postgresql+psycopg://punto:punto@127.0.0.1:5432/punto")


def test_accepts_a_test_database():
    url = "postgresql+psycopg://punto:punto@127.0.0.1:5432/punto_test"
    assert require_test_database(url) == url
