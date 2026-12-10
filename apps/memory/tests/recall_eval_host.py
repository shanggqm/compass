"""Dedicated test server for time-stable current and historical Memory reads."""

import os
from datetime import UTC, datetime
from urllib.parse import urlsplit

from compass_memory.main import app, recall_clock

if not urlsplit(os.environ["MEMORY_DATABASE_URL"]).path.startswith("/compass_memory_test_"):
    raise RuntimeError("Dedicated Memory test database required")
app.dependency_overrides[recall_clock] = lambda: datetime(2025, 12, 1, tzinfo=UTC)
