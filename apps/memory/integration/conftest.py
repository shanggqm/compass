import pytest

from .db_support import isolated_database


@pytest.fixture
def owned_database(monkeypatch):
    with isolated_database(monkeypatch):
        yield
