import os
import re
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql

APP = Path(__file__).resolve().parents[1]


def cli(*args, success=True):
    result = subprocess.run(
        [sys.executable, str(APP / "scripts/database.py"), *args], text=True, capture_output=True
    )
    assert (result.returncode == 0) is success, result.stdout + result.stderr
    return result.stdout.strip()


def dsn(name):
    return os.environ[name].replace("postgresql+psycopg://", "postgresql://", 1)


@contextmanager
def isolated_database(monkeypatch):
    suffix = uuid4().hex[:10]
    for source, target in (
        ("MEMORY_TEST_ADMIN_URL", "MEMORY_PROVISION_DATABASE_URL"),
        ("MEMORY_TEST_MIGRATION_DATABASE_URL", "MEMORY_MIGRATION_DATABASE_URL"),
        ("MEMORY_TEST_DATABASE_URL", "MEMORY_DATABASE_URL"),
    ):
        if source not in os.environ:
            pytest.fail(f"Set {source} for the PostgreSQL 17 integration suite")
        url = urlsplit(dsn(source))
        if source != "MEMORY_TEST_ADMIN_URL":
            assert re.fullmatch(r"/compass_memory_test_[a-z0-9_]{1,30}", url.path)
            url = url._replace(path=url.path + "_" + suffix)
        monkeypatch.setenv(target, url.geturl())
    monkeypatch.setenv("COMPASS_MEMORY_INTERNAL_TOKEN", "integration-test")
    name = urlsplit(dsn("MEMORY_DATABASE_URL")).path[1:]
    with psycopg.connect(dsn("MEMORY_PROVISION_DATABASE_URL"), autocommit=True) as admin:
        assert admin.info.server_version // 10000 == 17
        assert not admin.execute("SELECT 1 FROM pg_database WHERE datname=%s", (name,)).fetchone()
        try:
            assert cli("provision") == "provisioned"
            yield
        finally:
            registered = admin.execute(
                "SELECT shobj_description(oid,'pg_database') FROM pg_database WHERE datname=%s",
                (name,),
            ).fetchone()
            if registered == ("compass:memory/main",):
                admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))
