"""Dedicated Agent test host. Freeze prompt time and inject the C10 query-only outage."""

import os
from copy import copy
from pathlib import Path
from urllib.parse import urlsplit

from compass_agent.context_runtime import run_facts
from compass_agent.documents.embeddings import EmbeddingUnavailable
from compass_agent.execution_context import current_execution
from compass_agent.main import app
from compass_agent.memory.client import MemoryServiceClient

from .fixtures import AS_OF, fixture_id, login

if not urlsplit(os.environ["DATABASE_URL"]).path.startswith("/compass_agent_test_"):
    raise RuntimeError("A dedicated Agent test database is required")

_facts = run_facts.facts_for
_from_settings = MemoryServiceClient.from_settings


def frozen_facts(context, accepted_at, environment, search=None):
    return _facts(context, AS_OF, environment, search)


def configured(settings, trusted, engine=None, trace_sink=None):
    client = _from_settings(settings, trusted, engine, trace_sink)
    if client and trusted.actor_user_id == fixture_id(login("treatment", "C10")):

        async def unavailable(texts):
            journal = current_execution.get()
            if journal is not None:
                output = Path(os.environ["COMPASS_MEMORY_EVAL_OUTPUT"])
                output.mkdir(parents=True, exist_ok=True, mode=0o700)
                (output / f"{journal.run_id}.query-outage").touch(mode=0o600)
            raise EmbeddingUnavailable("evaluation_query_outage")

        # C10 is read-only. Fail only an embedding requested by the search tool.
        faulted = copy(client)
        faulted._embed_texts = unavailable
        original = client.vector

        async def vector(text, timeout):
            if timeout <= client.search_timeout_seconds:
                return await faulted.vector(text, timeout)
            return await original(text, timeout)

        client.vector = vector
    return client


run_facts.facts_for = frozen_facts
MemoryServiceClient.from_settings = staticmethod(configured)

__all__ = ["app"]
